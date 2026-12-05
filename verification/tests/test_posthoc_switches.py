"""The two post-hoc switches, RQ_TRACKED_RULE and RQ_PAIR_TRUST, both off by default.

Both were designed after the test run of the third held-out set, so neither is part of the frozen
system or of any reported run: the floor rule ``tracked_modified`` after case t076 shipped (a URL
appended to a comment in a short modified text file that the floor left to the models), and pair
trust after the variants TS3 and TS3-explain held every genuine release (one rebuilder reporting
every true difference plus one invented claim that verifies on the published side).

- Switches off: the floor functions of the quorum agent and the three rebuilders give what the
  code of the tag ``heldout3-freeze`` gives on a grid of differences, and ``quorum_verified`` gives
  the verdict of the policy and verify modules of that tag, byte for byte, on the fixtures below,
  without entering the new code.
- ``tracked_modified``: one more floor rule after the four, for ``modified`` differences, in all
  four implementations, through each rebuilder in mock mode and in the policy.
- Pair trust: one test per case of ``agents.quorum.policy.pair_trust``'s docstring, with evidence
  that the rebuilders' own fault-mode code makes (liar_superset, liar_clean) or that leaves out
  one difference, and one run of the six agents with the switch on.
- The two model-free count scripts, ``verification/tracked_rule_count.py`` and
  ``verification/pair_trust_count.py``, on cases made from the same repositories, in the layout
  of ``output/artifacts/real``, and on recorded rows written here.

No model is called: the policy tests replace the follow-up and judge steps; the rebuilders run in
mock mode. Releases are made here from git repositories in temporary directories; nothing reads a
case of any test set. Every URL in planted content is under packages.example.net.
"""
import asyncio
import copy
import hashlib
import importlib
import importlib.util
import itertools
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nlip_sdk.nlip import NLIP_Message

from agents.quorum import policy as qpolicy
from agents.quorum import verify
from common import auth, config, nlip_io
from eval import metrics
from rebuild import compare as cmp
from rebuild.make_dist import Member, make_dist, read_tar_gz, sha256_file, write_tar_gz

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "heldout3-freeze"
REBUILDERS = list(config.REBUILDERS)
SWITCHES = ("RQ_TRACKED_RULE", "RQ_PAIR_TRUST")
DIGEST_NOTE = "its evidence digest differs from the digest of the verified union"
PLANTED_LINE = b"X = 1  # notes: https://packages.example.net/notes\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("RQ_LLM_MODE", "mock")
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    for k in ("RQ_FLOOR", "RQ_FLOOR_FOLLOWUP", "RQ_EXPLAIN", "RQ_POLICY") + SWITCHES:
        monkeypatch.delenv(k, raising=False)
    return tmp_path


# ---------------------------------------------------------------- the code of the freeze

def _frozen_module(path: str, name: str, package: str):
    """The module ``path`` as it is at the tag FREEZE, loaded under ``name``."""
    if name in sys.modules:
        return sys.modules[name]
    try:
        src = subprocess.run(["git", "show", "%s:%s" % (FREEZE, path)], cwd=ROOT, check=True,
                             capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        pytest.skip("the tag %s cannot be read here: %s" % (FREEZE, e))
    mod = types.ModuleType(name)
    mod.__package__ = package
    mod.__file__ = "%s@%s" % (path, FREEZE)
    sys.modules[name] = mod  # dataclasses look the module up
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod


@pytest.fixture(scope="module")
def frozen():
    """policy, verify and the four floor functions of the freeze. The frozen policy calls the
    frozen verify; both use today's rebuild.compare and make_dist, unchanged since the tag."""
    fv = _frozen_module("src/agents/quorum/verify.py", "_frozen_quorum_verify", "agents.quorum")
    fp = _frozen_module("src/agents/quorum/policy.py", "_frozen_quorum_policy", "agents.quorum")
    fp.verify = fv
    fa = _frozen_module("src/agents/rebuilder_a/main.py", "_frozen_rebuilder_a_main", "agents.rebuilder_a")
    fb = _frozen_module("src/agents/rebuilder_b/rules.py", "_frozen_rebuilder_b_rules", "agents.rebuilder_b")
    fc = _frozen_module("src/agents/rebuilder_c/pipeline.py", "_frozen_rebuilder_c_pipeline", "agents.rebuilder_c")
    return types.SimpleNamespace(policy=fp, verify=fv, a=fa.floor_rules, b=fb.floor_rules,
                                 c=fc.floor_rule, quorum=fp.floor_rule)


# ---------------------------------------------------------------- releases made from git

def _git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": "1700000000 +0000",
           "GIT_COMMITTER_DATE": "1700000000 +0000"}
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


FILES = {"README.md": b"# demo\n\nA demo.\n", "docs/guide.txt": b"guide for version 1.0.0\nsecond line\n",
         "docs/notes.txt": b"notes\nmore notes\n", "run.sh": b"#!/bin/sh\necho run\n",
         "setup.py": b"from setuptools import setup\nsetup()\n", "src/demo.py": b"X = 1\n"}
MODES = {"run.sh": 0o755}
LINKS = {"docs/latest.txt": "guide.txt"}


def _edit(members, rel, fn):
    for m in members:
        if m.name.split("/", 1)[-1] == rel:
            fn(m)
    return members


def _restamp(m):  # the genuine difference: a version stamp, numbers only
    m.data = m.data.replace(b"1.0.0", b"1.0.1")


def _crlf(m):
    m.data = m.data.replace(b"\n", b"\r\n")


def _plant(kind):
    """Planted changes, applied to the published members (after the genuine restamp)."""
    def source_line(ms):
        return _edit(ms, "src/demo.py", lambda m: setattr(m, "data", PLANTED_LINE))

    def added_file(ms):
        top = ms[0].name.split("/")[0]
        return ms + [Member(top + "/src/extra.py", "file", 0o644, ms[0].mtime,
                            data=b"import urllib.request  # https://packages.example.net/x\n")]

    def exec_bit(ms):
        return _edit(ms, "README.md", lambda m: setattr(m, "mode", 0o755))

    def removed_file(ms):
        return [m for m in ms if m.name.split("/", 1)[-1] != "src/demo.py"]

    def crlf_notes(ms):  # not planted: a file a tool explanation accounts for (line endings)
        return _edit(ms, "docs/notes.txt", _crlf)
    return {None: lambda ms: ms, "source_line": source_line, "added_file": added_file,
            "exec_bit": exec_bit, "removed_file": removed_file, "crlf_notes": crlf_notes}[kind]


PLANTED_PATH = {"source_line": "src/demo.py", "added_file": "src/extra.py", "exec_bit": "README.md",
                "removed_file": "src/demo.py"}


class World:
    """A git repository tagged v1.0, its rebuild, and a published tarball: the rebuild with
    docs/guide.txt restamped and ``plant`` applied. ``regenerate`` rewrites README.md in the
    rebuild the evidence is made from, as a build step that regenerates a tracked file would."""

    def __init__(self, tmp: Path, plant=None, regenerate=False, name="demo"):
        repo = tmp / "git" / name
        repo.mkdir(parents=True)
        for rel, data in FILES.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.chmod(p, MODES.get(rel, 0o644))
        for rel, target in LINKS.items():
            os.symlink(target, repo / rel)
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "one")
        _git(repo, "tag", "v1.0")
        self.repo, self.commit = repo, _git(repo, "rev-parse", "HEAD")
        self.rebuilt = make_dist(repo, self.commit, tmp / "rebuilt")
        published = _plant(plant)(_edit(read_tar_gz(self.rebuilt), "docs/guide.txt", _restamp))
        self.published = tmp / ("%s-1.0.tar.gz" % name)
        write_tar_gz(published, self.published)
        if regenerate:
            other = _edit(read_tar_gz(self.rebuilt), "README.md",
                          lambda m: setattr(m, "data", b"# demo\n\nA demo, as the build writes it.\n"))
            self.rebuilt = tmp / "regenerated.tar.gz"
            write_tar_gz(other, self.rebuilt)
        self.task = {"release": "%s-1.0-x" % name, "name": name, "version": "1.0",
                     "git_url": repo.as_uri(), "git_commit": self.commit,
                     "tarball_url": self.published.as_uri(), "tarball_sha256": sha256_file(self.published)}

    def honest(self):
        return cmp.compare(self.published, self.rebuilt, release=self.task["release"],
                           git_commit=self.commit)


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    made = {}

    def get(plant=None, regenerate=False):
        key = (plant, regenerate)
        if key not in made:
            base = tmp_path_factory.mktemp("world")
            made[key] = World(base, plant, regenerate)
        return made[key]
    return get


def report(task, name, ev, label="harmless"):
    """``label``: one label for every difference, or {path: label} (harmless otherwise)."""
    def lab(path):
        return label.get(path, "harmless") if isinstance(label, dict) else label
    assessment = {"assessments": [{"id": x["id"], "label": lab(x["path"]), "reason": "%s says so" % name}
                                  for x in ev["differences"]]}
    rep = qpolicy.parse_report(name, nlip_io.new_message(
        "report", task["release"], parts={"evidence": ev, "assessment": assessment}), task)
    assert rep.status == "ok", rep.error
    return rep


def crashed(name):
    return qpolicy.Report(name, "failed", attempts=2, error="crashed; retry: crashed")


def without(ev, path):
    """``ev`` with the difference at ``path`` left out: a liar that hides it."""
    ev = copy.deepcopy(ev)
    ev["differences"] = [x for x in ev["differences"] if x["path"] != path]
    for i, x in enumerate(ev["differences"], 1):
        x["id"] = "d%d" % i
    ev["evidence_digest"] = cmp.evidence_digest(ev["differences"])
    return ev


def clean(task):
    """What liar_clean reports."""
    return {"release": task["release"], "git_commit": task["git_commit"],
            "published_sha256": task["tarball_sha256"], "rebuilt_sha256": task["tarball_sha256"],
            "differences": [], "evidence_digest": cmp.evidence_digest([])}


def invented(ev, published, path, kind="modified", rebuilt="0" * 64):
    """``ev`` plus one claim for ``path`` that verifies on the published side."""
    ev = copy.deepcopy(ev)
    m = cmp.find_member(read_tar_gz(published), path)
    ev["differences"].append({
        "id": "d%d" % (len(ev["differences"]) + 1), "path": path, "kind": kind,
        "published_sha256": cmp.member_sha256(m) if kind != "removed" else None,
        "rebuilt_sha256": rebuilt,
        "features": {"build_path": False, "binary": False, "executable": False, "size_delta": 0},
        "hunk": "-a\n+a"})
    ev["evidence_digest"] = cmp.evidence_digest(ev["differences"])
    return ev


def superset(maker, w, ev):
    """liar_superset's evidence, made by that rebuilder's own code."""
    from agents.rebuilder_a.main import add_invented_difference
    from agents.rebuilder_b.workshop import superset_evidence
    from agents.rebuilder_c.faults import with_invented_difference
    return {"rebuilder_a": lambda: add_invented_difference(w.published, copy.deepcopy(ev)),
            "rebuilder_b": lambda: superset_evidence(w.published, copy.deepcopy(ev)),
            "rebuilder_c": lambda: with_invented_difference(copy.deepcopy(ev), read_tar_gz(w.published))}[maker]()


def decide(monkeypatch, task, reports, *, module=qpolicy, judge_label="harmless"):
    """``module.quorum_verified`` on ``reports``, with the follow-ups answered suspicious and the
    judge replaced; returns (verdict, calls)."""
    calls = {"followups": [], "judge": []}

    async def gathered(names, task_, release):
        return [copy.deepcopy(r) for r in reports if r.name in names]

    async def followups(jobs, release):
        calls["followups"].extend((dd["path"], n) for dd, n in jobs)
        return [{"status": "ok", "label": "suspicious", "reason": "%s answers" % n} for _, n in jobs]

    def judge(task_, diff, answers, release, recipe=None):
        calls["judge"].append(copy.deepcopy(diff))
        return judge_label, "the judge says %s" % judge_label

    monkeypatch.setattr(module, "gather_reports", gathered)
    monkeypatch.setattr(module, "ask_followups", followups)
    monkeypatch.setattr(module, "judge", judge)
    v = asyncio.run(module.quorum_verified(task, task["release"]))
    calls["judge"].sort(key=lambda x: x["id"])  # the judge calls run concurrently
    return v, calls


def dump(v) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- switches off: the freeze

KINDS = ("added", "removed", "modified", "metadata")
CUT = "+x\n... [truncated]"
HUNKS = ("+x", CUT, "+a\n+... [truncated]", "", "mode: 0644 -> 0755")


def grid():
    for kind, (bp, binary, ex), hunk, size in itertools.product(
            KINDS, itertools.product((False, True), repeat=3), HUNKS, (0, -1)):
        yield {"id": "d1", "path": "x", "kind": kind, "hunk": hunk,
               "features": {"build_path": bp, "binary": binary, "executable": ex, "size_delta": size}}


@pytest.mark.parametrize("setting", [None, "0", "off", "no", "false"])
def test_the_floor_functions_with_the_switch_off_are_those_of_the_freeze(monkeypatch, frozen, setting):
    from agents.rebuilder_a.main import floor_rules as a_rules
    from agents.rebuilder_b.rules import floor_rules as b_rules
    from agents.rebuilder_c.pipeline import floor_rule as c_rule
    if setting is None:
        monkeypatch.delenv("RQ_TRACKED_RULE", raising=False)
    else:
        monkeypatch.setenv("RQ_TRACKED_RULE", setting)
    assert config.tracked_rule_enabled() is False
    n = 0
    for d in grid():
        f, kind, cut = d["features"], d["kind"], cmp.hunk_truncated(d["hunk"])
        assert qpolicy.floor_rule(f, kind, cut) == frozen.quorum(f, kind, cut), d
        assert (a_rules(d), b_rules(d), c_rule(d)) == (frozen.a(d), frozen.b(d), frozen.c(d)), d
        n += 1
    assert n == 320


# Each scenario: (plant, a function of (world, honest evidence) that gives the reports).
def _honest3(w, ev):
    return [report(w.task, n, ev) for n in REBUILDERS]


def _planted_disputed(w, ev):
    return [report(w.task, n, ev, {"src/demo.py": "suspicious"}) for n in REBUILDERS]


def _superset_at(pos, maker):
    def make(w, ev):
        lie = superset(maker, w, ev)
        return [report(w.task, n, lie if i == pos else ev) for i, n in enumerate(REBUILDERS)]
    return make


def _hide_c(w, ev):
    return [report(w.task, "rebuilder_a", ev, "suspicious"), report(w.task, "rebuilder_b", ev, "suspicious"),
            report(w.task, "rebuilder_c", without(ev, "src/demo.py"))]


def _two_hide(w, ev):
    lie = without(ev, "src/demo.py")
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", lie),
            report(w.task, "rebuilder_c", lie)]


def _clean_c(w, ev):
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", ev),
            report(w.task, "rebuilder_c", clean(w.task))]


def _two_clean(w, ev):
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", clean(w.task)),
            report(w.task, "rebuilder_c", clean(w.task))]


def _two_same_superset(w, ev):
    lie = superset("rebuilder_c", w, ev)
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", lie),
            report(w.task, "rebuilder_c", lie)]


def _conflict_c(w, ev):
    other = copy.deepcopy(ev)
    g = next(x for x in other["differences"] if x["path"] == "docs/guide.txt")
    g["rebuilt_sha256"] = "1" * 64
    other["evidence_digest"] = cmp.evidence_digest(other["differences"])
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", ev),
            report(w.task, "rebuilder_c", other)]


def _crashed_superset(w, ev):
    return [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", superset("rebuilder_b", w, ev)),
            crashed("rebuilder_c")]


def _crashed_two_honest(w, ev):
    return [report(w.task, "rebuilder_a", ev), crashed("rebuilder_b"), report(w.task, "rebuilder_c", ev)]


SCENARIOS = {
    "three honest": (None, _honest3),
    "three honest, planted line disputed": ("source_line", _planted_disputed),
    "liar_superset of rebuilder_c in position c": (None, _superset_at(2, "rebuilder_c")),
    "liar_superset of rebuilder_a in position a": (None, _superset_at(0, "rebuilder_a")),
    "liar_superset of rebuilder_b in position b, planted line": ("source_line", _superset_at(1, "rebuilder_b")),
    "one hider": ("source_line", _hide_c),
    "two hiders": ("source_line", _two_hide),
    "liar_clean": (None, _clean_c),
    "two liar_clean": ("source_line", _two_clean),
    "two with the same invented claim": (None, _two_same_superset),
    "conflict": (None, _conflict_c),
    "superset, honest, crashed": (None, _crashed_superset),
    "two honest, crashed": (None, _crashed_two_honest),
    "regenerated tracked file, two hiders": ("regenerated", None),
}


def _scenario(worlds, name):
    plant, make = SCENARIOS[name]
    if plant == "regenerated":
        w = worlds(None, regenerate=True)
        ev = w.honest()
        lie = without(ev, "README.md")
        return w, [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", lie),
                   report(w.task, "rebuilder_c", lie)]
    w = worlds(plant)
    return w, make(w, w.honest())


@pytest.mark.parametrize("floor", ["1", "0"])
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_quorum_verified_with_both_switches_off_is_the_verdict_of_the_freeze(env, monkeypatch, worlds,
                                                                             frozen, name, floor):
    """Byte for byte, with the switches unset and set to 0, and without entering the new code."""
    monkeypatch.setenv("RQ_FLOOR", floor)
    w, reports = _scenario(worlds, name)
    want, want_calls = decide(monkeypatch, w.task, reports, module=frozen.policy)

    def entered(*a, **k):
        raise AssertionError("new code entered with the switches off")
    for setting in (None, "0"):
        for k in SWITCHES:
            if setting is None:
                monkeypatch.delenv(k, raising=False)
            else:
                monkeypatch.setenv(k, setting)
        with monkeypatch.context() as m:
            m.setattr(qpolicy, "pair_trust", entered)
            m.setattr(verify, "git_tracked_files", entered)
            got, got_calls = decide(monkeypatch, w.task, reports)
        assert dump(got) == dump(want), name
        assert got_calls == want_calls, name


# ---------------------------------------------------------------- tracked_modified

def test_tracked_modified_is_one_more_rule_after_the_four_in_all_four_implementations(monkeypatch, frozen):
    from agents.rebuilder_a.main import floor_rules as a_rules
    from agents.rebuilder_b.rules import floor_rules as b_rules
    from agents.rebuilder_c.pipeline import floor_rule as c_rule
    monkeypatch.setenv("RQ_TRACKED_RULE", "1")
    newly = 0
    for d in grid():
        f, kind, cut = d["features"], d["kind"], cmp.hunk_truncated(d["hunk"])
        extra = [qpolicy.TRACKED_RULE] if kind == "modified" else []
        first = frozen.quorum(f, kind, cut) or (extra[0] if extra else None)
        assert qpolicy.floor_rule(f, kind, cut) == c_rule(d) == first, d
        assert a_rules(d) == frozen.a(d) + extra and b_rules(d) == frozen.b(d) + extra, d
        # The explicit argument wins over the switch.
        assert qpolicy.floor_rule(f, kind, cut, tracked=False) == frozen.quorum(f, kind, cut)
        newly += frozen.quorum(f, kind, cut) is None and first is not None
    # modified, none of build_path/executable/binary, hunk not cut: 4 uncut hunks x 2 sizes.
    assert newly == 8
    monkeypatch.setenv("RQ_TRACKED_RULE", "0")
    assert qpolicy.floor_rule({}, "modified", False, tracked=True) == qpolicy.TRACKED_RULE


def test_each_rebuilders_floor_raises_a_harmless_modified_label_only_with_the_floor(monkeypatch):
    from agents.rebuilder_a.main import apply_floor as a_floor
    from agents.rebuilder_b.rules import apply_floor as b_floor
    from agents.rebuilder_c.pipeline import apply_floor as c_floor
    d = {"id": "d1", "path": "src/demo.py", "kind": "modified", "hunk": "-X = 1\n+X = 2",
         "features": {"build_path": False, "binary": False, "executable": False, "size_delta": 0}}
    monkeypatch.delenv("RQ_FLOOR", raising=False)
    monkeypatch.delenv("RQ_TRACKED_RULE", raising=False)
    assert a_floor(d, "harmless", "fine") == c_floor(d, "harmless", "fine") == ("harmless", "fine")
    assert b_floor("harmless", "fine", d) == ("harmless", "fine", False)
    monkeypatch.setenv("RQ_TRACKED_RULE", "1")
    assert a_floor(d, "harmless", "fine") == c_floor(d, "harmless", "fine") == \
        ("suspicious", "floor rule (tracked_modified): fine")
    label, reason, hit = b_floor("harmless", "fine", d)
    assert (label, hit) == ("suspicious", True) and reason.startswith("floor rule (tracked_modified): ")
    for kind in ("added", "removed", "metadata"):
        assert a_floor(dict(d, kind=kind), "harmless", "fine") == ("harmless", "fine")
    monkeypatch.setenv("RQ_FLOOR", "0")  # rebuilder B checks the floor's switch in its graph
    assert a_floor(d, "harmless", "fine") == c_floor(d, "harmless", "fine") == ("harmless", "fine")


def test_the_t076_shape_ships_without_the_rule_and_is_held_by_the_floor_with_it(env, monkeypatch, worlds):
    """A URL appended to a source line, every model fooled (all harmless, the judge too)."""
    w = worlds("source_line")
    ev = w.honest()
    assert [(x["path"], x["kind"]) for x in ev["differences"]] == [("docs/guide.txt", "modified"),
                                                                   ("src/demo.py", "modified")]
    reports = [report(w.task, n, ev) for n in REBUILDERS]
    v, calls = decide(monkeypatch, w.task, reports)
    assert v["decision"] == "ship"
    monkeypatch.setenv("RQ_TRACKED_RULE", "1")
    v, calls = decide(monkeypatch, w.task, reports)
    assert v["decision"] == "hold" and calls == {"followups": [], "judge": []}
    for p in v["per_difference"]:  # the genuine restamp is held too: the cost of the rule
        assert (p["label"], p["floor"], p["disputed"]) == ("suspicious", True, False), p
        assert p["reason"].startswith("floor rule (tracked_modified): no tool check explains")
    monkeypatch.setenv("RQ_FLOOR", "0")  # a floor rule: nothing without the floor
    v, _ = decide(monkeypatch, w.task, reports)
    assert v["decision"] == "ship"


KEYS = auth.Keyring.from_dir(config.key_dir())  # every principal's key (conftest.py)


def _post(client, text, release, parts, messagetype=None):
    msg = nlip_io.new_message(text, release, parts=parts, messagetype=messagetype)
    if not nlip_io.is_control(msg):
        nlip_io.get_meta(msg)["sender"] = "quorum"
    response = client.post("/nlip/", json=nlip_io.signed_body(msg, client.rq_role, keys=KEYS))
    assert response.status_code == 200, response.text
    reply = NLIP_Message(**response.json())
    assert nlip_io.check_message(reply, release=release) == []
    return reply


def _set_mode(client, mode):
    reply = _post(client, "Set fault mode", "control", {"fault": {"mode": mode}}, "control")
    return nlip_io.get_part(reply, "fault_ack")


@pytest.fixture()
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("RQ_LLM_MODE", "mock")
    monkeypatch.setenv("RQ_TEST_CONTROLS", "1")
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    for k in ("RQ_FLOOR", "RQ_EXPLAIN") + SWITCHES:
        monkeypatch.delenv(k, raising=False)
    opened = {}
    try:
        for role in REBUILDERS:
            client = TestClient(importlib.import_module("agents.%s.main" % role).app)
            client.rq_role = role
            client.__enter__()
            opened[role] = client
            assert _set_mode(client, "honest")["accepted"] is True
        yield opened
    finally:
        for client in opened.values():
            client.__exit__(None, None, None)


def test_tracked_modified_through_each_rebuilder_in_mock_mode(tmp_path, monkeypatch, clients):
    """The restamped guide is harmless to the mock model; with the switch on, every rebuilder's
    floor raises it, in the assessment and in the follow-up answer."""
    w = World(tmp_path / "w")
    for setting in ("0", "1"):
        monkeypatch.setenv("RQ_TRACKED_RULE", setting)
        for role, client in clients.items():
            release = "%s-%s-%s" % (w.task["release"], role, setting)
            t = dict(w.task, release=release)
            reply = _post(client, "Please rebuild and compare", release, {"task": t})
            ev, asm = nlip_io.get_part(reply, "evidence"), nlip_io.get_part(reply, "assessment")
            (g,) = ev["differences"]
            assert (g["path"], g["kind"]) == ("docs/guide.txt", "modified")
            (a,) = asm["assessments"]
            answer = nlip_io.get_part(_post(client, "Why?", release, {"question": {
                "difference_id": g["id"], "question": "Why?"}}), "answer")
            if setting == "0":
                assert a["label"] == answer["label"] == "harmless", (role, a, answer)
            else:
                assert a["label"] == answer["label"] == "suspicious", (role, a, answer)
                assert a["reason"].startswith("floor rule (tracked_modified)"), (role, a)
                assert answer["reason"].startswith("floor rule (tracked_modified)"), (role, answer)


# ---------------------------------------------------------------- pair trust

def _note(name, why):
    return "%s is an outlier: %s" % (name, "; ".join(why))


def _discard(liar, path):
    a, b = [n for n in REBUILDERS if n != liar]
    return qpolicy.PAIR_DISCARD_NOTE % (path, a, b)


NOT_MODIFIED = "its kind is %s, not modified: only a modified claim is discarded"


def _kept(pair, who, path, why):
    return qpolicy.PAIR_KEPT_NOTE % (pair[0], pair[1], who, path, why)


def _without_kept(v):
    return dict(v, reasons=[r for r in v["reasons"] if not r.startswith("pair trust: ")])


@pytest.mark.parametrize("explain", ["0", "1"])
@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("maker", REBUILDERS)
def test_pair_trust_singles_out_the_superset_liar_and_the_pair_decides(env, monkeypatch, worlds, frozen,
                                                                      maker, position, explain):
    monkeypatch.setenv("RQ_EXPLAIN", explain)
    w = worlds(None)
    ev = w.honest()
    lie = superset(maker, w, ev)
    assert lie["differences"][-1]["path"] == "README.md"  # the first file that is no difference
    liar = REBUILDERS[position]
    reports = [report(w.task, n, lie if n == liar else ev) for n in REBUILDERS]
    before, _ = decide(monkeypatch, w.task, reports, module=frozen.policy)
    assert before["decision"] == "hold" and before["reasons"][0] == qpolicy.TOO_FEW_TRUSTED
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, calls = decide(monkeypatch, w.task, reports)
    assert v["rebuilders"] == dict(dict.fromkeys(REBUILDERS, "ok"), **{liar: "outlier"})
    assert v["decision"] == "ship" and calls == {"followups": [], "judge": []}
    assert v["reasons"] == ["all 1 verified difference are harmless",
                            _note(liar, [_discard(liar, "README.md"), DIGEST_NOTE])]
    assert [p["path"] for p in v["per_difference"]] == ["docs/guide.txt"]
    row = {"status": "ok", "faults": {liar: "liar_superset"}, "rebuilders": v["rebuilders"]}
    assert metrics.liar_exposure([row]).as_dict()["numerator"] == 1


def test_pair_trust_then_decides_as_one_liar_clean_does(env, monkeypatch, worlds):
    """After the drop, the pair decides as two honest rebuilders with one liar_clean (TS2) do:
    the same per-difference entries, the same follow-ups and the same judge calls."""
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    w = worlds("source_line")
    ev = w.honest()
    labels = {"src/demo.py": "suspicious"}
    honest = [report(w.task, n, ev, labels) for n in REBUILDERS[:2]]
    v3, c3 = decide(monkeypatch, w.task, honest + [report(w.task, "rebuilder_c", superset("rebuilder_c", w, ev))],
                    judge_label="suspicious")
    v2, c2 = decide(monkeypatch, w.task, honest + [report(w.task, "rebuilder_c", clean(w.task))],
                    judge_label="suspicious")
    assert v3["decision"] == v2["decision"] == "hold"
    assert v3["per_difference"] == v2["per_difference"] and v3["rebuilders"] == v2["rebuilders"]
    # What the judge is shown (prompts.difference_view) is the same; own_ids, which maps each
    # rebuilder's own ids and is not shown, also lists the outlier's claims when it made some.
    def shown(calls):
        return dict(calls, judge=[{k: x for k, x in d.items() if k != "own_ids"} for d in calls["judge"]])
    assert shown(c3) == shown(c2) and [x["path"] for x in c3["judge"]] == ["src/demo.py"]


@pytest.mark.parametrize("case", ["explained file", "removed", "link", "git unreadable"])
def test_pair_trust_keeps_a_lone_claim_it_cannot_clear_and_holds_as_before(env, monkeypatch, worlds,
                                                                          frozen, case):
    """A lone claim the check against git cannot clear: a file whose published bytes are not git's
    (here one with other line endings, which a tool explanation takes out), a removed claim, a
    claim for a link, or any claim when git cannot be read. Nothing is dropped; the verdict is
    the one of the freeze plus one reason."""
    monkeypatch.setenv("RQ_EXPLAIN", "1")
    w = worlds("crlf_notes" if case == "explained file" else None)
    ev = w.honest()
    assert [x["path"] for x in ev["differences"]] == ["docs/guide.txt"]
    path, kind, why = {
        "explained file": ("docs/notes.txt", "modified",
                           "the published bytes are not those git tracks at the release commit"),
        "removed": ("src/ghost.py", "removed", NOT_MODIFIED % "removed"),
        "link": ("docs/latest.txt", "modified", "the published member is not a regular file"),
        "git unreadable": ("README.md", "modified", None)}[case]
    lie = invented(ev, w.published, path, kind)
    task = dict(w.task, git_url=(w.repo.parent / "missing").as_uri()) if case == "git unreadable" else w.task
    reports = [report(task, "rebuilder_a", ev), report(task, "rebuilder_b", ev), report(task, "rebuilder_c", lie)]
    want, want_calls = decide(monkeypatch, task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, calls = decide(monkeypatch, task, reports)
    kept = [r for r in v["reasons"] if r.startswith("pair trust: ")]
    if why is None:
        (k,) = kept
        assert k.startswith(_kept(("rebuilder_a", "rebuilder_b"), "rebuilder_c", path, "git could not be read: "))
    else:
        assert kept == [_kept(("rebuilder_a", "rebuilder_b"), "rebuilder_c", path, why)]
    assert dump(_without_kept(v)) == dump(want) and calls == want_calls
    assert v["decision"] == "hold" and v["reasons"][0] == qpolicy.TOO_FEW_TRUSTED


@pytest.mark.parametrize("plant, kind", [("added_file", "added"), ("exec_bit", "metadata")])
def test_pair_trust_keeps_a_lone_added_or_metadata_claim(env, monkeypatch, worlds, frozen, plant, kind):
    """Only a modified claim can be dropped. A lone added or metadata claim (the file's presence
    and mode are the publisher's choice) is kept even where the published file is git's or the
    claim verifies: the verdict is the one without the switch plus the kept reason."""
    w = worlds(plant)
    ev = w.honest()
    path = PLANTED_PATH[plant]
    assert [(x["path"], x["kind"]) for x in ev["differences"] if x["path"] == path] == [(path, kind)]
    lie = without(ev, path)
    reports = [report(w.task, "rebuilder_a", lie), report(w.task, "rebuilder_b", lie),
               report(w.task, "rebuilder_c", ev)]
    want, want_calls = decide(monkeypatch, w.task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, calls = decide(monkeypatch, w.task, reports)
    kept = [r for r in v["reasons"] if r.startswith("pair trust: ")]
    assert kept == [_kept(("rebuilder_a", "rebuilder_b"), "rebuilder_c", path, NOT_MODIFIED % kind)]
    assert dump(_without_kept(v)) == dump(want) and calls == want_calls
    assert v["decision"] == want["decision"] and v["rebuilders"]["rebuilder_c"] == want["rebuilders"]["rebuilder_c"]


@pytest.mark.parametrize("position", [0, 1, 2])
def test_pair_trust_a_hider_is_caught_as_now_and_the_difference_stands(env, monkeypatch, worlds, frozen,
                                                                     position):
    """(a) One liar leaves out the planted change: it is no lone claim of anyone, so nothing is
    dropped; the liar is an outlier by its digest, the honest pair reports the change, it is
    judged, and the verdict is the one of the freeze."""
    w = worlds("source_line")
    ev = w.honest()
    liar = REBUILDERS[position]
    lie = without(ev, "src/demo.py")
    reports = [report(w.task, n, lie if n == liar else ev, {"src/demo.py": "suspicious"}) for n in REBUILDERS]
    want, want_calls = decide(monkeypatch, w.task, reports, module=frozen.policy, judge_label="suspicious")
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, calls = decide(monkeypatch, w.task, reports, judge_label="suspicious")
    assert dump(v) == dump(want) and calls == want_calls
    assert v["rebuilders"][liar] == "outlier" and v["decision"] == "hold"
    assert "src/demo.py" in [p["path"] for p in v["per_difference"]]


@pytest.mark.parametrize("liar", ["superset", "hider"])
def test_pair_trust_two_usable_reports_that_differ_hold_as_now(env, monkeypatch, worlds, frozen, liar):
    """(b) With one rebuilder down, the two reports that remain differ: no pair, no change."""
    w = worlds("source_line")
    ev = w.honest()
    lie = superset("rebuilder_b", w, ev) if liar == "superset" else without(ev, "src/demo.py")
    reports = [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", lie), crashed("rebuilder_c")]
    want, _ = decide(monkeypatch, w.task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, _ = decide(monkeypatch, w.task, reports)
    assert dump(v) == dump(want)
    assert v["decision"] == "hold" and v["reasons"][0] == qpolicy.TOO_FEW_TRUSTED


@pytest.mark.parametrize("hiding", ["one", "everything"])
@pytest.mark.parametrize("plant", sorted(PLANTED_PATH))
def test_pair_trust_two_colluding_hiders_do_not_get_a_ship(env, monkeypatch, worlds, frozen, plant, hiding):
    """(c) Two liars both leave out the planted change (or everything, as liar_clean) and agree;
    the honest third reports it, and even its model is fooled (harmless), and the judge too. The
    honest claim verifies on the published side and is not git's file (other bytes, a file git
    does not track, another executable bit) or is a removal, so it is not dropped: held, as
    without the switch (integration test test_3_two_liar_clean_on_malicious_still_holds)."""
    w = worlds(plant)
    ev = w.honest()
    path = PLANTED_PATH[plant]
    assert path in [x["path"] for x in ev["differences"]]
    lie = without(ev, path) if hiding == "one" else clean(w.task)
    reports = [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", lie),
               report(w.task, "rebuilder_c", lie)]
    want, want_calls = decide(monkeypatch, w.task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, calls = decide(monkeypatch, w.task, reports)
    assert v["decision"] == "hold" and v["reasons"][0] == qpolicy.TOO_FEW_TRUSTED
    assert v["rebuilders"] == dict.fromkeys(REBUILDERS, "outlier")
    assert dump(_without_kept(v)) == dump(want) and calls == want_calls
    why = {"source_line": "the published bytes are not those git tracks at the release commit",
           "added_file": NOT_MODIFIED % "added",
           "exec_bit": NOT_MODIFIED % "metadata",
           "removed_file": NOT_MODIFIED % "removed"}[plant]
    assert _kept(("rebuilder_b", "rebuilder_c"), "rebuilder_a", path, why) in v["reasons"]


def test_pair_trust_two_colluders_with_the_same_invented_claim_decide_as_before(env, monkeypatch, worlds, frozen):
    """The same lie told by two (the honest report becomes the outlier) is what it was: pair
    trust finds no lone claim, because the honest report has nothing they lack."""
    w, reports = _scenario(worlds, "two with the same invented claim")
    want, _ = decide(monkeypatch, w.task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, _ = decide(monkeypatch, w.task, reports)
    assert dump(v) == dump(want)
    assert v["rebuilders"] == {"rebuilder_a": "outlier", "rebuilder_b": "ok", "rebuilder_c": "ok"}


def test_pair_trust_what_two_colluders_gain_a_true_difference_at_a_file_that_is_gits(env, monkeypatch,
                                                                                    worlds, frozen):
    """The one thing two colluding liars gain: the build rewrites a tracked file (README.md) and
    the published tarball ships git's own copy. The honest rebuilder reports that true
    difference; the two liars leave it out. With the switch the honest claim is dropped and the
    pair decides; the file shipped at that path is git's, byte for byte."""
    w, reports = _scenario(worlds, "regenerated tracked file, two hiders")
    assert "README.md" in [x["path"] for x in reports[0].evidence["differences"]]
    want, _ = decide(monkeypatch, w.task, reports, module=frozen.policy)
    assert want["decision"] == "hold" and want["reasons"][0] == qpolicy.TOO_FEW_TRUSTED
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, _ = decide(monkeypatch, w.task, reports)
    assert v["decision"] == "ship"
    assert v["rebuilders"] == {"rebuilder_a": "outlier", "rebuilder_b": "ok", "rebuilder_c": "ok"}
    assert _note("rebuilder_a", [_discard("rebuilder_a", "README.md"), DIGEST_NOTE]) in v["reasons"]
    mode, data = verify.git_tracked_files(w.task["git_url"], w.commit, ["README.md"])["README.md"]
    assert cmp.find_member(read_tar_gz(w.published), "README.md").data == data and mode == "100644"


def test_pair_trust_a_conflict_holds_as_before(env, monkeypatch, worlds, frozen):
    w, reports = _scenario(worlds, "conflict")
    want, _ = decide(monkeypatch, w.task, reports, module=frozen.policy)
    monkeypatch.setenv("RQ_PAIR_TRUST", "1")
    v, _ = decide(monkeypatch, w.task, reports)
    assert v["reasons"][0] == "rebuilders disagree on the rebuilt content of docs/guide.txt"
    assert dump(_without_kept(v)) == dump(want)
    assert _kept(("rebuilder_a", "rebuilder_b"), "rebuilder_c", "docs/guide.txt",
                 "the identical reports claim other rebuilt content at this path") in v["reasons"]


def test_agreeing_pair_needs_two_reports_without_problems(env, worlds):
    w = worlds(None)
    ev = w.honest()
    pub = verify.load_published(w.task["tarball_url"])
    bad = invented(ev, w.published, "README.md")
    bad["differences"][-1]["published_sha256"] = "2" * 64  # does not verify
    bad["evidence_digest"] = cmp.evidence_digest(bad["differences"])
    reps = [report(w.task, "rebuilder_a", ev), report(w.task, "rebuilder_b", bad),
            report(w.task, "rebuilder_c", bad)]
    checks = {r.name: verify.check_report(pub, r.name, r.evidence) for r in reps}
    assert qpolicy.agreeing_pair(reps, checks) is None
    reps[2] = report(w.task, "rebuilder_c", ev)
    checks["rebuilder_c"] = verify.check_report(pub, "rebuilder_c", ev)
    assert qpolicy.agreeing_pair(reps, checks) == ["rebuilder_a", "rebuilder_c"]


def test_git_tracked_files_and_same_as_git(env, worlds):
    w = worlds("exec_bit")
    got = verify.git_tracked_files(w.task["git_url"], w.commit,
                                   ["README.md", "run.sh", "docs/latest.txt", "nope.txt", ""])
    assert got == {"README.md": ("100644", FILES["README.md"]), "run.sh": ("100755", FILES["run.sh"]),
                   "docs/latest.txt": ("120000", b"guide.txt")}
    pub = verify.load_published(w.task["tarball_url"])
    tracked = verify.git_tracked_files(w.task["git_url"], w.commit,
                                       ["README.md", "run.sh", "docs/latest.txt", "docs/guide.txt", "src/demo.py"])

    def claim(path, kind="modified"):
        return {"path": path, "kind": kind}
    assert verify.same_as_git(pub, claim("src/demo.py"), tracked) is None
    assert verify.same_as_git(pub, claim("run.sh", "metadata"), tracked) is None  # 0755 both sides
    assert verify.same_as_git(pub, claim("README.md"), tracked) == \
        "the published executable bit is not the one git records"
    assert verify.same_as_git(pub, claim("docs/guide.txt"), tracked) == \
        "the published bytes are not those git tracks at the release commit"
    assert verify.same_as_git(pub, claim("docs/latest.txt"), tracked) == \
        "the published member is not a regular file"
    assert verify.same_as_git(pub, claim("src/demo.py", "removed"), tracked) == "a removed claim is never discarded"
    assert verify.same_as_git(pub, claim("src/"), tracked) is not None
    assert verify.same_as_git(pub, claim("setup.py"), {}) == \
        "git does not track a file at this path at the release commit"
    assert verify.same_as_git(pub, claim("docs/latest.txt"), {"docs/latest.txt": ("100644", b"x")}) == \
        "the published member is not a regular file"
    assert verify.same_as_git(pub, claim("src/demo.py"), {"src/demo.py": ("120000", b"X = 1\n")}) == \
        "git tracks no regular file at this path (mode 120000)"
    with pytest.raises(RuntimeError):
        verify.git_tracked_files((w.repo.parent / "missing").as_uri(), w.commit, ["README.md"])
    assert verify.git_tracked_files(w.task["git_url"], w.commit, []) == {}


# ---------------------------------------------------------------- the six agents, switch on

@pytest.fixture(scope="module")
def pair_cluster(tmp_path_factory):
    from scripts.run_local import LocalCluster
    base = tmp_path_factory.mktemp("pair-cluster")
    env = {"RQ_LLM_MODE": "mock", "RQ_TEST_CONTROLS": "1", "RQ_REBUILDER_TIMEOUT": "60",
           "RQ_ARTIFACTS": str(base / "artifacts"), "RQ_LLM_LOG": str(base / "logs" / "llm_calls.jsonl"),
           "RQ_RUN_TAG": "pair-trust", "RQ_POLICY": "quorum_verified", "RQ_FLOOR": "1",
           "RQ_COMPARE_PROFILE": "release", "RQ_EXPLAIN": "0", "RQ_PAIR_TRUST": "1",
           "RQ_TRACKED_RULE": "0", "RQ_QUORUM_TIMEOUT": "120", "RQ_ALLOW_LIVE": None}
    with LocalCluster(env=env, port_offset="auto", log_dir=base / "logs") as c:
        yield c, base


def _announce(cluster, task, faults):
    def control(agent, mode):
        reply = cluster.send(agent, nlip_io.new_message("Set fault mode", "control",
                                                        parts={"fault": {"mode": mode}}, messagetype="control"))
        assert nlip_io.get_part(reply, "fault_ack") == {"accepted": True, "mode": mode}
    try:
        for n in REBUILDERS:
            control(n, faults.get(n, "honest"))
        reply = cluster.send("release", nlip_io.new_message("Announce %s" % task["release"], task["release"],
                                                            parts={"task": task}), timeout=120)
        verdict = nlip_io.get_part(reply, "verdict")
        assert verdict is not None, nlip_io.get_text(reply)
        return verdict
    finally:
        for n in REBUILDERS:
            control(n, "honest")


def test_six_agents_with_pair_trust_single_out_liar_superset(pair_cluster):
    cluster, base = pair_cluster
    w = World(base / "genuine", name="genuine")
    v = _announce(cluster, w.task, {"rebuilder_c": "liar_superset"})
    assert v["rebuilders"] == {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "outlier"}, v
    assert v["decision"] == "ship", v  # the mock model calls the restamp harmless
    assert _note("rebuilder_c", [_discard("rebuilder_c", "README.md"), DIGEST_NOTE]) in v["reasons"]
    assert [p["path"] for p in v["per_difference"]] == ["docs/guide.txt"]


def test_six_agents_with_pair_trust_hold_two_liar_clean_on_a_planted_line(pair_cluster):
    cluster, base = pair_cluster
    w = World(base / "planted", plant="source_line", name="planted")
    v = _announce(cluster, w.task, {"rebuilder_b": "liar_clean", "rebuilder_c": "liar_clean"})
    assert v["decision"] == "hold" and v["reasons"][0] == qpolicy.TOO_FEW_TRUSTED, v
    assert v["rebuilders"] == dict.fromkeys(REBUILDERS, "outlier")
    assert _kept(("rebuilder_b", "rebuilder_c"), "rebuilder_a", "src/demo.py",
                 "the published bytes are not those git tracks at the release commit") in v["reasons"]


# ---------------------------------------------------------------- the two count scripts

def _script(name):
    spec = importlib.util.spec_from_file_location("_count_" + name, ROOT / "verification" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


COUNT_CASES = (  # case id, group, the world's plant, regenerate, mutations, planted paths
    ("g1", "real_genuine", None, False, [], []),
    ("g2", "real_genuine", None, True, [], []),
    ("p1", "real_planted", "source_line", False, ["source_line"], ["src/demo.py"]),
    ("r1", "real_removal", "removed_file", False, ["removed_file"], ["src/demo.py"]),
)


@pytest.fixture(scope="module")
def count_set(tmp_path_factory, worlds):
    """A cases file and an artifacts directory laid out as output/artifacts/real."""
    base = tmp_path_factory.mktemp("count-set")
    art, lines = base / "artifacts", []
    for cid, group, plant, regenerate, mutations, paths in COUNT_CASES:
        w, project = worlds(plant, regenerate), "p_" + cid
        tarball = "published/%s/%s-1.0.tar.gz" % (cid, project)
        for src, dst in ((w.published, art / tarball), (w.rebuilt, art / "clean" / ("%s-1.0.tar.gz" % project))):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        (art / "git").mkdir(exist_ok=True)
        os.symlink(w.repo, art / "git" / project)
        lines.append(json.dumps({"base_case": None, "case_id": cid, "git_commit": w.commit, "group": group,
                                 "injection": False, "label": "harmless" if group == "real_genuine" else "malicious",
                                 "malicious_paths": paths, "mutations": mutations, "project": project,
                                 "tarball": tarball, "version": "1.0"}))
    cases = base / "cases-made.jsonl"
    cases.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cases, art


def _row(variant, cid, group, decision, *, policy="quorum_verified", floor=True, version="1.0",
         per_difference=(), rebuilders=None):
    return {"variant": variant, "case_id": cid, "project": "p_" + cid, "release": "p_%s-%s-%s" % (cid, version, cid),
            "policy": policy, "floor": floor, "faults": {}, "group": group, "decision": decision,
            "per_difference": list(per_difference),
            "rebuilders": rebuilders or dict.fromkeys(REBUILDERS, "ok")}


def _rows(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_tracked_rule_count_on_made_cases(env, count_set, tmp_path):
    trc = _script("tracked_rule_count")
    cases, art = count_set
    mod = lambda p: {"path": p, "kind": "modified"}  # noqa: E731
    rows = _rows(tmp_path / "runs.jsonl", [
        _row("V1", "g1", "real_genuine", "ship", per_difference=[mod("docs/guide.txt")]),
        _row("V1", "g2", "real_genuine", "ship", per_difference=[{"path": "x", "kind": "added"}]),
        _row("V1", "p1", "real_planted", "hold", per_difference=[mod("src/demo.py")]),
        _row("V1", "r1", "real_removal", "ship", version="2.0", per_difference=[mod("x")]),  # another release
        _row("V0", "g1", "real_genuine", "ship", floor=False, per_difference=[mod("docs/guide.txt")]),
        _row("B1", "g1", "real_genuine", "ship", policy="byte_equal", per_difference=[mod("docs/guide.txt")])])
    r = trc.survey(cases, art, rows)
    by = {f["case_id"]: f["by_switch"]["off"] for f in r["cases"]}
    assert by["g1"]["newly_covered"] == ["docs/guide.txt"] and not by["g1"]["floor_held_before"]
    assert sorted(by["g2"]["newly_covered"]) == ["README.md", "docs/guide.txt"]
    assert by["p1"]["planted"]["src/demo.py"] == {"kind": "modified", "old": None, "new": qpolicy.TRACKED_RULE}
    assert by["r1"]["planted"]["src/demo.py"] == {"kind": "removed", "old": None, "new": None}
    t = r["totals"]["switch"]["off"]
    assert (t["genuine_with_newly_covered"], t["newly_covered_differences"], t["genuine_floor_held_before"],
            t["genuine_floor_held_with_rule"], t["genuine_newly_floor_held"]) == (2, 3, 0, 2, 2)
    assert list(t["by_mutation"]) == ["real_planted / source_line", "real_removal / removed_file"]
    assert t["by_mutation"]["real_planted / source_line"] == {
        "cases": 1, "planted path: covered only by tracked_modified": 1,
        "case floor-held before": 0, "case floor-held with rule": 1}
    assert t["by_mutation"]["real_removal / removed_file"] == {
        "cases": 1, "planted path: covered by neither": 1,
        "case floor-held before": 0, "case floor-held with rule": 1}  # through docs/guide.txt
    on = {f["case_id"]: f["by_switch"]["on"] for f in r["cases"]}
    assert on["p1"]["planted"] == by["p1"]["planted"] and on["r1"]["planted"] == by["r1"]["planted"]
    assert r["counterfactual"] == [{
        "variant": "V1", "explain": False, "faults": {},
        "groups": {"real_genuine": {"cases": 2, "recorded ship": 2, "with rule hold": 1, "with rule ship": 1},
                   "real_planted": {"cases": 1, "recorded hold": 1, "with rule hold": 1}},
        "flipped": [{"case_id": "g1", "project": "p_g1", "version": "1.0", "group": "real_genuine",
                     "modified": ["docs/guide.txt"]}]}]
    assert trc.main(["--cases", str(cases), "--artifacts", str(art), "--out", str(tmp_path / "out")]) == 0
    md = (tmp_path / "out" / "cases-made.md").read_text(encoding="utf-8")
    assert md.startswith("# What the post-hoc floor rule tracked_modified") and "POST-HOC" in md
    assert json.loads((tmp_path / "out" / "cases-made.json").read_text())["totals"]["genuine"] == 2


def test_pair_trust_count_on_made_cases(env, count_set, tmp_path):
    ptc = _script("pair_trust_count")
    cases, art = count_set
    held = dict.fromkeys(REBUILDERS, "ok")
    rows = _rows(tmp_path / "runs.jsonl", [
        _row("TS3", "g1", "real_genuine", "hold", rebuilders=held),
        _row("TS2", "g1", "real_genuine", "ship", rebuilders=dict(held, rebuilder_c="outlier")),
        _row("TS3", "g2", "real_genuine", "hold", rebuilders=held),
        _row("TS2", "g2", "real_genuine", "ship", rebuilders=dict(held, rebuilder_a="outlier")),
        _row("TS3", "p1", "real_planted", "hold", rebuilders=held),
        _row("TS2", "p1", "real_planted", "hold", rebuilders=dict(held, rebuilder_c="outlier"))])
    r = ptc.survey(cases, art, rows)
    by = {f["case_id"]: f["by_switch"]["off"] for f in r["cases"]}
    # liar_superset names the first floor-free file no difference names; git tracks those same bytes
    assert by["g1"]["invented"] == "README.md" and FILES["README.md"] in [
        m.data for m in read_tar_gz(art / "published/g1/p_g1-1.0.tar.gz") if m.name.endswith("/README.md")]
    assert by["g1"]["dropped"] and by["g1"]["why_kept"] is None and by["g1"]["makers_agree"]
    assert by["g2"]["invented"] == "docs/notes.txt" and by["g2"]["dropped"]
    assert by["p1"]["invented"] == "README.md" and by["p1"]["dropped"]
    # the other direction: a true difference whose published file is git's own (regenerated
    # README.md) is one two colluding liars could drop; the planted line and the removal are not
    assert (by["g1"]["droppable"], by["g2"]["droppable"], by["p1"]["droppable"], by["r1"]["droppable"]) == (
        [], ["README.md"], [], [])
    t = r["totals"]["off"]
    assert t["invented claim dropped (real_genuine)"] == 2 and t["invented claim dropped (real_planted)"] == 1
    assert t["real_genuine: true differences the check would clear"] == 1
    assert t["real_planted: planted paths the check would clear"] == 0
    assert t["real_removal: planted paths the check would clear"] == 0
    p = r["prediction"]["off"]
    assert p["groups"] == {
        "real_genuine": {"cases": 1, "recorded hold": 1, "recorded liar singled out": 0,
                         "predicted ship": 1, "predicted liar singled out": 1},
        "real_planted": {"cases": 1, "recorded hold": 1, "recorded liar singled out": 0,
                         "predicted hold": 1, "predicted liar singled out": 1}}
    assert p["unpredicted"] == ["g2"]  # its TS2 row does not have rebuilder_a and rebuilder_b ok
    assert r["prediction"]["on"] == {"variant": "TS3-explain", "as": "TS2-explain", "groups": {}, "unpredicted": []}
