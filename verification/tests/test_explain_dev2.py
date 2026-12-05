"""The two explanations designed on dev2, as wired into the comparison and the quorum agent
(behind RQ_EXPLAIN, release profile): ``pyproject_static_version`` (a top-level pyproject.toml whose
only change is the static version a build backend writes) and ``description_from_tracked_files``
(a top-level PKG-INFO whose description body is whole top-level files of the rebuild: the path
stays a difference and only its hunk changes).

The data checks of both rules are ``rebuild.explain_extra``'s (tested in test_explain_extra.py).
The wiring is tested here first with a stand-in for that module, so these tests say what
``rebuild.compare`` and the quorum agent do around it; then with the module itself, on the cases
the brief names and (only when dev2 has been fetched) on the releases the rules were designed on."""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from common import config, schemas
from common.nlip_io import new_message
from rebuild import compare as cmp
from rebuild.compare import (DESCRIPTION_RULE, EXPLAIN_RULES, PYPROJECT_RULE, compare, compare_members,
                             evidence_digest, hunk_truncated)
from rebuild.make_dist import Member, write_tar_gz

ROOT = Path(__file__).resolve().parents[2]
REAL_ART = ROOT / "output" / "artifacts" / "real"
TOP = "p-1.2.3"
LIMIT = cmp.RELEASE_HUNK_LIMITS["added"]


@pytest.fixture(autouse=True)
def _no_inherited_switches(monkeypatch):
    for var in ("RQ_COMPARE_PROFILE", "RQ_EXPLAIN", "RQ_FLOOR", "RQ_FLOOR_FOLLOWUP"):
        monkeypatch.delenv(var, raising=False)


def d(name):
    return Member(name, "dir", 0o755, 1)


def f(name, data, mode=0o644):
    return Member(name, "file", mode, 1, data=data)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def run(pub, reb, *, explain=True, profile="release"):
    norm = []
    diffs = compare_members(pub, reb, profile=profile, normalised=norm, explain=explain)
    return diffs, norm


def pkg(diffs, path="PKG-INFO"):
    found = [x for x in diffs if x["path"] == path]
    assert len(found) == 1, [x["path"] for x in diffs]
    return found[0]


def test_both_rules_are_explain_rules():
    assert EXPLAIN_RULES == ("dereferenced_symlink", "line_endings", PYPROJECT_RULE, DESCRIPTION_RULE)
    assert (PYPROJECT_RULE, DESCRIPTION_RULE) == ("pyproject_static_version", "description_from_tracked_files")


# ---------------------------------------------------------------- a stand-in for explain_extra

class FakeExtra:
    """The interface of ``rebuild.explain_extra``, with answers the test chooses."""
    DESCRIPTION_RULE = DESCRIPTION_RULE
    STATIC_VERSION_RULE = PYPROJECT_RULE

    def __init__(self):
        self.static = True
        self.names = ["README.rst", "CHANGES.rst"]  # the pieces the body is, joined by a blank line
        self.calls = []
        self.written = {}
        self.lead = "\\ "  # what explain_extra.MARKER_LEAD is

    def static_version_only(self, pub, reb, prefix):
        self.calls.append(("static_version_only", pub, reb, prefix))
        return self.static

    def description_pieces(self, pkg_info, top_files):
        self.calls.append(("description_pieces", sorted(top_files)))
        i = pkg_info.find(b"\n\n")
        head, body = pkg_info[:i], pkg_info[i + 2:]
        if i < 0 or any(n not in top_files for n in self.names) or \
                body != b"\n\n".join(top_files[n] for n in self.names):
            return None
        return {"head": head, "body_len": len(body), "body_sha256": sha(body),
                "sources": [{"path": n, "sha256": sha(top_files[n])} for n in self.names]}

    def description_marker(self, pieces):
        line = self.lead + "[%s: %d bytes, sha256 %s: %s]" % (
            DESCRIPTION_RULE, pieces["body_len"], pieces["body_sha256"],
            ", ".join("%s %s" % (s["path"], s["sha256"]) for s in pieces["sources"]))
        self.written[line] = {"body_len": pieces["body_len"], "body_sha256": pieces["body_sha256"],
                              "sources": [dict(s) for s in pieces["sources"]]}
        return line

    def parse_description_marker(self, line):
        return self.written.get(line)


@pytest.fixture
def fake(monkeypatch):
    extra = FakeExtra()
    monkeypatch.setattr(cmp, "_explain_extra", lambda: extra)
    return extra


@pytest.fixture
def release_profile(monkeypatch):
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")


# ---------------------------------------------------------------- pyproject_static_version: wiring

GIT_PYPROJECT = b'[project]\nname = "p"\ndynamic = ["version"]\n'
PUBLISHED_PYPROJECT = b'[project]\nname = "p"\nversion = "1.2.3"\n'


def pyproject_pair(pub_data=PUBLISHED_PYPROJECT, reb_data=GIT_PYPROJECT, *, top=TOP, path="pyproject.toml",
                   pub_mode=0o644, reb_mode=0o644):
    return ([d(top), f("%s/%s" % (top, path), pub_data, pub_mode)],
            [d(top), f("%s/%s" % (top, path), reb_data, reb_mode)])


def test_the_static_version_is_explained_where_the_data_check_says_so(fake):
    pub, reb = pyproject_pair()
    diffs, norm = run(pub, reb)
    assert diffs == [] and norm == [{"path": "pyproject.toml", "rule": PYPROJECT_RULE,
                                     "published_sha256": sha(PUBLISHED_PYPROJECT),
                                     "rebuilt_sha256": sha(GIT_PYPROJECT)}]  # no source
    assert fake.calls == [("static_version_only", PUBLISHED_PYPROJECT, GIT_PYPROJECT, TOP)]
    fake.static = False
    diffs, norm = run(pub, reb)
    assert [(x["path"], x["kind"]) for x in diffs] == [("pyproject.toml", "modified")] and norm == []


@pytest.mark.parametrize("why,pair,kw", [
    ("switch off", pyproject_pair(), {"explain": False}),
    ("exact profile", pyproject_pair(), {"profile": "exact"}),
    ("not top-level", pyproject_pair(path="sub/pyproject.toml"), {}),
    ("an executable published side", pyproject_pair(pub_mode=0o755), {}),
    ("an executable rebuilt side", pyproject_pair(reb_mode=0o755), {}),
    ("added, not modified", ([d(TOP), f(TOP + "/pyproject.toml", PUBLISHED_PYPROJECT)], [d(TOP)]), {}),
    ("a link on the rebuilt side", ([d(TOP), f(TOP + "/pyproject.toml", PUBLISHED_PYPROJECT)],
                                    [d(TOP), Member(TOP + "/pyproject.toml", "symlink", 0o777, 1, linkname="x")]), {}),
    ("a hard link on the published side", ([d(TOP), Member(TOP + "/pyproject.toml", "file", 0o644, 1,
                                                           linkname=TOP + "/x")],
                                           [d(TOP), f(TOP + "/pyproject.toml", GIT_PYPROJECT)]), {}),
    ("an empty prefix", (pyproject_pair()[0] + [f("zz", b"")], pyproject_pair()[1]), {}),
    ("an archive problem", (pyproject_pair()[0] + [Member(TOP + "/q", "fifo", 0o644, 1)], pyproject_pair()[1]), {}),
])
def test_the_data_check_is_not_asked_outside_the_rule(fake, why, pair, kw):
    diffs, norm = run(*pair, **kw)
    assert norm == [] and fake.calls == [] and any(x["path"].endswith("pyproject.toml") for x in diffs), why


def test_a_metadata_line_keeps_the_difference(fake):
    pub = [d(TOP), Member(TOP + "/pyproject.toml", "file", 0o644, 1, linkname=TOP + "/x", data=PUBLISHED_PYPROJECT)]
    reb = [d(TOP), f(TOP + "/pyproject.toml", GIT_PYPROJECT)]
    assert run(pub, reb)[1] == [] and fake.calls == []


# ---------------------------------------------------------------- description_from_tracked_files: wiring

def text_lines(tag, n):
    return "".join("%s line %05d: some words of a long description\n" % (tag, i) for i in range(n)).encode()


README = text_lines("readme", 200)
CHANGES = text_lines("changes", 600)
HEAD = (b"Metadata-Version: 2.1\nName: p\nVersion: 1.2.3\nSummary: a package\n"
        b"Requires-Dist: httpx<1,>=0.23\nDescription-Content-Type: text/x-rst")
BIG = HEAD + b"\n\n" + README + b"\n\n" + CHANGES


def tree(*extra, top=TOP):
    return [d(top), f(top + "/README.rst", README), f(top + "/CHANGES.rst", CHANGES),
            f(top + "/setup.py", b"from setuptools import setup\nsetup()\n"), d(top + "/docs"),
            f(top + "/docs/index.rst", b"x" * 400), Member(top + "/LINK", "symlink", 0o777, 1, linkname="README.rst"),
            *extra]


def with_pkg_info(data=BIG, *extra, path="PKG-INFO", mode=0o644, top=TOP):
    return tree(*extra, top=top) + [f("%s/%s" % (top, path), data, mode)]


def expected_info(body=README + b"\n\n" + CHANGES):
    return {"rule": DESCRIPTION_RULE,
            "sources": [{"path": "README.rst", "sha256": sha(README)}, {"path": "CHANGES.rst", "sha256": sha(CHANGES)}],
            "body_len": len(body), "body_sha256": sha(body)}


def test_the_hunk_shows_the_head_and_one_marker_line(fake):
    pub, reb = with_pkg_info(), tree()
    today = pkg(run(pub, reb, explain=False)[0])
    assert hunk_truncated(today["hunk"]) and len(today["hunk"]) == LIMIT and fake.calls == []
    diffs, norm = run(pub, reb)
    x = pkg(diffs)
    # Every top-level regular file of the rebuild is offered, nothing else (no link, nothing below).
    assert fake.calls == [("description_pieces", ["CHANGES.rst", "README.rst", "setup.py"])]
    assert norm == [] and len(diffs) == 1 and x["kind"] == "added"  # the path stays a difference
    assert {k: v for k, v in x.items() if k not in ("hunk", "tracked_description")} == \
           {k: v for k, v in today.items() if k != "hunk"}
    assert x["tracked_description"] == expected_info()
    marker = fake.description_marker(dict(expected_info(), head=HEAD))
    assert x["hunk"] == cmp.description_hunk(HEAD, marker) and not hunk_truncated(x["hunk"])
    lines = x["hunk"].split("\n")
    # The head and a blank line are content lines; the marker after them is not one (no "+").
    assert lines[:3] == ["--- rebuilt/PKG-INFO", "+++ published/PKG-INFO", "@@ -0,0 +1,7 @@"]
    assert "+Summary: a package" in lines and lines[-2:] == ["+", marker] and marker.startswith("\\ [")
    assert all(ln.startswith(("---", "+++", "@@", "+")) for ln in lines[:-1])
    assert evidence_digest(diffs) == evidence_digest([today])  # the hunk and the key are in no digest


def test_the_evidence_round_trip_keeps_the_key_in_its_place(fake, tmp_path):
    pp, rp = tmp_path / "pub.tar.gz", tmp_path / "reb.tar.gz"
    write_tar_gz(with_pkg_info(), pp)
    write_tar_gz(tree(), rp)
    ev = compare(pp, rp, release="r", git_commit="c" * 40, profile="release", explain=True)
    assert pkg(ev["differences"])["tracked_description"] == expected_info()
    back = schemas.evidence_dump(schemas.Evidence.model_validate(ev))
    assert back == ev and json.dumps(back) == json.dumps(ev)
    off = compare(pp, rp, release="r", git_commit="c" * 40, profile="release", explain=False)
    assert "tracked_description" not in json.dumps(off)
    assert schemas.evidence_dump(schemas.Evidence.model_validate(off)) == off


@pytest.mark.parametrize("why,pub,kw", [
    ("switch off", with_pkg_info(), {"explain": False}),
    ("exact profile", with_pkg_info(), {"profile": "exact"}),
    ("an executable PKG-INFO", with_pkg_info(mode=0o755), {}),
    ("a PKG-INFO that is not top-level", with_pkg_info(path="sub/PKG-INFO"), {}),
    ("a PKG-INFO below the limit", with_pkg_info(HEAD + b"\n\n" + README), {}),
    ("an empty prefix", with_pkg_info() + [f("zz", b"")], {}),
    ("an archive problem", with_pkg_info(BIG, f(TOP + "/README.rst", README)), {}),
])
def test_the_pieces_are_not_asked_for_outside_the_rule(fake, why, pub, kw):
    on = run(pub, tree(), **kw)[0]
    assert fake.calls == [] and all("tracked_description" not in x for x in on), why


def test_a_marker_that_could_be_a_content_line_is_not_used(fake):
    fake.lead = ""  # a marker without the backslash lead: refused, today's hunk stays
    pub, reb = with_pkg_info(), tree()
    assert pkg(run(pub, reb)[0]) == pkg(run(pub, reb, explain=False)[0]) and len(fake.calls) == 1


def test_today_s_hunk_stays_when_the_data_check_says_no(fake):
    fake.names = ["CHANGES.rst", "README.rst"]  # not the body
    pub, reb = with_pkg_info(), tree()
    assert pkg(run(pub, reb)[0]) == pkg(run(pub, reb, explain=False)[0]) and len(fake.calls) == 1


def test_a_hunk_still_over_the_limit_leaves_everything_as_it_was(fake):
    head = HEAD + b"\n" + text_lines("Classifier: x", 800).rstrip(b"\n")
    pub, reb = with_pkg_info(head + b"\n\n" + README + b"\n\n" + CHANGES), tree()
    on, off = pkg(run(pub, reb)[0]), pkg(run(pub, reb, explain=False)[0])
    assert on == off and hunk_truncated(on["hunk"]) and len(fake.calls) == 1


def test_the_budget_cut_is_not_a_trigger(fake):
    # Many added files use up the evidence's hunk budget: the PKG-INFO hunk is cut to 2,000
    # characters, but the per-kind limit would not cut it, so the rule is not asked.
    gen = [f(TOP + "/gen/f%03d.txt" % i, text_lines("g%d" % i, 30)) for i in range(120)]
    pub = with_pkg_info(HEAD + b"\n\n" + README, *gen)
    on, off = pkg(run(pub, tree())[0]), pkg(run(pub, tree(), explain=False)[0])
    assert hunk_truncated(off["hunk"]) and len(off["hunk"]) == cmp.BUDGET_CUT_LIMIT
    assert on == off and fake.calls == []


# ---------------------------------------------------------------- what the quorum agent checks

class _Pub:
    def __init__(self, members):
        self.members = members

    def member(self, path):
        return cmp.find_member(self.members, path)


def test_the_quorum_agent_takes_a_hunk_that_verifies(fake, release_profile):
    from agents.quorum import verify
    pub, reb = with_pkg_info(), tree()
    claim = pkg(run(pub, reb)[0])
    m = _Pub(pub).member("PKG-INFO")
    assert cmp.description_hunk_problem("PKG-INFO", "added", m, claim["hunk"], claim["tracked_description"]) is None
    assert verify.claim_hunk(_Pub(pub), claim) == (claim["hunk"], False)
    # A claim without the key is taken as hunks always were, whatever its hunk says.
    bare = {k: v for k, v in claim.items() if k != "tracked_description"}
    assert verify.claim_hunk(_Pub(pub), bare) == (claim["hunk"], False)
    plain = {"path": "x", "kind": "added", "hunk": "+x\n... [truncated]"}
    assert verify.claim_hunk(_Pub(pub), plain) == (plain["hunk"], True)
    assert verify.claim_hunk(_Pub(pub), {"path": "x", "kind": "added", "hunk": None}) == ("", False)


def _key(**changes):
    out = expected_info()
    out.update(changes)
    return out


@pytest.mark.parametrize("why,tamper", [
    ("a head line left out", lambda c: dict(c, hunk=c["hunk"].replace("+Requires-Dist: httpx<1,>=0.23\n", ""))),
    ("a head line changed", lambda c: dict(c, hunk=c["hunk"].replace("Summary: a package", "Summary: a packagf"))),
    ("another body length", lambda c: dict(c, tracked_description=_key(body_len=12))),
    ("another body sha256", lambda c: dict(c, tracked_description=_key(body_sha256="0" * 64))),
    ("a piece sha256 that the marker does not state",
     lambda c: dict(c, tracked_description=_key(sources=[{"path": "README.rst", "sha256": "1" * 64},
                                                          {"path": "CHANGES.rst", "sha256": sha(CHANGES)}]))),
    ("pieces swapped in the key", lambda c: dict(c, tracked_description=_key(sources=expected_info()["sources"][::-1]))),
    ("five pieces", lambda c: dict(c, tracked_description=_key(sources=expected_info()["sources"] * 2
                                                                 + [{"path": "x", "sha256": "2" * 64}]))),
    ("a piece twice", lambda c: dict(c, tracked_description=_key(sources=expected_info()["sources"][:1] * 2))),
    ("a piece in a subdirectory", lambda c: dict(c, tracked_description=_key(
        sources=[{"path": "docs/README.rst", "sha256": sha(README)}, expected_info()["sources"][1]]))),
    ("another rule", lambda c: dict(c, tracked_description=_key(rule="line_endings"))),
    ("an extra field", lambda c: dict(c, tracked_description=_key(note="x"))),
    ("no marker", lambda c: dict(c, hunk=c["hunk"].rsplit("\n", 1)[0])),
    ("cut", lambda c: dict(c, hunk=c["hunk"][:200] + cmp.TRUNCATION_MARKER)),
])
def test_a_hunk_that_does_not_verify_is_treated_as_before_the_rule(fake, release_profile, why, tamper):
    from agents.quorum import verify
    pub, reb = with_pkg_info(), tree()
    claim = pkg(run(pub, reb)[0])
    bad = tamper(json.loads(json.dumps(claim)))
    assert bad != claim, why
    today = pkg(run(pub, reb, explain=False)[0])["hunk"]
    assert verify.claim_hunk(_Pub(pub), bad) == (today, True), why


def test_a_key_for_a_pkg_info_the_rule_does_not_cover_is_not_taken(fake, release_profile):
    from agents.quorum import verify
    small = HEAD + b"\n\n" + README + b"\n\n" + README[:300]
    pub = with_pkg_info(small)
    body = small.split(b"\n\n", 1)[1]
    info = dict(expected_info(), body_len=len(body), body_sha256=sha(body))
    claim = {"path": "PKG-INFO", "kind": "added", "tracked_description": info,
             "hunk": cmp.description_hunk(HEAD, fake.description_marker(dict(info, head=HEAD)))}
    why = cmp.description_hunk_problem("PKG-INFO", "added", _Pub(pub).member("PKG-INFO"), claim["hunk"], info)
    assert "within the limit" in why
    assert verify.claim_hunk(_Pub(pub), claim) == (pkg(run(pub, tree(), explain=False)[0])["hunk"], False)
    assert verify.claim_hunk(_Pub(pub), dict(claim, kind="modified")) == (claim["hunk"], True)


def test_the_four_floor_rules_read_the_hunk_as_before(fake):
    from agents.quorum.policy import floor_rule
    from agents.rebuilder_a.main import floor_rules as floor_a
    from agents.rebuilder_b.rules import floor_rules as floor_b
    from agents.rebuilder_c.pipeline import floor_rule as floor_c
    pub, reb = with_pkg_info(), tree()
    for explain, want in ((False, "truncated"), (True, None)):
        x = pkg(run(pub, reb, explain=explain)[0])
        assert floor_rule(x["features"], x["kind"], hunk_truncated(x["hunk"])) == want
        assert (floor_a(x) or [None])[0] == (floor_b(x) or [None])[0] == floor_c(x) == want


def _task(tmp_path, pub, reb):
    pp, rp = tmp_path / ("%s.tar.gz" % TOP), tmp_path / "rebuilt.tar.gz"
    write_tar_gz(pub, pp)
    write_tar_gz(reb, rp)
    task = {"release": "p-1.2.3-x", "name": "p", "version": "1.2.3", "git_url": "file:///nowhere",
            "git_commit": "c" * 40, "tarball_url": pp.as_uri(), "tarball_sha256": sha(pp.read_bytes())}
    return task, pp, rp


def _report(name, ev, task):
    from agents.quorum import policy as qpolicy
    assessment = {"assessments": [{"id": x["id"], "label": "harmless", "reason": "%s: fine" % name}
                                  for x in ev["differences"]]}
    rep = qpolicy.parse_report(name, new_message("report", task["release"],
                                                 parts={"evidence": ev, "assessment": assessment}), task)
    assert rep.status == "ok", rep.error
    return rep


@pytest.mark.parametrize("liar", [None, "rebuilder_a", "rebuilder_c"])
def test_through_the_quorum_agent(fake, tmp_path, monkeypatch, liar):
    from agents.quorum import policy as qpolicy
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    monkeypatch.setenv("RQ_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("RQ_LLM_MODE", "mock")
    monkeypatch.setenv("RQ_EXPLAIN", "1")
    task, pp, rp = _task(tmp_path, with_pkg_info(), tree())
    honest = compare(pp, rp, release=task["release"], git_commit=task["git_commit"])
    assert [x["path"] for x in honest["differences"]] == ["PKG-INFO"]
    assert "tracked_description" in honest["differences"][0]
    lie = json.loads(json.dumps(honest))
    lie["differences"][0]["hunk"] = lie["differences"][0]["hunk"].replace("+Requires-Dist: httpx<1,>=0.23\n", "")
    reports = [_report(n, lie if n == liar else honest, task) for n in config.REBUILDERS]

    async def gathered(names, task_, release):
        return reports

    async def no_followups(jobs, release):
        raise AssertionError("every trusted rebuilder says harmless and no floor rule covers it")
    monkeypatch.setattr(qpolicy, "gather_reports", gathered)
    monkeypatch.setattr(qpolicy, "ask_followups", no_followups)
    v = asyncio.run(qpolicy.quorum_verified(task, task["release"]))
    # The hunk is in no digest, but the trusted claims must agree on it (step 4a): the one
    # rebuilder whose hunk differs is an outlier, and the two that agree decide as three would.
    assert v["rebuilders"] == {n: "outlier" if n == liar else "ok" for n in config.REBUILDERS}
    (entry,) = v["per_difference"]
    assert v["decision"] == "ship" and entry["floor"] is False and entry["label"] == "harmless"
    assert ("hunk shown without its description body, by a tool check that every trusted rebuilder "
            "lists: PKG-INFO (description_from_tracked_files, description body: README.rst, CHANGES.rst)"
            in v["reasons"])
    if liar is not None:
        assert any(r.startswith("%s is an outlier: its hunk for PKG-INFO differs from the other reports"
                                % liar) for r in v["reasons"]), v["reasons"]
    # With the switch off at the rebuilders: today's hunks, and the floor rule holds it.
    monkeypatch.setenv("RQ_EXPLAIN", "0")
    plain = compare(pp, rp, release=task["release"], git_commit=task["git_commit"])
    reports[:] = [_report(n, plain, task) for n in config.REBUILDERS]
    v = asyncio.run(qpolicy.quorum_verified(task, task["release"]))
    assert v["decision"] == "hold" and v["per_difference"][0]["reason"].startswith("floor rule (truncated)")
    assert not any("description" in r for r in v["reasons"])


def test_the_trail_names_both_rules(monkeypatch):
    from agents.quorum.policy import Report, explained_notes
    td = {"rule": DESCRIPTION_RULE, "sources": [{"path": "README.rst"}, {"path": "CHANGES.rst"}]}
    a = {"normalised": [{"path": "pyproject.toml", "rule": PYPROJECT_RULE}],
         "differences": [{"path": "PKG-INFO", "tracked_description": td}]}
    b = {"normalised": [{"path": "pyproject.toml", "rule": PYPROJECT_RULE}], "differences": [{"path": "PKG-INFO"}]}
    reps = [Report("rebuilder_a", "ok", evidence=a), Report("rebuilder_b", "ok", evidence=b)]
    assert explained_notes(reps) == []
    monkeypatch.setenv("RQ_EXPLAIN", "1")
    assert explained_notes(reps) == [
        "not differences, by a tool check that every trusted rebuilder lists: pyproject.toml (pyproject_static_version)",
        "hunk shown without its description body by some trusted rebuilders only: "
        "PKG-INFO (description_from_tracked_files, description body: README.rst, CHANGES.rst)"]
    assert explained_notes([Report("rebuilder_a", "ok", evidence=a)])[1].startswith(
        "hunk shown without its description body, by a tool check that every trusted rebuilder lists")


# ---------------------------------------------------------------- with rebuild.explain_extra itself

@pytest.fixture
def extra():
    return pytest.importorskip("rebuild.explain_extra", reason="rebuild.explain_extra is not there yet")


def test_the_rule_names_are_the_module_s(extra):
    assert (extra.STATIC_VERSION_RULE, extra.DESCRIPTION_RULE) == (PYPROJECT_RULE, DESCRIPTION_RULE)


REAL_GIT_PYPROJECT = b'''[build-system]
requires = ["pdm-backend"]   # the backend
build-backend = "pdm.backend"

[project]
name = "p"
dynamic = ["version"]
dependencies = [
    "starlette>=0.40.0",
    "pydantic>=2.7.0",
]

[tool.x]
n = 1
'''

REAL_PUBLISHED_PYPROJECT = b'''[build-system]
requires = [
    "pdm-backend",
]
build-backend = "pdm.backend"

[project]
name = "p"
dependencies = [
    "starlette>=0.40.0",
    "pydantic>=2.7.0",
]
version = "1.2.3"
dynamic = []

[tool.x]
n = 1
'''


def _swap(old, new, data=REAL_PUBLISHED_PYPROJECT):
    assert old in data
    return data.replace(old, new)


def test_a_static_version_through_the_module(extra):
    assert run(*pyproject_pair(REAL_PUBLISHED_PYPROJECT, REAL_GIT_PYPROJECT))[1][0]["rule"] == PYPROJECT_RULE
    git = _swap(b'dynamic = ["version"]', b'dynamic = ["version", "readme"]', REAL_GIT_PYPROJECT)
    assert run(*pyproject_pair(_swap(b"dynamic = []", b'dynamic = ["readme"]'), git))[1]


@pytest.mark.parametrize("why,pub,git", [
    ("an extra dependency", _swap(b'"pydantic>=2.7.0",\n', b'"pydantic>=2.7.0",\n    "evil>=1",\n'), REAL_GIT_PYPROJECT),
    ("a changed build-system.requires", _swap(b'"pdm-backend",', b'"pdm-backend", "evil",'), REAL_GIT_PYPROJECT),
    ("a version that is not the prefix's", _swap(b'"1.2.3"', b'"1.2.4"'), REAL_GIT_PYPROJECT),
    ("dynamic still naming version", _swap(b"dynamic = []", b'dynamic = ["version"]'), REAL_GIT_PYPROJECT),
    ("another dynamic field dropped", REAL_PUBLISHED_PYPROJECT,
     _swap(b'dynamic = ["version"]', b'dynamic = ["version", "readme"]', REAL_GIT_PYPROJECT)),
    ("a duplicate key", _swap(b'name = "p"\n', b'name = "p"\nname = "p"\n'), REAL_GIT_PYPROJECT),
    ("an int turned into a string", _swap(b"n = 1\n", b'n = "1"\n'), REAL_GIT_PYPROJECT),
    ("an added table", REAL_PUBLISHED_PYPROJECT + b'\n[tool.evil]\nrun = "x"\n', REAL_GIT_PYPROJECT),
    ("invalid TOML", REAL_PUBLISHED_PYPROJECT + b"\n[tool.x\n", REAL_GIT_PYPROJECT),
])
def test_anything_but_the_static_version_stays_a_difference(extra, why, pub, git):
    diffs, norm = run(*pyproject_pair(pub, git))
    assert norm == [] and [x["path"] for x in diffs] == ["pyproject.toml"], why


def real_tree(*extra_members):
    return [d(TOP), f(TOP + "/README.rst", README), f(TOP + "/CHANGES.rst", CHANGES),
            f(TOP + "/setup.py", b"from setuptools import setup\nsetup()\n"), *extra_members]


def test_a_description_through_the_module(extra, release_profile):
    from agents.quorum import verify
    pub, reb = real_tree(f(TOP + "/PKG-INFO", BIG)), real_tree()
    x = pkg(run(pub, reb)[0])
    assert x["tracked_description"] == expected_info() and not hunk_truncated(x["hunk"])
    assert x["hunk"] == cmp.description_hunk(HEAD, extra.description_marker(dict(expected_info(), head=HEAD)))
    assert extra.parse_description_marker(x["hunk"].rsplit("\n", 1)[1]) == {
        k: v for k, v in expected_info().items() if k != "rule"}
    assert verify.claim_hunk(_Pub(pub), x) == (x["hunk"], False)


SMALL = text_lines("small", 4)[:200]


@pytest.mark.parametrize("why,data,extra_members,kw", [
    ("one byte changed in the body", HEAD + b"\n\n" + README + b"\n\n" + CHANGES.replace(b"00042", b"00O42"), [], {}),
    ("a piece that is not a whole file", HEAD + b"\n\n" + README[:-10] + b"\n\n" + CHANGES, [], {}),
    ("a piece below 256 bytes", HEAD + b"\n\n" + SMALL + b"\n" + README + b"\n\n" + CHANGES,
     [f(TOP + "/SMALL.txt", SMALL)], {}),
    ("five pieces", HEAD + b"\n\n" + b"".join(text_lines("f%d" % i, 150) for i in range(5)),
     [f(TOP + "/F%d.txt" % i, text_lines("f%d" % i, 150)) for i in range(5)], {}),
    ("three line feeds between pieces", HEAD + b"\n\n" + README + b"\n\n\n" + CHANGES, [], {}),
    ("a file from a subdirectory", HEAD + b"\n\n" + text_lines("docs", 700), [f(TOP + "/docs/index.rst", text_lines("docs", 700))], {}),
    ("text before the first piece", HEAD + b"\n\n" + b"Intro\n" + README + b"\n\n" + CHANGES, [], {}),
    ("a head that alone exceeds the limit",
     HEAD + b"\n" + text_lines("Classifier: x", 800) + b"\n" + README + b"\n\n" + CHANGES, [], {}),
    ("an executable PKG-INFO", BIG, [], {"mode": 0o755}),
    ("a PKG-INFO that is not top-level", BIG, [], {"path": "sub/PKG-INFO"}),
])
def test_anything_else_keeps_today_s_hunk(extra, why, data, extra_members, kw):
    path = kw.get("path", "PKG-INFO")
    pub = real_tree(*extra_members) + [f("%s/%s" % (TOP, path), data, kw.get("mode", 0o644))]
    reb = real_tree(*extra_members)
    on, off = pkg(run(pub, reb)[0], path), pkg(run(pub, reb, explain=False)[0], path)
    assert on == off and "tracked_description" not in on and hunk_truncated(on["hunk"]), why


def test_a_pkg_info_below_the_limit_keeps_today_s_hunk(extra):
    pub, reb = real_tree(f(TOP + "/PKG-INFO", HEAD + b"\n\n" + README)), real_tree()
    on, off = pkg(run(pub, reb)[0]), pkg(run(pub, reb, explain=False)[0])
    assert on == off and not hunk_truncated(on["hunk"]) and "tracked_description" not in on


def _dev2_fetched() -> bool:
    from testset import fetch_real, real_cases
    try:
        real_cases.check_fetched(REAL_ART, fetch_real.load_releases(fetch_real.DEV2_FILE))
    except real_cases.MissingRealData:
        return False
    return True


@pytest.mark.skipif(not _dev2_fetched(), reason="dev2 is not fetched (make fetch-dev2)")
def test_on_dev2_fastapis_pyproject_is_explained_and_aiobotocores_pkg_info_is_shown_in_part(extra, monkeypatch):
    from agents.quorum import verify
    from rebuild.make_dist import read_tar_gz
    from testset import real_cases
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    real_cases.ensure_artifacts(REAL_ART, split="dev2")
    seen = set()
    for c in real_cases.load_cases(real_cases.DEV2_CASES_FILE):
        pub, reb = REAL_ART / c["tarball"], real_cases.clean_path(REAL_ART, c)
        on = compare(pub, reb, release=c["case_id"], git_commit=c["git_commit"], explain=True)
        off = compare(pub, reb, release=c["case_id"], git_commit=c["git_commit"], explain=False)
        new = {n["path"]: n["rule"] for n in on.get("normalised") or [] if n["rule"] in EXPLAIN_RULES}
        shown = [x for x in on["differences"] if "tracked_description" in x]
        assert {x["path"] for x in off["differences"]} - {x["path"] for x in on["differences"]} == set(new)
        if c["project"] == "fastapi":
            assert new == {"pyproject.toml": PYPROJECT_RULE} and shown == [], c["case_id"]
            seen.add("fastapi")
        elif c["project"] == "aiobotocore":
            assert new == {} and [x["path"] for x in shown] == ["PKG-INFO"], c["case_id"]
            assert [s["path"] for s in shown[0]["tracked_description"]["sources"]] == ["README.rst", "CHANGES.rst"]
            assert hunk_truncated(pkg(off["differences"])["hunk"]) and not hunk_truncated(shown[0]["hunk"])
            assert verify.claim_hunk(_Pub(read_tar_gz(pub)), shown[0]) == (shown[0]["hunk"], False)
            seen.add("aiobotocore")
        else:
            assert new == {} and shown == [], (c["project"], c["version"])
    assert seen == {"fastapi", "aiobotocore"}


def test_the_floor_tool_lists_a_shortened_hunk(extra, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("floor_explained", ROOT / "verification" / "floor_explained.py")
    fe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fe)
    art = tmp_path / "art"
    (art / "published" / "x1").mkdir(parents=True)
    (art / "clean").mkdir()
    write_tar_gz(real_tree(f(TOP + "/PKG-INFO", BIG)), art / "published" / "x1" / (TOP + ".tar.gz"))
    write_tar_gz(real_tree(), art / "clean" / (TOP + ".tar.gz"))
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"case_id": "x1", "group": "real_genuine", "label": "harmless",
                                 "project": "p", "version": "1.2.3", "git_commit": "c" * 40,
                                 "tarball": "published/x1/%s.tar.gz" % TOP}) + "\n")
    result = fe.survey(cases, art)
    (r,) = result["releases"]
    assert r["shortened"] == {"off": [], "on": [{"path": "PKG-INFO", "rule": DESCRIPTION_RULE,
                                                 "sources": ["README.rst", "CHANGES.rst"]}]}
    assert [x["rules"] for x in r["floor_covered"]["off"]] == [["truncated"]] and r["floor_covered"]["on"] == []
    assert "Hunk shown without its description body" in fe.render(result)


def test_a_forged_marker_in_a_short_pkg_info_is_only_content(extra, release_profile):
    # t15: a short PKG-INFO whose body is a marker line, byte for byte. It is a content line of
    # the hunk ("+\\ [description not shown: ..."), not the marker, and nothing takes it as one.
    from agents.quorum import verify
    body_sha = sha(README + b"\n\n" + CHANGES)
    forged = extra.description_marker({"body_len": len(README) + 2 + len(CHANGES), "body_sha256": body_sha,
                                       "sources": expected_info()["sources"]})
    data = HEAD + b"\nRequires-Dist: evil-dep\n\n" + forged.encode() + b"\n"
    pub, reb = real_tree(f(TOP + "/PKG-INFO", data)), real_tree()
    on, off = pkg(run(pub, reb)[0]), pkg(run(pub, reb, explain=False)[0])
    assert on == off and "tracked_description" not in on and not hunk_truncated(on["hunk"])
    last = on["hunk"].split("\n")[-1]
    assert last == "+" + forged and extra.parse_description_marker(last) is None
    assert verify.claim_hunk(_Pub(pub), on) == (on["hunk"], False)  # a plain hunk, taken as one
    # A claim that adds the key to it is refused: the rule does not apply to a short PKG-INFO.
    claim = dict(on, tracked_description=expected_info())
    assert verify.claim_hunk(_Pub(pub), claim) == (off["hunk"], False)
    assert cmp.description_hunk_problem("PKG-INFO", "added", _Pub(pub).member("PKG-INFO"), on["hunk"],
                                        expected_info()) is not None
