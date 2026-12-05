"""The autoreconf recipe (docs/decisions.md D-043): the toolchain pins, the fetcher's unpacking,
when the recipe applies, and (only where `make fetch-real` has unpacked the toolchains and GNU
m4, perl and a sandbox are found) the regenerated rebuilds of the six autotools releases.

Tests above the last section run offline and never run autoreconf. Tests in the last section
run it only through make_dist or autoreconf.regenerate, that is on pinned git checkouts inside
the sandbox, and skip cleanly where the recipe cannot run.
"""
import gzip
import hashlib
import io
import json
import lzma
import os
import re
import socket
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

from common import config
from rebuild import autoreconf
from rebuild import make_dist as make_dist_mod
from rebuild.make_dist import make_dist, read_tar_gz, recipe, release_prefix, sha256_file, write_tar_gz
from testset import fetch_real, real_cases, toolchains
from testset.fetch_real import FetchError

ROOT = Path(__file__).resolve().parents[2]
REAL_ART = ROOT / "output" / "artifacts" / "real"
PINNED = {("uredir", "3.0"): "autotools-ubuntu-16.04", ("uredir", "3.1"): "autotools-ubuntu-16.04",
          ("uredir", "3.2"): "autotools-ubuntu-18.04", ("uredir", "3.3"): "autotools-ubuntu-18.04",
          ("fping", "5.1"): "autotools-ubuntu-22.04", ("fping", "5.2"): "autotools-ubuntu-22.04"}
# make_dist's tracked-files rebuild of the six releases before D-043; RQ_REGENERATE=0 gives it.
TRACKED_SHA256 = {
    ("uredir", "3.0"): "82c19c4301afbc587b598ae93885ebf0d7f3aa76ba07b800b19544b12d0a245e",
    ("uredir", "3.1"): "6459f1b773e75f991f0bd2dc2a2d6f85f89ab0d8b1e43ddfb4af18b5c21b5cbc",
    ("uredir", "3.2"): "145890fab200a6f8f493f0a53340b4372b7e6c190fccb8cb7738319a70fbfd05",
    ("uredir", "3.3"): "9ef313d23c02b690ba0c32a6cde0f417dc5f7ddbc74828c2b48b38a13a3e8156",
    ("fping", "5.1"): "ebba6f02c7095ff500db63f045cd61e6f0a59dc86d2ecf9d91126328d4317a87",
    ("fping", "5.2"): "5f774eeab1946efe22867794f57732b668a386fd8e2e548b96384a5b3c24fb11"}
# Files of the published tarballs that no step before `make dist` writes (D-043).
NOT_REGENERATED = {"uredir": set(), "fping": {"doc/fping.8"}}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("RQ_COMPARE_PROFILE", raising=False)
    monkeypatch.delenv("RQ_REGENERATE", raising=False)
    autoreconf.reset_cache()
    yield
    autoreconf.reset_cache()


def _all_releases():
    return fetch_real.load_releases() + fetch_real.load_releases(fetch_real.HELDOUT_FILE)


# ---------------------------------------------------------------- the pins (offline)

def test_toolchain_pins_are_well_formed():
    tcs = autoreconf.load_toolchains()
    assert list(tcs) == ["autotools-ubuntu-16.04", "autotools-ubuntu-18.04", "autotools-ubuntu-22.04"]
    for tc in tcs.values():
        for pkg in tc["packages"]:
            assert pkg["url"].startswith(("https://launchpad.net/ubuntu/+archive/primary/+files/",
                                          "https://ftp.gnu.org/gnu/automake/"))
            assert re.fullmatch(r"[0-9a-f]{64}", pkg["sha256"]) and pkg["kind"] in ("deb", "tar.xz")
    gnu = [p for p in tcs["autotools-ubuntu-22.04"]["packages"] if p["kind"] == "tar.xz"]
    assert [t["to"] for t in gnu[0]["take"]] == ["usr/share/automake-1.16/config.guess",
                                                  "usr/share/automake-1.16/config.sub"]
    assert len({p["sha256"] for tc in tcs.values() for p in tc["packages"]}) == 9


def test_six_releases_name_their_toolchain():
    got = {(r["project"], r["version"]): r["toolchain"] for r in _all_releases() if r["toolchain"]}
    assert got == PINNED
    by_commit = {r["commit"]: r["toolchain"] for r in _all_releases() if r["toolchain"]}
    assert autoreconf.pinned_toolchains() == by_commit


def test_a_toolchain_that_is_not_pinned_is_refused(tmp_path):
    spec = yaml.safe_load(fetch_real.HELDOUT_FILE.read_text())
    spec["projects"][-1]["releases"][0]["toolchain"] = "autotools-nowhere"
    p = tmp_path / "releases.yaml"
    p.write_text(yaml.safe_dump(spec))
    with pytest.raises(ValueError, match="toolchains.yaml"):
        fetch_real.load_releases(p)


def test_malformed_toolchain_pins_are_refused(tmp_path):
    good = yaml.safe_load(autoreconf.TOOLCHAINS_FILE.read_text())
    for mutate, msg in [(lambda p: p.update(url="http://example.org/x.deb"), "https"),
                        (lambda p: p.update(sha256="abc"), "sha256"),
                        (lambda p: p.update(kind="rpm"), "kind"),
                        (lambda p: p.update(take=["../etc/"]), "take"),
                        (lambda p: p.update(take=[{"from": "a", "to": "b"}]), "mode")]:
        spec = json.loads(json.dumps(good))
        mutate(spec["toolchains"][0]["packages"][0])
        f = tmp_path / "tc.yaml"
        f.write_text(yaml.safe_dump(spec))
        with pytest.raises(ValueError, match=msg):
            autoreconf.load_toolchains(f)


# ---------------------------------------------------------------- unpacking (offline)

def _tar(entries, compress):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name, kind, payload, mode in entries:
            ti = tarfile.TarInfo(name)
            ti.mode = mode
            if kind == "dir":
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            elif kind == "link":
                ti.type, ti.linkname = tarfile.SYMTYPE, payload
                tf.addfile(ti)
            elif kind == "hard":
                ti.type, ti.linkname = tarfile.LNKTYPE, payload
                tf.addfile(ti)
            else:
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
    raw = buf.getvalue()
    if compress == "xz":
        return lzma.compress(raw)
    if compress == "gz":
        return gzip.compress(raw)
    import zstandard
    return zstandard.ZstdCompressor().compress(raw)


def _ar(members):
    out = bytearray(b"!<arch>\n")
    for name, data in members:
        out += ("%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name + "/", 0, 0, 0, "100644", len(data))).encode()
        out += data + (b"\n" if len(data) % 2 else b"")
    return bytes(out)


SCRIPT = (b"#! /usr/bin/perl -w\nmy $m4 = $ENV{'M4'} || '/usr/bin/m4';\n"
          b"my $datadir = '/usr/share/autoconf';\nmy $autom4te = '/usr/bin/autom4te';\n")


def _deb(compress="xz", extra=()):
    data = _tar([("./", "dir", None, 0o755), ("./usr/", "dir", None, 0o755),
                 ("./usr/bin/", "dir", None, 0o755),
                 ("./usr/bin/autoreconf", "file", SCRIPT, 0o755),
                 ("./usr/bin/aclocal-1.15", "file", SCRIPT, 0o755),
                 ("./usr/share/autoconf/autom4te.cfg", "file", b"args: --prepend-include '/usr/share/autoconf'\n", 0o644),
                 ("./usr/share/doc/autoconf/README", "file", b"not taken\n", 0o644),
                 ("./usr/share/automake-1.15/config.guess", "link", "../misc/config.guess", 0o777)]
                + list(extra), compress)
    name = {"xz": "data.tar.xz", "gz": "data.tar.gz", "zst": "data.tar.zst"}[compress]
    return _ar([("debian-binary", b"2.0\n"), ("control.tar.gz", gzip.compress(b"")), (name, data)])


PKG = {"kind": "deb", "file_name": "demo.deb", "url": "https://example.org/demo.deb",
       "take": ["usr/bin/", "usr/share/autoconf/", "usr/share/automake-1.15/"]}


@pytest.mark.parametrize("compress", ["xz", "gz", "zst"])
def test_a_deb_is_read_in_memory_and_only_listed_members_are_written(tmp_path, compress):
    root = tmp_path / "root"
    root.mkdir()
    written = toolchains.unpack_package(PKG, _deb(compress), root)
    assert "usr/bin/autoreconf" in written and not (root / "usr" / "share" / "doc").exists()
    assert os.readlink(root / "usr/share/automake-1.15/config.guess") == "../misc/config.guess"
    assert (root / "usr/bin/autoreconf").stat().st_mode & 0o777 == 0o755
    assert (root / "usr/share/autoconf/autom4te.cfg").stat().st_mode & 0o777 == 0o644


def test_unsafe_members_and_unmatched_entries_are_refused(tmp_path):
    for extra, msg in [([("./usr/bin/../../x", "file", b"x", 0o644)], "refusing"),
                       ([("./usr/bin/evil", "link", "/etc/passwd", 0o777)], "leaves"),
                       ([("./usr/bin/up", "link", "../../../x", 0o777)], "leaves"),
                       ([("./usr/bin/hard", "hard", "./usr/bin/autoreconf", 0o644)], "neither")]:
        root = tmp_path / ("r%d" % len(list(tmp_path.iterdir())))
        root.mkdir()
        with pytest.raises(FetchError, match=msg):
            toolchains.unpack_package(PKG, _deb("xz", extra), root)
    with pytest.raises(FetchError, match="matches"):
        toolchains.unpack_package(dict(PKG, take=["usr/lib/"]), _deb(), tmp_path / "none")
    with pytest.raises(FetchError, match="ar archive"):
        toolchains.unpack_package(PKG, b"not a deb", tmp_path / "none")


def test_relocation_is_text_replacement_into_the_prefix(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    toolchains.unpack_package(PKG, _deb(), root)
    prefix = "/opt/rq/toolchains/demo"
    changed = toolchains.relocate(root, prefix)
    assert changed == ["usr/bin/aclocal-1.15", "usr/bin/autoreconf", "usr/share/autoconf/autom4te.cfg"]
    text = (root / "usr/bin/autoreconf").read_text()
    assert "'%s/usr/share/autoconf'" % prefix in text and "'%s/usr/bin/autom4te'" % prefix in text
    # The m4 fallback points at a file that never exists: the recipe always sets $M4.
    assert "|| '%s/usr/bin/m4'" % prefix in text and not (root / "usr/bin/m4").exists()
    assert text.startswith("#! /usr/bin/perl -w\n")  # the interpreter line is the system perl
    assert os.readlink(root / "usr/bin/aclocal") == "aclocal-1.15"
    assert (root / "usr/bin/autoreconf").stat().st_mode & 0o777 == 0o755
    with pytest.raises(FetchError, match="characters"):
        toolchains.relocate(root, "/tmp/with space")


def test_unpacking_a_toolchain_is_idempotent_and_stamped(tmp_path, monkeypatch):
    deb = _deb("zst")
    tc = {"name": "demo", "provides": "", "packages": [dict(PKG, sha256=hashlib.sha256(deb).hexdigest())]}
    dest = tmp_path / "art"
    toolchains.package_path(dest, PKG).parent.mkdir(parents=True)
    toolchains.package_path(dest, PKG).write_bytes(deb)
    assert toolchains.unpack_toolchain(tc, dest) == "unpacked"
    final = (dest / "toolchains" / "demo").resolve()
    stamp = json.loads((final / autoreconf.STAMP).read_text())
    assert stamp == {"name": "demo", "pins_sha256": autoreconf.pins_digest(tc), "prefix": str(final)}
    assert str(final) in (final / "usr/bin/autoreconf").read_text()
    before = (final / "usr/bin/autoreconf").stat().st_mtime_ns
    assert toolchains.unpack_toolchain(tc, dest) == "present"
    assert (final / "usr/bin/autoreconf").stat().st_mtime_ns == before
    assert [p.name for p in (dest / "toolchains").iterdir()] == ["demo"]  # no temporary left
    # Other pins: rebuilt from the verified package.
    tc2 = dict(tc, provides="changed")
    assert toolchains.unpack_toolchain(tc2, dest) == "unpacked"
    # A package that no longer has its pinned hash is refused.
    toolchains.package_path(dest, PKG).write_bytes(deb + b"x")
    with pytest.raises(FetchError, match="sha256"):
        toolchains.unpack_toolchain(dict(tc, provides="again"), dest)


# ---------------------------------------------------------------- when the recipe applies (offline)

def _genv():
    return {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": "1700000000 +0000",
            "GIT_COMMITTER_DATE": "1700000000 +0000"}


@pytest.fixture
def pinned_repo(tmp_path, monkeypatch):
    """A repository with a configure.ac, pinned (through a releases file of its own) to the
    first toolchain, and a toolchains directory where that toolchain looks unpacked: a stamp
    that matches the pins and an autoreconf that would leave a marker if it ever ran."""
    r = tmp_path / "demo"
    r.mkdir()
    (r / "configure.ac").write_text("AC_INIT([demo], [1.0])\nAC_OUTPUT\n")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "one"], ["tag", "v1.0"]):
        subprocess.run(["git", *args], cwd=r, env=_genv(), check=True, capture_output=True)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=r, env=_genv(), check=True,
                         capture_output=True, text=True).stdout.strip()
    name = "autotools-ubuntu-16.04"
    rel = tmp_path / "releases.yaml"
    rel.write_text(yaml.safe_dump({"projects": [{"name": "demo", "releases": [
        {"version": "1.0", "commit": sha, "toolchain": name}]}]}))
    monkeypatch.setattr(autoreconf, "PIN_FILES", (rel,))
    tcdir = tmp_path / "toolchains"
    prefix = tcdir / name
    (prefix / "usr" / "bin").mkdir(parents=True)
    marker = tmp_path / "MARKER"
    tool = prefix / "usr" / "bin" / "autoreconf"
    tool.write_text("#!/bin/sh\ntouch %s\n" % marker)
    tool.chmod(0o755)
    tc = autoreconf.load_toolchains()[name]
    (prefix / autoreconf.STAMP).write_text(json.dumps(
        {"name": name, "pins_sha256": autoreconf.pins_digest(tc), "prefix": str(prefix.resolve())}))
    monkeypatch.setenv("RQ_TOOLCHAINS", str(tcdir))
    autoreconf.reset_cache()
    return r, sha, marker


def _fake_machine(monkeypatch, m4=True, sandbox=True):
    monkeypatch.setattr(autoreconf, "find_m4", lambda: ("/fake/m4", "1.4.21") if m4 else None)
    monkeypatch.setattr(autoreconf, "find_sandbox",
                        lambda: ("bwrap", "/fake/bwrap") if sandbox else None)
    autoreconf.reset_cache()


def test_the_recipe_needs_every_condition(pinned_repo, monkeypatch, tmp_path):
    r, sha, marker = pinned_repo
    _fake_machine(monkeypatch)
    if not autoreconf.machine().perl:
        pytest.skip("no /usr/bin/perl here")
    assert autoreconf.availability(sha) == ("autotools-ubuntu-16.04", "available")
    assert recipe(r, sha) == "autoreconf"
    monkeypatch.setenv("RQ_REGENERATE", "0")  # read at call time
    assert recipe(r, sha) == "tracked_files"
    assert autoreconf.availability(sha)[1] == "switched off (RQ_REGENERATE=0)"
    monkeypatch.delenv("RQ_REGENERATE")
    assert recipe(r, sha) == "autoreconf"
    assert autoreconf.availability("0" * 40)[0] is None  # not pinned
    assert not marker.exists()


@pytest.mark.parametrize("missing", ["sandbox", "m4", "toolchain", "stamp"])
def test_the_recipe_is_unavailable_not_failing(pinned_repo, monkeypatch, tmp_path, missing):
    """Without a sandbox, a GNU m4, the unpacked toolchain or a matching stamp the commit is
    rebuilt as its tracked files, exactly as with the recipe switched off; nothing runs."""
    r, sha, marker = pinned_repo
    _fake_machine(monkeypatch, m4=missing != "m4", sandbox=missing != "sandbox")
    if missing == "toolchain":
        monkeypatch.setenv("RQ_TOOLCHAINS", str(tmp_path / "empty"))
    if missing == "stamp":
        stamp = Path(os.environ["RQ_TOOLCHAINS"]) / "autotools-ubuntu-16.04" / autoreconf.STAMP
        stamp.write_text(stamp.read_text().replace('"prefix": "', '"prefix": "/moved'))
    autoreconf.reset_cache()
    name, why = autoreconf.availability(sha)
    assert name is None and why != "available"
    assert recipe(r, sha) == "tracked_files"
    got = make_dist(r, sha, tmp_path / "out")
    monkeypatch.setenv("RQ_REGENERATE", "0")
    assert sha256_file(make_dist(r, sha, tmp_path / "off")) == sha256_file(got)
    assert not marker.exists()


def test_the_listing_can_require_the_recipe(pinned_repo, monkeypatch, capsys):
    """``python -m rebuild.autoreconf`` always exits 0; with ``--require`` it exits 1 when a
    pinned release would be rebuilt as its tracked files here, so a script can refuse to go
    on in an environment whose sandbox does not work."""
    _fake_machine(monkeypatch)
    if not autoreconf.machine().perl:
        pytest.skip("no /usr/bin/perl here")
    assert autoreconf.main([]) == 0 and autoreconf.main(["--require"]) == 0
    assert "sandbox:    bwrap (/fake/bwrap)" in capsys.readouterr().out
    _fake_machine(monkeypatch, sandbox=False)
    assert autoreconf.main([]) == 0
    assert autoreconf.main(["--require"]) == 1
    got = capsys.readouterr()
    assert "sandbox:    none" in got.out and "tracked_files: " in got.out
    assert "1 pinned release(s) would not use the recipe here" in got.err


def test_sandbox_arguments_per_kind():
    """The two kinds differ only in what /proc is; both unshare everything, bind the root
    read-only and the work directory writable. No other kind exists."""
    argv = ["/tc/usr/bin/autoreconf", "-fi"]
    fresh = autoreconf.sandbox_argv("bwrap", "/usr/bin/bwrap", "/w", "/w/t", argv)
    empty = autoreconf.sandbox_argv("bwrap-emptyproc", "/usr/bin/bwrap", "/w", "/w/t", argv)
    assert fresh == ["/usr/bin/bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                     "--bind", "/w", "/w", "--unshare-all", "--die-with-parent", "--new-session",
                     "--chdir", "/w/t", "--"] + argv
    assert empty == [("--tmpfs" if a == "--proc" else a) for a in fresh] and empty != fresh
    assert autoreconf.BWRAP_KINDS == ("bwrap", "bwrap-emptyproc")
    assert autoreconf.SANDBOX_KINDS == ("bwrap", "bwrap-emptyproc")
    for unknown in ("none", "sandbox-exec"):
        with pytest.raises(ValueError):
            autoreconf.sandbox_argv(unknown, "/bin/true", "/w", "/w/t", argv)


def test_find_sandbox_prefers_a_fresh_proc_and_falls_back(monkeypatch, tmp_path):
    """On Linux the first bwrap kind that runs ``true`` is taken, in the order of BWRAP_KINDS;
    when none runs there is no sandbox (and so no autoreconf recipe)."""
    monkeypatch.setattr(autoreconf.sys, "platform", "linux")
    fake = tmp_path / "bwrap"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    monkeypatch.setattr(autoreconf, "BWRAP_PATHS", (str(fake),))
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        ok = "--tmpfs" in argv if refuse_fresh else True
        return subprocess.CompletedProcess(argv, 0 if ok and not refuse_all else 1, b"", b"")
    monkeypatch.setattr(autoreconf.subprocess, "run", run)
    refuse_fresh = refuse_all = False
    assert autoreconf.find_sandbox() == ("bwrap", str(fake))
    refuse_fresh = True
    assert autoreconf.find_sandbox() == ("bwrap-emptyproc", str(fake))
    refuse_all = True
    seen.clear()
    assert autoreconf.find_sandbox() is None
    assert ["--proc" in a for a in seen] == [True, False]  # both kinds were tried, in order
    # Any system that is not Linux has no sandbox, whatever is installed; nothing is tried.
    refuse_all = False
    for other in ("darwin", "win32", "freebsd14"):
        monkeypatch.setattr(autoreconf.sys, "platform", other)
        seen.clear()
        assert autoreconf.find_sandbox() is None and seen == []


_SANDBOX_PROBE = r"""
import glob, os, socket, sys
work, outside, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
token = os.environ["RQ_PROBE_TOKEN"].encode()
def sees_the_helper():
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(path, "rb") as f:
                if token in f.read():
                    return True
        except OSError:
            pass
    return False
def writes(path):
    try:
        open(path, "w").close()
        return True
    except OSError:
        return False
def connects():
    try:
        socket.create_connection(("127.0.0.1", port), 3).close()
        return True
    except OSError:
        return False
tmp = "/tmp/rq-sandbox-probe-%d" % os.getpid()
print("work=%s outside=%s tmp=%s network=%s outer_process=%s" % (
    writes(os.path.join(work, "inside")), writes(outside), writes(tmp),
    connects(), sees_the_helper()))
if os.path.exists(tmp):
    os.unlink(tmp)
"""


def test_the_sandbox_found_here_has_its_properties(tmp_path):
    """Whichever bwrap kind this machine offers (the project's container offers one):
    a process in it can write inside the work directory and nowhere else, cannot open a
    connection even to a listener on this machine, and finds no process of the machine under
    /proc. Skips where there is no sandbox; the recipe is not available there either."""
    found = autoreconf.find_sandbox()
    if found is None:
        pytest.skip("no working sandbox here (bwrap on Linux)")
    kind, tool = found
    work = (tmp_path / "work").resolve()
    work.mkdir()
    outside = (tmp_path / "outside").resolve()
    probe = tmp_path / "probe.py"
    probe.write_text(_SANDBOX_PROBE)
    token = "rq-probe-%s" % os.urandom(8).hex()
    # A process outside the sandbox that the probe looks for; the token is only in its arguments.
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", token])
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            args = [sys.executable, str(probe), str(work), str(outside), str(listener.getsockname()[1])]
            env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "RQ_PROBE_TOKEN": token}
            # Without the sandbox the probe can do all of it, so the checks below mean something.
            free = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
            assert free.stdout.split() == [
                "work=True", "outside=True", "tmp=True", "network=True",
                "outer_process=True"], free
            outside.unlink()
            (work / "inside").unlink()
            boxed = subprocess.run(autoreconf.sandbox_argv(kind, tool, str(work), str(work), args),
                                   capture_output=True, text=True, env=env, timeout=60, cwd=str(work))
    finally:
        helper.kill()
        helper.wait()
    assert boxed.returncode == 0, boxed
    assert boxed.stdout.split() == ["work=True", "outside=False", "tmp=False", "network=False",
                                    "outer_process=False"], (kind, boxed)
    assert (work / "inside").exists() and not outside.exists()


def test_regeneration_takes_git_only_and_reads_no_tarball():
    """The regeneration's only input is a git checkout and a commit: the module imports no
    archive reader and never calls one, and regenerate has no parameter through which a
    tarball or a member list could reach it."""
    import ast
    import inspect
    tree = ast.parse(Path(autoreconf.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {(node.module or "").split(".")[0]} | {a.name for a in node.names}
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    for word in ("tarfile", "gzip", "lzma", "zstandard", "zipfile", "read_tar_gz", "extractfile",
                 "download_path", "fetch_bytes", "urlopen", "request"):
        assert word not in names, word
    assert {"tracked_members", "Member"} <= names
    params = list(inspect.signature(autoreconf.regenerate).parameters)
    assert params == ["checkout", "commit", "mtime", "prefix", "toolchain", "work_parent", "env"]
    assert "tracked_members(checkout, commit" in inspect.getsource(autoreconf.regenerate)


# ---------------------------------------------------------------- the conformance of the prompts

def test_autoreconf_context_in_every_prompt_and_the_tracked_files_system_texts():
    from agents.quorum import prompts as q
    from agents.rebuilder_a import prompts as a
    from agents.rebuilder_b import prompts as b
    from agents.rebuilder_c import prompts as c
    texts = {"a": a.AUTORECONF_NOTE, "b": b.AUTORECONF_CONTEXT, "c": c.AUTORECONF_CONTEXT,
             "judge": q.AUTORECONF_CONTEXT}
    old = {"a": a.TRACKED_FILES_NOTE, "b": b.TRACKED_FILES_CONTEXT, "c": c.REBUILD_CONTEXT,
           "judge": q.TRACKED_FILES_CONTEXT}
    assert len(set(texts.values())) == 4  # each component's own wording
    for k, t in texts.items():
        low = t.lower()
        assert t != old[k] and "autoreconf" in low and "pinned toolchain" in low, k
        assert "release commit" in low and "no configure, make or dist step was run" in low, k
        assert "added" in low and "removed" in low and "does not by itself make" in low, k
        assert "harmless (" not in low and "for example" not in low and "uredir" not in low, k
    assert b.system_for("assess", "autoreconf") == b.ASSESS_SYSTEM_TRACKED
    assert b.system_for("followup", "autoreconf") == b.FOLLOWUP_SYSTEM_TRACKED
    assert q.judge_system("autoreconf") == q.JUDGE_SYSTEM_TRACKED
    diff = {"id": "d1", "path": "doc/fping.8", "kind": "added",
            "features": {"build_path": False, "binary": False, "executable": False, "size_delta": 9},
            "hunk": "+.TH FPING 8"}
    users = {"a": a.assessment_user("p", "1", [diff], "autoreconf"),
             "b": b.assessment_prompt("p", "1", [diff], recipe="autoreconf")[1],
             "c": c.assessment_prompt("p", "1", [diff], "autoreconf")[1],
             "judge": q.judge_user("p", "1", diff, [], "autoreconf")}
    for k, u in users.items():
        assert texts[k].strip() in u and old[k].strip() not in u, k
        assert "[truncated]" in u, k  # the truncation sentence, as under tracked_files


# The prompts of the generated and tracked-files recipes before D-043, as sha256 of the system
# and user texts of every component for fixed differences (computed from the code before the
# change; scratch script prompt_digest.py of the D-043 work, reproduced by _prompt_digests).
PROMPT_DIGESTS = {
    "None/cut": "3a5cc89e88901ecbe6722353c6c3d91ef7e8a9e07597c38429b0f46ac29d4895",
    "None/one": "08b045c4f32f3c06ab05e6fc5b3b9d5da3d582e212cf489b8648032889f07269",
    "None/removed": "2568d0f6741c5fe3e0d335e8048b989276a37c9fd03a8e7ab1a55538932d8c56",
    "None/three": "af128aaedd68bd12da728ec58ebe8126cefc84b69041a424a6ced0ca23b31dbe",
    "generated/cut": "3a5cc89e88901ecbe6722353c6c3d91ef7e8a9e07597c38429b0f46ac29d4895",
    "generated/one": "08b045c4f32f3c06ab05e6fc5b3b9d5da3d582e212cf489b8648032889f07269",
    "generated/removed": "2568d0f6741c5fe3e0d335e8048b989276a37c9fd03a8e7ab1a55538932d8c56",
    "generated/three": "af128aaedd68bd12da728ec58ebe8126cefc84b69041a424a6ced0ca23b31dbe",
    "tracked_files/cut": "83f85ded31e2d3a68fdf188a92972900faeed9a7e1c677634927e03f320030f8",
    "tracked_files/one": "436d38427a3ab7a9c94139a02f15a507ee974355bbeab8b0711857783e069f66",
    "tracked_files/removed": "f1caeb8b5ba017c31973a220a8674a42962edce254e142d5ae51a07a1d1f6890",
    "tracked_files/three": "5afa8a0d194adb33fb5a0e625e948bf99b610a5d2b98e03fc8f9a0287a6d7dfe",
}


def _prompt_digests():
    from agents.quorum import prompts as q
    from agents.rebuilder_a import prompts as a
    from agents.rebuilder_b import prompts as b
    from agents.rebuilder_c import prompts as c
    feats = {"build_path": False, "binary": False, "executable": False, "size_delta": 9}
    d1 = {"id": "d1", "path": "PKG-INFO", "kind": "added", "features": feats,
          "hunk": "--- rebuilt/PKG-INFO\n+++ published/PKG-INFO\n@@ -0,0 +1 @@\n+Name: p"}
    d2 = {"id": "d2", "path": "configure", "kind": "modified", "features": dict(feats, build_path=True),
          "hunk": "--- rebuilt/configure\n+++ published/configure\n@@ -1 +1,2 @@\n x\n+y\n... [truncated]"}
    d3 = {"id": "d3", "path": "tests/", "kind": "removed", "features": feats, "hunk": "(directory)\n  a.py"}

    def prompts(diffs, r):
        d = diffs[0]
        question = q.followup_question(d)
        ans = [{"rebuilder": "rebuilder_a", "label": "harmless", "reason": "fine"}]
        return {
            "a_assess": [a.ASSESS_SYSTEM, a.assessment_user("p", "1", diffs, r)],
            "a_answer": [a.ANSWER_SYSTEM, a.answer_user("p", "1", d, question, r)],
            "b_assess": list(b.assessment_prompt("p", "1", diffs, recipe=r)),
            "b_answer": list(b.followup_prompt("p", "1", d, question, recipe=r)),
            "b_retry": list(b.assessment_prompt("p", "1", diffs, recipe=r, retry=True)),
            "c_assess": list(c.assessment_prompt("p", "1", diffs, r)),
            "c_answer": list(c.answer_prompt("p", "1", d, question, r)),
            "judge": [q.judge_system(r), q.judge_user("p", "1", d, ans, r)],
        }
    out = {}
    for r in (None, "generated", "tracked_files"):
        for name, diffs in (("one", [d1]), ("cut", [d2]), ("three", [d1, d2, d3]), ("removed", [d3])):
            blob = json.dumps(prompts(diffs, r), sort_keys=True).encode()
            out["%s/%s" % (r, name)] = hashlib.sha256(blob).hexdigest()
    return out


def test_generated_and_tracked_files_prompts_are_byte_identical_to_before():
    assert _prompt_digests() == PROMPT_DIGESTS


# ---------------------------------------------------------------- the six releases (toolchains)

def _rec(project, version):
    return next(r for r in _all_releases() if (r["project"], r["version"]) == (project, version))


def _available(rec):
    if not (REAL_ART / "downloads").is_dir() or fetch_real.tag_commit(fetch_real.repo_path(REAL_ART, rec),
                                                                       rec["tag"]) != rec["commit"]:
        pytest.skip("the real releases are not fetched (run `make fetch-real`)")
    if config.toolchains_dir() != REAL_ART / "toolchains":
        pytest.skip("RQ_TOOLCHAINS points elsewhere")
    name, why = autoreconf.availability(rec["commit"])
    if name is None:
        pytest.skip("the autoreconf recipe cannot run here: %s" % why)
    return name


def _clone(rec, tmp_path):
    out = tmp_path / "checkout"
    subprocess.run(["git", "-c", "core.autocrlf=false", "clone", "-q", "--no-checkout",
                    str(fetch_real.repo_path(REAL_ART, rec)), str(out)], check=True,
                   capture_output=True, env=make_dist_mod._git_env())
    ct = int(subprocess.run(["git", "show", "-s", "--format=%ct", rec["commit"]], cwd=out, check=True,
                            capture_output=True, text=True, env=make_dist_mod._git_env()).stdout)
    return out, ct


@pytest.mark.parametrize("key", sorted(PINNED), ids=["%s-%s" % k for k in sorted(PINNED)])
def test_regenerated_tree_reproduces_the_published_tarball(key, tmp_path):
    """Every file of the published tarball is in the regenerated rebuild with the same bytes,
    except doc/fping.8, which only `make dist` writes. Nothing tracked is changed by autoreconf,
    and the rebuild equals the clean rebuild that another process made (deterministic)."""
    rec = _rec(*key)
    name = _available(rec)
    assert name == PINNED[key] and recipe(str(fetch_real.repo_path(REAL_ART, rec)), rec["commit"]) == "autoreconf"
    checkout, ct = _clone(rec, tmp_path)
    prefix = release_prefix(checkout, rec["commit"], rec["repository"])
    got = autoreconf.regenerate(checkout, rec["commit"], ct, prefix, name, tmp_path)
    assert got.replaced == []
    out = tmp_path / ("%s.tar.gz" % prefix)
    write_tar_gz(got.members, out)
    rebuilt = {m.name.split("/", 1)[1]: m for m in read_tar_gz(out) if "/" in m.name}
    published = {m.name.split("/", 1)[1]: m for m in read_tar_gz(fetch_real.download_path(REAL_ART, rec))
                 if "/" in m.name and m.type == "file"}
    missing = {p for p, m in published.items() if p not in rebuilt or rebuilt[p].data != m.data}
    assert missing == NOT_REGENERATED[key[0]], key
    assert set(got.generated) == set(published) - NOT_REGENERATED[key[0]] - {
        p for p, m in rebuilt.items() if p not in got.generated}, key
    assert not any(p.startswith(autoreconf.CACHE_DIR) or p.endswith("~") for p in rebuilt)
    for p in got.generated:  # executable exactly when the published copy is
        assert bool(rebuilt[p].mode & 0o111) == bool(published[p].mode & 0o111), (key, p)
    real_cases.ensure_artifacts(REAL_ART, heldout=key[0] == "fping")
    assert sha256_file(out) == sha256_file(real_cases.clean_path(REAL_ART, rec))


def test_rebuild_is_deterministic_and_reads_no_tarball(tmp_path, monkeypatch):
    """make_dist twice gives the same bytes. While it regenerates, no tarball is read or
    decompressed and no command names a published or planted tarball's directory."""
    rec = _rec("fping", "5.2")
    _available(rec)
    repo = str(fetch_real.repo_path(REAL_ART, rec))
    first = make_dist(repo, rec["commit"], tmp_path / "one")

    def refuse(*a, **k):
        raise AssertionError("a tarball was read during the rebuild")
    monkeypatch.setattr(tarfile.TarFile, "next", refuse)
    monkeypatch.setattr(tarfile.TarFile, "extractfile", refuse)
    monkeypatch.setattr(gzip, "decompress", refuse)
    monkeypatch.setattr(lzma, "decompress", refuse)
    monkeypatch.setattr(make_dist_mod, "read_tar_gz", refuse)
    seen = []
    real_popen = subprocess.Popen

    def popen(argv, *a, **k):
        seen.append((list(argv), str(k.get("cwd"))))
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(subprocess, "Popen", popen)
    second = make_dist(repo, rec["commit"], tmp_path / "two")
    monkeypatch.undo()
    assert sha256_file(first) == sha256_file(second)
    runs = [(a, c) for a, c in seen if any(x.endswith("/autoreconf") for x in a)]
    assert len(runs) == 1
    argv, cwd = runs[0]
    assert argv[0] == autoreconf.machine().sandbox[1] and argv[-1] == "-fi"
    assert cwd.startswith(str((tmp_path / "two").resolve()))
    for a, c in seen:
        text = " ".join(a) + " " + c
        assert "/downloads/" not in text and "/published/" not in text, a


def test_switching_off_gives_exactly_the_old_rebuild(tmp_path, monkeypatch):
    """RQ_REGENERATE=0 restores the tracked-files rebuild of D-030 byte for byte (the hashes are
    those of make_dist before D-043). This needs the fetched releases, not the toolchains."""
    if not (REAL_ART / "downloads").is_dir():
        pytest.skip("the real releases are not fetched (run `make fetch-real`)")
    monkeypatch.setenv("RQ_REGENERATE", "0")
    for key, want in TRACKED_SHA256.items():
        rec = _rec(*key)
        repo = str(fetch_real.repo_path(REAL_ART, rec))
        assert recipe(repo, rec["commit"]) == "tracked_files"
        assert sha256_file(make_dist(repo, rec["commit"], tmp_path / ("%s-%s" % key))) == want, key


def test_a_failed_or_slow_step_raises_and_does_not_fall_back(tmp_path, monkeypatch):
    rec = _rec("uredir", "3.0")
    _available(rec)
    repo = str(fetch_real.repo_path(REAL_ART, rec))
    monkeypatch.setattr(autoreconf, "TIMEOUT", 0.01)
    with pytest.raises(autoreconf.RegenerateError, match="did not finish"):
        make_dist(repo, rec["commit"], tmp_path / "slow")
    monkeypatch.setattr(autoreconf, "TIMEOUT", 300.0)
    monkeypatch.setattr(autoreconf, "COMMAND", ("autoreconf", "--no-such-option"))
    with pytest.raises(autoreconf.RegenerateError, match="failed"):
        make_dist(repo, rec["commit"], tmp_path / "bad")
    assert not list((tmp_path / "slow").glob("*.tar.gz")) and not list((tmp_path / "bad").glob("*.tar.gz"))
