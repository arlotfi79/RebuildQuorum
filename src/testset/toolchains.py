"""Download, verify and unpack the pinned toolchains of data/real/toolchains.yaml (D-043).

    python -m testset.toolchains [--dest DIR] [--only NAME[,NAME...]]

``make fetch-real`` calls ``fetch_toolchains`` after the releases. For every package of every
toolchain:

- the file is downloaded to ``<dest>/toolchain-packages/<file name>`` the way the release
  tarballs are (``fetch_real.download_verified``: https only, a generic User-Agent, at most
  ``fetch_real.MAX_BYTES``, through a temporary file) and kept only if its sha256 is the pinned
  one. The check is by hash; no signature is checked;
- it is read in memory, never run: a ``deb`` is parsed as an ar archive in Python and its
  ``data.tar.*`` member decompressed in Python (gzip, xz, or zstd through the pinned
  ``zstandard`` package); a ``tar.xz`` is decompressed with ``lzma``. ``tarfile`` only reads the
  archive; the members the pin's ``take`` list names are written out by this module, with no
  absolute path, no ``..``, no hard link and no link that leaves the toolchain directory;
- the scripts are relocated by text replacement, as in the builder's trial: in every regular
  file of ``usr/bin``, in ``usr/share/autoconf/autom4te.cfg`` and in
  ``usr/share/automake-*/Automake/Config.pm``, ``/usr/share/`` becomes ``<prefix>/usr/share/``,
  ``'/usr/bin/<tool>'`` becomes ``'<prefix>/usr/bin/<tool>'`` for the autotools programs, and
  ``/usr/bin/m4`` becomes ``<prefix>/usr/bin/m4``, a file that is never created: the scripts
  read the m4 to use from ``$M4``, which the recipe always sets (rebuild.autoreconf), so a run
  without it fails instead of quietly using another m4. Each ``usr/bin/<name>-<version>``
  also gets the link ``usr/bin/<name>`` that Debian's alternatives would have made.

The toolchain is assembled in a temporary directory next to ``<dest>/toolchains/<name>/`` and
moved there with a stamp (``rebuild.autoreconf.STAMP``: name, digest of the pins, final path)
written last. A toolchain whose stamp matches is left alone, so a refetch is idempotent; a
stale one (other pins, or the directory moved) is rebuilt from the verified packages. Nothing
from a package is executed here.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import lzma
import os
import posixpath
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

from rebuild import autoreconf
from testset import fetch_real
from testset.fetch_real import FetchError

PACKAGES_DIR = "toolchain-packages"
TOOLCHAINS_DIR = "toolchains"
TOOLS = ("autoconf", "autoheader", "autom4te", "autoreconf", "automake", "aclocal")


def package_path(dest, pkg: dict) -> Path:
    return Path(dest) / PACKAGES_DIR / pkg["file_name"]


def toolchains_dir(dest) -> Path:
    return Path(dest) / TOOLCHAINS_DIR


# ---------------------------------------------------------------- reading packages (in memory)

def ar_members(data: bytes):
    """(name, bytes) of every member of an ar archive (the .deb container), in order."""
    if data[:8] != b"!<arch>\n":
        raise FetchError("not an ar archive")
    i = 8
    while i + 60 <= len(data):
        hdr = data[i:i + 60]
        i += 60
        if hdr[58:60] != b"`\n":
            raise FetchError("malformed ar member header")
        name = hdr[:16].decode("ascii", "replace").strip().rstrip("/")
        size = int(hdr[48:58].decode("ascii").strip())
        if i + size > len(data):
            raise FetchError("truncated ar member %s" % name)
        yield name, data[i:i + size]
        i += size + (size & 1)


def _zstd(blob: bytes) -> bytes:
    try:
        import zstandard
    except ImportError:
        raise FetchError("unpacking a zstd-compressed package needs the zstandard package of "
                         "requirements.txt (run `make setup`)") from None
    return zstandard.ZstdDecompressor().stream_reader(io.BytesIO(blob)).read()


def _decompress(name: str, blob: bytes) -> bytes:
    if name.endswith(".zst"):
        return _zstd(blob)
    if name.endswith(".xz"):
        return lzma.decompress(blob)
    if name.endswith(".gz"):
        return gzip.decompress(blob)
    if name.endswith(".tar"):
        return blob
    raise FetchError("unsupported compression of %s" % name)


def package_tar(pkg: dict, data: bytes) -> bytes:
    """The uncompressed tar that the package's files are in."""
    if pkg["kind"] == "deb":
        found = [(n, b) for n, b in ar_members(data) if n.startswith("data.tar")]
        if len(found) != 1:
            raise FetchError("%s: expected one data.tar member, found %d" % (pkg["file_name"], len(found)))
        return _decompress(*found[0])
    if pkg["kind"] == "tar.xz":
        return lzma.decompress(data)
    raise FetchError("unknown package kind %r" % pkg["kind"])


def _norm(name: str) -> str:
    n = name[2:] if name.startswith("./") else name
    n = n.rstrip("/")
    if n in ("", "."):
        return ""
    if n.startswith("/") or any(p in ("", ".", "..") for p in n.split("/")):
        raise FetchError("refusing archive member %r" % name)
    return n


def _selected(name: str, entry: str) -> bool:
    if entry.endswith("/"):
        return name == entry[:-1] or name.startswith(entry)
    return name == entry


# ---------------------------------------------------------------- writing the toolchain

def _place(root: Path, rel: str) -> Path:
    dest = root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    return dest


def _link_ok(rel: str, target: str) -> bool:
    if target.startswith("/"):
        return False
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
    return not (joined == ".." or joined.startswith("../") or joined.startswith("/"))


def unpack_package(pkg: dict, data: bytes, root: Path) -> list[str]:
    """Write the members ``pkg["take"]`` names from the package bytes under ``root``; returns
    the paths written. Raises FetchError when an entry matches nothing or a member is unsafe."""
    raw = package_tar(pkg, data)
    written = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
        members = [(m, _norm(m.name)) for m in tf.getmembers()]
        by_name = {n: m for m, n in members if n}
        for entry in pkg["take"]:
            if isinstance(entry, dict):
                m = by_name.get(entry["from"])
                if m is None or not m.isreg():
                    raise FetchError("%s: %s is not a regular file in the package"
                                     % (pkg["file_name"], entry["from"]))
                dest = _place(root, entry["to"])
                dest.write_bytes(tf.extractfile(m).read())
                dest.chmod(int(entry["mode"], 8))
                written.append(entry["to"])
                continue
            hits = [(m, n) for m, n in members if n and _selected(n, entry)]
            if not hits:
                raise FetchError("%s: nothing in the package matches %r" % (pkg["file_name"], entry))
            for m, n in hits:
                if m.isdir():
                    (root / n).mkdir(parents=True, exist_ok=True)
                elif m.isreg():
                    dest = _place(root, n)
                    dest.write_bytes(tf.extractfile(m).read())
                    dest.chmod(0o755 if m.mode & 0o100 else 0o644)
                elif m.issym():
                    if not _link_ok(n, m.linkname):
                        raise FetchError("%s: link %s -> %s leaves the toolchain"
                                         % (pkg["file_name"], n, m.linkname))
                    os.symlink(m.linkname, _place(root, n))
                else:
                    raise FetchError("%s: member %s is neither a file, a link nor a directory"
                                     % (pkg["file_name"], n))
                written.append(n)
    return written


def relocate(root: Path, prefix: str) -> list[str]:
    """Point the scripts under ``root`` at ``prefix`` by text replacement (module docstring);
    returns the files changed. ``prefix`` is the toolchain's final absolute path."""
    if not autoreconf.SAFE_PREFIX.fullmatch(prefix):
        raise FetchError("the toolchain path %s holds characters the relocation does not allow" % prefix)
    files = []
    bindir = root / "usr" / "bin"
    if bindir.is_dir():
        files += sorted(p for p in bindir.iterdir() if p.is_file() and not p.is_symlink())
    cfg = root / "usr" / "share" / "autoconf" / "autom4te.cfg"
    if cfg.is_file():
        files.append(cfg)
    files += sorted((root / "usr" / "share").glob("automake-*/Automake/Config.pm"))
    changed = []
    for p in files:
        s = p.read_text(encoding="latin-1")
        t = s.replace("/usr/bin/m4", prefix + "/usr/bin/m4")
        t = t.replace("/usr/share/", prefix + "/usr/share/")
        for tool in TOOLS:
            t = t.replace("'/usr/bin/%s'" % tool, "'%s/usr/bin/%s'" % (prefix, tool))
        if t != s:
            mode = p.stat().st_mode
            p.write_text(t, encoding="latin-1")
            p.chmod(mode & 0o777)
            changed.append(p.relative_to(root).as_posix())
    if bindir.is_dir():
        for link in sorted(bindir.glob("*-[0-9]*")):
            plain = link.with_name(link.name.split("-")[0])
            if not plain.exists() and not plain.is_symlink():
                plain.symlink_to(link.name)
    return changed


def _stamp_for(tc: dict, final: Path) -> dict:
    return {"name": tc["name"], "pins_sha256": autoreconf.pins_digest(tc), "prefix": str(final)}


def unpack_toolchain(tc: dict, dest) -> str:
    """Make sure ``<dest>/toolchains/<name>/`` holds the toolchain, relocated, with its stamp.
    Returns "present" or "unpacked". The packages must already be downloaded and verified."""
    base = toolchains_dir(dest)
    base.mkdir(parents=True, exist_ok=True)
    final = base.resolve() / tc["name"]
    want = _stamp_for(tc, final)
    stamp = final / autoreconf.STAMP
    if stamp.is_file():
        try:
            if json.loads(stamp.read_text(encoding="utf-8")) == want:
                return "present"
        except ValueError:
            pass
    tmp = Path(tempfile.mkdtemp(prefix=".%s-" % tc["name"], dir=base))
    try:
        for pkg in tc["packages"]:
            path = package_path(dest, pkg)
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != pkg["sha256"]:
                raise FetchError("%s does not have the pinned sha256" % path)
            unpack_package(pkg, data, tmp)
        relocate(tmp, str(final))
        (tmp / autoreconf.STAMP).write_text(json.dumps(want, sort_keys=True) + "\n", encoding="utf-8")
        tmp.chmod(0o755)
        if final.exists() or final.is_symlink():
            shutil.rmtree(final)
        os.replace(tmp, final)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return "unpacked"


def fetch_toolchains(dest, only=None, log=print, toolchains=None) -> list[dict]:
    """Download and verify every package of every pinned toolchain (of those in ``only``), then
    unpack each toolchain. Returns one status row per toolchain."""
    tcs = toolchains if toolchains is not None else autoreconf.load_toolchains()
    if only:
        bad = sorted(set(only) - set(tcs))
        if bad:
            raise FetchError("unknown toolchain(s) %s" % ", ".join(bad))
        tcs = {k: v for k, v in tcs.items() if k in only}
    rows = []
    for name, tc in tcs.items():
        got = [fetch_real.download_verified(pkg["url"], pkg["sha256"], package_path(dest, pkg),
                                            "toolchain %s, %s" % (name, pkg["file_name"]), "toolchains.yaml")
               for pkg in tc["packages"]]
        status = unpack_toolchain(tc, dest)
        rows.append({"toolchain": name, "packages": got, "unpacked": status})
        log("%-24s packages %s, %s" % (name, " ".join(got), status))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="testset.toolchains", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", default=str(fetch_real.DEFAULT_DEST))
    ap.add_argument("--only", default=None, help="toolchain names, comma-separated")
    a = ap.parse_args(argv)
    only = [x.strip() for x in a.only.split(",") if x.strip()] if a.only else None
    try:
        fetch_toolchains(a.dest, only)
    except (FetchError, ValueError, OSError) as e:
        print("toolchains: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
