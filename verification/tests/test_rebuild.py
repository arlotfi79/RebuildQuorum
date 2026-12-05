"""Phase 1 tests: deterministic rebuild and comparison."""
import copy
import gzip
from dataclasses import replace
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from rebuild.compare import (build_path, compare, compare_members, evidence_digest,
                             find_member, hunk_truncated, member_sha256)
from rebuild.make_dist import (Member, canonical_members, make_dist, read_tar_gz,
                               sha256_file, write_tar_gz)

COMMIT_TIME = 1700000000
GEN_PY = '''\
import json, os, subprocess, pathlib
meta = json.load(open("tools/project.json"))
(pathlib.Path("src")).mkdir(exist_ok=True)
open("src/_version.py", "w").write("__version__ = %r\\n" % meta["version"])
log = subprocess.run(["git", "log", "--format=%h %s"], capture_output=True, text=True, check=True).stdout
open("CHANGELOG", "w").write(log)
open("doc.generated.txt", "w").write("epoch=" + os.environ["SOURCE_DATE_EPOCH"] + "\\n")
'''


def _genv():
    return {
        "PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": f"{COMMIT_TIME} +0000", "GIT_COMMITTER_DATE": f"{COMMIT_TIME} +0000",
    }


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, env=_genv(),
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(autouse=True)
def _default_profile(monkeypatch):
    # The tests below state the comparison profile they mean; an inherited value must not leak in.
    monkeypatch.delenv("RQ_COMPARE_PROFILE", raising=False)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "tools").mkdir(parents=True)
    (r / "tools" / "project.json").write_text('{"name": "toy", "version": "1.0"}')
    (r / "tools" / "gen.py").write_text(GEN_PY)
    (r / "README.txt").write_text("hello\nworld\n")
    (r / "run.sh").write_text("#!/bin/sh\necho hi\n")
    (r / "run.sh").chmod(0o755)
    (r / "logo.bin").write_bytes(bytes(range(256)))
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "initial")
    return r, _git(r, "rev-parse", "HEAD")


@pytest.fixture
def built(repo, tmp_path):
    r, sha = repo
    return make_dist(r, sha, tmp_path / "out1")


def _variant(src, tmp_path, name, mutate, sort=True):
    ms = read_tar_gz(src)
    ms = mutate(ms) or ms
    p = tmp_path / name
    write_tar_gz(ms, p, sort=sort)
    return p


def _get(ms, suffix):
    return next(m for m in ms if m.name.endswith(suffix))


def test_rebuild_deterministic(repo, tmp_path):
    r, sha = repo
    a = make_dist(r, sha, tmp_path / "a")
    b = make_dist(r, sha, tmp_path / "b")
    assert a.name == "toy-1.0.tar.gz"
    assert sha256_file(a) == sha256_file(b)
    assert [p.name for p in (tmp_path / "a").iterdir()] == ["toy-1.0.tar.gz"]


def test_gzip_header_and_readback(built):
    raw = built.read_bytes()
    assert raw[:10] == bytes.fromhex("1f8b08000000000000ff")
    assert raw[3] == 0  # no FNAME flag
    assert gzip.decompress(raw)
    with tarfile.open(built, mode="r:gz") as tf:
        assert "toy-1.0/README.txt" in tf.getnames()


def test_canonical_metadata(built):
    ms = read_tar_gz(built)
    names = [m.name for m in ms]
    assert names == sorted(names)
    assert "toy-1.0" in names and "toy-1.0/tools" in names
    assert not any(".git" in n.split("/") for n in names)
    for m in ms:
        assert (m.uid, m.gid, m.uname, m.gname, m.mtime) == (0, 0, "", "", COMMIT_TIME)
    assert _get(ms, "/README.txt").mode == 0o644
    assert _get(ms, "/run.sh").mode == 0o755
    assert _get(ms, "toy-1.0/tools").mode == 0o755
    assert _get(ms, "toy-1.0/tools").type == "dir"
    assert b"initial" in _get(ms, "/CHANGELOG").data
    assert _get(ms, "doc.generated.txt").data == b"epoch=1700000000\n"


def test_gen_failure_raises(tmp_path):
    r = tmp_path / "bad"
    (r / "tools").mkdir(parents=True)
    (r / "tools" / "project.json").write_text('{"name": "x", "version": "1"}')
    (r / "tools" / "gen.py").write_text("import sys; sys.stderr.write('boom-marker'); sys.exit(3)")
    _git(r, "init", "-q"); _git(r, "add", "-A"); _git(r, "commit", "-q", "-m", "m")
    with pytest.raises(RuntimeError, match="boom-marker"):
        make_dist(r, _git(r, "rev-parse", "HEAD"), tmp_path / "o")
    assert list((tmp_path / "o").iterdir()) == []


def test_cli(repo, tmp_path):
    r, sha = repo
    res = subprocess.run([sys.executable, "-m", "rebuild.make_dist", str(r), sha, "--out", str(tmp_path / "cli")],
                         capture_output=True, text=True, check=True,
                         env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")})
    lines = res.stdout.split()
    assert lines[0].endswith("toy-1.0.tar.gz") and len(lines[1]) == 64


def test_self_compare_zero_differences(built):
    ev = compare(built, built, release="toy-1.0", git_commit="abc")
    assert ev["differences"] == []
    assert ev["published_sha256"] == ev["rebuilt_sha256"]
    assert set(ev) == {"release", "git_commit", "published_sha256", "rebuilt_sha256",
                       "differences", "evidence_digest"}
    assert len(ev["evidence_digest"]) == 64


def test_kinds(built, tmp_path):
    def mut(ms):
        ms.append(Member("toy-1.0/extra.txt", "file", 0o644, COMMIT_TIME, data=b"new\n"))
        ms[:] = [m for m in ms if not m.name.endswith("README.txt")]
        _get(ms, "/run.sh").data = b"#!/bin/sh\necho changed\n"
        _get(ms, "logo.bin").mode = 0o664
        _get(ms, "/CHANGELOG").mtime += 3600
    pub = _variant(built, tmp_path, "pub.tar.gz", mut)
    ev = compare(pub, built, release="toy-1.0", git_commit="abc")
    by = {d["path"]: d for d in ev["differences"]}
    assert by["extra.txt"]["kind"] == "added" and by["extra.txt"]["rebuilt_sha256"] is None
    assert by["README.txt"]["kind"] == "removed" and by["README.txt"]["published_sha256"] is None
    assert by["run.sh"]["kind"] == "modified"
    assert by["run.sh"]["features"]["executable"] is True
    assert "+echo changed" in by["run.sh"]["hunk"] and "--- rebuilt/run.sh" in by["run.sh"]["hunk"]
    assert by["logo.bin"]["kind"] == "metadata" and by["logo.bin"]["hunk"] == "mode: 0644 -> 0664"
    assert by["CHANGELOG"]["kind"] == "metadata"
    assert by["CHANGELOG"]["hunk"] == f"mtime: {COMMIT_TIME} -> {COMMIT_TIME + 3600}"
    assert [d["id"] for d in ev["differences"]] == [f"d{i}" for i in range(1, 6)]
    assert [d["path"] for d in ev["differences"]] == sorted(by)


def test_modified_with_metadata_appends_lines():
    base = [Member("p-1", "dir"), Member("p-1/a", "file", 0o644, 5, data=b"x\n")]
    pub = [Member("p-1", "dir"), Member("p-1/a", "file", 0o755, 5, data=b"y\n")]
    d = compare_members(pub, base)
    assert len(d) == 1 and d[0]["kind"] == "modified"
    assert d[0]["hunk"].endswith("mode: 0644 -> 0755") and "+y" in d[0]["hunk"]


def test_top_dir_metadata_and_no_strip():
    a = [Member("p-1", "dir", 0o755, 1), Member("p-1/f", "file", data=b"1")]
    b = [Member("p-1", "dir", 0o700, 1), Member("p-1/f", "file", data=b"1")]
    d = compare_members(b, a)
    assert [(x["path"], x["kind"]) for x in d] == [(".", "metadata")]
    c = [Member("q-1/f", "file", data=b"1")]
    d = compare_members(a, c)
    assert {x["path"] for x in d} == {"p-1", "p-1/f", "q-1/f"}


def test_order_only_change(built, tmp_path):
    shuffled = _variant(built, tmp_path, "shuf.tar.gz", lambda ms: ms.reverse(), sort=False)
    assert sha256_file(shuffled) != sha256_file(built)
    ev = compare(shuffled, built, release="r", git_commit="c")
    assert ev["differences"] == []
    assert ev["published_sha256"] != ev["rebuilt_sha256"]


def test_evidence_digest(built, tmp_path):
    def mut(ms):
        _get(ms, "/README.txt").data = b"other\n"
        _get(ms, "/run.sh").mode = 0o644
        ms.append(Member("toy-1.0/zzz", "file", 0o644, 1, data=b"z"))
    pub = _variant(built, tmp_path, "p.tar.gz", mut)
    ev = compare(pub, built, release="r", git_commit="c")
    diffs = ev["differences"]
    assert len(diffs) == 3
    assert evidence_digest(list(reversed(diffs))) == ev["evidence_digest"]
    def mut2(ms):
        mut(ms)
        _get(ms, "/README.txt").data = b"another\n"
    pub2 = _variant(built, tmp_path, "p2.tar.gz", mut2)
    ev2 = compare(pub2, built, release="r", git_commit="c")
    assert ev2["evidence_digest"] != ev["evidence_digest"]
    assert len(evidence_digest([])) == 64


def test_features():
    assert build_path("m4/build-helper.m4") and build_path("configure.ac") and build_path("a/Makefile.in")
    assert build_path("x/setup.py") and build_path("pyproject.toml") and build_path("cmake/Foo.cmake")
    assert build_path("CMakeLists.txt") and build_path("scripts/install.sh") and build_path("a/pkg.spec")
    assert build_path("hooks/pre.sh") and build_path("debian/rules") and build_path("packaging/x.txt")
    assert build_path("a/postinst") and build_path("MANIFEST.in") and build_path("setup.cfg")
    assert not build_path("README.txt") and not build_path("src/main.py") and not build_path("docs/hooksy.md")
    pub = [Member("p", "dir"),
           Member("p/bin.dat", "file", 0o755, 0, data=b"\x00\x01\x02"),
           Member("p/bad.txt", "file", 0o644, 0, data=b"\xff\xfe"),
           Member("p/t.txt", "file", 0o644, 0, data=b"abcdef\n")]
    reb = [Member("p", "dir"),
           Member("p/bin.dat", "file", 0o755, 0, data=b"\x00"),
           Member("p/t.txt", "file", 0o644, 0, data=b"abc\n"),
           Member("p/gone.sh", "file", 0o755, 0, data=b"echo\n")]
    by = {d["path"]: d for d in compare_members(pub, reb)}
    assert by["bin.dat"]["features"] == {"build_path": False, "binary": True, "executable": True, "size_delta": 2}
    assert by["bin.dat"]["hunk"] == ""
    assert by["bad.txt"]["features"]["binary"] is True and by["bad.txt"]["features"]["size_delta"] == 2
    assert by["t.txt"]["features"]["size_delta"] == 3 and by["t.txt"]["features"]["binary"] is False
    g = by["gone.sh"]
    assert g["kind"] == "removed" and g["features"]["executable"] is True and g["features"]["size_delta"] == -5
    assert "-echo" in g["hunk"]


def test_hunk_truncation():
    big = "".join(f"line {i} xxxxxxxxxxxxxxxxxxxx\n" for i in range(2000)).encode()
    pub = [Member("p", "dir"), Member("p/big.txt", "file", data=big)]
    reb = [Member("p", "dir")]
    d = compare_members(pub, reb)[0]
    assert len(d["hunk"]) <= 4000 and d["hunk"].endswith("\n... [truncated]")


def test_symlink_and_member_helpers():
    ms = [Member("p", "dir"), Member("p/l", "symlink", 0o777, linkname="target"),
          Member("p/f", "file", data=b"1"), Member("p/f", "file", data=b"2")]
    assert member_sha256(ms[1]) == member_sha256(Member("x", "file", data=b"target"))
    assert find_member(ms, "f").data == b"2"
    assert find_member(ms, "l").type == "symlink"
    assert find_member(ms, ".").type == "dir"
    assert find_member(ms, "nope") is None


def test_large_roundtrip(tmp_path):
    data = os.urandom(200_000)
    ms = [Member("p", "dir"), Member("p/big", "file", data=data), Member("p/empty", "file")]
    p = tmp_path / "big.tar.gz"
    write_tar_gz(ms, p)
    assert p.stat().st_size > 65535
    back = read_tar_gz(p)
    assert _get(back, "/big").data == data
    with tarfile.open(p, mode="r:gz") as tf:
        assert tf.extractfile("p/big").read() == data
    empty = tmp_path / "empty.tar.gz"
    write_tar_gz([], empty)
    assert read_tar_gz(empty) == []


def test_untrusted_names_and_duplicates(tmp_path, monkeypatch):
    work = tmp_path / "w"
    work.mkdir()
    monkeypatch.chdir(work)
    ms = [Member("p", "dir"), Member("../evil", "file", data=b"e"), Member("/abs/x", "file", data=b"a"),
          Member("p/dup", "file", data=b"first"), Member("p/dup", "file", data=b"last")]
    p = tmp_path / "evil.tar.gz"
    write_tar_gz(ms, p, sort=False)
    back = read_tar_gz(p)
    assert {m.name for m in back} >= {"../evil", "/abs/x"}
    d = compare_members(back, back)
    assert d == []
    ref = [Member("p", "dir"), Member("p/dup", "file", data=b"last")]
    names = {x["path"] for x in compare_members(back, ref)}
    assert "../evil" in names and "p/dup" not in names and "p" not in names
    assert list(work.iterdir()) == []
    assert not (tmp_path / "evil").exists()


def test_relative_paths_and_file_url(repo, tmp_path, monkeypatch):
    # Regression: git runs in other working directories, so relative repo and
    # output paths must be resolved first. A file:// URL must work as well.
    r, sha = repo
    ref = sha256_file(make_dist(r, sha, tmp_path / "abs"))
    monkeypatch.chdir(tmp_path)
    rel = make_dist("repo", sha, "rel-out")
    assert rel.is_absolute() and sha256_file(rel) == ref
    url = make_dist(r.as_uri(), sha, "url-out")
    assert sha256_file(url) == ref


def test_line_ending_and_final_newline_changes_are_visible():
    # Regression: a CRLF-only change used to give an empty hunk.
    def f(data):
        return [Member(name="p-1/README.md", type="file", mode=0o644, mtime=1, uid=0, gid=0,
                       uname="", gname="", linkname="", data=data)]
    d = compare_members(f(b"one\r\ntwo\r\n"), f(b"one\ntwo\n"))
    assert len(d) == 1 and d[0]["kind"] == "modified"
    assert "-one\n" in d[0]["hunk"] + "\n" and "+one\\r" in d[0]["hunk"]
    d = compare_members(f(b"one\ntwo"), f(b"one\ntwo\n"))
    assert "No newline at end of file" in d[0]["hunk"]
    d = compare_members(f(b"one \ntwo\n"), f(b"one\ntwo\n"))
    assert "+one " in d[0]["hunk"]


def test_added_directory_and_symlink_say_what_they_are():
    # Found by the smoke test: an added directory came through as an entry with an
    # empty hunk, and the explainers described it as "a file with no content".
    def m(name, type_, data=b"", linkname="", mode=0o755):
        return Member(name=name, type=type_, mode=mode, mtime=1, uid=0, gid=0, uname="",
                      gname="", linkname=linkname, data=data)
    base = [m("p-1", "dir"), m("p-1/a.txt", "file", b"a\n", mode=0o644)]
    pub = base + [m("p-1/hooks", "dir"), m("p-1/latest", "symlink", linkname="a.txt", mode=0o777)]
    d = {x["path"]: x for x in compare_members(pub, base)}
    assert d["hooks"]["kind"] == "added" and "directory entry" in d["hooks"]["hunk"]
    assert "symbolic link to a.txt" in d["latest"]["hunk"]
    d = {x["path"]: x for x in compare_members(base, pub)}
    assert d["hooks"]["kind"] == "removed" and "directory entry" in d["hooks"]["hunk"]


# ---------------------------------------------------------------- the tracked-files recipe

LONG = "d" * 120  # a path component USTAR cannot store


@pytest.fixture
def plain_repo(tmp_path):
    """A repository without tools/gen.py: tracked files only, a tag, an executable, a link, a
    nested and a very long path, a .gitattributes that would rewrite line endings on checkout,
    and files that would leave a marker behind if anything ran them."""
    r = tmp_path / "plainproj"
    (r / "src" / "deep").mkdir(parents=True)
    (r / LONG).mkdir()
    (r / "README.md").write_bytes(b"plain\r\n")
    (r / ".gitattributes").write_text("*.md text eol=crlf\n")
    (r / "src" / "deep" / "mod.py").write_text("X = 1\n")
    (r / LONG / "f.txt").write_text("long\n")
    marker = tmp_path / "MARKER"
    for name in ("configure", "setup.py"):
        (r / name).write_text("#!/bin/sh\ntouch %s\n" % marker)
        (r / name).chmod(0o755)
    (r / "tools").mkdir()
    (r / "tools" / "project.json").write_text('{"name": "other", "version": "9"}')
    os.symlink("README.md", r / "link.md")
    (r / "untracked.txt").write_text("not added\n")
    _git(r, "init", "-q")
    _git(r, "add", "README.md", ".gitattributes", "src", LONG, "configure", "setup.py", "tools",
         "link.md")
    _git(r, "commit", "-q", "-m", "one")
    _git(r, "tag", "v2.4.1")
    return r, _git(r, "rev-parse", "HEAD"), marker


def test_tracked_files_recipe(plain_repo, tmp_path):
    r, sha, marker = plain_repo
    out = make_dist(r, sha, tmp_path / "o1")
    assert out.name == "plainproj-2.4.1.tar.gz"  # repository name and tag, not tools/project.json
    ms = {m.name: m for m in read_tar_gz(out)}
    p = "plainproj-2.4.1"
    files = sorted(n[len(p) + 1:] for n, m in ms.items() if m.type != "dir")
    assert files == sorted([".gitattributes", "README.md", "configure", "link.md", "setup.py",
                            "src/deep/mod.py", LONG + "/f.txt", "tools/project.json"])
    # The committed blob (git add normalised it to LF); a checkout would have written CRLF.
    assert ms[p + "/README.md"].data == b"plain\n"
    assert ms[p + "/configure"].mode == 0o755 and ms[p + "/README.md"].mode == 0o644
    assert ms[p + "/link.md"].type == "symlink" and ms[p + "/link.md"].linkname == "README.md"
    assert {n for n, m in ms.items() if m.type == "dir"} == {p, p + "/src", p + "/src/deep",
                                                             p + "/" + LONG, p + "/tools"}
    assert {(m.mtime, m.uid, m.gid, m.uname, m.gname) for m in ms.values()} == {(COMMIT_TIME, 0, 0, "", "")}
    assert not marker.exists()  # nothing from the repository ran
    assert sha256_file(make_dist(r.as_uri(), sha, tmp_path / "o2")) == sha256_file(out)
    assert list((tmp_path / "o1").iterdir()) == [out]


def test_tracked_files_recipe_without_tag_and_with_submodule(plain_repo, tmp_path):
    r, sha, _ = plain_repo
    _git(r, "tag", "-d", "v2.4.1")
    # A gitlink (submodule entry) has no content in this repository and is left out.
    _git(r, "update-index", "--add", "--cacheinfo", "160000,%s,vendor/sub" % sha)
    _git(r, "commit", "-q", "-m", "submodule")
    head = _git(r, "rev-parse", "HEAD")
    out = make_dist(r, head, tmp_path / "o")
    assert out.name == "plainproj-%s.tar.gz" % head[:12]
    assert not any("vendor" in m.name for m in read_tar_gz(out))


def test_ustar_fallback_only_for_members_that_need_it(tmp_path):
    short = [Member("p", "dir", 0o755, 5), Member("p/a.txt", "file", 0o644, 5, data=b"a\n")]
    p1 = tmp_path / "short.tar.gz"
    write_tar_gz(short, p1)
    raw = gzip.decompress(p1.read_bytes())
    assert b"ustar\x0000" in raw and b"PaxHeader" not in raw  # plain USTAR, as before
    longm = short + [Member("p/" + LONG + "/b.txt", "file", 0o644, 5, data=b"b\n"),
                     Member("p/l", "symlink", 0o777, 5, linkname="x" * 150)]
    p2 = tmp_path / "long.tar.gz"
    write_tar_gz(longm, p2)
    back = {m.name: m for m in read_tar_gz(p2)}
    assert back["p/" + LONG + "/b.txt"].data == b"b\n" and back["p/l"].linkname == "x" * 150
    assert gzip.decompress(p2.read_bytes())[:1536] == raw[:1536]  # the short members are unchanged


# ---------------------------------------------------------------- the release profile

def _m(name, type_="file", data=b"", mode=0o644, **kw):
    base = dict(mtime=1, uid=0, gid=0, uname="", gname="", linkname="")
    base.update(kw)
    return Member(name=name, type=type_, mode=mode, data=data, **base)


@pytest.mark.parametrize("field,value", [
    ("mtime", 99), ("uid", 1000), ("gid", 1000), ("uname", "travis"), ("gname", "staff"),
    ("mode", 0o664), ("mode", 0o600)])
def test_release_profile_ignores_packaging_metadata(field, value):
    reb = [_m("p-1", "dir", mode=0o755), _m("p-1/a.txt", data=b"a\n")]
    pub = [_m("p-1", "dir", mode=0o755), replace(_m("p-1/a.txt", data=b"a\n"), **{field: value})]
    assert [d["kind"] for d in compare_members(pub, reb, profile="exact")] == ["metadata"]
    assert compare_members(pub, reb, profile="release") == []


def test_release_profile_ignores_directory_entries():
    reb = [_m("p-1", "dir", mode=0o755), _m("p-1/src", "dir", mode=0o755), _m("p-1/src/a", data=b"a")]
    pub = [_m("p-1/src/a", data=b"a"), _m("p-1/docs", "dir", mode=0o700)]
    assert {d["path"] for d in compare_members(pub, reb, profile="exact")} == {".", "src", "docs"}
    assert compare_members(pub, reb, profile="release") == []


def test_release_profile_still_counts_content_type_link_and_executable_bit():
    reb = [_m("p-1", "dir"), _m("p-1/c.txt", data=b"one\n"), _m("p-1/t", data=b"x"),
           _m("p-1/l", "symlink", mode=0o777, linkname="a"), _m("p-1/run.sh", data=b"echo\n"),
           _m("p-1/gone", data=b"g\n"), _m("p-1/d", "dir")]
    pub = [_m("p-1", "dir", mtime=7), _m("p-1/c.txt", data=b"two\n", mtime=7, uid=5),
           _m("p-1/t", "symlink", mode=0o777, linkname="x"),
           _m("p-1/l", "symlink", mode=0o777, linkname="b"),
           _m("p-1/run.sh", data=b"echo\n", mode=0o775, mtime=7), _m("p-1/new", data=b"n\n"),
           _m("p-1/d", data=b"")]
    by = {d["path"]: d for d in compare_members(pub, reb, profile="release")}
    assert {p: d["kind"] for p, d in by.items()} == {
        "c.txt": "modified", "t": "modified", "l": "modified", "run.sh": "metadata",
        "new": "added", "gone": "removed", "d": "modified"}
    assert "+two" in by["c.txt"]["hunk"] and "mtime" not in by["c.txt"]["hunk"]
    assert "uid" not in by["c.txt"]["hunk"]
    assert by["run.sh"]["hunk"] == "mode: 0644 -> 0775"
    assert by["run.sh"]["features"]["executable"] is True
    exact = {d["path"]: d for d in compare_members(pub, reb, profile="exact")}
    for p in by:  # features and hashes do not depend on the profile
        assert by[p]["features"] == exact[p]["features"]
        assert (by[p]["published_sha256"], by[p]["rebuilt_sha256"]) == (
            exact[p]["published_sha256"], exact[p]["rebuilt_sha256"])


def test_profile_comes_from_the_environment_at_call_time(monkeypatch):
    from common import config
    reb = [_m("p-1", "dir"), _m("p-1/a", data=b"a")]
    pub = [_m("p-1", "dir"), _m("p-1/a", data=b"a", mtime=50)]
    assert config.compare_profile() == "exact" and len(compare_members(pub, reb)) == 1
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    assert config.compare_profile() == "release" and compare_members(pub, reb) == []
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "Exact ")
    assert config.compare_profile() == "exact"
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "loose")
    with pytest.raises(ValueError, match="RQ_COMPARE_PROFILE"):
        compare_members(pub, reb)
    with pytest.raises(ValueError):
        compare_members(pub, reb, profile="loose")


def test_exact_profile_is_unchanged_on_the_toy_cases():
    """Every toy case compares the same with the variable unset and with exact; release only
    drops metadata and directory differences (a guard for the saved smoke-test sample)."""
    from common import config
    from testset.generate_cases import ensure_artifacts, load_cases
    ensure_artifacts()
    art = config.artifacts_dir()
    for c in load_cases():
        pub = read_tar_gz(art / c["tarball"])
        clean = read_tar_gz(art / "clean" / ("%s-%s.tar.gz" % (c["project"], c["version"])))
        unset = compare_members(pub, clean)
        assert compare_members(pub, clean, profile="exact") == unset
        kept = {d["path"] for d in compare_members(pub, clean, profile="release")}
        for d in unset:
            if d["path"] not in kept:
                assert d["kind"] == "metadata" or "directory entry" in d["hunk"], (c["case_id"], d["path"])


# ---------------------------------------------------------------- hunk limits by profile

def _big(n_lines):
    return "".join("line %05d xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n" % i for i in range(n_lines)).encode()


def test_hunk_limits_by_profile_and_kind():
    from rebuild.compare import HUNK_LIMIT, hunk_limit, hunk_truncated
    assert {k: hunk_limit(k, "exact") for k in ("added", "removed", "modified", "metadata")} == dict.fromkeys(
        ("added", "removed", "modified", "metadata"), HUNK_LIMIT) and HUNK_LIMIT == 4000
    assert {k: hunk_limit(k, "release") for k in ("added", "removed", "modified", "metadata")} == {
        "added": 32000, "removed": 1000, "modified": 32000, "metadata": 32000}
    big = _big(2000)  # about 100,000 characters
    old = _big(1000)
    pub = [_m("p", "dir"), _m("p/new.txt", data=big), _m("p/mod.txt", data=big + b"tail\n")]
    reb = [_m("p", "dir"), _m("p/gone.txt", data=big), _m("p/mod.txt", data=old)]
    for profile, want in (("exact", {"new.txt": 4000, "gone.txt": 4000, "mod.txt": 4000}),
                          ("release", {"new.txt": 32000, "gone.txt": 1000, "mod.txt": 32000})):
        by = {d["path"]: d for d in compare_members(pub, reb, profile=profile)}
        assert {p: len(d["hunk"]) for p, d in by.items()} == want, profile
        assert all(hunk_truncated(d["hunk"]) for d in by.values())
    small = compare_members([_m("p", "dir"), _m("p/s.txt", data=b"x\n")], [_m("p", "dir")], profile="release")
    assert not hunk_truncated(small[0]["hunk"])
    # A file whose last line reads like the marker is not mistaken for a cut hunk.
    fake = compare_members([_m("p", "dir"), _m("p/f.txt", data=b"a\n... [truncated]\n")], [_m("p", "dir")])
    assert not hunk_truncated(fake[0]["hunk"]) and not hunk_truncated(None)


def test_exact_profile_hunks_are_unchanged():
    big = "".join(f"line {i} xxxxxxxxxxxxxxxxxxxx\n" for i in range(2000)).encode()
    d = compare_members([Member("p", "dir"), Member("p/big.txt", "file", data=big)], [Member("p", "dir")],
                        profile="exact")[0]
    assert len(d["hunk"]) == 4000 and d["hunk"].endswith("\n... [truncated]")


# ---------------------------------------------------------------- the setuptools stamp

SIX_CFG = (b"[bdist_wheel]\nuniversal = 1\n\n[metadata]\nlicense_file = LICENSE\n\n[tool:pytest]\n"
           b"minversion=2.2.0\npep8ignore =\n    documentation/*.py ALL\n    test_six.py ALL\n\n"
           b"flakes-ignore =\n    documentation/*.py ALL\n    test_six.py ALL\n    six.py UndefinedName\n")
# What an older setuptools writes: the same sections, keys and values re-serialised, plus the stamp.
SIX_SDIST = (b"[bdist_wheel]\nuniversal = 1\n\n[metadata]\nlicense_file = LICENSE\n\n[tool:pytest]\n"
             b"minversion = 2.2.0\npep8ignore = \n\tdocumentation/*.py ALL\n\ttest_six.py ALL\n"
             b"flakes-ignore = \n\tdocumentation/*.py ALL\n\ttest_six.py ALL\n\tsix.py UndefinedName\n\n"
             b"[egg_info]\ntag_build = \ntag_date = 0\n\n")
STAMP = b"\n[egg_info]\ntag_build = \ntag_date = 0\n\n"


def _cfg_pair(pub_cfg, reb_cfg, *, pub_mode=0o644, reb_mode=0o644, path="setup.cfg"):
    pub = [_m("p", "dir"), _m("p/README", data=b"r\n")]
    reb = [_m("p", "dir"), _m("p/README", data=b"r\n")]
    if pub_cfg is not None:
        pub.append(_m("p/" + path, data=pub_cfg, mode=pub_mode))
    if reb_cfg is not None:
        reb.append(_m("p/" + path, data=reb_cfg, mode=reb_mode))
    return pub, reb


def _diff_and_norm(pub, reb, profile="release"):
    norm = []
    return compare_members(pub, reb, profile=profile, normalised=norm), norm


@pytest.mark.parametrize("pub_cfg,reb_cfg", [
    (SIX_SDIST, SIX_CFG),                                      # re-serialised plus the stamp
    (b"[metadata]\nlicense_file = LICENSE.txt\n" + STAMP, b"[metadata]\nlicense_file = LICENSE.txt\n"),
    (b"[egg_info]\ntag_build = \ntag_date = 0\ntag_svn_revision = 0\n", None),  # added: stamp only
    (b"[metadata]\nname = x\r\n\r\n[egg_info]\r\ntag_build =\r\ntag_date = 0\r\n", b"[metadata]\nname = x\n"),
])
def test_setuptools_stamp_is_not_a_difference_under_release(pub_cfg, reb_cfg):
    from rebuild.compare import member_sha256
    pub, reb = _cfg_pair(pub_cfg, reb_cfg)
    diffs, norm = _diff_and_norm(pub, reb)
    assert diffs == []
    assert norm == [{"path": "setup.cfg", "rule": "setuptools_egg_info",
                     "published_sha256": member_sha256(pub[-1]),
                     "rebuilt_sha256": member_sha256(reb[-1]) if reb_cfg is not None else None}]
    # The exact profile still shows it, and nothing is normalised there.
    diffs, norm = _diff_and_norm(pub, reb, "exact")
    assert [d["path"] for d in diffs] == ["setup.cfg"] and norm == []


@pytest.mark.parametrize("why,pub_cfg,reb_cfg,kw", [
    ("another key in egg_info", b"[metadata]\nname = x\n\n[egg_info]\ntag_build = \ntag_date = 0\negg_base = /tmp\n",
     b"[metadata]\nname = x\n", {}),
    ("a non-default stamp value", b"[metadata]\nname = x\n\n[egg_info]\ntag_build = .dev1\ntag_date = 0\n",
     b"[metadata]\nname = x\n", {}),
    ("tag_date not 0", b"[metadata]\nname = x\n\n[egg_info]\ntag_build = \ntag_date = 1\n", b"[metadata]\nname = x\n", {}),
    ("a changed value elsewhere", b"[metadata]\nname = y\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("an added key elsewhere", b"[metadata]\nname = x\nurl = https://example.net/x\n" + STAMP,
     b"[metadata]\nname = x\n", {}),
    ("an option's case changed", b"[metadata]\nName = x\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("a new section", b"[metadata]\nname = x\n\n[options]\nscripts = run.sh\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("a DEFAULT section", b"[DEFAULT]\nk = v\n\n[metadata]\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("a parse error", b"[metadata\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("a duplicate key", b"[metadata]\nname = x\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("a duplicate section", b"[metadata]\nname = x\n\n[metadata]\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("rebuilt side does not parse", b"[metadata]\nname = x\n" + STAMP, b"name = x\n", {}),
    ("not UTF-8", b"[metadata]\nname = \xff\n" + STAMP, b"[metadata]\nname = x\n", {}),
    ("no stamp at all, only re-serialised", SIX_SDIST.replace(STAMP.lstrip(b"\n"), b""), SIX_CFG, {}),
    ("the rebuilt side has the stamp too", b"[metadata]\nname=y\n" + STAMP, b"[metadata]\nname = y\n" + STAMP, {}),
    ("executable bit changed", b"[metadata]\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {"pub_mode": 0o755}),
    ("an added executable setup.cfg", STAMP, None, {"pub_mode": 0o755}),
    ("an added setup.cfg with more than the stamp", b"[metadata]\nname = x\n" + STAMP, None, {}),
    ("not top-level", b"[metadata]\nname = x\n" + STAMP, b"[metadata]\nname = x\n", {"path": "sub/setup.cfg"}),
])
def test_anything_but_the_setuptools_stamp_stays_a_difference(why, pub_cfg, reb_cfg, kw):
    pub, reb = _cfg_pair(pub_cfg, reb_cfg, **kw)
    diffs, norm = _diff_and_norm(pub, reb)
    assert len(diffs) == 1 and diffs[0]["path"].endswith("setup.cfg") and norm == [], why


def test_stamp_rule_needs_regular_files():
    pub = [_m("p", "dir"), _m("p/setup.cfg", "symlink", linkname="other.cfg")]
    reb = [_m("p", "dir"), _m("p/setup.cfg", data=b"[metadata]\nname = x\n")]
    diffs, norm = _diff_and_norm(pub, reb)
    assert [d["path"] for d in diffs] == ["setup.cfg"] and norm == []
    hard = [_m("p", "dir"), _m("p/setup.cfg", data=b"", linkname="p/other.cfg")]  # a hard link as read
    diffs, norm = _diff_and_norm(hard, [_m("p", "dir")])
    assert [d["path"] for d in diffs] == ["setup.cfg"] and norm == []


def test_normalised_and_recipe_keys_appear_only_when_they_apply(tmp_path):
    pub, reb = _cfg_pair(SIX_SDIST, SIX_CFG)
    pp, rp = tmp_path / "pub.tar.gz", tmp_path / "reb.tar.gz"
    write_tar_gz(pub, pp)
    write_tar_gz(reb, rp)
    plain = compare(pp, rp, release="r", git_commit="c" * 40, profile="exact")
    assert set(plain) == {"release", "git_commit", "published_sha256", "rebuilt_sha256", "differences",
                          "evidence_digest"}
    assert compare(pp, rp, release="r", git_commit="c" * 40, profile="exact", recipe="generated") == plain
    ev = compare(pp, rp, release="r", git_commit="c" * 40, profile="release", recipe="tracked_files")
    assert ev["differences"] == [] and ev["evidence_digest"] == evidence_digest([])  # not in the digest
    assert ev["rebuild_recipe"] == "tracked_files" and ev["normalised"][0]["rule"] == "setuptools_egg_info"
    with pytest.raises(ValueError):
        compare(pp, rp, release="r", git_commit="c" * 40, recipe="something")
    from common import schemas
    back = schemas.evidence_dump(schemas.Evidence.model_validate(ev))
    assert back == ev and schemas.evidence_dump(schemas.Evidence.model_validate(plain)) == plain


def test_recipe_names_how_make_dist_rebuilds(repo, plain_repo):
    from rebuild.make_dist import recipe
    toy, toy_sha = repo
    r, sha, marker = plain_repo
    assert recipe(toy, toy_sha) == "generated"
    assert recipe(r, sha) == "tracked_files" and recipe(r.as_uri(), sha) == "tracked_files"
    assert not marker.exists()
    with pytest.raises(RuntimeError):
        recipe(r, "0" * 40)


# ---------------------------------------------------------------- absent directories (release)

def _tree(files, prefix="p-1", dirs=True):
    """Members for {relative path: bytes or (bytes, mode)}, with directory entries if ``dirs``."""
    out = [_m(prefix, "dir", mode=0o755)]
    seen = set()
    for rel, v in sorted(files.items()):
        data, mode = v if isinstance(v, tuple) else (v, 0o644)
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if dirs and d not in seen:
                seen.add(d)
                out.append(_m("%s/%s" % (prefix, d), "dir", mode=0o755))
        out.append(_m("%s/%s" % (prefix, rel), data=data, mode=mode))
    return out


def _dir_sha(rel_members):
    import hashlib
    lines = sorted("%s\0%s\n" % (rel, hashlib.sha256(data).hexdigest()) for rel, data in rel_members)
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def test_wholly_absent_directory_is_one_removed_difference():
    from rebuild.compare import hunk_truncated
    reb = _tree({"a.py": b"a\n", "tests/t1.py": b"one\n", "tests/data/blob.bin": b"\x00\x01\x02",
                 "tests/run.sh": (b"#!/bin/sh\n", 0o755), "debian/rules": b"%:\n"})
    pub = _tree({"a.py": b"a\n"})
    exact = compare_members(pub, reb, profile="exact")
    assert {d["path"] for d in exact if d["kind"] == "removed"} >= {"tests/t1.py", "tests/data/blob.bin",
                                                                       "debian/rules"}
    diffs = compare_members(pub, reb, profile="release")
    assert [(d["id"], d["path"], d["kind"]) for d in diffs] == [("d1", "debian/", "removed"),
                                                               ("d2", "tests/", "removed")]
    t = diffs[1]
    assert t["published_sha256"] is None
    assert t["rebuilt_sha256"] == _dir_sha([("t1.py", b"one\n"), ("data/blob.bin", b"\x00\x01\x02"),
                                            ("run.sh", b"#!/bin/sh\n")])
    assert t["features"] == {"build_path": False, "binary": True, "executable": True, "size_delta": -17}
    assert diffs[0]["features"] == {"build_path": True, "binary": False, "executable": False, "size_delta": -3}
    assert t["hunk"].split("\n") == [
        "(directory tracked in git and absent from the published tarball: 3 files, 17 bytes)",
        "  data/blob.bin", "  run.sh", "  t1.py"]
    assert diffs[0]["hunk"].startswith("(directory tracked in git and absent from the published tarball: "
                                       "1 file, 3 bytes)")  # a single-file directory is grouped too
    assert not hunk_truncated(t["hunk"])
    # Many files: the list is cut at the removed limit, with the usual marker.
    many = _tree({"a.py": b"a\n", **{"fixtures/case_%04d.txt" % i: b"x\n" for i in range(300)}})
    (d,) = compare_members(_tree({"a.py": b"a\n"}), many, profile="release")
    assert d["path"] == "fixtures/" and len(d["hunk"]) == 1000 and hunk_truncated(d["hunk"])
    assert "300 files, 600 bytes" in d["hunk"]


def test_nested_absent_directories_give_the_top_most():
    reb = _tree({"a.py": b"a\n", "docs/x/y/z.txt": b"z\n", "docs/x/w.txt": b"w\n", "docs/v.txt": b"v\n"})
    diffs = compare_members(_tree({"a.py": b"a\n"}), reb, profile="release")
    assert [d["path"] for d in diffs] == ["docs/"] and "3 files" in diffs[0]["hunk"]
    # docs/ has something published: the absent docs/x/ is the top-most absent directory.
    diffs = compare_members(_tree({"a.py": b"a\n", "docs/v.txt": b"v\n"}), reb, profile="release")
    assert [d["path"] for d in diffs] == ["docs/x/"] and "  y/z.txt" in diffs[0]["hunk"]


def test_partly_present_directory_and_the_root_are_not_grouped():
    reb = _tree({"a.py": b"a\n", "b.py": b"b\n", "src/one.py": b"1\n", "src/two.py": b"2\n"})
    pub = _tree({"a.py": b"a\n", "src/one.py": b"1\n"})
    diffs = compare_members(pub, reb, profile="release")
    assert [(d["path"], d["kind"]) for d in diffs] == [("b.py", "removed"), ("src/two.py", "removed")]
    # Only a directory entry published under it: still not wholly absent.
    pub2 = _tree({"a.py": b"a\n", "b.py": b"b\n"}) + [_m("p-1/src", "dir", mode=0o755)]
    assert [d["path"] for d in compare_members(pub2, reb, profile="release")] == ["src/one.py", "src/two.py"]
    # Nothing published at all under the top-level directory: the root is never grouped.
    diffs = compare_members([_m("p-1", "dir"), _m("p-1/README", data=b"r\n")], reb, profile="release")
    assert [d["path"] for d in diffs] == ["README", "a.py", "b.py", "src/"]
    # Without directory entries on either side the result is the same.
    assert [d["path"] for d in compare_members(_tree({"a.py": b"a\n"}, dirs=False),
                                               _tree({"a.py": b"a\n", "t/x": b"x"}, dirs=False),
                                               profile="release")] == ["t/"]


def test_exact_profile_does_not_group_or_budget():
    reb = _tree({"a.py": b"a\n", "tests/t1.py": b"one\n", "tests/t2.py": b"two\n"})
    exact = compare_members(_tree({"a.py": b"a\n"}), reb, profile="exact")
    assert [d["path"] for d in exact] == ["tests", "tests/t1.py", "tests/t2.py"]
    # 40 added files of 5,200 characters: 160,000 hunk characters under exact, none cut to 2000.
    big = {"f%02d.txt" % i: _big(100) for i in range(40)}
    out = [d for d in compare_members(_tree(big), _tree({}), profile="exact") if d["path"].endswith(".txt")]
    assert len(out) == 40 and all(len(d["hunk"]) == 4000 for d in out)
    rel = compare_members(_tree(big), _tree({}), profile="release")
    assert {len(d["hunk"]) for d in rel} >= {2000} and all(len(d["hunk"]) > 4000 or len(d["hunk"]) == 2000
                                                           for d in rel)


def test_directory_claim_verifies_only_when_nothing_is_published_under_it(tmp_path, monkeypatch):
    import hashlib
    from agents.quorum import verify
    reb = _tree({"a.py": b"a\n", "tests/t1.py": b"one\n", "tests/sub/t2.py": b"two\n"})
    pub_members = _tree({"a.py": b"a\n", "tests_extra.txt": b"e\n"})
    pp = tmp_path / "pub.tar.gz"
    write_tar_gz(pub_members, pp)
    pub = verify.Published(sha256_file(pp), pp, read_tar_gz(pp))
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    honest = compare_members(read_tar_gz(pp), reb)
    (d,) = [c for c in honest if c["path"] == "tests/"]
    assert all(verify.check_claim(pub, c) is None for c in honest)
    assert verify.published_features(pub, "tests/", "removed") == {
        "build_path": False, "binary": False, "executable": False}
    assert verify.check_claim(pub, dict(d, published_sha256=hashlib.sha256(b"").hexdigest())) is not None
    assert verify.check_claim(pub, dict(d, rebuilt_sha256=None)) is not None
    # False claims: the tarball has a file under the directory, or a directory entry at it.
    for members in (_tree({"a.py": b"a\n", "tests/sub/t2.py": b"two\n"}, dirs=False),
                    _tree({"a.py": b"a\n"}) + [_m("p-1/tests", "dir", mode=0o755)]):
        p2 = tmp_path / "pub2.tar.gz"
        write_tar_gz(members, p2)
        pub2 = verify.Published(sha256_file(p2), p2, read_tar_gz(p2))
        why = verify.check_claim(pub2, d)
        assert why and "at or under tests/" in why
    # The root, however it is spelled, always has something under it.
    for root in ("/", "./"):
        assert verify.check_claim(pub, dict(d, path=root)) is not None
    # The same claim under the exact profile is checked the same way.
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "exact")
    assert verify.check_claim(pub, d) is None


def test_directory_claims_in_the_quorum_union_and_digest(tmp_path):
    """A report with a directory claim digests and verifies, its claim key is that of any
    other claim, and two such reports agree; one that lists the files instead has another
    digest."""
    from agents.quorum import verify
    from rebuild.compare import evidence_digest
    reb = _tree({"a.py": b"a\n", "tests/t1.py": b"one\n", "tests/t2.py": b"two\n"})
    pp = tmp_path / "pub.tar.gz"
    write_tar_gz(_tree({"a.py": b"a\n"}), pp)
    pub = verify.Published(sha256_file(pp), pp, read_tar_gz(pp))
    grouped = compare_members(read_tar_gz(pp), reb, profile="release")
    listed = [d for d in compare_members(read_tar_gz(pp), reb, profile="exact") if d["path"] != "tests"]
    ev = lambda ds: {"published_sha256": pub.sha256, "differences": ds, "evidence_digest": evidence_digest(ds)}
    a, b, c = (verify.check_report(pub, n, ev(ds)) for n, ds in (("a", grouped), ("b", grouped), ("c", listed)))
    assert a.problems == b.problems == c.problems == [] and a.own_digest == b.own_digest != c.own_digest
    assert [verify.claim_key(x) for x in a.verified] == [verify.claim_key(x) for x in b.verified]
    assert verify.claim_key(a.verified[0])[:2] == ("tests/", "removed")


# ---------------------------------------------------------------- hunk budget (release)

def test_hunk_budget_fills_smallest_first():
    from rebuild.compare import (BUDGET_CUT_LIMIT, EVIDENCE_HUNK_BUDGET, apply_hunk_budget,
                                 hunk_truncated)
    assert (EVIDENCE_HUNK_BUDGET, BUDGET_CUT_LIMIT) == (120000, 2000)
    diffs = [{"path": "e", "hunk": "e" * 50000}, {"path": "a", "hunk": "a" * 30000},
             {"path": "c", "hunk": "c" * 40000}, {"path": "b", "hunk": "b" * 40000},
             {"path": "s", "hunk": "s" * 1500}, {"path": "z", "hunk": "z" * 10}]
    apply_hunk_budget(diffs)
    got = {d["path"]: (len(d["hunk"]), hunk_truncated(d["hunk"])) for d in diffs}
    # z, s, a, then b (ties by path: b before c) fit: 10 + 1500 + 30000 + 40000 = 71,510;
    # c would make 111,510, also fits; e would make 161,510: cut.
    assert got == {"z": (10, False), "s": (1500, False), "a": (30000, False), "b": (40000, False),
                   "c": (40000, False), "e": (2000, True)}
    assert [d["path"] for d in diffs] == ["e", "a", "c", "b", "s", "z"]  # order and ids untouched
    # Ties by path decide which of two equal hunks still fits.
    two = [{"path": "y", "hunk": "y" * 70000}, {"path": "x", "hunk": "x" * 70000}]
    apply_hunk_budget(two)
    assert [(d["path"], len(d["hunk"])) for d in two] == [("y", 2000), ("x", 70000)]
    # Once one hunk does not fit, every larger one is cut; a remaining short one stays.
    many = [{"path": "h%d" % i, "hunk": "h" * 25000} for i in range(6)]
    apply_hunk_budget(many)
    assert [len(d["hunk"]) for d in many] == [25000] * 4 + [2000] * 2
    again = [dict(d) for d in diffs]
    assert apply_hunk_budget(again) == diffs  # deterministic, and stable once applied


def test_budget_cut_hunks_are_truncated_and_floor_covered():
    from agents.quorum.policy import floor_rule
    from rebuild.compare import hunk_truncated
    files = {"g%d.txt" % i: _big(500) for i in range(6)}  # six added files, hunks of about 26,500
    files["mod.txt"] = _big(900) + b"changed\n"
    reb = _tree({"mod.txt": _big(900), "keep.txt": b"k\n"})
    diffs = compare_members(_tree(dict(files, **{"keep.txt": b"k\n"})), reb, profile="release")
    by = {d["path"]: d for d in diffs}
    assert sum(len(d["hunk"]) for d in diffs if len(d["hunk"]) > 2000) <= 120000
    cut = [p for p, d in by.items() if len(d["hunk"]) == 2000]
    assert cut == ["g4.txt", "g5.txt"] and all(hunk_truncated(by[p]["hunk"]) for p in cut)
    assert not any(hunk_truncated(d["hunk"]) for p, d in by.items() if p not in cut)
    assert all(floor_rule(by[p]["features"], by[p]["kind"], True) == "truncated" for p in cut)
    assert not hunk_truncated(by["mod.txt"]["hunk"])  # a small modified hunk is kept in full
    # A cut modified hunk is floor-covered too.
    # Five modified files, every line changed: hunks of about 26,600, so the fifth is cut.
    reb2 = _tree({"m%d.txt" % i: _big(250) for i in range(5)})
    pub2 = _tree({"m%d.txt" % i: _big(250).replace(b"line", b"LINE") for i in range(5)})
    d2 = compare_members(pub2, reb2, profile="release")
    assert [d["kind"] for d in d2] == ["modified"] * 5
    mods = [d for d in d2 if len(d["hunk"]) == 2000]
    assert [d["path"] for d in mods] == ["m4.txt"]
    assert floor_rule(mods[0]["features"], "modified", hunk_truncated(mods[0]["hunk"])) == "truncated"
    assert all(len(d["hunk"]) < 32000 for d in d2)


# ---------------------------------------------------------------- mentions of a removed path (D-044)

def _named(name, line):
    """Whether the build-file line ``line`` names the removed file ``name``."""
    from rebuild.compare import removed_mentions
    return bool(removed_mentions(name, [("Makefile.am", line)]))


@pytest.mark.parametrize("name,line", [
    ("youdp.c", "uredir_SOURCES  = uredir.c uredir.h youdp.c"),
    ("seqmap.c", "fping_SOURCES = fping.c src/seqmap.c"),           # a "/" before it is fine
    ("seqmap.c", "$(srcdir)/seqmap.c: gen"),
    ("seqmap.c", "see 'seqmap.c', \"seqmap.c\" and (seqmap.c)"),
    ("seqmap.c", "the last one is seqmap.c."),                      # a "." that ends the text
    ("seqmap.c", "seqmap.c,fping.c"),
    ("Makefile", "include Makefile"),
    ("Makefile", "Makefile: Makefile.in"),
    (".gitignore", 'exclude = [".gitignore", ".github/"]'),
    (".github", 'exclude = [".gitignore", ".github/"]'),             # a grouped directory's name
    ("six.py", "py_modules = six.py"),
])
def test_a_name_counts_as_a_whole_file_name_token(name, line):
    assert _named(name, line), (name, line)


@pytest.mark.parametrize("name,line", [
    ("Makefile", "include Makefile.in"),                             # "." and a letter after it
    ("six.py", "recursive-include six.pyc"),
    ("seqmap.c", "seqmap.cc seqmap.c.orig seqmap.c-old seqmap.c_x seqmap.c2"),
    ("seqmap.c", "xseqmap.c .seqmap.c -seqmap.c _seqmap.c 1seqmap.c"),
    ("seqmap.c", "seqmap.h seqmap.o seqmapXc"),                      # the "." is not a wildcard
    ("six.py", 'py_modules = ["six"]'),                              # only the exact file name
    ("six.py", "include *.py"),
    ("README", "readme"),                                            # case counts
])
def test_a_name_inside_a_longer_name_does_not_count(name, line):
    assert not _named(name, line), (name, line)


def test_mentions_format_order_and_cap():
    from rebuild.compare import MENTION_LINE_CHARS, MENTIONS_MAX, removed_mentions
    assert (MENTIONS_MAX, MENTION_LINE_CHARS) == (5, 160)
    texts = [("Makefile.am", "  bin_SOURCES = a.c x.c  \nnothing\nx.c: x.h\n"),
             ("configure.ac", "AC_CONFIG_SRCDIR([x.c])\n")]
    got = removed_mentions("src/x.c", sorted(texts))
    assert got == ["Makefile.am:1: bin_SOURCES = a.c x.c", "Makefile.am:3: x.c: x.h",
                   "configure.ac:1: AC_CONFIG_SRCDIR([x.c])"]
    long = "SRC = " + "a" * 300 + " x.c"
    (one,) = removed_mentions("x.c", [("Makefile", long)])
    assert one == "Makefile:1: " + long[:160]                       # cut to 160, the name beyond it
    six = [("Makefile", "\n".join(["x.c"] * 6))]
    assert removed_mentions("x.c", six) == ["Makefile:%d: x.c" % i for i in range(1, 6)] + ["... and 1 more"]
    five = [("Makefile", "\n".join(["x.c"] * 5))]
    assert removed_mentions("x.c", five) == ["Makefile:%d: x.c" % i for i in range(1, 6)]  # no "more"
    # In order of file path (as build_file_texts sorts them: "M" before "a"), then line number.
    many = sorted([("a.mk", "x.c\nx.c\nx.c\n"), ("Makefile", "\n".join(["x.c"] * 4))])
    assert removed_mentions("x.c", many) == ["Makefile:1: x.c", "Makefile:2: x.c", "Makefile:3: x.c",
                                             "Makefile:4: x.c", "a.mk:1: x.c", "... and 2 more"]
    assert removed_mentions("x.c", [("Makefile", "y.c\n")]) == [] and removed_mentions("/", texts) == []
    # A line break in a member name cannot fake a second entry.
    assert removed_mentions("x.c", [("a\nb/Makefile", "x.c")]) == ["a\\nb/Makefile:1: x.c"]


def test_which_members_are_searched():
    from rebuild.compare import MENTION_FILE_MAX_BYTES, build_file_texts
    assert MENTION_FILE_MAX_BYTES == 1_000_000
    line = b"SOURCES = gone.c\n"
    pub = _tree({"Makefile.am": line, "debian/rules": line, "README": line, "src/notes.txt": line,
                 "nul.mk": b"\x00" + line, "big.mk": line + b"#" * MENTION_FILE_MAX_BYTES,
                 "edge.mk": line + b"#" * (MENTION_FILE_MAX_BYTES - len(line)),
                 "latin.mk": b"\xe9 " + line})
    pub += [_m("p-1/link.mk", "symlink", linkname="Makefile.am"),
            _m("p-1/hard.mk", data=b"", linkname="p-1/Makefile.am")]
    texts = dict(build_file_texts(pub))
    assert sorted(texts) == ["Makefile.am", "debian/rules", "edge.mk", "latin.mk"]
    assert texts["latin.mk"].startswith("� ")                  # invalid UTF-8 read as U+FFFD
    reb = pub + [_m("p-1/gone.c", data=b"int g;\n")]
    (d,) = compare_members(pub, reb, profile="release")
    assert d["path"] == "gone.c" and d["mentions"] == [
        "Makefile.am:1: SOURCES = gone.c", "debian/rules:1: SOURCES = gone.c",
        "edge.mk:1: SOURCES = gone.c", "latin.mk:1: � SOURCES = gone.c"]
    assert compare_members(pub, reb, profile="exact")[0]["mentions"] == d["mentions"]  # both profiles


def test_mentions_only_on_removed_differences_and_only_when_found():
    pub = _tree({"Makefile.am": b"SOURCES = a.c b.c new.c\n", "a.c": b"A\n", "new.c": b"N\n",
                 "MANIFEST.in": b"recursive-include tests *.py\n"})
    reb = _tree({"Makefile.am": b"SOURCES = a.c b.c new.c\n", "a.c": b"a\n", "b.c": b"B\n",
                 "other.c": b"O\n", "tests/t.py": b"t\n", "docs/d.txt": b"d\n",
                 "MANIFEST.in": b"recursive-include tests *.py\n"})
    by = {d["path"]: d for d in compare_members(pub, reb, profile="release")}
    assert {p: d["kind"] for p, d in by.items()} == {"a.c": "modified", "b.c": "removed", "docs/": "removed",
                                                      "new.c": "added", "other.c": "removed",
                                                      "tests/": "removed"}
    assert by["b.c"]["mentions"] == ["Makefile.am:1: SOURCES = a.c b.c new.c"]
    assert by["tests/"]["mentions"] == ["MANIFEST.in:1: recursive-include tests *.py"]
    for p in ("a.c", "new.c", "other.c", "docs/"):                   # named, but not removed; or not named
        assert "mentions" not in by[p], p
    # Paths are those of the published tarball's own top-level directory, even when the rebuild
    # has another one (so no prefix is shared and every path keeps its top directory).
    other_top = [replace(m, name=m.name.replace("p-1", "q-2", 1)) for m in pub]
    gone = [d for d in compare_members(other_top, reb, profile="exact") if d["path"] == "p-1/b.c"]
    assert gone and gone[0]["mentions"] == ["Makefile.am:1: SOURCES = a.c b.c new.c"]


def test_mentions_enter_the_digest_only_when_present(tmp_path):
    from common import schemas
    pub = _tree({"Makefile.am": b"SOURCES = b.c\n"})
    reb = _tree({"Makefile.am": b"SOURCES = b.c\n", "b.c": b"B\n", "c.c": b"C\n"})
    pp, rp = tmp_path / "pub.tar.gz", tmp_path / "reb.tar.gz"
    write_tar_gz(pub, pp)
    write_tar_gz(reb, rp)
    ev = compare(pp, rp, release="r", git_commit="c" * 40, profile="release")
    b, c = ev["differences"]
    assert b["mentions"] == ["Makefile.am:1: SOURCES = b.c"] and "mentions" not in c
    bare = [{k: v for k, v in d.items() if k != "mentions"} for d in ev["differences"]]
    assert evidence_digest([c]) == evidence_digest([dict(c, mentions=[])])     # empty: as absent
    assert ev["evidence_digest"] == evidence_digest(ev["differences"]) != evidence_digest(bare)
    assert evidence_digest([dict(b, mentions=["Makefile.am:2: b.c"])]) != evidence_digest([b])
    back = schemas.evidence_dump(schemas.Evidence.model_validate(ev))
    assert back == ev and "mentions" not in back["differences"][1]


def test_the_quorum_agent_finds_the_same_lines_itself(tmp_path):
    from agents.quorum import verify
    pub_members = _tree({"Makefile.am": b"SOURCES = b.c\n", "debian/install": b"tests usr/share\n"})
    reb = _tree({"Makefile.am": b"SOURCES = b.c\n", "debian/install": b"tests usr/share\n", "b.c": b"B\n",
                 "tests/t.py": b"t\n"})
    pp = tmp_path / "pub.tar.gz"
    write_tar_gz(pub_members, pp)
    pub = verify.Published(sha256_file(pp), pp, read_tar_gz(pp))
    for d in compare_members(read_tar_gz(pp), reb, profile="release"):
        assert verify.published_mentions(pub, d["path"], d["kind"]) == d.get("mentions", []), d["path"]
    assert verify.published_mentions(pub, "tests/", "removed") == ["debian/install:1: tests usr/share"]
    for kind in ("added", "modified", "metadata"):
        assert verify.published_mentions(pub, "b.c", kind) == []


# ---------------------------------------------------------------- D-052: removed build files, the build backend

FLIT = b'[build-system]\nrequires = ["flit_core >=3.2,<4"]\nbuild-backend = "flit_core.buildapi"\n'


def test_the_two_classes_and_the_removed_build_file_hunk_limit():
    from rebuild.compare import always_searched, difference_hunk_limit, hunk_limit, removed_build_file
    assert removed_build_file("setup.cfg", "removed") and removed_build_file("m4/x.m4", "removed")
    assert removed_build_file("debian/rules", "removed")                    # a build directory
    assert not removed_build_file("debian/", "removed")                     # a grouped directory
    assert not removed_build_file("README", "removed")
    for kind in ("added", "modified", "metadata"):
        assert not removed_build_file("setup.cfg", kind)
    assert always_searched("setup.cfg", "removed", "release") and always_searched("a.sh", "metadata", "release")
    for path, kind in (("README", "removed"), ("debian/", "removed"), ("setup.cfg", "modified"),
                       ("setup.cfg", "added")):
        assert not always_searched(path, kind, "release"), (path, kind)
    for path, kind in (("setup.cfg", "removed"), ("a.sh", "metadata")):
        assert not always_searched(path, kind, "exact"), (path, kind)      # release profile only
    assert difference_hunk_limit("setup.cfg", "removed", "release") == hunk_limit("added", "release") == 32000
    assert difference_hunk_limit("README", "removed", "release") == hunk_limit("removed", "release") == 1000
    assert difference_hunk_limit("debian/", "removed", "release") == 1000
    assert difference_hunk_limit("setup.cfg", "removed", "exact") == 4000
    for kind in ("added", "modified", "metadata"):
        assert difference_hunk_limit("setup.cfg", kind, "release") == hunk_limit(kind, "release")


def test_a_removed_build_file_is_shown_in_full_under_the_release_profile():
    cfg = _big(100)   # about 5,000 characters
    pub = _tree({"pyproject.toml": FLIT, "a.py": b"A\n"})
    reb = _tree({"pyproject.toml": FLIT, "a.py": b"A\n", "setup.cfg": cfg, "NOTES.txt": cfg,
                 "debian/rules": cfg})
    by = {d["path"]: d for d in compare_members(pub, reb, profile="release")}
    assert set(by) == {"setup.cfg", "NOTES.txt", "debian/"}
    assert len(by["setup.cfg"]["hunk"]) > 5000 and not hunk_truncated(by["setup.cfg"]["hunk"])
    assert len(by["NOTES.txt"]["hunk"]) == 1000 and hunk_truncated(by["NOTES.txt"]["hunk"])
    assert len(by["debian/"]["hunk"]) < 1000                                  # the grouped list
    exact = {d["path"]: d for d in compare_members(pub, reb, profile="exact")}
    assert len(exact["setup.cfg"]["hunk"]) == 4000 and "build_backend" not in exact["setup.cfg"]
    # The evidence budget still applies afterwards: a hunk that does not fit is cut to 2,000.
    big = _big(700)   # about 35,000 characters, so the file is cut at 32,000
    many = {"m%d.mk" % i: big for i in range(4)}
    by = {d["path"]: d for d in compare_members(pub, _tree(dict(many, **{"pyproject.toml": FLIT, "a.py": b"A\n"})),
                                                  profile="release")}
    assert sorted(len(d["hunk"]) for d in by.values()) == [2000, 32000, 32000, 32000]


def test_build_backend_and_the_empty_mentions_list():
    pub = _tree({"pyproject.toml": FLIT, "a.py": b"A\n", "run.sh": (b"echo\n", 0o755),
                 "tool.sh": (b"t\n", 0o755), "MANIFEST.in": b"include tool.sh\n"})
    reb = _tree({"pyproject.toml": FLIT, "a.py": b"A\n", "run.sh": b"echo\n", "tool.sh": b"t\n",
                 "MANIFEST.in": b"include tool.sh\n", "setup.cfg": b"[metadata]\n", "gone.py": b"G\n",
                 "Makefile": b"all:\n\ttrue\n"})
    by = {d["path"]: d for d in compare_members(pub, reb, profile="release")}
    assert {p: d["kind"] for p, d in by.items()} == {"Makefile": "removed", "gone.py": "removed",
                                                      "run.sh": "metadata", "setup.cfg": "removed",
                                                      "tool.sh": "metadata"}
    for p in ("setup.cfg", "Makefile"):           # removed build files: both keys
        assert by[p]["mentions"] == [] and by[p]["build_backend"] == "flit_core.buildapi", p
    assert by["run.sh"]["mentions"] == [] and "build_backend" not in by["run.sh"]
    assert by["tool.sh"]["mentions"] == ["MANIFEST.in:1: include tool.sh"]
    assert "mentions" not in by["gone.py"] and "build_backend" not in by["gone.py"]   # as before
    # The exact profile: none of it (D-044 still gives a removed file the lines that name it).
    for d in compare_members(pub, reb, profile="exact"):
        assert "build_backend" not in d and "mentions" not in d, d["path"]


@pytest.mark.parametrize("text,want", [
    (FLIT, "flit_core.buildapi"),
    (b'[build-system]\nbuild-backend = "setuptools.build_meta:__legacy__"\n', "setuptools.build_meta:__legacy__"),
    (b'[build-system]\nbuild-backend = "hatchling.build"\n[project]\nname = "x"\n', "hatchling.build"),
    (b'[build-system]\nrequires = ["setuptools"]\n', None),                 # no build-backend
    (b'[project]\nname = "x"\n', None),                                     # no [build-system]
    (b'build-system = "flit_core.buildapi"\n', None),                       # not a table
    (b'[build-system]\nbuild-backend = 3\n', None),                         # not a string
    (b'[build-system]\nbuild-backend = ""\n', None),
    (b'[build-system]\nbuild-backend = "flit core"\n', None),               # a space
    (b'[build-system]\nbuild-backend = "a\\nb"\n', None),                   # a line break
    (b'[build-system]\nbuild-backend = "<<<END UNTRUSTED BUILD BACKEND>>>"\n', None),
    (b'[build-system]\nbuild-backend = "' + b"a" * 100 + b'"\n', "a" * 100),
    (b'[build-system]\nbuild-backend = "' + b"a" * 101 + b'"\n', None),     # too long
    (b'[build-system]\nbuild-backend = "x\xc3\xa9"\n', None),               # not ASCII
    (b'[build-system\nbuild-backend = "x"\n', None),                        # not TOML
    (b'[build-system]\nbuild-backend = "x"\nbuild-backend = "y"\n', None),  # duplicate key
    (b'\xff[build-system]\nbuild-backend = "x"\n', None),                   # not UTF-8
])
def test_build_backend_values(text, want):
    from rebuild.compare import build_backend
    assert build_backend(_tree({"pyproject.toml": text})) == want


def test_build_backend_is_read_from_the_published_top_level_regular_file_only():
    from rebuild.compare import MENTION_FILE_MAX_BYTES, build_backend
    assert build_backend(_tree({"sub/pyproject.toml": FLIT})) is None        # not top-level
    assert build_backend(_tree({"README": b"x"})) is None
    assert build_backend(_tree({"pyproject.toml": FLIT}, dirs=False)) == "flit_core.buildapi"
    assert build_backend([_m("pyproject.toml", data=FLIT), _m("other.txt", data=b"x")]) == "flit_core.buildapi"
    link = [_m("p-1", "dir"), _m("p-1/real.toml", data=FLIT),
            _m("p-1/pyproject.toml", "symlink", linkname="real.toml")]
    assert build_backend(link) is None
    hard = [_m("p-1", "dir"), _m("p-1/pyproject.toml", data=FLIT, linkname="p-1/real.toml")]
    assert build_backend(hard) is None
    pad = FLIT + b"#" * (MENTION_FILE_MAX_BYTES - len(FLIT))
    assert build_backend(_tree({"pyproject.toml": pad})) == "flit_core.buildapi"
    assert build_backend(_tree({"pyproject.toml": pad + b"#"})) is None    # over the size limit
    # The last entry of a name wins, as in the comparison.
    twice = _tree({"pyproject.toml": b'[project]\nname = "x"\n'}) + [_m("p-1/pyproject.toml", data=FLIT)]
    assert build_backend(twice) == "flit_core.buildapi"
    # Only the published side counts: a backend in the rebuild alone is not reported.
    reb = _tree({"pyproject.toml": FLIT, "setup.cfg": b"[metadata]\n"})
    pub = _tree({"pyproject.toml": b'[project]\nname = "x"\n'})
    (cfg,) = [d for d in compare_members(pub, reb, profile="release") if d["path"] == "setup.cfg"]
    assert "build_backend" not in cfg and cfg["mentions"] == []


def test_the_d052_keys_in_the_digest_and_the_schema(tmp_path):
    from common import schemas
    pub = _tree({"pyproject.toml": FLIT, "run.sh": (b"echo\n", 0o755)})
    reb = _tree({"pyproject.toml": FLIT, "run.sh": b"echo\n", "setup.cfg": b"[metadata]\n"})
    pp, rp = tmp_path / "pub.tar.gz", tmp_path / "reb.tar.gz"
    write_tar_gz(pub, pp)
    write_tar_gz(reb, rp)
    ev = compare(pp, rp, release="r", git_commit="c" * 40, profile="release")
    sh, cfg = ev["differences"]
    assert (sh["path"], sh["mentions"]) == ("run.sh", [])
    assert (cfg["path"], cfg["mentions"], cfg["build_backend"]) == ("setup.cfg", [], "flit_core.buildapi")
    bare = [{k: v for k, v in d.items() if k not in ("mentions", "build_backend")} for d in ev["differences"]]
    no_backend = [{k: v for k, v in d.items() if k != "build_backend"} for d in ev["differences"]]
    # An empty list adds nothing; a build backend does, so a false or missing one shows.
    assert evidence_digest(no_backend) == evidence_digest(bare)
    assert ev["evidence_digest"] == evidence_digest(ev["differences"]) != evidence_digest(bare)
    assert evidence_digest([dict(cfg, build_backend="evil.backend")]) != evidence_digest([cfg])
    assert evidence_digest([dict(cfg, build_backend=None)]) == evidence_digest(no_backend[1:])
    # The digest of a row with lines and a backend differs from one with either alone.
    both = dict(cfg, mentions=["pyproject.toml:1: setup.cfg"])
    assert len({evidence_digest([both]), evidence_digest([dict(both, build_backend=None)]),
                evidence_digest([cfg])}) == 3
    back = schemas.evidence_dump(schemas.Evidence.model_validate(ev))
    assert back == ev and back["differences"][0]["mentions"] == [] and "build_backend" not in back["differences"][0]
    # Evidence without the keys is dumped without them, as before.
    plain = dict(ev, differences=bare, evidence_digest=evidence_digest(bare))
    assert schemas.evidence_dump(schemas.Evidence.model_validate(plain)) == plain


def test_the_quorum_agent_computes_the_d052_facts_itself(tmp_path, monkeypatch):
    from agents.quorum import verify
    pub_members = _tree({"pyproject.toml": FLIT + b'[tool.flit.sdist]\ninclude = ["tool.sh"]\n',
                         "run.sh": (b"echo\n", 0o755), "tool.sh": (b"t\n", 0o755)})
    reb = _tree({"pyproject.toml": FLIT + b'[tool.flit.sdist]\ninclude = ["tool.sh"]\n',
                 "run.sh": b"echo\n", "tool.sh": b"t\n", "setup.cfg": b"[metadata]\n", "gone.py": b"G\n"})
    pp = tmp_path / "pub.tar.gz"
    write_tar_gz(pub_members, pp)
    pub = verify.Published(sha256_file(pp), pp, read_tar_gz(pp))
    for profile in ("release", "exact"):
        monkeypatch.setenv("RQ_COMPARE_PROFILE", profile)
        diffs = compare_members(read_tar_gz(pp), reb, profile=profile)
        if profile == "release":
            assert {d["path"] for d in diffs} == {"run.sh", "tool.sh", "setup.cfg", "gone.py"}
        for d in diffs:
            want = {k: d[k] for k in ("mentions", "build_backend") if k in d}
            assert verify.published_facts(pub, d["path"], d["kind"]) == want, (profile, d["path"])
    monkeypatch.setenv("RQ_COMPARE_PROFILE", "release")
    assert verify.published_facts(pub, "setup.cfg", "removed") == {"mentions": [], "build_backend": "flit_core.buildapi"}
    assert verify.published_facts(pub, "tool.sh", "metadata") == {
        "mentions": ['pyproject.toml:5: include = ["tool.sh"]']}
    assert verify.published_facts(pub, "gone.py", "removed") == {}
    assert verify.published_facts(pub, "x/", "removed") == {}
    assert verify.published_facts(pub, "pyproject.toml", "modified") == {}


def test_the_comparison_command_prints_the_d052_keys(tmp_path, capsys):
    from rebuild import compare as cmp
    pp, rp = tmp_path / "pub.tar.gz", tmp_path / "reb.tar.gz"
    write_tar_gz(_tree({"pyproject.toml": FLIT}), pp)
    write_tar_gz(_tree({"pyproject.toml": FLIT, "setup.cfg": b"[metadata]\n"}), rp)
    for profile, want in (("release", {"mentions": [], "build_backend": "flit_core.buildapi"}), ("exact", {})):
        assert cmp.main([str(pp), str(rp), "--release", "r", "--commit", "c" * 40, "--profile", profile]) == 0
        (d,) = json.loads(capsys.readouterr().out)["differences"]
        assert {k: d[k] for k in ("mentions", "build_backend") if k in d} == want, profile
