"""Deterministic release tarballs (the build brief, 6.2).

Tarballs are written with tarfile (USTAR) and a hand-written gzip container
made of stored deflate blocks, so the bytes do not depend on the zlib build.
Nothing read from a tarball is ever extracted to disk.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path

from rebuild import autoreconf

GZIP_HEADER = bytes.fromhex("1f8b08000000000000ff")
_MAX_STORED = 65535


@dataclass
class Member:
    name: str
    # "file" | "dir" | "symlink"; ``read_tar_gz`` also gives a member type of SPECIAL_TYPES or
    # OTHER_TYPE (never in a rebuild). A hard link is read as a "file" with a ``linkname``.
    type: str
    mode: int = 0o644
    mtime: int = 0
    uid: int = 0
    gid: int = 0
    uname: str = ""
    gname: str = ""
    linkname: str = ""
    data: bytes = b""


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _gzip_stored(raw: bytes) -> bytes:
    out = bytearray(GZIP_HEADER)
    n = len(raw)
    pos = 0
    while True:
        chunk = raw[pos:pos + _MAX_STORED]
        pos += len(chunk)
        final = 1 if pos >= n else 0
        out += struct.pack("<BHH", final, len(chunk), len(chunk) ^ 0xFFFF)
        out += chunk
        if final:
            break
    out += struct.pack("<II", zlib.crc32(raw) & 0xFFFFFFFF, n & 0xFFFFFFFF)
    return bytes(out)


def _add_member(tf: tarfile.TarFile, ti: tarfile.TarInfo, data: bytes | None) -> None:
    """Add one member as USTAR; only a member USTAR cannot encode (a path component over 100
    characters, a link target over 100, a path that cannot be split) is written in pax format.

    ``TarInfo.tobuf`` raises before anything is written, so a member that fits USTAR, which is
    every member of the toy projects, is written exactly as before."""
    try:
        tf.addfile(ti, None if data is None else io.BytesIO(data))
    except ValueError:
        tf.format = tarfile.PAX_FORMAT
        try:
            tf.addfile(ti, None if data is None else io.BytesIO(data))
        finally:
            tf.format = tarfile.USTAR_FORMAT


def write_tar_gz(members, path, *, sort: bool = True) -> str:
    items = sorted(members, key=lambda m: m.name) if sort else list(members)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for m in items:
            ti = tarfile.TarInfo(m.name)
            ti.mode = m.mode
            ti.mtime = m.mtime
            ti.uid = m.uid
            ti.gid = m.gid
            ti.uname = m.uname
            ti.gname = m.gname
            if m.type == "dir":
                ti.type = tarfile.DIRTYPE
                _add_member(tf, ti, None)
            elif m.type == "symlink":
                ti.type = tarfile.SYMTYPE
                ti.linkname = m.linkname
                _add_member(tf, ti, None)
            else:
                ti.type = tarfile.REGTYPE
                ti.size = len(m.data)
                _add_member(tf, ti, m.data)
    blob = _gzip_stored(buf.getvalue())
    Path(path).write_bytes(blob)
    return hashlib.sha256(blob).hexdigest()


# Member types ``read_tar_gz`` gives what is not a regular file, directory, symbolic link or hard
# link: a FIFO or a device by its kind, anything else tarfile reads as a member as OTHER_TYPE.
SPECIAL_TYPES = {tarfile.FIFOTYPE: "fifo", tarfile.CHRTYPE: "chardev", tarfile.BLKTYPE: "blockdev"}
OTHER_TYPE = "other"


class MemberList(list):
    """The members ``read_tar_gz`` read, in archive order (a list), plus what the tar stream holds
    that tarfile and another extractor (pip's ``untar_file``, bsdtar/libarchive, GNU tar) could
    read differently, as plain text that ``rebuild.compare.archive_problems`` reports:

    - ``header_problems``: in the headers of the members tarfile read (``_header_problems``);
    - ``stream_problems``: bytes other than zero bytes after the last member tarfile returned (a
      damaged header, a header tarfile refuses and drops, or data after the end-of-archive
      marker).

    A plain list of members has neither."""

    def __init__(self, items=(), stream_problems=(), header_problems=()):
        super().__init__(items)
        self.stream_problems = list(stream_problems)
        self.header_problems = list(header_problems)


def _stream_problems(raw: bytes, stop: int, last: str | None) -> list[str]:
    """``raw`` is the decompressed tar stream and ``stop`` the offset at which tarfile began to
    read what follows the last member it returned (the end-of-archive marker, a header it could
    not read or dropped, or the end of the data); anything after it but zero bytes is a
    problem."""
    rest = raw[stop:]
    if not rest.strip(b"\0"):
        return []
    first = stop + len(rest) - len(rest.lstrip(b"\0"))
    after = "after member %s" % json.dumps(last, ensure_ascii=False) if last is not None else "before any member"
    return ["the tar stream holds bytes other than zero bytes at offset %d; tarfile stopped "
            "reading at offset %d, %s (a damaged header, or data after the end-of-archive "
            "marker), so what follows was not read" % (first, stop, after)]


_BLOCK = tarfile.BLOCKSIZE
# Extension headers that tarfile reads before a member's own header: pax (local, Solaris, global)
# and GNU long name and long link name.
_PAX_LOCAL = (tarfile.XHDTYPE, tarfile.SOLARIS_XHDTYPE)
_EXTENSION_TYPES = _PAX_LOCAL + (tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK)
# The numeric fields of a header, as (name, start, end).
_HEADER_NUMBERS = (("mode", 100, 108), ("uid", 108, 116), ("gid", 116, 124), ("size", 124, 136),
                   ("mtime", 136, 148))
_OCTAL_FIELD = re.compile(rb" *[0-7]* *")
# The pax records tarfile reads as numbers, and the form POSIX gives them. tarfile takes what
# Python's int() or float() takes ("5_12", " 512", "1e3", "inf") and reads anything else as 0,
# where another reader may take a digit prefix or refuse.
_PAX_NUMBERS = {"size": re.compile(r"[0-9]+", re.ASCII), "uid": re.compile(r"[0-9]+", re.ASCII),
                "gid": re.compile(r"[0-9]+", re.ASCII)}
# A time may carry an exponent: Python's tarfile writes a float with str(), which gives
# "1e-05" for a small value, so refusing it would refuse archives tarfile itself writes. A time
# sets a timestamp only; whatever a reader makes of the exponent, no name and no content changes.
_PAX_NUMBERS.update({k: re.compile(r"-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?", re.ASCII)
                     for k in ("mtime", "atime", "ctime")})
# Global pax records that tarfile applies to every member after them and other extractors may
# not (POSIX leaves path and linkpath in a global header unspecified in effect).
_GLOBAL_REFUSED = ("path", "linkpath", "size")


def _header_number(field: bytes) -> int | None:
    """A numeric header field as GNU tar and libarchive read it: base-256 (first byte 0x80 or
    0xff), or leading spaces, octal digits and then a space or NUL (an empty field is 0); None
    for anything else, which tarfile may still read (it takes what int(..., 8) takes, so
    ``0o17`` or ``1_0``)."""
    if field[:1] in (b"\x80", b"\xff"):
        n = int.from_bytes(field[1:], "big")
        return n - (256 ** (len(field) - 1)) if field[:1] == b"\xff" else n
    s = field.split(b"\0", 1)[0]
    if not _OCTAL_FIELD.fullmatch(s):
        return None
    s = s.strip(b" ")
    return int(s, 8) if s else 0


def _nts(b: bytes, tf) -> str:
    return b.split(b"\0", 1)[0].decode(tf.encoding, tf.errors)


def _header_problems(raw: bytes, ti, tf, start: int, globals_seen: set) -> list[str]:
    """What the headers of member ``ti`` hold that tarfile and another extractor could read
    differently. ``start`` is where tarfile began to read this member (the end of the previous
    one): from there to ``ti.offset`` only global pax headers may stand, from ``ti.offset`` to the
    member's own header only extension headers, as tarfile read them. ``globals_seen`` holds the
    global pax keys already reported, so each is reported once, at the first member it reaches.

    Each of these is a problem: a header's numeric field that is not base-256 or plain octal; an
    extension header that is not where tarfile's offsets put it (a GNU sparse member is one); more
    than one local pax header, GNU long name or GNU long link name for one member, or a long name
    from both a pax ``path`` and a GNU record (or a long link name from ``linkpath`` and a GNU
    record), whose winner depends on the order; a global pax ``path``, ``linkpath`` or ``size``;
    a pax number (``size``, ``uid``, ``gid``, ``mtime``, ``atime``, ``ctime``) not in the form
    POSIX gives it; a member other than a regular file whose size (header or pax) is not 0,
    since tarfile then reads its data as the next header; a sparse member; and a name or link
    name that tarfile reports other than its header gives it, the ustar prefix joined only under
    the POSIX magic ``ustar\\0`` (GNU tar and libarchive do not join it otherwise; tarfile does
    whenever the field is not empty), when no pax record or GNU record names it instead."""
    out: list[str] = []
    name = json.dumps(ti.name, ensure_ascii=False)

    def walk(pos: int, end: int, allowed) -> tuple[list, int]:
        found = []
        while pos < end:
            blk = raw[pos:pos + _BLOCK]
            typ = blk[156:157]
            size = _header_number(blk[124:136]) if len(blk) == _BLOCK else None
            if typ not in allowed or size is None or size < 0:
                return found, -1
            body = raw[pos + _BLOCK:pos + _BLOCK + size]
            found.append((typ, body))
            pos += _BLOCK + -(-size // _BLOCK) * _BLOCK
        return found, pos

    gap, pos = walk(start, ti.offset, (tarfile.XGLTYPE,))
    chain, end = walk(ti.offset, ti.offset_data - _BLOCK, _EXTENSION_TYPES)
    if pos != ti.offset or end != ti.offset_data - _BLOCK or ti.issparse():
        out.append("the headers of member %s cannot be followed as GNU tar and libarchive read them "
                   "(an extension header with a size field that is not plain octal or base-256, a "
                   "header where tarfile's offsets put none, or a sparse member)" % name)
        return out
    final = raw[ti.offset_data - _BLOCK:ti.offset_data]
    bad = [field for field, a, b in _HEADER_NUMBERS if _header_number(final[a:b]) is None]
    if bad:
        out.append("the header of member %s has a %s field that is not plain octal or base-256, "
                   "which tarfile and another extractor may read differently" % (name, " and ".join(bad)))
    kinds = [typ for typ, _ in chain]
    local = sum(k in _PAX_LOCAL for k in kinds)
    longname = [body for typ, body in chain if typ == tarfile.GNUTYPE_LONGNAME]
    longlink = [body for typ, body in chain if typ == tarfile.GNUTYPE_LONGLINK]
    pax_path = "path" in ti.pax_headers
    pax_link = "linkpath" in ti.pax_headers
    if local > 1 or len(longname) > 1 or len(longlink) > 1 or (longname and pax_path) or (longlink and pax_link):
        out.append("member %s has more than one record of its name or link name (pax headers, GNU "
                   "long-name records), and which one wins depends on the reader" % name)
    for key in _GLOBAL_REFUSED:
        if key in tf.pax_headers and key not in globals_seen:
            globals_seen.add(key)
            out.append("a global pax header sets %s for member %s and every member after it, which "
                       "another extractor may not apply" % (key, name))
    for key, form in _PAX_NUMBERS.items():
        value = ti.pax_headers.get(key)
        if value is not None and not form.fullmatch(value):
            out.append("member %s has the pax record %s=%s, which is not a number in the form POSIX "
                       "gives it; tarfile reads such a value other than another extractor may"
                       % (name, key, json.dumps(value, ensure_ascii=False)))
    if not ti.isreg() and (ti.size or _header_number(final[124:136])):
        out.append("member %s is a %s with a size other than 0; tarfile reads its data as the next "
                   "header, another extractor may skip it or write it" % (name, _TAR_TYPE_NAMES.get(ti.type, "special member")))
    if not out:
        head_name = _nts(final[0:100], tf)
        prefix = _nts(final[345:500], tf)
        if prefix and final[257:263] == b"ustar\0":
            head_name = prefix + "/" + head_name
        if longname:
            want = _nts(longname[0], tf)
        elif pax_path:
            want = ti.pax_headers["path"]
        else:
            want = head_name
        got = ti.name
        if ti.isdir():
            want, got = want.rstrip("/"), got.rstrip("/")
        if want != got:
            why = ("a prefix field that tarfile joins under the magic %s, where GNU tar and "
                   "libarchive do not" % json.dumps(final[257:265].decode("latin-1"))
                   if not longname and not pax_path and prefix and final[257:263] != b"ustar\0"
                   else "a header that tarfile reads differently")
            out.append("tarfile reads member %s where its header names %s (%s)"
                       % (name, json.dumps(want, ensure_ascii=False), why))
        if longlink:
            want_link = _nts(longlink[0], tf)
        elif pax_link:
            want_link = ti.pax_headers["linkpath"]
        else:
            want_link = _nts(final[157:257], tf)
        if want_link != ti.linkname:
            out.append("tarfile reads the link name of member %s as %s where its header gives %s"
                       % (name, json.dumps(ti.linkname, ensure_ascii=False),
                          json.dumps(want_link, ensure_ascii=False)))
    return out


_TAR_TYPE_NAMES = {tarfile.LNKTYPE: "hard link", tarfile.SYMTYPE: "symbolic link",
                   tarfile.DIRTYPE: "directory entry", tarfile.FIFOTYPE: "FIFO",
                   tarfile.CHRTYPE: "character device", tarfile.BLKTYPE: "block device"}


def read_tar_gz(path) -> MemberList:
    """The members of a gzipped tarball, read in memory, in archive order (``MemberList``).

    A FIFO or device member, or one of a type tarfile does not know, is recorded with its own
    type (``SPECIAL_TYPES``, ``OTHER_TYPE``) and no data; a hard link as an empty ``file`` with
    its target in ``linkname``. The headers are read a second time from the decompressed bytes
    (``_header_problems``) for what another extractor could read differently. Nothing is
    extracted to disk."""
    import gzip
    raw = gzip.decompress(Path(path).read_bytes())
    members = MemberList()
    start, globals_seen = 0, set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
        for ti in tf:
            if ti.isdir():
                typ, data = "dir", b""
            elif ti.issym():
                typ, data = "symlink", b""
            elif ti.isreg():
                f = tf.extractfile(ti)
                typ, data = "file", (f.read() if f else b"")
            elif ti.islnk():  # a hard link: an empty file that names its target
                typ, data = "file", b""
            else:  # a FIFO, a device, or a type tarfile does not know: its own type, no data
                typ, data = SPECIAL_TYPES.get(ti.type, OTHER_TYPE), b""
            members.append(Member(
                name=ti.name.rstrip("/") if typ == "dir" and ti.name != "/" else ti.name,
                # A pax mtime of inf or nan (a problem, _header_problems) is read as 0.
                type=typ, mode=ti.mode, mtime=int(ti.mtime) if math.isfinite(ti.mtime) else 0, uid=ti.uid,
                gid=ti.gid, uname=ti.uname or "", gname=ti.gname or "",
                linkname=ti.linkname if typ == "symlink" or ti.islnk() else "",
                data=data))
            members.header_problems.extend(_header_problems(raw, ti, tf, start, globals_seen))
            start = tf.offset
    # Where tarfile began to read what follows the last member it returned. Not ``tf.offset``
    # after the loop: a member whose pax header tarfile refuses (a negative size) is dropped with
    # the offset already past it, so its bytes would not count.
    members.stream_problems = _stream_problems(raw, start, members[-1].name if members else None)
    return members


def canonical_members(tree_root, mtime: int, prefix: str | None = None) -> list[Member]:
    """Walk tree_root (excluding .git); prefix is '<name>-<version>'."""
    root = Path(tree_root)
    if prefix is None:
        meta = json.loads((root / "tools" / "project.json").read_text())
        prefix = f"{meta['name']}-{meta['version']}"
    out = [Member(prefix, "dir", 0o755, mtime)]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not (d == ".git" and Path(dirpath) == root))
        rel_dir = Path(dirpath).relative_to(root)
        for d in list(dirnames):
            full = Path(dirpath) / d
            name = f"{prefix}/{(rel_dir / d).as_posix()}"
            if full.is_symlink():
                out.append(Member(name, "symlink", 0o777, mtime, linkname=os.readlink(full)))
                dirnames.remove(d)
            else:
                out.append(Member(name, "dir", 0o755, mtime))
        for fn in sorted(filenames):
            full = Path(dirpath) / fn
            name = f"{prefix}/{(rel_dir / fn).as_posix()}"
            if full.is_symlink():
                out.append(Member(name, "symlink", 0o777, mtime, linkname=os.readlink(full)))
                continue
            st = full.stat()
            mode = 0o755 if st.st_mode & 0o111 else 0o644
            out.append(Member(name, "file", mode, mtime, data=full.read_bytes()))
    return out


def _git_env() -> dict:
    return {
        "PATH": os.environ.get("PATH", ""),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }


def _run(cmd, cwd, env, what):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{what} failed (exit {p.returncode}): {p.stderr.strip()}")
    return p.stdout


def _run_bytes(cmd, cwd, env, what, stdin: bytes | None = None) -> bytes:
    p = subprocess.run(cmd, cwd=cwd, env=env, input=stdin, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"{what} failed (exit {p.returncode}): "
                           f"{p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


GEN_SCRIPT = "tools/gen.py"
_GIT = ["git", "-c", "core.autocrlf=false"]


def has_gen_script(checkout, commit, env=None) -> bool:
    """Whether ``tools/gen.py`` is a tracked file at ``commit`` (the toy-project contract)."""
    p = subprocess.run(_GIT + ["cat-file", "-e", f"{commit}:{GEN_SCRIPT}"], cwd=str(checkout),
                       env=env or _git_env(), capture_output=True)
    return p.returncode == 0


_recipes: dict[tuple[str, str], str] = {}
_recipes_lock = threading.Lock()


def recipe(repo, commit) -> str:
    """Which recipe ``make_dist`` uses for ``commit``: ``"generated"`` when the commit tracks
    ``tools/gen.py`` (the toy-project contract); otherwise ``"autoreconf"`` when the commit is
    pinned to a toolchain and that recipe can run here (``rebuild.autoreconf.applies``: switch
    ``RQ_REGENERATE`` on, toolchain unpacked, GNU m4, perl and a sandbox found; D-043), else
    ``"tracked_files"`` (D-030).

    The repository is cloned without a checkout into a temporary directory, as ``make_dist``
    does, and asked whether the commit tracks ``tools/gen.py``; nothing is checked out or run.
    A commit is immutable, so that answer is remembered per (repository, commit) in this
    process; the autoreconf check is made at every call. Raises RuntimeError when the commit is
    not in the repository."""
    base = _base_recipe(repo, commit)
    if base == "tracked_files" and autoreconf.applies(commit):
        return "autoreconf"
    return base


def _base_recipe(repo, commit) -> str:
    """``"generated"`` or ``"tracked_files"``, remembered per (repository, commit)."""
    repo = str(repo)
    if "://" not in repo:
        repo = str(Path(repo).resolve())
    key = (repo, commit)
    with _recipes_lock:
        hit = _recipes.get(key)
    if hit is not None:
        return hit
    work = Path(tempfile.mkdtemp(prefix="rq-recipe-"))
    try:
        genv = _git_env()
        checkout = work / "checkout"
        _run(["git", "-c", "core.autocrlf=false", "clone", "-q", "--no-checkout",
              repo, str(checkout)], str(work), genv, "git clone")
        _run(_GIT + ["cat-file", "-e", f"{commit}^{{commit}}"], str(checkout), genv,
             "git cat-file")
        found = "generated" if has_gen_script(checkout, commit, genv) else "tracked_files"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    with _recipes_lock:
        _recipes[key] = found
    return found


def _repo_name(repo: str) -> str:
    name = repo.rstrip("/").rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".git") and len(name) > 4 else name


def release_prefix(checkout, commit, repo: str, env=None) -> str:
    """``<name>-<version>`` for a checkout without ``tools/project.json``.

    The name is the repository's directory name (without ``.git``); the version is the tag
    that points at ``commit`` with everything before its first digit dropped (``v2.4.1`` gives
    ``2.4.1``); with several such tags the first in byte order is used, and without one the
    first 12 hex digits of the commit stand in."""
    tags = [t for t in _run(_GIT + ["tag", "--points-at", commit], str(checkout), env or _git_env(),
                            "git tag").splitlines() if t.strip()]
    if tags:
        tag = sorted(tags)[0]
        version = tag[next((i for i, ch in enumerate(tag) if ch.isdigit()), 0):] or tag
    else:
        version = commit[:12]
    return f"{_repo_name(repo)}-{version}"


def tracked_members(checkout, commit, mtime: int, prefix: str, env=None) -> list[Member]:
    """The files git tracks at ``commit``, read from the object store (nothing is checked out,
    nothing is run). Regular files get mode 0644 or 0755 as git records them, links mode 0777
    with the blob as target, and every directory on the way an entry with mode 0755; all carry
    ``mtime``. Submodule entries (gitlinks) have no content in this repository and are left
    out. Paths are decoded as UTF-8 with surrogateescape, as tarfile encodes them."""
    env = env or _git_env()
    listing = _run_bytes(_GIT + ["ls-tree", "-r", "-z", "--full-tree", commit], str(checkout), env,
                         "git ls-tree")
    entries = []
    for rec in listing.split(b"\0"):
        if not rec:
            continue
        head, _, raw_path = rec.partition(b"\t")
        mode, typ, oid = head.decode("ascii").split(" ")
        if typ != "blob":  # "commit": a submodule
            continue
        entries.append((mode, oid, raw_path.decode("utf-8", "surrogateescape")))
    blobs: dict[str, bytes] = {}
    if entries:
        want = sorted({oid for _, oid, _ in entries})
        out = _run_bytes(_GIT + ["cat-file", "--batch"], str(checkout), env, "git cat-file",
                         stdin=("\n".join(want) + "\n").encode("ascii"))
        pos = 0
        for oid in want:
            nl = out.index(b"\n", pos)
            got, typ, size = out[pos:nl].decode("ascii").split(" ")
            if got != oid or typ != "blob":
                raise RuntimeError(f"git cat-file returned {got} {typ} for {oid}")
            start = nl + 1
            blobs[oid] = out[start:start + int(size)]
            pos = start + int(size) + 1
    members = [Member(prefix, "dir", 0o755, mtime)]
    dirs: set[str] = set()
    for mode, oid, path in entries:
        parts = path.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
        name = f"{prefix}/{path}"
        if mode == "120000":
            members.append(Member(name, "symlink", 0o777, mtime,
                                  linkname=blobs[oid].decode("utf-8", "surrogateescape")))
        else:
            members.append(Member(name, "file", 0o755 if mode == "100755" else 0o644, mtime,
                                  data=blobs[oid]))
    members += [Member(f"{prefix}/{d}", "dir", 0o755, mtime) for d in sorted(dirs)]
    return members


def make_dist(repo, commit, out_dir) -> Path:
    """Rebuild the release tarball of ``commit`` into ``out_dir``; returns its path.

    A checkout that tracks ``tools/gen.py`` follows the toy-project contract (D-008): it is
    checked out, ``tools/gen.py`` runs in it, and the tree is packed as
    ``<name>-<version>`` from ``tools/project.json``. Any other checkout gets the "tracked
    files" recipe: the files git tracks at the commit, packed under ``release_prefix``, with
    nothing checked out and nothing run; or, for a commit pinned to a toolchain when that
    recipe can run here, the "autoreconf" recipe (D-043): those tracked files written from git
    objects to a private directory, ``autoreconf -fi`` of the pinned toolchain run on them in a
    sandbox, and the tree packed as it is then (``rebuild.autoreconf.regenerate``, which raises
    if the step fails; there is no fallback). ``recipe`` says which a commit gets."""
    # Resolve both paths: the git commands below run with other working directories.
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = str(repo)
    if "://" not in repo:
        repo = str(Path(repo).resolve())
    work = Path(tempfile.mkdtemp(prefix=".work-", dir=out_dir))
    try:
        genv = _git_env()
        checkout = work / "checkout"
        _run(["git", "-c", "core.autocrlf=false", "clone", "-q", "--no-checkout",
              str(repo), str(checkout)], str(work), genv, "git clone")
        if not has_gen_script(checkout, commit, genv):
            ct = int(_run(_GIT + ["show", "-s", "--format=%ct", commit], str(checkout), genv,
                          "git show").strip())
            prefix = release_prefix(checkout, commit, repo, genv)
            toolchain = autoreconf.applies(commit)
            if toolchain:
                members = autoreconf.regenerate(checkout, commit, ct, prefix, toolchain, work,
                                                genv).members
            else:
                members = tracked_members(checkout, commit, ct, prefix, genv)
            dest = out_dir / f"{prefix}.tar.gz"
            write_tar_gz(members, dest)
            return dest
        _run(["git", "-c", "core.autocrlf=false", "checkout", "-q", "--detach", commit],
             str(checkout), genv, "git checkout")
        ct = int(_run(["git", "-c", "core.autocrlf=false", "show", "-s", "--format=%ct", commit],
                      str(checkout), genv, "git show").strip())
        env = dict(genv, SOURCE_DATE_EPOCH=str(ct), TZ="UTC", LC_ALL="C")
        _run([sys.executable, "tools/gen.py"], str(checkout), env, "tools/gen.py")
        meta = json.loads((checkout / "tools" / "project.json").read_text())
        prefix = f"{meta['name']}-{meta['version']}"
        members = canonical_members(checkout, ct, prefix)
        dest = out_dir / f"{prefix}.tar.gz"
        write_tar_gz(members, dest)
        return dest
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rebuild.make_dist")
    ap.add_argument("repo")
    ap.add_argument("commit")
    ap.add_argument("--out", default="output/artifacts/rebuilt")
    a = ap.parse_args(argv)
    p = make_dist(a.repo, a.commit, a.out)
    print(p)
    print(sha256_file(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
