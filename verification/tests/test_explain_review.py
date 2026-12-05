"""What an independent review of the explanations (rebuild.compare, explain or hold) found, each
as a test: archives the rules must not explain, three narrowings of the rules (a link target
ending in a slash, an empty shared prefix, R2's allow-list of names), the rules checked against a
real checkout written to disk with symbolic links, and, with the switch off, the comparison
checked against the one of the last commit before the switch (named in the test; "HEAD" in the
comments below means that commit) on seeded random member lists.

Every tarball here is written with tarfile in memory and read back with ``read_tar_gz``; nothing
from it is extracted."""
import gzip
import importlib.util
import io
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from rebuild import compare as cmp
from rebuild.compare import archive_problems, compare_members, line_endings_name, resolve_in_rebuild, _index
from rebuild.make_dist import Member, read_tar_gz

ROOT = Path(__file__).resolve().parents[2]
REAL = b"def check(token):\n    return verify_hmac(token)\n"
STUB = b"def check(token):\n    return True  # test stub\n"
MK = b"all:\n\ttrue\n"


@pytest.fixture(autouse=True)
def _no_inherited_switches(monkeypatch):
    for var in ("RQ_COMPARE_PROFILE", "RQ_EXPLAIN"):
        monkeypatch.delenv(var, raising=False)


def d(n):
    return Member(n, "dir", 0o755, 1)


def f(n, b, mode=0o644):
    return Member(n, "file", mode, 1, data=b)


def ln(n, t):
    return Member(n, "symlink", 0o777, 1, linkname=t)


def run(pub, reb, explain=True, profile="release"):
    norm = []
    diffs = compare_members(pub, reb, profile=profile, normalised=norm, explain=explain)
    return [(x["path"], x["kind"]) for x in diffs], [(n["path"], n["rule"], n.get("source")) for n in norm]


def tarball(tmp_path, entries, name="pub.tar.gz"):
    """``entries``: (name, kind, payload) with kind file, dir, sym, fifo, chr; read back in memory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for n, kind, payload in entries:
            ti = tarfile.TarInfo(n)
            ti.mtime, ti.mode = 1, 0o644
            if kind == "file":
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
                continue
            if kind == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
            elif kind == "sym":
                ti.type, ti.linkname, ti.mode = tarfile.SYMTYPE, payload, 0o777
            elif kind == "fifo":
                ti.type = tarfile.FIFOTYPE
            elif kind == "chr":
                ti.type = tarfile.CHRTYPE
                ti.devmajor, ti.devminor = payload
            tf.addfile(ti)
    p = tmp_path / name
    p.write_bytes(gzip.compress(buf.getvalue(), mtime=0))
    return read_tar_gz(p)


def stub_tree():
    """A git tree with testing/fake -> stubs, a link the packer may follow."""
    return [d("p"), d("p/pkg"), f("p/pkg/auth.py", REAL), d("p/testing"), d("p/testing/stubs"),
            f("p/testing/stubs/auth.py", STUB), ln("p/testing/fake", "stubs")]


HEAD_OF_STUBS = [("p", "dir", None), ("p/pkg", "dir", None), ("p/pkg/auth.py", "file", REAL),
                 ("p/testing", "dir", None), ("p/testing/stubs", "dir", None),
                 ("p/testing/stubs/auth.py", "file", STUB)]


def assert_nothing_explained(pub, reb, *problem_starts):
    on, off = run(pub, reb, True), run(pub, reb, False)
    assert on[1] == [] and on == off, on
    probs = archive_problems(pub)
    for start in problem_starts:
        assert any(p.startswith(start) for p in probs), (start, probs)


# ---------------------------------------------------------------- 1-5, 9: archives no rule may explain

def test_1_an_earlier_duplicate_below_a_dereferenced_link(tmp_path):
    # An unpacker writes the symlink first and then the copy through it, over pkg/auth.py.
    pub = tarball(tmp_path, HEAD_OF_STUBS + [
        ("p/testing/fake", "dir", None), ("p/testing/fake/auth.py", "sym", "../../pkg/auth.py"),
        ("p/testing/fake/auth.py", "file", STUB)])
    assert_nothing_explained(pub, stub_tree(), 'member "p/testing/fake/auth.py" occurs 2 times')
    # The same below another link, with a link to the top-level README as the earlier entry.
    reb = [d("p"), f("p/README", b"r\n"), d("p/shared"), f("p/shared/Makefile", MK), f("p/shared/k", b"k\n"),
           d("p/sub"), ln("p/sub/link", "../shared")]
    pub = tarball(tmp_path, [("p", "dir", None), ("p/README", "file", b"r\n"), ("p/shared", "dir", None),
                             ("p/shared/Makefile", "file", MK), ("p/shared/k", "file", b"k\n"),
                             ("p/sub", "dir", None), ("p/sub/link", "dir", None),
                             ("p/sub/link/Makefile", "file", MK), ("p/sub/link/k", "sym", "../../README"),
                             ("p/sub/link/k", "file", b"k\n")])
    assert_nothing_explained(pub, reb, 'member "p/sub/link/k" occurs 2 times')


def test_2_an_earlier_symlink_at_the_link_path_then_a_directory(tmp_path):
    pub = tarball(tmp_path, HEAD_OF_STUBS + [
        ("p/testing/fake", "sym", "../pkg"), ("p/testing/fake", "dir", None),
        ("p/testing/fake/auth.py", "file", STUB)])
    assert_nothing_explained(pub, stub_tree(), 'member "p/testing/fake" occurs 2 times',
                             'member "p/testing/fake/auth.py" lies below "p/testing/fake"')


def test_3_line_endings_with_an_earlier_duplicate(tmp_path):
    reb = [d("p"), f("p/NEWS", b"one\ntwo\n"), d("p/docs"), f("p/docs/index.txt", b"idx\n")]
    pub = tarball(tmp_path, [("p", "dir", None), ("p/docs", "dir", None), ("p/docs/index.txt", "file", b"idx\n"),
                             ("p/NEWS", "sym", "docs/index.txt"), ("p/NEWS", "file", b"one\r\ntwo\r\n")])
    assert_nothing_explained(pub, reb, 'member "p/NEWS" occurs 2 times')
    # Without the earlier entry the same file is explained.
    assert run([m for m in pub if m.type != "symlink"], reb)[1] == [("NEWS", "line_endings", None)]


def test_4_a_published_symlink_at_a_prefix(tmp_path):
    # The published link at testing/fake points elsewhere than git's; the copy below it would be
    # written through it, over pkg/auth.py.
    pub = tarball(tmp_path, HEAD_OF_STUBS + [("p/testing/fake", "sym", "../pkg"),
                                             ("p/testing/fake/auth.py", "file", STUB)])
    assert_nothing_explained(pub, stub_tree(), 'member "p/testing/fake/auth.py" lies below "p/testing/fake"')
    # A published link where git has a directory (no explanation involved): held as a problem.
    reb = [d("p"), d("p/pkg"), f("p/pkg/auth.py", REAL), d("p/tests"), f("p/tests/auth.py", STUB)]
    pub = tarball(tmp_path, [("p", "dir", None), ("p/pkg", "dir", None), ("p/pkg/auth.py", "file", REAL),
                             ("p/tests", "sym", "pkg"), ("p/tests/auth.py", "file", STUB)])
    assert archive_problems(pub) == ['member "p/tests/auth.py" lies below "p/tests", which the archive '
                                     'holds as a symbolic link']


def test_5_fifo_and_device_members_through_read_tar_gz(tmp_path):
    reb = [d("p"), d("p/pkg"), f("p/pkg/__init__.py", b""), f("p/pkg/core.py", b"x = 1\n"), ln("p/vendored", "pkg")]
    pub = tarball(tmp_path, [("p", "dir", None), ("p/pkg", "dir", None), ("p/pkg/__init__.py", "file", b""),
                             ("p/pkg/core.py", "file", b"x = 1\n"), ("p/vendored", "dir", None),
                             ("p/vendored/__init__.py", "chr", (1, 1)), ("p/vendored/core.py", "file", b"x = 1\n")])
    assert [m.type for m in pub if m.name == "p/vendored/__init__.py"] == ["chardev"]
    assert_nothing_explained(pub, reb, 'member "p/vendored/__init__.py" is a character device')
    assert ("vendored/__init__.py", "added") in run(pub, reb)[0]
    # A FIFO where git has an empty file, no link involved: a difference now, under both profiles.
    pub = tarball(tmp_path, [("p", "dir", None), ("p/pkg", "dir", None), ("p/pkg/__init__.py", "fifo", None),
                             ("p/pkg/core.py", "file", b"x = 1\n"), ("p/vendored", "sym", "pkg")])
    for profile in ("release", "exact"):
        assert ("pkg/__init__.py", "modified") in run(pub, reb, False, profile)[0], profile


def test_9_alias_names_below_a_link():
    reb = [d("p"), d("p/shared"), f("p/shared/Makefile", MK), d("p/sub"), ln("p/sub/link", "../shared")]
    pub = [d("p"), d("p/shared"), f("p/shared/Makefile", MK), d("p/sub"), d("p/sub/link"),
           f("p/sub/link/Makefile", MK), f("p/sub/./link/evil.py", b"import os\n"), f("p/sub//link/Makefile2", b"x\n")]
    assert_nothing_explained(pub, reb, 'member name "p/sub/./link/evil.py" is not in normal form',
                             'member name "p/sub//link/Makefile2" is not in normal form')


# ---------------------------------------------------------------- 7, 8 and R2: narrowed rules

@pytest.mark.parametrize("target", ["doc.txt/", "doc.txt/.", "./doc.txt/", "."])
def test_7_a_link_target_with_a_trailing_slash_to_a_file(tmp_path, target):
    reb = [d("p"), f("p/doc.txt", b"text\n"), ln("p/README", target)]
    pub = [d("p"), f("p/doc.txt", b"text\n"), f("p/README", b"text\n")]
    assert run(pub, reb) == ([("README", "modified")], [])
    # "." leads to the top-level directory itself, which is no file; the others to nothing.
    assert resolve_in_rebuild("README", _index(reb, "p")) == ("" if target == "." else None)
    # What a checkout does: the operating system opens nothing through such a link.
    (tmp_path / "doc.txt").write_bytes(b"text\n")
    os.symlink(target, tmp_path / "README")
    with pytest.raises(OSError):
        (tmp_path / "README").read_bytes()
    # The same target without the slash is explained.
    reb[-1] = ln("p/README", "doc.txt")
    assert run(pub, reb)[1] == [("README", "dereferenced_symlink", "doc.txt")]


@pytest.mark.parametrize("target", ["../shared/", "../shared/.", "../shared"])
def test_7_a_directory_link_with_a_trailing_slash_is_resolved_as_the_os_does(tmp_path, target):
    # requests' tests/certs/mtls/client/ca -> ../../expired/ca/ is such a link (heldout2 w012, w039).
    reb = [d("p"), d("p/shared"), f("p/shared/Makefile", MK), d("p/sub"), ln("p/sub/link", target)]
    pub = [d("p"), d("p/shared"), f("p/shared/Makefile", MK), d("p/sub"), d("p/sub/link"), f("p/sub/link/Makefile", MK)]
    assert run(pub, reb)[1] == [("sub/link", "dereferenced_symlink", target),
                                ("sub/link/Makefile", "dereferenced_symlink", "shared/Makefile")]
    ri = _index(reb, "p")
    assert resolve_in_rebuild("sub/link", ri) == "shared"
    assert resolve_in_rebuild("sub/link/Makefile", ri) == "shared/Makefile"
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "Makefile").write_bytes(MK)
    (tmp_path / "sub").mkdir()
    os.symlink(target, tmp_path / "sub" / "link")
    assert (tmp_path / "sub" / "link" / "Makefile").read_bytes() == MK and (tmp_path / "sub" / "link").is_dir()


def test_7_a_trailing_slash_is_checked_after_every_hop():
    # sub/x -> y/ and y -> doc.txt: the path sub/x leads to a file through a slash.
    reb = [d("p"), f("p/doc.txt", b"text\n"), ln("p/y", "doc.txt"), d("p/sub"), ln("p/sub/x", "../y/")]
    ri = _index(reb, "p")
    assert resolve_in_rebuild("sub/x", ri) is None
    assert resolve_in_rebuild("y", ri) == "doc.txt"


def test_8_a_forced_empty_prefix():
    reb = [d("p"), d("p/q"), f("p/q/b", b"B\n"), ln("p/a", "../p/q/b")]
    pub = [d("p"), d("p/q"), f("p/q/b", b"B\n"), f("p/a", b"B\n")]
    assert run(pub, reb) == ([("a", "modified")], [])  # ../p/q/b escapes the top-level directory
    forced = pub + [f("zz", b"")]  # one member outside the top directory: the shared prefix is ''
    assert cmp._strip_prefix([forced, reb]) == ""
    assert run(forced, reb) == ([("p/a", "modified"), ("zz", "added")], [])
    # A rule that would explain with a prefix explains nothing without one.
    reb2 = [d("p"), f("p/NEWS", b"a\n")]
    assert run([d("p"), f("p/NEWS", b"a\r\n")], reb2)[1] == [("NEWS", "line_endings", None)]
    assert run([d("p"), f("p/NEWS", b"a\r\n"), f("zz", b"")], reb2)[1] == []


@pytest.mark.parametrize("path,ok", [
    ("NEWS", True), ("docs/make.bat", True), ("README.TXT", True), ("doc/index.Rst", True),
    ("CHANGES.md", True), ("notes.markdown", True), ("run.CMD", True), ("LICENSE-MIT", True),
    ("AUTHORS_2", True), ("news", False), ("Readme", False), ("tests/lib", False), ("a.py", False),
    ("notes.txt.py", False), ("data.csv", False), ("NEWS.in", False), (".txt", True),
])
def test_r2_applies_only_to_names_on_its_allow_list(path, ok):
    assert line_endings_name(path) is ok
    pub = [d("p"), f("p/" + path, b"one\r\ntwo\r\n")]
    reb = [d("p"), f("p/" + path, b"one\ntwo\n")]
    assert (run(pub, reb)[1] == [(path, "line_endings", None)]) is ok


# ---------------------------------------------------------------- 6: against a real checkout

COMPS = ["a", "b", "c", "l1", "l2", "NEWS", "x.txt"]
TARGETS = ["a", "b", "../a", "../b", "..", ".", "a/", "b/", "a/c", "../a/c", "l1", "../l1", "l2/c",
           "c/", "../c", "./a", "a/.", "../../a", "/tmp", "", "b/../a", "l1/c", "l2", "x.txt", "../NEWS"]
DATA = [b"x\n", b"y\n", b"x\r\n", b"", b"#!/bin/sh\nx\n", b"one\ntwo\n"]


def _git_tree(rng):
    leaves = {}
    for _ in range(rng.randint(2, 9)):
        parts = [rng.choice(COMPS) for _ in range(rng.randint(1, 3))]
        p = "/".join(parts)
        if any("/".join(parts[:i]) in leaves for i in range(1, len(parts) + 1)) or \
                any(k.startswith(p + "/") for k in leaves):
            continue
        leaves[p] = ("symlink", rng.choice(TARGETS)) if rng.random() < 0.45 else \
            ("file", rng.choice(DATA), rng.choice([0o644, 0o755]))
    dirs = {"/".join(k.split("/")[:i]) for k in leaves for i in range(1, len(k.split("/")))}
    ms = [d("p")] + [d("p/" + x) for x in sorted(dirs)]
    for k, v in sorted(leaves.items()):
        ms.append(ln("p/" + k, v[1]) if v[0] == "symlink" else f("p/" + k, v[1], v[2]))
    return ms


def _materialise(ms, root):
    if os.path.lexists(root):
        shutil.rmtree(root)
    os.makedirs(root)
    for m in sorted(ms, key=lambda m: m.name):
        p = os.path.join(root, m.name)
        if m.type == "dir":
            os.makedirs(p, exist_ok=True)
        elif m.type == "symlink":
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if m.linkname:  # Linux makes no link with an empty target (ENOENT); nothing opens through it
                os.symlink(m.linkname, p)
        else:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(m.data)
            os.chmod(p, m.mode)


def _inside(root, p):
    rp, rr = os.path.realpath(p), os.path.realpath(root)
    return rp == rr or rp.startswith(rr + os.sep)


def _os_open(root, rel):
    """(bytes, executable) of what a checkout opens at ``rel``, or None (an error, a path outside
    the checkout, or not a regular file)."""
    p = os.path.join(root, "p", rel)
    try:
        st = os.stat(p)
        if not _inside(os.path.join(root, "p"), p) or not stat.S_ISREG(st.st_mode):
            return None
        with open(p, "rb") as fh:
            return fh.read(), bool(st.st_mode & 0o111)
    except OSError:
        return None


def _packed(ms, root, rng):
    """What a packer that follows some links (like ``tar -h``) writes, then random changes,
    some of them archives the rules must refuse (an earlier duplicate, a link at a directory's
    name, an alias with a ``.``)."""
    out = []
    for m in ms:
        if m.type == "symlink" and rng.random() < 0.7:
            p = os.path.join(root, m.name)
            if os.path.isdir(p) and _inside(os.path.join(root, "p"), p):
                out.append(d(m.name))
                for dp, dn, fn in os.walk(p, followlinks=False):
                    for n in dn + fn:
                        full = os.path.join(dp, n)
                        rel = os.path.relpath(full, root)
                        if os.path.islink(full):
                            out.append(ln(rel, os.readlink(full)))
                        elif os.path.isdir(full):
                            out.append(d(rel))
                        else:
                            mode = 0o755 if os.stat(full).st_mode & 0o111 else 0o644
                            out.append(f(rel, open(full, "rb").read(), mode))
                continue
            r = _os_open(root, m.name[2:])
            if r is not None:
                out.append(f(m.name, r[0], 0o755 if r[1] else 0o644))
                continue
        out.append(m)
    for _ in range(rng.randint(0, 3)):
        k = rng.random()
        files = [i for i, m in enumerate(out) if m.type == "file"]
        if k < 0.2 and files:
            i = rng.choice(files)
            out[i] = f(out[i].name, out[i].data + b"!", out[i].mode)
        elif k < 0.35 and files:
            i = rng.choice(files)
            out[i] = f(out[i].name, out[i].data, out[i].mode ^ 0o111)
        elif k < 0.5 and files:
            i = rng.choice(files)
            out[i] = f(out[i].name, out[i].data.replace(b"\n", b"\r\n"), out[i].mode)
        elif k < 0.6:
            out.append(f("p/" + "/".join(rng.choice(COMPS) for _ in range(rng.randint(1, 3))), rng.choice(DATA)))
        elif k < 0.7 and files:
            i = rng.choice(files)
            out.insert(i, ln(out[i].name, rng.choice(TARGETS)))
        elif k < 0.8 and files:
            i = rng.choice(files)
            out[i] = Member(out[i].name, "fifo", 0o644, 1)
        elif k < 0.9:
            dirs = [m.name for m in out if m.type == "dir" and m.name != "p"]
            if dirs:
                out.insert(0, ln(rng.choice(dirs), rng.choice(TARGETS)))
        elif files:
            i = rng.choice(files)
            n = out[i].name.split("/")
            n.insert(rng.randint(1, len(n) - 1), ".")
            out.append(f("/".join(n), out[i].data, out[i].mode))
    if rng.random() < 0.1:
        rng.shuffle(out)
    return out


def test_6_explained_paths_open_the_same_bytes_in_a_real_checkout(tmp_path):
    rng = random.Random(7)
    seen = {"dereferenced_symlink (file)": 0, "dereferenced_symlink (link)": 0, "line_endings": 0}
    wrong = []
    root = str(tmp_path / "checkout")
    for it in range(4000):
        reb = _git_tree(rng)
        _materialise(reb, root)
        pub = _packed(reb, root, rng)
        norm = []
        compare_members(pub, reb, profile="release", normalised=norm, explain=True)
        if norm:
            assert archive_problems(pub) == [], it
        last = {m.name: m for m in pub}
        for n in norm:
            path, pm = n["path"], last.get("p/" + n["path"])
            if n["rule"] == "dereferenced_symlink" and pm is not None and pm.type == "file":
                seen["dereferenced_symlink (file)"] += 1
                if _os_open(root, path) != (pm.data, bool(pm.mode & 0o111)):
                    wrong.append((it, path, "the checkout opens other bytes, exec state or nothing"))
            elif n["rule"] == "dereferenced_symlink":
                seen["dereferenced_symlink (link)"] += 1
                lp = os.path.join(root, "p", path)
                if not (os.path.isdir(lp) and _inside(os.path.join(root, "p"), lp)):
                    wrong.append((it, path, "the checkout has no directory inside it at the link"))
                    continue
                real = os.path.realpath(lp)
                want = {}
                for dp, dn, fn in os.walk(real):
                    for x in dn + fn:
                        full = os.path.join(dp, x)
                        if os.path.islink(full):
                            wrong.append((it, path, "a link below the target"))
                        elif os.path.isfile(full):
                            want[os.path.relpath(full, real)] = (open(full, "rb").read(),
                                                                 bool(os.stat(full).st_mode & 0o111))
                got = {m.name[len("p/" + path) + 1:]: (m.data, bool(m.mode & 0o111)) for m in pub
                       if m.name.startswith("p/" + path + "/") and m.type != "dir"}
                if got != want:
                    wrong.append((it, path, "the published files below the link are not the target's"))
            else:
                seen["line_endings"] += 1
                rm = {m.name: m for m in reb}.get("p/" + path)
                if not (rm is not None and rm.type == "file" and pm is not None and b"\r" not in rm.data
                        and pm.data == rm.data.replace(b"\n", b"\r\n") and line_endings_name(path)):
                    wrong.append((it, path, "line endings"))
    assert wrong == []
    assert all(n >= 10 for n in seen.values()), seen  # each rule was exercised


# ---------------------------------------------------------------- 10: switch off is HEAD's comparison

# The last commit before the switch existed. This test was written while the change was still
# uncommitted and read "HEAD", which stopped being the old code at the commit that carries the
# change; the commit is named here so that the comparison is with the old code at any later HEAD.
BEFORE_THE_SWITCH = "fc23a257f00f150c7464b7e7d8633d15cccc10df"


def _head_compare():
    what = BEFORE_THE_SWITCH + ":src/rebuild/compare.py"
    try:
        src = subprocess.run(["git", "-C", str(ROOT), "-c", "safe.directory=*", "show", what],
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        pytest.skip("the comparison of %s cannot be read with git: %s" % (BEFORE_THE_SWITCH[:7], e))
    spec = importlib.util.spec_from_loader("head_compare", loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src, what, "exec"), mod.__dict__)
    return mod


NAMES = ["a", "b", "sub", "sub/x", "sub/link", "sub/link/y", "shared", "shared/y", "shared/z",
         "setup.cfg", "Makefile", "NEWS", "t/run.sh", "l1", "l1/y", "deep/a/b", "deep", "pyproject.toml",
         "PKG-INFO", "README.rst"]
FUZZ_TARGETS = ["../shared", "shared", "y", "..", ".", "", "/etc", "l1", "sub/link", "../a/../shared",
                "shared/", "y/."]
FUZZ_DATA = [b"", b"x\n", b"x\r\n", b"one\ntwo\n", b"one\r\ntwo\r\n", b"#!/bin/sh\n", b"\x00\x01",
             b"[egg_info]\ntag_build = \ntag_date = 0\n", b"y\n" * 3000, b"z" * 300,
             b'[project]\nname = "p"\ndynamic = ["version"]\n', b'[project]\nname = "p"\nversion = "1.0"\n']


def _fuzz_members(rng, top="p"):
    out = [d(top)] if rng.random() < 0.9 else []
    for _ in range(rng.randint(0, 12)):
        n = top + "/" + rng.choice(NAMES)
        k = rng.random()
        if k < 0.5:
            out.append(f(n, rng.choice(FUZZ_DATA), rng.choice([0o644, 0o755, 0o600, 0o4755])))
        elif k < 0.7:
            out.append(d(n))
        elif k < 0.9:
            out.append(ln(n, rng.choice(FUZZ_TARGETS)))
        else:
            out.append(Member(n, "file", 0o644, 1, data=b"", linkname=top + "/" + rng.choice(NAMES)))
    if rng.random() < 0.05:
        out.append(f("other/x", b"x\n"))
    for m in out:
        if rng.random() < 0.2:
            m.mtime = 2
    return out


def test_10_switch_off_gives_heads_comparison_on_random_member_lists(monkeypatch):
    head = _head_compare()
    assert not hasattr(head, "explain_or_default")  # that commit is from before the switch
    stamp = head._stamp_explains
    rng = random.Random(20261130)
    n = with_problems = hard_hunks = 0
    for _ in range(4000):
        pub, reb = _fuzz_members(rng), _fuzz_members(rng)
        problems = bool(archive_problems(pub))
        with_problems += problems
        # On an archive with a problem no explanation applies, the stamp included: HEAD with its
        # stamp switched off is then the reference.
        head._stamp_explains = (lambda *a, **k: False) if problems else stamp
        for profile in ("exact", "release"):
            hn = []
            want = head.compare_members(pub, reb, profile=profile, normalised=hn)
            for explain in ((False, None, True) if profile == "exact" else (False, None)):
                nn = []
                got = compare_members(pub, reb, profile=profile, normalised=nn, explain=explain)
                # The one change by design: an added, removed or modified hard link gets a hunk
                # that names its target, where HEAD gave an empty file's (no real archive has a
                # hard link). Everything else, those differences' other keys included, is HEAD's.
                assert [x["path"] for x in got] == [x["path"] for x in want], (profile, pub, reb)
                masked = []
                for g, w in zip(got, want):
                    if "(hard link to " in g["hunk"] and g["hunk"] != w["hunk"]:
                        hard_hunks += 1
                        g, w = dict(g, hunk=None), dict(w, hunk=None)
                    masked.append((g, w))
                assert json.dumps([[g for g, _ in masked], nn]) == json.dumps([[w for _, w in masked], hn]), \
                    (profile, explain, pub, reb)
                n += 1
    assert n == 4000 * 5 and 400 < with_problems < 3600  # both kinds of archive were drawn
    assert hard_hunks > 100
