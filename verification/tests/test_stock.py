"""The stock-copy rule of rebuild.compare (switch RQ_STOCK, rebuild.stock), POST-HOC.

The rule was designed after looking at the backdoored xz releases, so it is a demonstration and
not part of the frozen system. These tests check, with small synthetic tool tarballs and member
lists and no network:

- with the switch off, with no reference passed, under the exact profile, without a shared
  top-level directory and on an archive with problems, ``compare_members`` gives exactly what
  the code of the tag ``heldout3-freeze`` gives, and ``floor_rule`` without the new feature gives
  what the frozen one gives on a grid;
- with it on: a byte copy at a stock install path (same sha256 and executable bit) is explained
  (``stock_copy``), a file there with other bytes is marked ``differs_from_stock`` with its hunk
  against the stock copy and is floor-covered whatever its path, a copy at another path is not
  explained, the closest of two candidates is the one diffed against, and such a hunk is taken
  first when the hunk budget is filled;
- manifests, pins and tool tarballs are checked (sha256 of the tarball and of each file);
- the committed manifests: well-formed, the gettext one equal to the reference of the xz pins
  (made independently), and, when the tool tarballs are downloaded, made again byte for byte by
  ``verification/stock_manifest.py``; no releases file but the xz one has a stock pin.
"""
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import types
from pathlib import Path

import pytest
import yaml

from agents.quorum.policy import floor_rule
from rebuild import compare as cmp
from rebuild import stock as rstock
from rebuild.make_dist import Member

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "heldout3-freeze"
XZ_PINS = ROOT / "data" / "real" / "releases-xz.yaml"
TOOLS = ROOT / "output" / "artifacts" / "xz" / "tools"
DIRS = {"aux": "build-aux", "m4": "m4", "po": "po"}

spec = importlib.util.spec_from_file_location("stock_manifest", ROOT / "verification" / "stock_manifest.py")
stock_manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stock_manifest)

INSTALL_SH = b"#!/bin/sh\n# install - install a program\nscriptversion=2020-11-14.01\necho install\n"
INSTALL_SH_2 = b"#!/bin/sh\n# install - install a program\nscriptversion=2023-11-23.18\necho install\necho more\n"
MACRO = (b"# macro.m4 serial 3\ndnl stock macro\nAC_DEFUN([gl_X],\n[\n"
         b"  gl_final_[$1]=\"$[$1]\"\n])\n")
INJECTED = b"  gl_[$1]_prefix=`echo $gl_am_configmake | sed \"s/.*\\.//g\"`\n"
TAMPERED = (MACRO.replace(b"serial 3", b"serial 30")
            .replace(b"  gl_final_[$1]=\"$[$1]\"\n", b"  gl_final_[$1]=\"$[$1]\"\n" + INJECTED))
NOTES = b"Notes on the tool.\n"
QUOT = b"s/\"\\([^\"]*\\)\"/\\1/g\n"
LOGO = b"\x89PNG\r\n\x1a\n\x00\x01"


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    for var in ("RQ_STOCK", "RQ_EXPLAIN", "RQ_COMPARE_PROFILE", "RQ_TRACKED_RULE"):
        monkeypatch.delenv(var, raising=False)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _tar(files: dict, mode="w:xz") -> bytes:
    """A tar archive of ``files`` ({name: (bytes, mode)}), in memory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, (data, m) in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), m, 0
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _manifest(name: str, tarball: bytes, files: list[dict]) -> dict:
    tool, version = name.rsplit("-", 1)
    return rstock.check_manifest({
        "format": rstock.FORMAT, "name": name, "tool": tool, "version": version,
        "tarball": {"url": "https://ftp.example.invalid/%s.tar.xz" % name, "file": "%s.tar.xz" % name,
                    "sha256": _sha(tarball), "size": len(tarball), "verified": ["test"]},
        "files": files})


def _entry(install, path, data, executable=False, archive=None):
    e = {"install": install, "path": path, "sha256": _sha(data), "size": len(data), "executable": executable}
    if archive:
        e["archive"] = archive
    return e


@pytest.fixture
def world(tmp_path):
    """Two tool releases (tool-1.0 with an inner archive, other-2.0 with a second install-sh) as
    tarballs and manifests under tmp_path."""
    inner = _tar({"v1/po/quot.sed": (QUOT, 0o644), "v1/m4/macro.m4": (MACRO, 0o644)}, mode="w")
    t1 = _tar({"tool-1.0/lib/install-sh": (INSTALL_SH, 0o755), "tool-1.0/NOTES": (NOTES, 0o644),
               "tool-1.0/lib/logo.bin": (LOGO, 0o644), "tool-1.0/misc/archive.tar": (inner, 0o644),
               "tool-1.0/README": (b"not installed\n", 0o644)})
    t2 = _tar({"other-2.0/build-aux/install-sh": (INSTALL_SH_2, 0o755)})
    tools, manifests = tmp_path / "tools", tmp_path / "manifests"
    tools.mkdir()
    manifests.mkdir()
    m1 = _manifest("tool-1.0", t1, [
        _entry("{aux}/install-sh", "tool-1.0/lib/install-sh", INSTALL_SH, True),
        _entry("NOTES", "tool-1.0/NOTES", NOTES),
        _entry("{aux}/logo.bin", "tool-1.0/lib/logo.bin", LOGO),
        _entry("{po}/quot.sed", "v1/po/quot.sed", QUOT, archive="tool-1.0/misc/archive.tar"),
        _entry("{m4}/macro.m4", "v1/m4/macro.m4", MACRO, archive="tool-1.0/misc/archive.tar")])
    m2 = _manifest("other-2.0", t2, [_entry("{aux}/install-sh", "other-2.0/build-aux/install-sh", INSTALL_SH_2, True)])
    for m, data in ((m1, t1), (m2, t2)):
        (tools / m["tarball"]["file"]).write_bytes(data)
        (manifests / (m["name"] + ".json")).write_text(json.dumps(m))
    pin = {"manifests": ["tool-1.0", "other-2.0"], "dirs": dict(DIRS)}
    ref = rstock.load_reference(pin, tools, manifests)
    return types.SimpleNamespace(tools=tools, manifests=manifests, pin=pin, ref=ref, m1=m1, m2=m2, t1=t1)


def _members(pre: str, files: dict) -> list[Member]:
    out = [Member(pre, "dir", 0o755, 5)]
    for p, v in files.items():
        data, mode = v if isinstance(v, tuple) else (v, 0o644)
        out.append(Member("%s/%s" % (pre, p), "file", mode, 5, data=data))
    return out


REBUILT = {"configure.ac": b"AC_INIT([pkg], [1.0])\nAC_CONFIG_AUX_DIR([build-aux])\n", "README": b"pkg\n"}
PUBLISHED = dict(REBUILT, **{
    "build-aux/install-sh": (INSTALL_SH, 0o755),   # a stock copy: explained
    "po/quot.sed": QUOT,                            # a stock copy from the inner archive: explained
    "m4/macro.m4": TAMPERED,                        # differs from stock: marked, build path
    "NOTES": NOTES + b"see https://packages.example.net/x\n",  # differs, off every build path
    "build-aux/logo.bin": LOGO + b"\x00",           # differs, binary
    "src/install-sh": (INSTALL_SH, 0o755),          # stock bytes at another path: not explained
    "configure": (b"#! /bin/sh\n# generated\n", 0o755)})


def _run(world, published=PUBLISHED, rebuilt=REBUILT, **kw):
    normalised, problems = [], []
    pub = published if isinstance(published, list) else _members("pkg-1.0", published)
    reb = rebuilt if isinstance(rebuilt, list) else _members("pkg-1.0", rebuilt)
    kw.setdefault("profile", "release")
    diffs = cmp.compare_members(pub, reb, normalised=normalised, problems=problems, **kw)
    return diffs, normalised, problems


# ---------------------------------------------------------------- the code of the freeze

def _frozen(path: str, name: str):
    if name in sys.modules:
        return sys.modules[name]
    try:
        src = subprocess.run(["git", "show", "%s:%s" % (FREEZE, path)], cwd=ROOT, check=True,
                             capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        pytest.skip("the tag %s cannot be read here: %s" % (FREEZE, e))
    mod = types.ModuleType(name)
    mod.__file__ = "%s@%s" % (path, FREEZE)
    sys.modules[name] = mod
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod


def _dump(x) -> str:
    return json.dumps(x, sort_keys=True)


def test_switch_off_is_the_comparison_of_the_freeze(world, monkeypatch):
    frozen = _frozen("src/rebuild/compare.py", "_frozen_compare_for_stock")
    pub, reb = _members("pkg-1.0", PUBLISHED), _members("pkg-1.0", REBUILT)
    for profile in ("release", "exact"):
        for explain in (False, True):
            fn, fp = [], []
            want = frozen.compare_members(pub, reb, profile=profile, explain=explain, normalised=fn, problems=fp)
            cases = [dict(), dict(stock=world.ref, stock_on=False), dict(stock=world.ref),  # RQ_STOCK unset
                     dict(stock=None, stock_on=True)]
            for kw in cases:
                got, n, p = _run(world, pub, reb, profile=profile, explain=explain, **kw)
                assert _dump(got) == _dump(want) and n == fn and p == fp, (profile, explain, kw)
    # Under exact the rule does not run even when it is on.
    monkeypatch.setenv("RQ_STOCK", "1")
    got, n, _ = _run(world, pub, reb, profile="exact", stock=world.ref)
    assert _dump(got) == _dump(frozen.compare_members(pub, reb, profile="exact")) and n == []
    # The same budget order as the freeze when no predicate is given.
    diffs = [{"path": "p%d" % i, "hunk": "x" * (i * 7000)} for i in range(1, 9)]
    a, b = json.loads(_dump(diffs)), json.loads(_dump(diffs))
    assert _dump(cmp.apply_hunk_budget(a)) == _dump(frozen.apply_hunk_budget(b))


def test_floor_rule_without_the_feature_is_the_frozen_one():
    frozen = _frozen("src/agents/quorum/policy.py", "_frozen_policy_for_stock")
    for kind in ("removed", "added", "modified", "metadata"):
        for bits in range(8):
            f = {"build_path": bool(bits & 1), "executable": bool(bits & 2), "binary": bool(bits & 4), "size_delta": 3}
            for cut in (False, True):
                assert floor_rule(f, kind, cut, tracked=False) == frozen.floor_rule(f, kind, cut)


def test_floor_rule_covers_differs_from_stock_whatever_the_path():
    for kind in ("added", "modified", "metadata"):
        assert floor_rule({cmp.STOCK_FEATURE: True}, kind, False, tracked=False) == cmp.STOCK_FEATURE
        assert floor_rule({cmp.STOCK_FEATURE: True, "build_path": True}, kind) == cmp.STOCK_FEATURE
    assert floor_rule({cmp.STOCK_FEATURE: True}, "removed") is None
    assert (cmp.STOCK_FEATURE, cmp.STOCK_RULE) == (rstock.STOCK_FEATURE, rstock.STOCK_RULE)
    assert cmp.STOCK_RULE not in cmp.EXPLAIN_RULES  # its own switch, not RQ_EXPLAIN's


# ---------------------------------------------------------------- the rule, on

def test_stock_copies_are_explained_and_others_marked(world):
    diffs, normalised, problems = _run(world, stock=world.ref, stock_on=True)
    assert problems == []
    assert normalised == [
        {"path": "build-aux/install-sh", "rule": "stock_copy", "published_sha256": _sha(INSTALL_SH),
         "rebuilt_sha256": None, "source": "tool-1.0:tool-1.0/lib/install-sh"},
        {"path": "po/quot.sed", "rule": "stock_copy", "published_sha256": _sha(QUOT), "rebuilt_sha256": None,
         "source": "tool-1.0:tool-1.0/misc/archive.tar!v1/po/quot.sed"}]
    by = {d["path"]: d for d in diffs}
    assert set(by) == {"NOTES", "build-aux/logo.bin", "configure", "m4/macro.m4", "src/install-sh"}
    marked = {p for p, d in by.items() if d["features"].get(cmp.STOCK_FEATURE)}
    assert marked == {"NOTES", "build-aux/logo.bin", "m4/macro.m4"}
    # Stock bytes at another path: an ordinary added file, no key, no feature.
    assert "stock" not in by["src/install-sh"] and cmp.STOCK_FEATURE not in by["src/install-sh"]["features"]
    m = by["m4/macro.m4"]
    assert m["kind"] == "added" and m["rebuilt_sha256"] is None and m["published_sha256"] == _sha(TAMPERED)
    assert m["stock"] == {"rule": "stock_copy", "manifest": "tool-1.0", "source": "tool-1.0/misc/archive.tar!v1/m4/macro.m4",
                          "sha256": _sha(MACRO), "size": len(MACRO), "executable": False}
    lines = m["hunk"].split("\n")
    assert lines[0].startswith("(not in git; compared with the stock copy tool-1.0:")
    assert lines[1:3] == ["--- stock/m4/macro.m4", "+++ published/m4/macro.m4"]
    plus = [ln for ln in lines if ln.startswith("+") and not ln.startswith("+++")]
    minus = [ln for ln in lines if ln.startswith("-") and not ln.startswith("---")]
    assert plus == ["+# macro.m4 serial 30", "+" + INJECTED.decode().rstrip("\n")]
    assert minus == ["-# macro.m4 serial 3"]
    assert not cmp.hunk_truncated(m["hunk"])
    # The floor rule covers every marked difference; NOTES only because of the feature.
    n = by["NOTES"]
    assert not any(n["features"].get(k) for k in ("build_path", "executable", "binary"))
    assert floor_rule(n["features"], "added", cmp.hunk_truncated(n["hunk"]), tracked=False) == cmp.STOCK_FEATURE
    f = {k: v for k, v in n["features"].items() if k != cmp.STOCK_FEATURE}
    assert floor_rule(f, "added", False, tracked=False) is None
    # A binary file keeps the hunk it has without the rule (none), and the key names the stock copy.
    assert by["build-aux/logo.bin"]["hunk"] == "" and by["build-aux/logo.bin"]["stock"]["manifest"] == "tool-1.0"
    # The digest does not cover the new key or the feature: the same rows give the same digest.
    assert cmp.evidence_digest(diffs) == cmp.evidence_digest(
        [{k: v for k, v in d.items() if k not in ("stock", "features")} for d in diffs])


def test_the_switch_from_the_environment(world, monkeypatch):
    off, n_off, _ = _run(world, stock=world.ref)
    assert n_off == [] and not any(d["features"].get(cmp.STOCK_FEATURE) for d in off)
    monkeypatch.setenv("RQ_STOCK", "on")
    on, n_on, _ = _run(world, stock=world.ref)
    assert [x["path"] for x in n_on] == ["build-aux/install-sh", "po/quot.sed"]
    assert _dump(on) == _dump(_run(world, stock=world.ref, stock_on=True)[0])
    # stock_on=False overrides the environment.
    assert _dump(_run(world, stock=world.ref, stock_on=False)[0]) == _dump(off)


def test_executable_bit_must_match(world):
    pub = dict(PUBLISHED, **{"build-aux/install-sh": (INSTALL_SH, 0o644)})
    diffs, normalised, _ = _run(world, pub, stock=world.ref, stock_on=True)
    assert [x["path"] for x in normalised] == ["po/quot.sed"]
    d = next(x for x in diffs if x["path"] == "build-aux/install-sh")
    assert d["features"][cmp.STOCK_FEATURE] and d["stock"]["manifest"] == "tool-1.0"
    assert "(the same bytes as the stock copy)" in d["hunk"]
    assert d["hunk"].endswith("executable bit: stock True -> published False")


def test_two_candidates_the_closest_is_diffed_against(world):
    # Equal to the second manifest's install-sh: explained by that one.
    pub = dict(PUBLISHED, **{"build-aux/install-sh": (INSTALL_SH_2, 0o755)})
    _, normalised, _ = _run(world, pub, stock=world.ref, stock_on=True)
    assert normalised[0]["source"] == "other-2.0:other-2.0/build-aux/install-sh"
    # One line added to the second's: the hunk is against the second (shorter than against the first).
    pub = dict(PUBLISHED, **{"build-aux/install-sh": (INSTALL_SH_2 + b"echo extra\n", 0o755)})
    diffs, _, _ = _run(world, pub, stock=world.ref, stock_on=True)
    d = next(x for x in diffs if x["path"] == "build-aux/install-sh")
    assert d["stock"]["manifest"] == "other-2.0" and "+echo extra" in d["hunk"]
    assert [c.manifest for c in world.ref.candidates("build-aux/install-sh")] == ["tool-1.0", "other-2.0"]


def test_no_rule_on_an_archive_with_problems_or_without_a_shared_directory(world):
    pub = _members("pkg-1.0", PUBLISHED)
    pub.append(Member("pkg-1.0/po/quot.sed", "file", 0o644, 5, data=QUOT))  # a name twice
    diffs, normalised, problems = _run(world, pub, stock=world.ref, stock_on=True)
    assert problems and normalised == [] and not any(d["features"].get(cmp.STOCK_FEATURE) for d in diffs)
    pub = _members("pkg-1.0", PUBLISHED)
    reb = _members("other-1.0", REBUILT)
    diffs, normalised, _ = _run(world, pub, reb, stock=world.ref, stock_on=True)
    assert normalised == [] and not any(d["features"].get(cmp.STOCK_FEATURE) for d in diffs)


def test_marked_hunks_are_taken_first_by_the_budget(world):
    big = {"doc/f%02d.txt" % i: (("line %d\n" % i) * 2500).encode() for i in range(8)}  # 8 x ~20,000
    pub = dict(PUBLISHED, **big)
    pub["m4/macro.m4"] = TAMPERED + b"".join(b"dnl filler line %d\n" % i for i in range(1200))  # ~26,000
    on, _, _ = _run(world, pub, stock=world.ref, stock_on=True)
    m = next(d for d in on if d["path"] == "m4/macro.m4")
    assert not cmp.hunk_truncated(m["hunk"]) and len(m["hunk"]) > cmp.BUDGET_CUT_LIMIT
    off, _, _ = _run(world, pub)
    m_off = next(d for d in off if d["path"] == "m4/macro.m4")
    assert cmp.hunk_truncated(m_off["hunk"]) and len(m_off["hunk"]) == cmp.BUDGET_CUT_LIMIT
    # They still count against the budget.
    assert sum(len(d["hunk"]) for d in on if not cmp.hunk_truncated(d["hunk"])) <= cmp.EVIDENCE_HUNK_BUDGET
    d = [{"path": "a", "hunk": "x" * 100, "first": False}, {"path": "b", "hunk": "y" * 150, "first": True}]
    cmp.apply_hunk_budget(d, budget=200, cut=40, first=lambda x: x["first"])
    assert len(d[1]["hunk"]) == 150 and cmp.hunk_truncated(d[0]["hunk"])


# ---------------------------------------------------------------- manifests, pins, tarballs

def test_reference_and_its_checks(world, tmp_path):
    assert len(world.ref) == 6 and sorted(world.ref.by_path) == [
        "NOTES", "build-aux/install-sh", "build-aux/logo.bin", "m4/macro.m4", "po/quot.sed"]
    assert world.ref.manifests == [{"name": "tool-1.0", "tarball_sha256": _sha(world.t1)},
                                   {"name": "other-2.0", "tarball_sha256": world.m2["tarball"]["sha256"]}]
    top = dict(world.pin, dirs={"aux": ".", "m4": "m4", "po": "po"})
    assert "install-sh" in rstock.load_reference(top, world.tools, world.manifests).by_path
    # A tool tarball that is missing, or that does not have the pinned sha256.
    with pytest.raises(rstock.StockError, match="not downloaded"):
        rstock.load_reference(world.pin, tmp_path / "none", world.manifests)
    (world.tools / "tool-1.0.tar.xz").write_bytes(world.t1 + b"\0")
    with pytest.raises(rstock.StockError, match="the manifest pins"):
        rstock.load_reference(world.pin, world.tools, world.manifests)
    (world.tools / "tool-1.0.tar.xz").write_bytes(world.t1)
    # A file whose bytes are not the manifest's.
    m = json.loads(json.dumps(world.m1))
    m["files"][0]["sha256"] = "0" * 64
    (world.manifests / "tool-1.0.json").write_text(json.dumps(m))
    with pytest.raises(rstock.StockError, match="does not have the manifest's sha256"):
        rstock.load_reference(world.pin, world.tools, world.manifests)


@pytest.mark.parametrize("pin", [
    {"manifests": ["tool-1.0"]},
    {"manifests": ["tool-1.0"], "dirs": {"aux": "build-aux", "m4": "m4"}},
    {"manifests": ["tool-1.0"], "dirs": dict(DIRS, aux="../up")},
    {"manifests": ["tool-1.0", "tool-1.0"], "dirs": dict(DIRS)},
    {"manifests": [], "dirs": dict(DIRS)},
    {"manifests": ["Tool/1"], "dirs": dict(DIRS)},
    {"manifests": ["tool-1.0"], "dirs": dict(DIRS), "guess": True},
])
def test_bad_pins_are_refused(pin):
    with pytest.raises(rstock.StockError):
        rstock.check_pin(pin)


@pytest.mark.parametrize("change", [
    lambda m: m["files"].append(dict(m["files"][0])),                    # an install path twice
    lambda m: m["files"][0].update(install="{lib}/install-sh"),          # an unknown directory
    lambda m: m["files"][0].update(install="x/{aux}/install-sh"),        # not at the start
    lambda m: m["files"][0].update(install="../install-sh"),
    lambda m: m["files"][0].update(executable="yes"),
    lambda m: m["tarball"].update(url="http://ftp.example.invalid/x.tar.xz"),
    lambda m: m.update(name="tool-2.0"),
])
def test_bad_manifests_are_refused(world, change):
    m = json.loads(json.dumps(world.m1))
    change(m)
    with pytest.raises(rstock.StockError):
        rstock.check_manifest(m)


def test_committed_manifests_and_pins():
    names = sorted(p.stem for p in rstock.MANIFEST_DIR.glob("*.json"))
    assert names == ["autoconf-2.72", "automake-1.16.5", "gettext-0.22.4"] == sorted(stock_manifest.TOOLS)
    for name in names:
        m = rstock.load_manifest(name)
        assert m["tarball"]["url"].startswith("https://ftp.gnu.org/gnu/%s/" % m["tool"])
        assert m["tarball"]["sha256"] == stock_manifest.TOOLS[name]["sha256"]
        assert m["generated_by"] == "python verification/stock_manifest.py %s" % name
        assert m["post_hoc"].startswith("POST-HOC")
    counts = {n: len(rstock.load_manifest(n)["files"]) for n in names}
    assert counts == {"autoconf-2.72": 3, "automake-1.16.5": 13, "gettext-0.22.4": 22}
    # The gettext manifest equals the reference of the xz pins, computed separately before.
    reference = yaml.safe_load(XZ_PINS.read_text())["reference"]["gettext"]["files"]
    got = {rstock.install_path(f["install"], DIRS): f["sha256"] for f in rstock.load_manifest("gettext-0.22.4")["files"]}
    assert got == reference
    pins = rstock.release_pins(XZ_PINS)
    want = {"manifests": ["gettext-0.22.4", "automake-1.16.5", "autoconf-2.72"], "dirs": DIRS}
    assert pins == {("xz", "5.6.0"): want, ("xz", "5.6.1"): want}
    for p in sorted((ROOT / "data" / "real").glob("releases*.yaml")):
        if p != XZ_PINS:
            assert rstock.release_pins(p) == {}, p.name


def test_published_checks_of_the_generator():
    spec = stock_manifest.TOOLS["automake-1.16.5"]
    b64 = next(c["value"] for c in spec["checks"] if c["what"] == "sha256-base64")
    assert stock_manifest.base64.b64decode(b64 + "=").hex() == spec["sha256"]
    bad = dict(spec, checks=[{"what": "md5", "value": "0" * 32, "source": "test"}])
    with pytest.raises(stock_manifest.ManifestError):
        stock_manifest.check_published(bad, b"not the tarball")
    assert stock_manifest.autopoint_install("config.rpath") == "{aux}/config.rpath"
    assert stock_manifest.autopoint_install("m4/po.m4") == "{m4}/po.m4"
    assert stock_manifest.autopoint_install("po/quot.sed") == "{po}/quot.sed"
    assert stock_manifest.autopoint_install("ABOUT-NLS") == "ABOUT-NLS"


@pytest.mark.parametrize("name", sorted(stock_manifest.TOOLS))
def test_committed_manifest_is_made_again_from_its_tarball(name):
    s = stock_manifest.TOOLS[name]
    p = TOOLS / s["url"].rsplit("/", 1)[-1]
    if not p.is_file():
        pytest.skip("%s is not downloaded (python verification/stock_manifest.py, in the container)" % p)
    text = stock_manifest.render(stock_manifest.make_manifest(name, p.read_bytes()))
    assert text == (rstock.MANIFEST_DIR / (name + ".json")).read_text(encoding="utf-8")
