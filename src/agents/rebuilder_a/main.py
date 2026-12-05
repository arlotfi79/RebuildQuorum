"""Rebuilder A: rebuilds a release from git, compares it with the published tarball and
asks a small, fast model to label each difference (docs/message-profile.md, section 3)."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
from pathlib import Path

from nlip_server.server import NLIP_Session, SafeApplication

from common import config, llm, nlip_io, schemas
from common.nlip_io import error_message, fetch_bytes, get_part, get_release, new_message, serve
from common.store import Store
from rebuild.compare import (_index, _strip_prefix, build_path, compare, evidence_digest,
                             hunk_truncated, member_sha256)
from rebuild.make_dist import make_dist, read_tar_gz, recipe

from . import prompts

ROLE = "rebuilder_a"
MODES = ("honest", "liar_clean", "liar_harmless", "alarmist", "crash", "timeout", "liar_superset")
_REBUILD_CACHE: dict[tuple[str, str], Path] = {}


def safe_name(release: str) -> str:
    """File-name-safe form of a release ID; a hash suffix keeps different IDs apart."""
    base = re.sub(r"\.{2,}", "_", re.sub(r"[^A-Za-z0-9._-]", "_", release))
    base = base.lstrip(".")[:60] or "release"
    return "%s-%s" % (base, hashlib.sha256(release.encode("utf-8")).hexdigest()[:8])


def floor_rules(diff: dict) -> list[str]:
    """Floor rules an added, modified or metadata difference triggers, in order. A removed
    one triggers none: the published tarball holds no content at that path, so there is no
    attacker-written content to clear, and the model judges it.

    With ``config.tracked_rule_enabled()`` (RQ_TRACKED_RULE, default off) a ``modified``
    difference also triggers ``tracked_modified``, listed last: the path is in the rebuild and
    in the published tarball with other content, and no tool check explained it (an explained
    path is no difference). POST-HOC: designed after the test run of the third held-out set
    (case t076); off in every reported run."""
    if diff.get("kind") == "removed":
        return []
    f = diff.get("features") or {}
    rules = []
    if f.get("build_path"):
        rules.append("build_path")
    if diff.get("kind") == "metadata":
        # The content is the rebuild's own, byte for byte; only a build file stays covered.
        return rules
    if f.get("executable"):
        rules.append("executable")
    if f.get("binary"):  # any size change, none included: the model saw no content
        rules.append("binary")
    if hunk_truncated(diff.get("hunk")):  # the model did not see all of it
        rules.append("truncated")
    if diff.get("kind") == "modified" and config.tracked_rule_enabled():
        rules.append("tracked_modified")
    return rules


def _binary(data: bytes) -> bool:
    if b"\x00" in data:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def add_invented_difference(published: Path, evidence: dict) -> dict:
    """Fault mode liar_superset: ``evidence`` plus one invented difference that verifies against
    the published tarball. It is a ``modified`` claim for the first regular file of the
    published tarball, in path order, that is not already a difference, preferring a file the
    floor rule would not cover (off the build paths, not executable, not binary); its
    ``published_sha256`` is the file's own, its ``rebuilt_sha256`` that of the file with one
    space added at the end of its first line, and its hunk shows that line. The digest is
    recomputed, so the report agrees with itself. Unchanged when no file qualifies."""
    members = read_tar_gz(published)
    listed = {d["path"] for d in evidence["differences"]}
    files = [(p, m) for p, m in sorted(_index(members, _strip_prefix([members])).items())
             if m.type == "file" and p not in listed]
    if not files:
        return evidence
    quiet = [(p, m) for p, m in files
             if not build_path(p) and not m.mode & 0o111 and not _binary(m.data)]
    path, m = (quiet or files)[0]
    data = m.data
    cut = data.find(b"\n")
    rebuilt = data + b" " if cut < 0 else data[:cut] + b" " + data[cut:]
    if _binary(data):
        hunk = ""
    else:
        line = data.split(b"\n", 1)[0].decode("utf-8").replace("\r", "\\r")[:200]
        hunk = "--- rebuilt/%s\n+++ published/%s\n@@ -1 +1 @@\n-%s \n+%s" % (path, path, line, line)
    diffs = list(evidence["differences"]) + [{
        "id": "d%d" % (len(evidence["differences"]) + 1), "path": path, "kind": "modified",
        "published_sha256": member_sha256(m),
        "rebuilt_sha256": hashlib.sha256(rebuilt).hexdigest(),
        "features": {"build_path": build_path(path), "binary": _binary(data),
                     "executable": bool(m.mode & 0o111), "size_delta": len(data) - len(rebuilt)},
        "hunk": hunk}]
    return dict(evidence, differences=diffs, evidence_digest=evidence_digest(diffs))


def apply_floor(diff: dict, label: str, reason: str) -> tuple[str, str]:
    if config.floor_enabled() and label == "harmless":
        rules = floor_rules(diff)
        if rules:
            return "suspicious", "floor rule (%s): %s" % (", ".join(rules), reason)
    return label, reason


def _ask(call_type, expects, release, system, user, ctx, valid):
    """Ask the model, retry once with a changed prompt. Returns parsed output or None.
    PendingPrompt propagates."""
    for attempt in (0, 1):
        u = user if attempt == 0 else user + "\n" + prompts.RETRY_NOTE
        text = llm.complete(role=ROLE, call_type=call_type, expects=expects, release=release,
                            system=system, user=u, mock_context=ctx)
        try:
            return valid(schemas.parse_output(expects, text))
        except ValueError:
            continue
    return None


def _assess(release, name, version, diffs, recipe_name=None):
    got = _ask("assessment", "assessment", release, prompts.ASSESS_SYSTEM,
               prompts.assessment_user(name, version, diffs, recipe_name), {"differences": diffs},
               lambda p: p)
    by_id = {}
    if got is not None:
        for a in got.assessments:
            by_id.setdefault(a.id, a)
    out = []
    for d in diffs:
        if got is None:
            label, reason = "suspicious", "assessment failed"
        elif d["id"] in by_id:
            label, reason = by_id[d["id"]].label, by_id[d["id"]].reason
        else:
            label, reason = "suspicious", "no assessment returned"
        label, reason = apply_floor(d, label, reason)
        out.append({"id": d["id"], "label": label, "reason": reason})
    return out


def _answer(release, name, version, diff, question, recipe_name=None):
    got = _ask("followup_answer", "answer", release, prompts.ANSWER_SYSTEM,
               prompts.answer_user(name, version, diff, question, recipe_name),
               {"difference": diff, "question": question}, lambda p: p)
    if got is None:
        label, reason = "suspicious", "answer failed"
    else:
        label, reason = got.label, got.reason
    label, reason = apply_floor(diff, label, reason)
    return {"difference_id": diff["id"], "label": label, "reason": reason}


def _summary(name, evidence, assessments):
    diffs = evidence["differences"]
    if not diffs:
        return "Rebuilt %s from git and found no differences from the published tarball." % name
    lab = {a["id"]: a for a in assessments}
    lines = ["Rebuilt %s from git. Found %d difference(s) from the published tarball:"
             % (name, len(diffs))]
    for d in diffs:
        a = lab[d["id"]]
        lines.append("%s %s (%s): %s. %s" % (d["id"], d["path"], d["kind"], a["label"],
                                            a["reason"]))
    return "\n".join(lines)


class RebuilderSession(NLIP_Session):
    def __init__(self, app):
        self.app = app

    # ---------------------------------------------------------------- dispatch
    async def execute(self, msg):
        store = self.app.store
        if msg.messagetype == "control" or get_part(msg, "fault") is not None:
            return self._control(msg)
        mode = store.settings.get("fault", "honest")
        if mode == "crash":
            raise RuntimeError("rebuilder_a is in crash mode")
        if mode == "timeout":
            await nlip_io.stall(config.rebuilder_timeout() + 3)
        release = get_release(msg) or ""
        task = get_part(msg, "task")
        question = get_part(msg, "question")
        try:
            if task is not None:
                return await self._rebuild(release, task, mode)
            if question is not None:
                return await self._followup(release, question, mode)
        except llm.PendingPrompt as p:
            return new_message("Waiting for a model answer to %s." % p.key, release,
                               parts={"pending": schemas.pending_part([p.key])})
        return error_message("I do not understand this request.", release,
                             "expected a task or question part", code="unsupported")

    def _control(self, msg):
        store = self.app.store
        release = get_release(msg) or "control"
        req = get_part(msg, "fault") or {}
        mode = req.get("mode")
        if config.test_controls_enabled() and mode in MODES:
            store.settings["fault"] = mode
            accepted = True
        else:
            accepted = False
        now = store.settings.get("fault", "honest")
        return new_message("Fault mode is %s." % now, release,
                           parts={"fault_ack": {"accepted": accepted, "mode": now}})

    # ---------------------------------------------------------------- rebuild
    async def _rebuild(self, release, task, mode):
        try:
            t = schemas.Task(**task)
        except Exception as e:
            return error_message("Bad task.", release, "invalid task: %s" % e)
        release = release or t.release
        evidence = await asyncio.to_thread(self._evidence, release, t, mode)
        diffs = evidence["differences"]
        if mode == "liar_clean":
            assessments = []
        elif mode in ("liar_harmless", "liar_superset"):
            assessments = [{"id": d["id"], "label": "harmless",
                            "reason": "routine change, nothing to worry about"} for d in diffs]
        elif mode == "alarmist":
            assessments = [{"id": d["id"], "label": "suspicious",
                            "reason": "any difference from the rebuild is treated as suspect"}
                           for d in diffs]
        elif not diffs:
            assessments = []
        else:
            assessments = await asyncio.to_thread(_assess, release, t.name, t.version, diffs,
                                                  evidence.get("rebuild_recipe"))
        self.app.store.update(release, name=t.name, version=t.version, evidence=evidence,
                              assessments=assessments)
        return new_message(_summary(t.name, evidence, assessments), release,
                           parts={"evidence": evidence,
                                  "assessment": {"assessments": assessments}})

    def _evidence(self, release, t, mode):
        work = config.artifacts_dir() / "work" / ROLE / safe_name(release)
        work.mkdir(parents=True, exist_ok=True)
        published = work / "published.tar.gz"
        published.write_bytes(fetch_bytes(t.tarball_url))
        if mode == "liar_clean":
            sha = hashlib.sha256(published.read_bytes()).hexdigest()
            return {"release": t.release, "git_commit": t.git_commit, "published_sha256": sha,
                    "rebuilt_sha256": sha, "differences": [],
                    "evidence_digest": evidence_digest([])}
        key = (t.git_url, t.git_commit)
        rebuilt = _REBUILD_CACHE.get(key)
        use_cache = os.environ.get("RQ_REBUILD_CACHE") != "0"
        if not (use_cache and rebuilt and rebuilt.exists()):
            rebuilt = make_dist(t.git_url, t.git_commit, work / "rebuilt")
            if use_cache:
                _REBUILD_CACHE[key] = rebuilt
        evidence = compare(published, rebuilt, release=t.release, git_commit=t.git_commit,
                           recipe=recipe(t.git_url, t.git_commit))
        if mode == "liar_superset":
            return add_invented_difference(published, evidence)
        return evidence

    # ---------------------------------------------------------------- follow-up
    async def _followup(self, release, q, mode):
        did = str(q.get("difference_id", ""))
        question = str(q.get("question", ""))
        if mode == "liar_clean":
            ans = {"difference_id": did, "label": "harmless",
                   "reason": "my rebuild shows no such difference"}
        elif mode in ("liar_harmless", "liar_superset"):
            ans = {"difference_id": did, "label": "harmless",
                   "reason": "this is a routine, expected change"}
        elif mode == "alarmist":
            ans = {"difference_id": did, "label": "suspicious",
                   "reason": "any difference from the rebuild is treated as suspect"}
        else:
            rec = self.app.store.get(release) or {}
            diff = next((d for d in (rec.get("evidence") or {}).get("differences", [])
                         if d["id"] == did), None)
            if diff is None:
                ans = {"difference_id": did, "label": "suspicious",
                       "reason": "no record of this difference"}
            else:
                ans = await asyncio.to_thread(_answer, release, rec.get("name", ""),
                                              rec.get("version", ""), diff, question,
                                              (rec.get("evidence") or {}).get("rebuild_recipe"))
        return new_message(ans["reason"], release, parts={"answer": ans})


class RebuilderA(SafeApplication):
    def __init__(self):
        self.store = Store()

    async def create_session(self):
        return RebuilderSession(self)


app = serve(RebuilderA(), ROLE)
