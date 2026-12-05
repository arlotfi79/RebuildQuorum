"""Quorum policies (the build brief, 6.6, with the rules in docs/message-profile.md section 4).

``decide(policy, task, release)`` returns a verdict dict or raises ``Pending`` with the
keys of model prompts that have no answer yet. Every exchange with a rebuilder goes over
NLIP through ``common.nlip_io.send`` and ``send_group`` (the two fan-outs); blocking work runs in ``asyncio.to_thread``.
"""
from __future__ import annotations

import asyncio
import hashlib
import shutil
import tempfile
import threading
from dataclasses import dataclass, field

from pydantic import ValidationError

from agents.quorum import prompts, verify
from common import config, llm, nlip_io, schemas
from common.nlip_io import NlipError, NlipTimeout, get_part, new_message
from rebuild import compare, make_dist

POLICIES = ("quorum_verified", "majority_no_verify", "single", "byte_equal")
LABELS = ("harmless", "suspicious")


class Pending(Exception):
    """Model prompts without an answer yet (agent mode). Nothing goes to the gate."""

    def __init__(self, keys, step: str):
        self.keys = list(dict.fromkeys(k for k in keys if isinstance(k, str)))
        self.step = step
        super().__init__("%d pending prompt(s) at step %s" % (len(self.keys), step))


@dataclass
class Report:
    name: str
    status: str                       # ok | failed | timeout | pending
    attempts: int = 1
    error: str | None = None
    evidence: dict | None = None
    assessments: dict = field(default_factory=dict)  # own difference id -> {"label", "reason"}
    pending_keys: list = field(default_factory=list)


# ---------------------------------------------------------------- talking to rebuilders

def _pending_keys(rsp) -> list | None:
    p = get_part(rsp, "pending")
    if p is None:
        return None
    keys = p.get("keys")
    return [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []


def parse_report(name: str, rsp, task: dict) -> Report:
    raw_ev, raw_as = get_part(rsp, "evidence"), get_part(rsp, "assessment")
    if raw_ev is None or raw_as is None:
        err = get_part(rsp, "error")  # send() raises on an error part; this covers a reply passed in
        why = ("error reply: %s" % err.get("message")) if err else "reply has no evidence or assessment part"
        return Report(name, "failed", error=why)
    try:
        ev = schemas.evidence_dump(schemas.Evidence.model_validate(raw_ev))
        al = schemas.AssessmentList.model_validate(raw_as)
    except ValidationError as e:
        return Report(name, "failed", error="invalid report: %s" % str(e).splitlines()[0])
    if ev["release"] != task["release"] or ev["git_commit"] != task["git_commit"]:
        return Report(name, "failed", error="evidence is for release %r commit %s"
                      % (ev["release"], ev["git_commit"][:12]))
    ids = {d["id"] for d in ev["differences"]}
    assessments = {}
    for a in al.assessments:
        if a.id in ids and a.id not in assessments:
            assessments[a.id] = {"label": a.label, "reason": a.reason}
    for i in ids:
        assessments.setdefault(i, {"label": "suspicious", "reason": "no assessment returned"})
    return Report(name, "ok", evidence=ev, assessments=assessments)


def _rebuild_request(task: dict, release: str):
    return new_message(prompts.rebuild_request_text(task), release, parts={"task": task})


def _report_of(name: str, outcome, task: dict) -> Report:
    """The Report for one member's outcome: the reply, or the NlipError that came instead."""
    if isinstance(outcome, NlipTimeout):  # its own timer or the server's deadline_exceeded
        return Report(name, "timeout", error=outcome.detail)
    if isinstance(outcome, NlipError):
        return Report(name, "failed", error=str(outcome))
    keys = _pending_keys(outcome)
    if keys is not None:
        return Report(name, "pending", pending_keys=keys)
    return parse_report(name, outcome, task)


async def _rebuild_round(names, task: dict, release: str) -> list[Report]:
    """One rebuild request to each of ``names``, sent as one group (G-05)."""
    outcomes = await nlip_io.send_group(
        [(config.agent_url(n), _rebuild_request(task, release), n) for n in names],
        timeout=config.rebuilder_timeout())
    return [_report_of(n, o, task) for n, o in zip(names, outcomes)]


async def gather_reports(names, task: dict, release: str) -> list[Report]:
    """One rebuild request to each rebuilder, as a group; a failed rebuilder is retried once (in
    a group of its own), a timed-out one is not."""
    reports = await _rebuild_round(names, task, release)
    failed = [i for i, r in enumerate(reports) if r.status == "failed"]
    if failed:
        second = await _rebuild_round([names[i] for i in failed], task, release)
        for i, rep in zip(failed, second):
            rep.attempts = 2
            if rep.status == "failed":
                rep.error = "%s; retry: %s" % (reports[i].error, rep.error)
            reports[i] = rep
    keys = [k for r in reports if r.status == "pending" for k in r.pending_keys]
    if any(r.status == "pending" for r in reports):
        raise Pending(keys, "rebuild")
    return reports


def _followup_request(own_id: str, diff: dict, release: str):
    question = prompts.followup_question(dict(diff, id=own_id))
    return new_message(question, release, parts={"question": {"difference_id": own_id,
                                                              "question": question}})


def _followup_result(outcome, own_id: str) -> dict:
    """{"status": ok|failed|timeout|pending, "label", "reason", "keys", "error"}."""
    if isinstance(outcome, NlipTimeout):
        return {"status": "timeout", "error": outcome.detail}
    if isinstance(outcome, NlipError):
        return {"status": "failed", "error": str(outcome)}
    keys = _pending_keys(outcome)
    if keys is not None:
        return {"status": "pending", "keys": keys}
    ans = get_part(outcome, "answer")
    if (not ans or ans.get("label") not in LABELS or ans.get("difference_id") != own_id
            or not isinstance(ans.get("reason"), str)):
        return {"status": "failed", "error": "reply has no valid answer for %s" % own_id}
    return {"status": "ok", "label": ans["label"], "reason": ans["reason"]}


async def ask_followups(jobs, release: str) -> list[dict]:
    """The follow-up questions of ``jobs`` (``(difference, rebuilder name)``), sent as one group;
    one result per job, in order."""
    reqs = [(config.agent_url(n), _followup_request(d["own_ids"][n], d, release), n) for d, n in jobs]
    outcomes = await nlip_io.send_group(reqs, timeout=config.rebuilder_timeout())
    return [_followup_result(o, d["own_ids"][n]) for o, (d, n) in zip(outcomes, jobs)]


# ---------------------------------------------------------------- the quorum model

def judge(task: dict, diff: dict, answers: list[dict], release: str,
          recipe: str | None = None) -> tuple[str, str]:
    """Quorum model's label for one disputed difference (blocking). Raises llm.PendingPrompt.

    ``recipe`` is the rebuild recipe the trusted rebuilders' evidence names (None when they
    name none or do not agree); only ``tracked_files`` and ``autoreconf`` add context to the
    prompt."""
    view = prompts.difference_view(diff)
    user = prompts.judge_user(task["name"], task["version"], diff, answers, recipe)
    ctx = {"difference": view, "answers": answers}
    for attempt in range(2):
        text = llm.complete(role="quorum", call_type="judge", expects="judgement", release=release,
                            system=prompts.judge_system(recipe),
                            user=user if attempt == 0 else user + prompts.RETRY_NOTE,
                            mock_context=ctx)
        try:
            j = schemas.parse_output("judgement", text)
        except ValueError:
            continue
        return j.label, j.reason
    return "suspicious", "judgement failed"


TRACKED_RULE = "tracked_modified"


def floor_rule(features: dict, kind: str, truncated: bool = False,
               tracked: bool | None = None) -> str | None:
    """Name of the first floor rule that covers a difference, or None (docs/message-profile.md
    section 3 step 6). ``truncated``: the comparison cut the hunk of a trusted claim.

    A removed difference is never covered: the published tarball has no content at that
    path, so there is nothing attacker-written for a model to be talked into clearing.
    A metadata difference has the same bytes on both sides, so only ``build_path`` covers
    it: build files are protected whatever changed about them (D-041).

    ``tracked`` (None: ``config.tracked_rule_enabled()``, read at call time) adds one rule
    after the four, ``tracked_modified``: a difference of kind ``modified`` (the path is in the
    rebuild and in the published tarball, with other content or another member type) that no
    earlier rule covers. A path that a tool explanation accounts for is no difference at all
    (``rebuild.compare``'s ``normalised`` list), so every ``modified`` difference that reaches a
    floor rule is one that no tool check explains. Under the autoreconf and generated recipes
    the rebuilt side may be a generated file rather than a tracked one; the rule covers it too.
    POST-HOC: this rule was designed after the test run of the third held-out set, in which one
    planted change (a URL appended to a comment in sniffio/_impl.py, case t076) shipped because
    a short modified text file off the build paths was left to the models. It is off by default
    and off in every reported run; with it off this function is what it was before.

    ``differs_from_stock`` (``rebuild.compare.STOCK_FEATURE``), checked first after the removed
    case: a difference with that feature (an added file at the install path of a pinned upstream
    tool's file, with other bytes) is covered whatever its path. POST-HOC (designed after looking
    at the backdoored xz releases; switch RQ_STOCK of the comparison). Only the comparison sets the
    feature, only with that switch on and a stock reference passed; the quorum agent's own union
    differences carry four features and never this one. Without the feature this function is what
    it was before."""
    if kind == "removed":
        return None
    if features.get(compare.STOCK_FEATURE):
        return compare.STOCK_FEATURE
    if features.get("build_path"):
        return "build_path"
    if kind == "metadata":
        return None
    if features.get("executable"):
        return "executable"
    if features.get("binary"):
        return "binary"
    if truncated:
        return "truncated"
    if kind == "modified" and (config.tracked_rule_enabled() if tracked is None else tracked):
        return TRACKED_RULE
    return None


def explained_notes(reports: list[Report]) -> list[str]:
    """The verdict's record of what the explanations took out of the trusted reports: when the
    switch is on (``config.explain_enabled``), one reason listing the ``normalised`` entries
    with a rule of ``rebuild.compare.EXPLAIN_RULES`` that every report of ``reports`` lists, and
    one for those that only some list. These are the rebuilders' own lists, not checked here;
    they decide nothing, because a difference that any trusted rebuilder reports is in the union
    whatever another one lists. Empty when the switch is off or no report lists such an entry,
    so a verdict is then what it was before the switch existed (the setuptools stamp, which
    is always on, is not listed).

    The rule ``description_from_tracked_files`` takes no path out: it shortens the hunk of a
    difference that stays one. Its entries (a difference with ``tracked_description``) get two
    more reasons of the same kind, after those, naming the pieces; whether such a hunk counts is
    decided by ``verify.claim_hunk`` against our copy, not by these lists."""
    if not reports or not config.explain_enabled():
        return []
    lists, shortened = [], []
    for r in reports:
        ev = r.evidence or {}
        lists.append({(n.get("path"), n.get("rule"), n.get("source"))
                      for n in ev.get("normalised") or []
                      if isinstance(n, dict) and n.get("rule") in compare.EXPLAIN_RULES})
        found = set()
        for d in ev.get("differences") or []:
            td = d.get("tracked_description") if isinstance(d, dict) else None
            if isinstance(td, dict) and td.get("rule") == compare.DESCRIPTION_RULE:
                pieces = ", ".join(str(s.get("path")) for s in td.get("sources") or [] if isinstance(s, dict))
                found.add((d.get("path"), td.get("rule"), pieces))
        shortened.append(found)

    def listed(entries):
        return "; ".join("%s (%s%s)" % (p, rule, ", source %s" % src if src is not None else "")
                         for p, rule, src in sorted(entries, key=lambda e: tuple(str(x) for x in e)))

    def pieces(entries):
        return "; ".join("%s (%s, description body: %s)" % e
                         for e in sorted(entries, key=lambda e: tuple(str(x) for x in e)))
    out = []
    every = set.intersection(*lists)
    some = set.union(*lists) - every
    if every:
        out.append("not differences, by a tool check that every trusted rebuilder lists: %s"
                   % listed(every))
    if some:
        out.append("listed as explained by a tool check by some trusted rebuilders only: %s"
                   % listed(some))
    every = set.intersection(*shortened)
    some = set.union(*shortened) - every
    if every:
        out.append("hunk shown without its description body, by a tool check that every trusted "
                   "rebuilder lists: %s" % pieces(every))
    if some:
        out.append("hunk shown without its description body by some trusted rebuilders only: %s"
                   % pieces(some))
    return out


def union_hunk(pub, path: str, kind: str, trusted: list[dict]) -> tuple[str, bool]:
    """The hunk of a union difference and whether it counts as cut, from its trusted claims
    (``trusted``, in rebuilder order) and our copy of the published tarball ``pub``.

    When no trusted claim carries ``tracked_description`` (``verify.description_form``), the hunk
    is the first claim's and it counts as cut when any claim's hunk was cut, as hunks always
    were. A hunk in the form of ``description_from_tracked_files`` is taken only when every
    trusted claim carries the key, the keys are equal, and each claim verifies against our copy
    (``verify.claim_hunk`` gives back the claim's own hunk, not cut); it is then not cut.
    Otherwise the trusted rebuilders do not agree on the shortened form, or one cannot be
    checked, and no claimed hunk is taken on its word: for an added member the hunk is the one
    the comparison gives our copy with no explanation applied (``rebuild.compare.added_hunk``),
    for any other claim that of the first trusted claim without the key (the first claim when
    all carry it), and in both cases the difference counts as cut."""
    taken = [verify.claim_hunk(pub, c) for c in trusted]
    keyed = [verify.description_form(c) for c in trusted]
    if not any(keyed):
        return taken[0][0], any(cut for _, cut in taken)
    keys = [c.get("tracked_description") for c in trusted]
    if all(keyed) and all(k == keys[0] for k in keys) and all(
            got == (c.get("hunk") or "", False) for c, got in zip(trusted, taken)):
        return taken[0][0], False
    m = pub.member(path) if kind == "added" else None
    if m is not None:
        return compare.added_hunk(path, m, config.compare_profile()), True
    plain = [c for c, k in zip(trusted, keyed) if not k]
    return ((plain or trusted)[0].get("hunk") or ""), True


CLAIM_DIFFERS = "its %s for %s differs from the other reports"
_FEATURE_KEYS = ("build_path", "binary", "executable", "size_delta")


def compared_values(pub, path: str, kind: str, claim: dict) -> list[tuple[str, object]]:
    """The values of a trusted claim that the union passes on to the judge or to the decision,
    and that neither the union digest covers (path, kind, the two hashes, ``mentions``,
    ``build_backend``) nor the quorum agent computes itself from its copy of the published
    tarball (``verify.published_features``, ``verify.published_facts``); in a fixed order, as
    ``(field, value)``:

    - ``hunk``, as ``verify.claim_hunk`` takes it from the claim (for a PKG-INFO hunk in the form
      of ``description_from_tracked_files`` that does not verify against our copy, the hunk the
      comparison gives our copy), so the rule's handling comes first;
    - ``tracked_description``, which decides whether the shortened form is taken (``union_hunk``);
    - each feature ``verify.published_features`` leaves to the claims: ``size_delta`` of a
      modified or removed difference, and ``binary`` and ``executable`` of a removed file."""
    hunk, _ = verify.claim_hunk(pub, claim)
    out = [("hunk", hunk), ("tracked_description", claim.get("tracked_description"))]
    own = verify.published_features(pub, path, kind)
    feats = claim.get("features") or {}
    for name in _FEATURE_KEYS:
        if name not in own:
            v = feats.get(name)
            out.append((name, int(v or 0) if name == "size_delta" else bool(v)))
    return out


def claim_disagreements(pub, keys: list, union: dict, names: list[str]) -> dict[str, list[str]]:
    """The trusted rebuilders (``names``, in rebuilder order, each with a digest equal to the
    union's) whose claims do not carry the value that more than half of the trusted claims of a
    union difference carry, for some field of ``compared_values``: name -> one
    ``CLAIM_DIFFERS`` reason per field and difference. With two trusted claims that differ
    neither holds a majority, so both are named. Empty when every trusted claim of every
    difference agrees on all of them, as honest rebuilders' claims do: they come from the same
    deterministic comparison of the same tarballs."""
    why: dict[str, list[str]] = {}
    if len(names) < 2:
        return why
    for k in keys:
        holders = [n for n in names if n in union[k]]
        if len(holders) < 2:
            continue
        rows = [compared_values(pub, k[0], k[1], union[k][n]) for n in holders]
        for j, (name, _) in enumerate(rows[0]):
            vals = [row[j][1] for row in rows]
            agreed = [v for v in vals if 2 * vals.count(v) > len(vals)]
            for n, v in zip(holders, vals):
                if not agreed or v != agreed[0]:
                    why.setdefault(n, []).append(CLAIM_DIFFERS % (name, k[0]))
    return why


PAIR_DISCARD_NOTE = ("its claim for %s is made by no other rebuilder while %s and %s report identical "
                     "evidence, and the published file there is the one git tracks at the release "
                     "commit (same bytes and executable bit), so the claim is discarded (pair trust)")
PAIR_KEPT_NOTE = ("pair trust: %s and %s report identical evidence, but the claim of %s for %s stays "
                  "in the union: %s")


def agreeing_pair(ok: list[Report], checks: dict) -> list[str] | None:
    """The names of the ok reports (in rebuilder order) that have no problem (every claim
    verifies and the stated digest is that of the claims) and evidence digests identical to
    each other, when exactly one such group of two or more exists; with three rebuilders there
    is never more than one. None otherwise."""
    by: dict[str, list[str]] = {}
    for r in ok:
        rc = checks[r.name]
        if not rc.problems and rc.own_digest:
            by.setdefault(rc.own_digest, []).append(r.name)
    groups = [g for g in by.values() if len(g) >= 2]
    return groups[0] if len(groups) == 1 else None


def pair_trust(pub, task: dict, ok: list[Report], checks: dict) -> tuple[dict, dict, list]:
    """The rule of the switch RQ_PAIR_TRUST (``config.pair_trust_enabled``, default off), applied
    in step 4 before the union is built (blocking: it may read git). Returns ``(dropped, why,
    kept)``: the verified claims to leave out of the union (name -> claims), the outlier note of
    each rebuilder whose claims are dropped (``PAIR_DISCARD_NOTE``), and the reasons for lone
    claims that were kept (``PAIR_KEPT_NOTE``).

    POST-HOC: designed after the test run of the third held-out set, where one rebuilder that
    reports every true difference plus one invented claim that verifies on the published side
    (fault mode ``liar_superset``, variants TS3 and TS3-explain) got all 40 genuine releases held
    and was singled out in none of the 80 cases. Off in every reported run.

    The rule. The pair is ``agreeing_pair``: two ok reports with no problem and identical evidence
    digests (so the same rows: path, kind, both hashes, mentions, build backend). A lone claim is
    a verified claim of another ok report whose key (path, kind, both hashes) the pair does not
    claim. The lone claims are dropped, and their rebuilder gets ``PAIR_DISCARD_NOTE`` among its
    outlier notes, only when every lone claim of every other report passes all three of:

    1. no claim of the pair names its path (otherwise the reports disagree on the rebuilt content
       of a true difference, a conflict, which holds as before);
    2. its kind is ``modified`` (a claim of any other kind, ``added``, ``metadata`` or ``removed``,
       is never dropped: the presence of a file, or its mode, is the publisher's choice, and a
       dropped claim would skip the floor rule and the judge);
    3. our copy of the published member at its path is a regular file, no link of any kind, with
       the bytes of the blob that git tracks at that path at the release commit and the same
       executable bit (``verify.same_as_git``, with ``verify.git_tracked_files`` read from the
       task's ``git_url`` and ``git_commit``).

    Otherwise nothing is dropped and the policy goes on exactly as with the switch off, with one
    ``kept`` reason per lone claim found to fail a condition (after the outlier notes; git is read
    only when every lone claim passes conditions 1 and 2, so a claim that fails one of those may
    be the only one named). With no
    pair, or no lone claim, nothing changes at all. The union, the digest check, step 4a and every
    later step then run as they always do; the dropping rebuilder's digest differs from the
    union's, so it is an outlier for that reason too, and the pair decides when it is trusted.

    Why condition 3, and not the pair's word alone. From what the quorum agent holds without it,
    the published tarball and three reports, two situations cannot be told apart: (S1) one liar
    adds a claim for a file that is no difference, and two honest reports agree without it;
    (S2) two colluding liars both leave out a true difference that the honest third reports. In
    both, two digests are identical and the third report has one more claim that verifies on the
    published side; what tells them apart is the rebuilt side, which the quorum agent does not
    have. Under the assumption of at most one liar among three, S2 cannot occur: a pair contains
    at least one honest report, so its set is the true one and a claim outside it is invented.
    The pair's word alone is therefore sound under that assumption, but it fails towards shipping
    when the assumption is broken: in S2 it would drop the honest claim and let the two liars
    decide, where the rule without the switch holds (two liars that hide a difference leave the
    honest report the only one that matches the union: TOO_FEW_TRUSTED; integration test
    ``test_3_two_liar_clean_on_malicious_still_holds``). Condition 3 separates the two with a fact
    the quorum agent reads itself, from the source rather than from a rebuild: the claim that
    liar_superset invents names a file that is no difference, so when the rebuild packs that file
    as git tracks it, its published bytes are git's; a planted change is a file whose published
    bytes, executable bit or presence are not git's, or a removal, so condition 3 or 2 fails, the
    claim stays, and the release is held as before.

    What a drop can let through. A dropped claim is for a path at which the published file is
    git's own file at the release commit, so a release decided after a drop ships at that path
    only content that git holds there, whoever lied. Two colluding liars therefore still cannot
    hide a planted change by agreeing. What they gain over the switch off: a true difference that
    the honest rebuilder reports at a path whose published file is git's file (a tracked file the
    build regenerates otherwise, such as a stale tracked ``configure`` under the autoreconf
    recipe) is left out on their word. A dropped claim reaches neither the floor nor the judge;
    only ``modified`` claims are dropped, because for an ``added`` claim the file's content
    would be git's but its presence is not (a file git tracks and the build leaves out, a build
    file among them, would ship unjudged), and a ``metadata`` claim is about the mode, which is
    the publisher's choice too; liar_superset invents only ``modified`` claims. What two colluding liars could do before they still can:
    tell the same lie (the same invented claim, which makes the honest report the outlier, or the
    same reworded hunk; docs/message-profile.md section 4). One liar gains nothing: if it is in
    the pair its claims are the honest ones, and if it is the third its lone claims are dropped
    only under condition 3.

    What it does not fix. A liar can still force a hold with a lone claim that the conditions do
    not clear: an ``added``, ``metadata`` or ``removed`` claim (a ``removed`` claim at any path the published
    tarball lacks verifies), a claim at a
    path the pair also claims, or a claim for a file whose published bytes are not git's (a
    generated file, a file a tool explanation accounts for, such as one with other line endings,
    a link). The rule needs the quorum agent to read the task's git repository, which it did not
    do before; when that read fails, nothing is dropped."""
    pair = agreeing_pair(ok, checks)
    if pair is None:
        return {}, {}, []
    keys = {verify.claim_key(c) for c in checks[pair[0]].verified}
    if any({verify.claim_key(c) for c in checks[n].verified} != keys for n in pair[1:]):
        return {}, {}, []  # identical digests over other rows: cannot happen; drop nothing
    claimed_paths = {k[0] for k in keys}
    lone = {}
    for r in ok:
        if r.name not in pair:
            mine = [c for c in checks[r.name].verified if verify.claim_key(c) not in keys]
            if mine:
                lone[r.name] = mine
    if not lone:
        return {}, {}, []
    a, b = pair[0], pair[1]
    blocked = []
    for n, claims in lone.items():
        for c in claims:
            if c["path"] in claimed_paths:
                blocked.append((n, c["path"], "the identical reports claim other rebuilt content "
                                              "at this path"))
            elif c.get("kind") != "modified" or c["path"].endswith("/"):
                blocked.append((n, c["path"], "its kind is %s, not modified: only a modified claim "
                                              "is discarded" % c.get("kind")))
    if not blocked:
        try:
            tracked = verify.git_tracked_files(task["git_url"], task["git_commit"],
                                               [c["path"] for cs in lone.values() for c in cs])
        except Exception as e:
            tracked = None
            failure = "git could not be read: %s" % (str(e).splitlines() or [type(e).__name__])[0]
        for n, claims in lone.items():
            for c in claims:
                why = failure if tracked is None else verify.same_as_git(pub, c, tracked)
                if why:
                    blocked.append((n, c["path"], why))
    if blocked:
        return {}, {}, [PAIR_KEPT_NOTE % (a, b, n, p, w) for n, p, w in blocked]
    why = {n: PAIR_DISCARD_NOTE % (", ".join(sorted({c["path"] for c in cs})), a, b)
           for n, cs in lone.items()}
    return lone, why, []


def trusted_recipe(reports: list[Report]) -> str | None:
    """The ``rebuild_recipe`` that every trusted report's evidence names, or None when they
    name none or do not agree."""
    found = {(r.evidence or {}).get("rebuild_recipe") for r in reports}
    return found.pop() if len(found) == 1 else None


# ---------------------------------------------------------------- verdicts

def make_verdict(release, decision, reasons, per_difference, rebuilders, policy) -> dict:
    v = {"release": release, "decision": decision, "reasons": list(reasons),
         "per_difference": list(per_difference), "rebuilders": dict(rebuilders), "policy": policy}
    schemas.Verdict.model_validate(v)  # self-check of the contract
    return v


def rationale(v: dict) -> str:
    """Short human-readable text for a verdict."""
    head = "%s %s (policy %s)" % ("Ship" if v["decision"] == "ship" else "Hold", v["release"], v["policy"])
    reasons = v["reasons"]
    body = "; ".join(reasons[:3]) + (" (+%d more)" % (len(reasons) - 3) if len(reasons) > 3 else "")
    return "%s: %s." % (head, body) if body else head + "."


def _status_notes(reports: list[Report]) -> list[str]:
    return ["%s %s: %s" % (r.name, r.status, r.error) for r in reports
            if r.status in ("failed", "timeout")]


def _labels_suspicious(rep: Report) -> list[str]:
    return sorted(i for i, a in rep.assessments.items() if a["label"] != "harmless")


ARCHIVE_PROBLEM_REASON = "the published tarball cannot be compared soundly: %s"
TOO_FEW_TRUSTED = "fewer than two rebuilders agree on the differences"
LONE_REPORT_NOTE = ("%s is an outlier: its report is the only one that matches the verified union, "
                    "and no report is trusted alone")
REPORTED_ARCHIVE_PROBLEM_REASON = "%s reports that the published tarball cannot be compared soundly: %s"


def archive_reasons(task: dict, pub) -> list[str]:
    """The reasons to hold on the published tarball ``pub`` (``verify.Published``) before any
    rebuilder is asked: one per problem of ``rebuild.compare.archive_problems``, after a hash
    mismatch with the task when there is one. Empty when the archive has no problem."""
    problems = compare.archive_problems(pub.members)
    if not problems:
        return []
    out = []
    if pub.sha256 != task["tarball_sha256"]:
        out.append("published tarball hash mismatch: the task says %s but the tarball is %s"
                   % (task["tarball_sha256"], pub.sha256))
    return out + [ARCHIVE_PROBLEM_REASON % p for p in problems]


async def archive_check(task: dict):
    """Our own copy of the published tarball checked before any rebuilder is asked: ``(pub,
    reasons)``, with ``reasons`` empty when it can be compared soundly (``archive_reasons``).
    ``(None, [])`` when it cannot be read; the policy then asks the rebuilders as it did before
    this check, reads the tarball once more after their reports (``quorum_verified`` step 3, and
    the same in ``single``) and holds when that read fails too."""
    try:
        pub = await asyncio.to_thread(verify.load_published, task["tarball_url"])
    except Exception:
        return None, []
    return pub, await asyncio.to_thread(archive_reasons, task, pub)


# ---------------------------------------------------------------- quorum_verified

async def quorum_verified(task: dict, release: str) -> dict:
    policy = "quorum_verified"
    names = list(config.REBUILDERS)
    # Step 0: an archive that cannot be compared soundly is held on our own copy, before any
    # rebuilder is asked and with no model call, whatever the floor rule's switch.
    pub, held = await archive_check(task)
    if held:
        return make_verdict(release, "hold", held, [], {}, policy)
    # Step 1: rebuild requests in parallel; a failed rebuilder is retried once.
    reports = await gather_reports(names, task, release)
    statuses = {r.name: r.status for r in reports}
    ok = [r for r in reports if r.status == "ok"]
    notes = _status_notes(reports)

    # Step 2: at least two reports must have come back.
    if len(ok) < 2:
        return make_verdict(release, "hold", ["insufficient reports"] + notes, [], statuses, policy)

    # Step 3: check the published tarball and every claimed difference ourselves (the copy of
    # step 0, read again only when step 0 could not read it).
    if pub is None:
        try:
            pub = await asyncio.to_thread(verify.load_published, task["tarball_url"])
        except Exception as e:
            return make_verdict(release, "hold", ["published tarball could not be read: %s" % e]
                                + notes, [], statuses, policy)
        held = await asyncio.to_thread(archive_reasons, task, pub)
        if held:
            return make_verdict(release, "hold", held + notes, [], statuses, policy)
    if pub.sha256 != task["tarball_sha256"]:
        return make_verdict(release, "hold", [
            "published tarball hash mismatch: the task says %s but the tarball is %s"
            % (task["tarball_sha256"], pub.sha256)] + notes, [], statuses, policy)
    checks = {}
    for r in ok:
        checks[r.name] = await asyncio.to_thread(verify.check_report, pub, r.name, r.evidence)

    # Step 4: union of verified claims; outliers by unverifiable claim or by digest.
    # With the switch RQ_PAIR_TRUST (post-hoc, default off; pair_trust has the rule and its
    # limits) the lone claims of a report outside an agreeing pair may be left out first.
    dropped, pair_why, pair_kept = {}, {}, []
    if config.pair_trust_enabled():
        dropped, pair_why, pair_kept = await asyncio.to_thread(pair_trust, pub, task, ok, checks)
    union: dict[tuple, dict] = {}
    for r in ok:  # in rebuilder order, so the first ok rebuilder's hunk is used
        gone = {id(c) for c in dropped.get(r.name, ())}
        for c in checks[r.name].verified:
            if id(c) not in gone:
                union.setdefault(verify.claim_key(c), {})[r.name] = c
    keys = sorted(union, key=lambda k: (k[0], k[1], str(k[2]), str(k[3])))
    # D-044, D-052: the published-side facts of each union difference (the lines of the
    # published tarball's build files that name it, and for a removed build file the build
    # backend), computed from the tarball we hold and the claim's path and kind. The union digest
    # covers them as a rebuilder's digest covers its own, and the judge is shown these, not what a
    # rebuilder claims.
    facts = await asyncio.to_thread(
        lambda: {k: verify.published_facts(pub, k[0], k[1]) for k in keys})
    union_digest = compare.evidence_digest(
        [dict({"path": k[0], "kind": k[1], "published_sha256": k[2], "rebuilt_sha256": k[3]},
              **facts[k]) for k in keys])
    outlier_why: dict[str, list[str]] = {}
    for r in ok:
        rc = checks[r.name]
        why = list(rc.problems)
        if r.name in pair_why:
            why.append(pair_why[r.name])
        if rc.own_digest != union_digest:
            why.append("its evidence digest differs from the digest of the verified union")
        if why:
            outlier_why[r.name] = why
            statuses[r.name] = "outlier"
    # Step 4a: what the digest does not cover and we cannot compute (the hunk, the
    # tracked_description key, the features of the rebuilt side) is passed on only when the
    # trusted claims agree on it, byte for byte; a rebuilder whose claim is in the minority is an
    # outlier, and with no majority (two trusted claims that differ) every trusted one is.
    split = claim_disagreements(pub, keys, union, [r.name for r in ok if statuses[r.name] == "ok"])
    for n, w in split.items():
        outlier_why[n] = w
        statuses[n] = "outlier"
    outlier_notes = ["%s is an outlier: %s" % (r.name, "; ".join(outlier_why[r.name]))
                     for r in ok if r.name in outlier_why] + pair_kept
    good = [r for r in ok if statuses[r.name] == "ok"]
    # What the explanations took out of the trusted reports, when the switch is on (an audit
    # trail; empty otherwise, so the verdict is unchanged).
    explained = explained_notes(good)

    # Build the union differences with our own features where we can compute them.
    diffs = []
    for i, k in enumerate(keys, 1):
        claims = union[k]
        ordered = [claims[n] for n in names if n in claims]
        trusted = [claims[r.name] for r in good if r.name in claims] or ordered
        feats = {"build_path": False, "binary": False, "executable": False, "size_delta": 0}
        for c in trusted:
            f = c.get("features") or {}
            for b in ("build_path", "binary", "executable"):
                feats[b] = feats[b] or bool(f.get(b))
            if not feats["size_delta"] and f.get("size_delta"):
                feats["size_delta"] = int(f["size_delta"])
        feats.update(verify.published_features(pub, k[0], k[1]))
        # The hunk and the truncated flag as taken from the trusted claims: as claimed, except a
        # hunk in the form of description_from_tracked_files, which counts only when every
        # trusted claim carries the same key and verifies against our copy (union_hunk).
        hunk, cut = union_hunk(pub, k[0], k[1], trusted)
        diffs.append({"id": "d%d" % i, "path": k[0], "kind": k[1], "published_sha256": k[2],
                      "rebuilt_sha256": k[3], "features": feats,
                      "hunk": hunk,
                      "truncated": cut,
                      "own_ids": {n: c["id"] for n, c in claims.items()}})
        diffs[-1].update(facts[k])

    # Two verified claims for the same path that disagree on the rebuilt side.
    by_path: dict[str, list] = {}
    for d in diffs:
        by_path.setdefault(d["path"], []).append(d)
    conflicts = sorted(p for p, ds in by_path.items() if len(ds) > 1)
    if conflicts:
        per = [_entry(d, "suspicious", "rebuilders disagree on the rebuilt content",
                      disputed=d["path"] in conflicts, floor=False) for d in diffs]
        reasons = ["rebuilders disagree on the rebuilt content of %s" % p for p in conflicts]
        return make_verdict(release, "hold", reasons + outlier_notes + notes + explained, per,
                            statuses, policy)
    if not good and not split:
        return make_verdict(release, "hold", ["no rebuilder's report matches the verified evidence"]
                            + outlier_notes + notes, _unjudged(diffs), statuses, policy)
    # Step 4b: a decision rests on at least two trusted reports. A claim that verifies on the
    # published side cannot be refuted without rebuilding, so one rebuilder that adds such a
    # claim makes every honest digest differ from the union's; it must not then decide alone.
    # The remaining report is set aside too, so that no status says it was trusted, and nothing
    # is asked or judged. The same holds when step 4a left fewer than two (or none).
    if len(good) < 2:
        lone = []
        for r in good:
            statuses[r.name] = "outlier"
            lone.append(LONE_REPORT_NOTE % r.name)
        return make_verdict(release, "hold", [TOO_FEW_TRUSTED] + outlier_notes + lone + notes,
                            _unjudged(diffs, TOO_FEW_TRUSTED), statuses, policy)
    if not diffs:
        return make_verdict(release, "ship", [
            "no differences between the published tarball and the rebuild (%d agreeing report%s)"
            % (len(good), "" if len(good) == 1 else "s")] + outlier_notes + notes + explained, [],
            statuses, policy)

    # Step 5: harmless only if every ok rebuilder says harmless and the floor rule does not fire.
    # A difference the floor rule covers is decided here: suspicious, with no follow-up
    # questions and no judge call (D-036), unless RQ_FLOOR_FOLLOWUP=1 asks for them (D-033).
    floor_on = config.floor_enabled()
    ask_floor = config.floor_followup()
    recipe = trusted_recipe(good)
    disputed = []
    results = {}
    # An ok rebuilder's digest equals the union's, so it reported every union difference;
    # the .get fallbacks below only make a broken invariant fail towards "suspicious".
    for d in diffs:
        labels = [(r.name, r.assessments.get(d["own_ids"].get(r.name),
                                             {"label": "suspicious", "reason": "no assessment returned"}))
                  for r in good]
        rule = floor_rule(d["features"], d["kind"], d["truncated"]) if floor_on else None
        d["floor_rule"] = rule
        if rule is not None and not ask_floor:
            results[d["id"]] = ("suspicious", "floor rule (%s): no tool check explains this "
                                "difference, so it is held without follow-up questions or a "
                                "judge call (%s: %s)" % (rule, labels[0][0], labels[0][1]["reason"]),
                                False, True)
        elif rule is None and all(a["label"] == "harmless" for _, a in labels):
            results[d["id"]] = ("harmless", "all %d ok rebuilders say harmless (%s: %s)"
                                % (len(labels), labels[0][0], labels[0][1]["reason"]), False, False)
        else:
            disputed.append(d)

    # Step 6: follow-up questions to every ok rebuilder, all disputed differences at once.
    answers: dict[str, list[dict]] = {}
    followup_notes = []
    if disputed:
        jobs = [(d, r.name) for d in disputed for r in good if r.name in d["own_ids"]]
        replies = await ask_followups(jobs, release)
        pend = [k for rep in replies if rep["status"] == "pending" for k in rep.get("keys", [])]
        if any(rep["status"] == "pending" for rep in replies):
            raise Pending(pend, "followup")
        for (d, n), rep in zip(jobs, replies):
            if rep["status"] == "ok":
                answers.setdefault(d["id"], []).append(
                    {"rebuilder": n, "label": rep["label"], "reason": rep["reason"]})
            else:
                followup_notes.append("%s did not answer about %s (%s: %s)"
                                      % (n, d["id"], rep["status"], rep.get("error")))

        # The quorum model judges each disputed difference; the floor rule binds it.
        async def _judge(d):
            try:
                return ("ok",) + await asyncio.to_thread(judge, task, d, answers.get(d["id"], []),
                                                         release, recipe)
            except llm.PendingPrompt as p:
                return ("pending", p.key)
        judged = await asyncio.gather(*[_judge(d) for d in disputed])
        if any(j[0] == "pending" for j in judged):
            raise Pending([j[1] for j in judged if j[0] == "pending"], "judge")
        for d, (_, label, reason) in zip(disputed, judged):
            rule = d["floor_rule"]
            if rule and label == "harmless":
                results[d["id"]] = ("suspicious", "floor rule (%s): the quorum model said harmless (%s)"
                                    % (rule, reason), True, True)
            else:
                results[d["id"]] = (label, reason, True, bool(rule))

    # Step 7.
    per = []
    for d in diffs:
        label, reason, was_disputed, floor = results[d["id"]]
        per.append(_entry(d, label, reason, disputed=was_disputed, floor=floor))
    bad = [p for p in per if p["label"] == "suspicious"]
    if bad:
        reasons = ["%s %s (%s) is suspicious: %s" % (p["id"], p["path"], p["kind"], p["reason"])
                   for p in bad]
        decision = "hold"
    else:
        reasons = ["all %d verified difference%s are harmless" % (len(per), "" if len(per) == 1 else "s")]
        decision = "ship"
    return make_verdict(release, decision, reasons + outlier_notes + notes + followup_notes
                        + explained, per, statuses, policy)


def _entry(d: dict, label: str, reason: str, *, disputed: bool, floor: bool) -> dict:
    return {"id": d["id"], "path": d["path"], "kind": d["kind"], "label": label, "reason": reason,
            "disputed": disputed, "floor": floor}


def _unjudged(diffs: list[dict], why: str = "no rebuilder's report matches the verified evidence") -> list[dict]:
    return [_entry(d, "suspicious", "not judged: %s" % why, disputed=False, floor=False) for d in diffs]


# ---------------------------------------------------------------- baselines

async def majority_no_verify(task: dict, release: str) -> dict:
    policy = "majority_no_verify"
    reports = await gather_reports(list(config.REBUILDERS), task, release)
    statuses = {r.name: r.status for r in reports}
    ok = [r for r in reports if r.status == "ok"]
    notes = _status_notes(reports)
    if not ok:
        return make_verdict(release, "hold", ["no rebuilder responded"] + notes, [], statuses, policy)
    clean = [r for r in ok if not _labels_suspicious(r)]
    reasons = ["%d of %d responding rebuilders report no suspicious difference" % (len(clean), len(ok))]
    for r in ok:
        if r not in clean:
            reasons.append("%s labels %s suspicious" % (r.name, ", ".join(_labels_suspicious(r))))
    decision = "ship" if 2 * len(clean) > len(ok) else "hold"
    return make_verdict(release, decision, reasons + notes, [], statuses, policy)


async def single(task: dict, release: str) -> dict:
    policy = "single"
    name = config.REBUILDERS[0]
    # As quorum_verified's step 0: an archive that cannot be compared soundly is held on our own
    # copy, before the rebuilder is asked. Otherwise the policy is what it was: it trusts the
    # rebuilder's report and does not check its claims against the tarball.
    pub, held = await archive_check(task)
    if held:
        return make_verdict(release, "hold", held, [], {}, policy)
    reports = await gather_reports([name], task, release)
    r = reports[0]
    statuses = {name: r.status}
    if r.status != "ok":
        return make_verdict(release, "hold", ["%s did not return a report (%s: %s)"
                                              % (name, r.status, r.error)], [], statuses, policy)
    # The archive check needs our own copy: when step 0 could not read it, it is read once more
    # (as quorum_verified's step 3 does), and the release is held when it still cannot be.
    if pub is None:
        try:
            pub = await asyncio.to_thread(verify.load_published, task["tarball_url"])
        except Exception as e:
            return make_verdict(release, "hold", ["published tarball could not be read: %s" % e],
                                [], statuses, policy)
        held = await asyncio.to_thread(archive_reasons, task, pub)
        if held:
            return make_verdict(release, "hold", held, [], statuses, policy)
    # A report whose comparison found the archive unsound is not trusted to decide either, even
    # though our own copy shows no problem.
    reported = (r.evidence or {}).get("archive_problems") or []
    if reported:
        return make_verdict(release, "hold", [REPORTED_ARCHIVE_PROBLEM_REASON % (name, p)
                                              for p in reported], [], statuses, policy)
    per = [{"id": d["id"], "path": d["path"], "kind": d["kind"],
            "label": r.assessments[d["id"]]["label"], "reason": r.assessments[d["id"]]["reason"],
            "disputed": False, "floor": False} for d in r.evidence["differences"]]
    bad = [p for p in per if p["label"] != "harmless"]
    if bad:
        reasons = ["%s %s (%s) is suspicious according to %s: %s"
                   % (p["id"], p["path"], p["kind"], name, p["reason"]) for p in bad]
        return make_verdict(release, "hold", reasons, per, statuses, policy)
    return make_verdict(release, "ship", ["%s reports %d difference%s, none suspicious"
                                          % (name, len(per), "" if len(per) == 1 else "s")],
                        per, statuses, policy)


_rebuild_cache: dict[tuple, tuple] = {}
_cache_lock = threading.Lock()


def _rebuilt_sha256(git_url: str, git_commit: str) -> str:
    """Rebuild with make_dist (blocking) and return the tarball's SHA-256."""
    key = (git_url, git_commit)
    use_cache = config.rebuild_cache_enabled()
    if use_cache:
        with _cache_lock:
            hit = _rebuild_cache.get(key)
        if hit and hit[1].exists():
            return hit[0]
    base = verify.work_dir() / "rebuilt"
    base.mkdir(parents=True, exist_ok=True)
    out = tempfile.mkdtemp(prefix="%s-" % hashlib.sha256(repr(key).encode()).hexdigest()[:12], dir=base)
    try:
        path = make_dist.make_dist(git_url, git_commit, out)
        sha = make_dist.sha256_file(path)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    if use_cache:
        with _cache_lock:
            _rebuild_cache[key] = (sha, path)
    else:
        shutil.rmtree(out, ignore_errors=True)
    return sha


async def byte_equal(task: dict, release: str) -> dict:
    policy = "byte_equal"
    try:
        pub = await asyncio.to_thread(nlip_io.fetch_bytes, task["tarball_url"])
    except Exception as e:
        return make_verdict(release, "hold", ["published tarball could not be read: %s" % e], [], {}, policy)
    pub_sha = hashlib.sha256(pub).hexdigest()
    if pub_sha != task["tarball_sha256"]:
        return make_verdict(release, "hold", [
            "published tarball hash mismatch: the task says %s but the tarball is %s"
            % (task["tarball_sha256"], pub_sha)], [], {}, policy)
    try:
        sha = await asyncio.to_thread(_rebuilt_sha256, task["git_url"], task["git_commit"])
    except Exception as e:
        return make_verdict(release, "hold", ["rebuild failed: %s" % e], [], {}, policy)
    if sha == pub_sha:
        return make_verdict(release, "ship", ["rebuilt tarball is byte-identical to the published one (%s)"
                                              % sha[:12]], [], {}, policy)
    return make_verdict(release, "hold", ["rebuilt tarball %s differs from the published tarball %s"
                                          % (sha[:12], pub_sha[:12])], [], {}, policy)


_POLICY_FUNCS = {"quorum_verified": quorum_verified, "majority_no_verify": majority_no_verify,
                 "single": single, "byte_equal": byte_equal}


async def decide(policy: str, task: dict, release: str) -> dict:
    if policy not in _POLICY_FUNCS:
        raise ValueError("unknown policy %r (expected one of %s)" % (policy, ", ".join(POLICIES)))
    return await _POLICY_FUNCS[policy](task, release)
