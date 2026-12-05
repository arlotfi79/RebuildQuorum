"""The autoreconf recipe (docs/decisions.md D-043).

A commit that data/real/releases.yaml or data/real/releases-heldout.yaml pins to a toolchain of
data/real/toolchains.yaml is rebuilt as its tracked files plus what ``autoreconf -fi`` from that
toolchain generates from them. ``rebuild.make_dist`` asks ``applies`` whether a commit gets this
recipe and calls ``regenerate`` for it.

What runs: ``autoreconf -fi`` of the pinned toolchain that ``make fetch-real`` unpacked under
``config.toolchains_dir()`` (testset.toolchains; it downloads, verifies and unpacks, and runs
nothing), with the local GNU m4 and ``/usr/bin/perl``, on the files git tracks at the pinned
commit, written from the git object store into a fresh private directory. It runs inside a
sandbox with no network that may write only inside that directory, with an empty environment
(PATH, HOME, TMPDIR, LC_ALL and M4 only), umask 022 and a timeout. ``autoreconf`` executes the
toolchain's own scripts and expands the m4 macros of the checkout; that is the code that runs.

What never runs and is never read here: anything from a published or planted tarball. This
module reads no tarball at all: ``regenerate`` takes a git checkout and a commit, and the only
files it writes come from ``make_dist.tracked_members`` (git objects). ``configure``, ``make``
and any dist step are never run.

When the recipe applies (``availability``): the switch is on (``config.regenerate_enabled``,
``RQ_REGENERATE``), the commit is pinned to a toolchain, that toolchain is unpacked and its stamp
matches the pins, a GNU m4 of at least 1.4.8 is found (``RQ_M4``, then ``gm4`` and ``m4`` on
PATH, then ``/usr/bin/m4``), ``/usr/bin/perl`` exists (the toolchain's scripts name it in
their first line), and a sandbox works here: ``bwrap`` on Linux (no network, the root
read-only except the work directory, and a /proc that shows no other process: a fresh one, or
an empty one inside a container, where the kernel allows no fresh one). This is the sandbox
of the project's Docker image, the one environment the recipe supports; in a container it
needs the system calls that docker/seccomp-sandbox.json allows and no extra capability.
Without that sandbox, which includes every system that is not Linux, the recipe is not
available and the rebuild stays ``tracked_files``; there is no unsandboxed mode. What the machine offers is checked once
per process and toolchain, so a process never changes recipe half-way: if the recipe was found
available and then fails, ``regenerate`` raises instead of falling back.

    python -m rebuild.autoreconf      # prints what the availability check finds
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from common import config

ROOT = Path(__file__).resolve().parents[2]
TOOLCHAINS_FILE = ROOT / "data" / "real" / "toolchains.yaml"
PIN_FILES = (ROOT / "data" / "real" / "releases.yaml", ROOT / "data" / "real" / "releases-heldout.yaml")
COMMAND = ("autoreconf", "-fi")
TIMEOUT = 300.0  # seconds for one autoreconf run
M4_MIN = (1, 4, 8)
PERL = "/usr/bin/perl"
SHELL = "/bin/sh"
STAMP = ".rq-toolchain.json"
# A prefix is written into the toolchain's scripts by text replacement, so it must be plain.
SAFE_PREFIX = re.compile(r"/[A-Za-z0-9._+/-]+")
_HEX = set("0123456789abcdef")
PACKAGE_KINDS = ("deb", "tar.xz")
BWRAP_PATHS = ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap")
# The sandbox kinds, in order of preference; they differ only in what /proc is (find_sandbox).
BWRAP_KINDS = ("bwrap", "bwrap-emptyproc")
SANDBOX_KINDS = BWRAP_KINDS
BACKUP_SUFFIX = "~"
CACHE_DIR = "autom4te.cache"


class RegenerateError(RuntimeError):
    """The autoreconf step failed, timed out, or found a tree it cannot pack."""


# ---------------------------------------------------------------- pins

def _is_hex(s, n: int) -> bool:
    return isinstance(s, str) and len(s) == n and set(s) <= _HEX


def load_toolchains(path=None) -> dict[str, dict]:
    """{name: {"name", "provides", "packages": [{"url", "sha256", "kind", "take", "file_name"}]}}
    from the pins file. Raises ValueError on a malformed entry."""
    import urllib.parse
    p = Path(path) if path else TOOLCHAINS_FILE
    with open(p, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}
    out: dict[str, dict] = {}
    for tc in spec.get("toolchains") or []:
        name = str(tc.get("name") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or name in out:
            raise ValueError("%s: bad or repeated toolchain name %r" % (p, name))
        pkgs = []
        for pkg in tc.get("packages") or []:
            url, sha, kind, take = pkg.get("url"), pkg.get("sha256"), pkg.get("kind"), pkg.get("take")
            where = "%s: toolchain %s, package %s" % (p, name, url)
            if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme != "https":
                raise ValueError("%s: url must be https" % where)
            if not _is_hex(sha, 64):
                raise ValueError("%s: sha256 must be 64 lowercase hex digits" % where)
            if kind not in PACKAGE_KINDS:
                raise ValueError("%s: kind must be one of %s" % (where, ", ".join(PACKAGE_KINDS)))
            if not isinstance(take, list) or not take:
                raise ValueError("%s: take must be a non-empty list" % where)
            for t in take:
                paths = [t] if isinstance(t, str) else [t.get("from"), t.get("to")] if isinstance(t, dict) else [None]
                if isinstance(t, dict) and not re.fullmatch(r"0[0-7]{3}", str(t.get("mode") or "")):
                    raise ValueError("%s: a {from, to, mode} entry needs a mode like \"0755\"" % where)
                for x in paths:
                    if (not isinstance(x, str) or not x or x.startswith("/") or "\\" in x
                            or any(c in ("", ".", "..") for c in x.rstrip("/").split("/"))):
                        raise ValueError("%s: bad take entry %r" % (where, t))
            fname = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
            if not fname or fname.startswith(".") or "/" in fname:
                raise ValueError("%s: bad file name" % where)
            pkgs.append({"url": url, "sha256": sha, "kind": kind, "take": take, "file_name": fname})
        if not pkgs:
            raise ValueError("%s: toolchain %s has no packages" % (p, name))
        out[name] = {"name": name, "provides": str(tc.get("provides") or ""), "packages": pkgs}
    return out


def pins_digest(tc: dict) -> str:
    """sha256 of the toolchain's pin entry, as recorded in the unpacked toolchain's stamp."""
    return hashlib.sha256(json.dumps(tc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_pins: dict[tuple, dict[str, str]] = {}
_pins_lock = threading.Lock()


def pinned_toolchains() -> dict[str, str]:
    """{commit: toolchain name} for every release of ``PIN_FILES`` that names a toolchain."""
    key = tuple(str(p) for p in PIN_FILES)
    with _pins_lock:
        hit = _pins.get(key)
    if hit is not None:
        return hit
    found: dict[str, str] = {}
    for p in PIN_FILES:
        if not Path(p).is_file():
            continue
        with open(p, encoding="utf-8") as f:
            spec = yaml.safe_load(f) or {}
        for proj in spec.get("projects") or []:
            for rel in proj.get("releases") or []:
                if rel.get("toolchain"):
                    found[str(rel["commit"])] = str(rel["toolchain"])
    with _pins_lock:
        _pins[key] = found
    return found


def pinned_toolchain(commit: str) -> str | None:
    """The toolchain a pinned commit names, or None."""
    return pinned_toolchains().get(str(commit))


def toolchain_prefix(name: str) -> Path:
    return config.toolchains_dir() / name


def toolchain_problem(name: str) -> str | None:
    """None when toolchain ``name`` is unpacked under ``toolchains_dir()`` and its stamp matches
    the pins and the directory; otherwise why not."""
    try:
        tc = load_toolchains().get(name)
    except (OSError, ValueError) as e:
        return "the toolchain pins cannot be read (%s)" % e
    if tc is None:
        return "toolchain %s is not in %s" % (name, TOOLCHAINS_FILE.name)
    prefix = toolchain_prefix(name)
    stamp = prefix / STAMP
    if not stamp.is_file():
        return "toolchain %s is not unpacked under %s (run `make fetch-real`)" % (name, prefix)
    try:
        got = json.loads(stamp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "the stamp of toolchain %s cannot be read (run `make fetch-real`)" % name
    real = str(prefix.resolve())
    if got != {"name": name, "pins_sha256": pins_digest(tc), "prefix": real}:
        return ("toolchain %s under %s was unpacked from other pins or at another path "
                "(run `make fetch-real`)" % (name, prefix))
    if not SAFE_PREFIX.fullmatch(real):
        return "the toolchain path %s holds characters the relocation does not allow" % real
    tool = prefix / "usr" / "bin" / COMMAND[0]
    if not (tool.is_file() and os.access(tool, os.X_OK)):
        return "toolchain %s has no executable %s" % (name, tool)
    return None


# ---------------------------------------------------------------- the machine

def _m4_version(path: str) -> tuple[int, ...] | None:
    try:
        p = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20,
                           env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"GNU M4\)? (\d+)\.(\d+)(?:\.(\d+))?", p.stdout or "")
    if p.returncode != 0 or not m:
        return None
    return tuple(int(x) for x in m.groups() if x is not None)


def find_m4() -> tuple[str, str] | None:
    """(path, version) of the first GNU m4 of at least ``M4_MIN``: ``RQ_M4`` if set, then
    ``gm4`` and ``m4`` on PATH, then ``/usr/bin/m4``; None if none is."""
    cands = []
    if os.environ.get("RQ_M4"):
        cands.append(os.environ["RQ_M4"])
    cands += [w for w in (shutil.which("gm4"), shutil.which("m4")) if w]
    cands.append("/usr/bin/m4")
    for c in dict.fromkeys(cands):
        if not (os.path.isfile(c) and os.access(c, os.X_OK)):
            continue
        v = _m4_version(c)
        if v is not None and v >= M4_MIN:
            return str(Path(c).resolve()), ".".join(str(x) for x in v)
    return None


def _bwrap_argv(bwrap: str, work: str, tree: str, argv: list[str], proc: str = "--proc") -> list[str]:
    # No network, every namespace that can be unshared (``--unshare-all`` fails unless the
    # network, pid, ipc and uts namespaces are new), the root read-only, the work directory
    # writable, a fresh /dev, and a /proc that shows nothing of the machine: a fresh procfs
    # (``--proc``) or, where the kernel refuses one, an empty directory (``--tmpfs``).
    return [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", proc, "/proc",
            "--bind", work, work, "--unshare-all", "--die-with-parent", "--new-session",
            "--chdir", tree, "--"] + argv


def sandbox_argv(kind: str, tool: str, work: str, tree: str, argv: list[str]) -> list[str]:
    """``argv`` wrapped in the sandbox ``kind`` (one of ``SANDBOX_KINDS``) at ``tool``."""
    if kind == "bwrap":
        return _bwrap_argv(tool, work, tree, argv)
    if kind == "bwrap-emptyproc":
        return _bwrap_argv(tool, work, tree, argv, proc="--tmpfs")
    raise ValueError("unknown sandbox %r" % kind)


def find_sandbox() -> tuple[str, str] | None:
    """(kind, path) of a sandbox that runs ``true`` here, or None. Linux only: ``bwrap`` with
    a fresh /proc, else ``bwrap-emptyproc`` (the same with an empty /proc, for a container: the
    kernel mounts no fresh procfs in a user namespace while the container's own /proc is
    partly masked, which Docker does by default). On any other system: None, and the recipe
    is not available."""
    if not sys.platform.startswith("linux"):
        return None
    cands = [(k, p) for p in BWRAP_PATHS for k in BWRAP_KINDS]
    true = next((t for t in ("/usr/bin/true", "/bin/true") if os.path.isfile(t)), None)
    for kind, path in cands:
        if not (true and os.path.isfile(path) and os.access(path, os.X_OK)):
            continue
        probe = Path(tempfile.mkdtemp(prefix="rq-sandbox-probe-")).resolve()
        try:
            p = subprocess.run(sandbox_argv(kind, path, str(probe), str(probe), [true]),
                               capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                               env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, cwd=str(probe))
            if p.returncode == 0:
                return kind, path
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            shutil.rmtree(probe, ignore_errors=True)
    return None


@dataclass
class Machine:
    """What this process found once: GNU m4, perl and a sandbox."""
    m4: tuple[str, str] | None = None
    perl: bool = False
    sandbox: tuple[str, str] | None = None
    problems: list[str] = field(default_factory=list)


_machine: Machine | None = None
_ready: dict[tuple[str, str], str | None] = {}  # (toolchains dir, name) -> problem or None
_lock = threading.Lock()


def machine() -> Machine:
    global _machine
    with _lock:
        if _machine is not None:
            return _machine
    m = Machine(m4=find_m4(), perl=os.path.isfile(PERL) and os.access(PERL, os.X_OK)
                and os.path.isfile(SHELL), sandbox=find_sandbox())
    if m.m4 is None:
        m.problems.append("no GNU m4 of at least %s found" % ".".join(map(str, M4_MIN)))
    if not m.perl:
        m.problems.append("%s or %s is missing" % (PERL, SHELL))
    if m.sandbox is None:
        m.problems.append("no working sandbox (bwrap on Linux)")
    with _lock:
        if _machine is None:
            _machine = m
        return _machine


def reset_cache() -> None:
    """Forget what this process found (tests only)."""
    global _machine
    with _lock:
        _machine = None
        _ready.clear()
    with _pins_lock:
        _pins.clear()


def availability(commit: str) -> tuple[str | None, str]:
    """(toolchain name, "available") when the autoreconf recipe applies to ``commit``, else
    (None, why not). The switch and the pin are read at call time; the toolchain and the
    machine once per process."""
    if not config.regenerate_enabled():
        return None, "switched off (RQ_REGENERATE=0)"
    name = pinned_toolchain(commit)
    if name is None:
        return None, "the commit is not pinned to a toolchain"
    key = (str(config.toolchains_dir()), name)
    with _lock:
        known = key in _ready
        problem = _ready.get(key)
    if not known:
        problem = toolchain_problem(name)
        with _lock:
            problem = _ready.setdefault(key, problem)
    if problem:
        return None, problem
    m = machine()
    if m.problems:
        return None, "; ".join(m.problems)
    return name, "available"


def applies(commit: str) -> str | None:
    """The toolchain ``make_dist`` regenerates ``commit`` with, or None (tracked files only)."""
    return availability(commit)[0]


# ---------------------------------------------------------------- the run

@dataclass
class Regenerated:
    members: list            # make_dist.Member, ready for write_tar_gz
    generated: list[str]     # paths (relative to the prefix) that autoreconf added
    replaced: list[str]      # tracked paths whose content or type autoreconf changed
    log: str                 # autoreconf's output


def _safe_rel(rel: str) -> str:
    parts = rel.split("/")
    if not rel or rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise RegenerateError("refusing tracked path %r" % rel)
    return rel


def _write_tree(members, prefix: str, tree: Path, mtime: int) -> dict:
    """Write the tracked members under ``tree``: directories, then regular files (created new,
    never through a link), then links, so that no link can redirect a write. Returns
    {relative path: member}."""
    tracked = {}
    for m in members:
        if m.name == prefix:
            continue
        if not m.name.startswith(prefix + "/"):
            raise RegenerateError("member %r is outside %s/" % (m.name, prefix))
        tracked[_safe_rel(m.name[len(prefix) + 1:])] = m
    for rel, m in sorted(tracked.items()):
        if m.type == "dir":
            (tree / rel).mkdir(parents=True, exist_ok=True)
    for rel, m in sorted(tracked.items()):
        if m.type != "file":
            continue
        dest = tree / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(m.data)
        os.chmod(dest, 0o755 if m.mode & 0o111 else 0o644)
        os.utime(dest, (mtime, mtime), follow_symlinks=False)
    for rel, m in sorted(tracked.items()):
        if m.type == "symlink":
            dest = tree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(m.linkname, dest)
    return tracked


def _run(argv: list[str], cwd: Path, env: dict, timeout: float) -> str:
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True, umask=0o022)
    except OSError as e:
        raise RegenerateError("autoreconf could not be started: %s" % e) from e
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        raise RegenerateError("autoreconf did not finish within %g seconds" % timeout) from None
    log = out.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RegenerateError("autoreconf failed (exit %d): %s" % (proc.returncode, log.strip()[-2000:]))
    return log


def _clean(tree: Path, tracked: dict) -> None:
    """Delete autom4te.cache directories and editor backups (``*~``) that git does not track."""
    for dirpath, dirnames, filenames in os.walk(tree):
        rel_dir = Path(dirpath).relative_to(tree)
        for d in list(dirnames):
            rel = (rel_dir / d).as_posix()
            if d == CACHE_DIR and rel not in tracked and not (Path(dirpath) / d).is_symlink():
                shutil.rmtree(Path(dirpath) / d)
                dirnames.remove(d)
        for fn in filenames:
            rel = (rel_dir / fn).as_posix()
            if fn.endswith(BACKUP_SUFFIX) and rel not in tracked:
                os.unlink(Path(dirpath) / fn)


def _collect(tree: Path, tracked: dict, prefix: str, mtime: int):
    """The tree as autoreconf left it, as members: a tracked path whose content and type are
    unchanged keeps its member from git; anything else is generated, with mode 0755 if any
    executable bit is set on disk and 0644 otherwise, and the commit's mtime. Links are
    recorded as links and never followed."""
    from rebuild.make_dist import Member
    out = [Member(prefix, "dir", 0o755, mtime)]
    generated, replaced, seen = [], [], set()
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        rel_dir = Path(dirpath).relative_to(tree)
        dirnames.sort()
        entries = sorted(dirnames) + sorted(filenames)
        for name in entries:
            full = Path(dirpath) / name
            rel = (rel_dir / name).as_posix()
            st = os.lstat(full)
            member_name = "%s/%s" % (prefix, rel)
            old = tracked.get(rel)
            if os.path.islink(full):
                if name in dirnames:
                    dirnames.remove(name)
                m = Member(member_name, "symlink", 0o777, mtime, linkname=os.readlink(full))
            elif name in dirnames:
                out.append(old if old is not None and old.type == "dir" else Member(member_name, "dir", 0o755, mtime))
                seen.add(rel)
                continue
            elif os.path.isfile(full):
                fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as f:
                    data = f.read()
                m = Member(member_name, "file", 0o755 if st.st_mode & 0o111 else 0o644, mtime, data=data)
            else:
                raise RegenerateError("autoreconf left %s, which is neither a file, a link nor a "
                                      "directory" % rel)
            seen.add(rel)
            if old is not None and old.type == m.type and old.data == m.data and old.linkname == m.linkname:
                out.append(old)
                continue
            out.append(m)
            (replaced if old is not None else generated).append(rel)
    gone = sorted(set(tracked) - seen)
    if gone:
        raise RegenerateError("autoreconf removed tracked path(s) %s" % ", ".join(gone[:10]))
    return out, generated, replaced


def regenerate(checkout, commit: str, mtime: int, prefix: str, toolchain: str, work_parent,
               env=None) -> Regenerated:
    """Members of the rebuild of ``commit``: its tracked files (read from the git object store
    of ``checkout``) plus what ``autoreconf -fi`` of ``toolchain`` generates from them.

    The input is git only; this function never reads a tarball. The work directory is a fresh
    private directory under ``work_parent``, deleted afterwards. Raises RegenerateError when the
    toolchain or the machine is not usable after all, or when autoreconf fails or times out."""
    from rebuild.make_dist import tracked_members
    problem = toolchain_problem(toolchain)
    m = machine()
    if problem or m.problems:
        raise RegenerateError("the autoreconf recipe cannot run for %s: %s"
                              % (commit[:12], problem or "; ".join(m.problems)))
    members = tracked_members(checkout, commit, mtime, prefix, env)
    work = Path(tempfile.mkdtemp(prefix=".autoreconf-", dir=str(work_parent))).resolve()
    try:
        tree, home, tmp = work / prefix, work / "home", work / "tmp"
        for d in (tree, home, tmp):
            d.mkdir()
        tracked = _write_tree(members, prefix, tree, mtime)
        tc = toolchain_prefix(toolchain).resolve()
        run_env = {"PATH": "%s/usr/bin:/usr/bin:/bin" % tc, "HOME": str(home), "TMPDIR": str(tmp),
                   "LC_ALL": "C", "M4": m.m4[0]}
        argv = [str(tc / "usr" / "bin" / COMMAND[0])] + list(COMMAND[1:])
        kind, tool = m.sandbox
        log = _run(sandbox_argv(kind, tool, str(work), str(tree), argv), tree, run_env, TIMEOUT)
        _clean(tree, tracked)
        out, generated, replaced = _collect(tree, tracked, prefix, mtime)
        return Regenerated(out, generated, replaced, log)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="rebuild.autoreconf", description="Print what the "
                                 "availability check of the autoreconf recipe finds (D-043).")
    ap.add_argument("--require", action="store_true",
                    help="exit 1 unless every pinned release would be rebuilt with the recipe here "
                         "(without it a missing sandbox only shows in this listing)")
    args = ap.parse_args(argv)
    m = machine()
    print("switch:     %s" % ("on" if config.regenerate_enabled() else "off (RQ_REGENERATE=0)"))
    print("GNU m4:     %s" % ("%s (%s)" % m.m4 if m.m4 else "not found"))
    print("perl:       %s" % (PERL if m.perl else "missing"))
    print("sandbox:    %s" % ("%s (%s)" % m.sandbox if m.sandbox else "none"))
    print("toolchains: %s" % config.toolchains_dir())
    for name in load_toolchains():
        print("  %-24s %s" % (name, toolchain_problem(name) or "unpacked"))
    missing = 0
    for commit, name in sorted(pinned_toolchains().items(), key=lambda kv: kv[1]):
        tc, why = availability(commit)
        missing += tc is None
        print("  %s %-24s %s" % (commit[:12], name, "autoreconf" if tc else "tracked_files: " + why))
    if args.require and missing:
        print("rebuild.autoreconf: %d pinned release(s) would not use the recipe here" % missing,
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
