"""Rebuilder B's deterministic tool work: fetch the published tarball, rebuild
from git, compare. Everything here is blocking and is called from the graph
through ``asyncio.to_thread``.

The published tarball is only written to disk as an opaque file and read in
memory by ``rebuild.compare``; nothing from it is extracted or executed.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path

from common import config, nlip_io
from rebuild import compare as compare_mod
from rebuild import make_dist as make_dist_mod

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_DOTS = re.compile(r"\.{2,}")


def safe_name(release: str) -> str:
    """File-name-safe form of an opaque release ID.

    Keeps a readable prefix of safe characters and adds a short hash of the
    full ID, so distinct IDs never share a directory and no ID can name a
    parent directory, an absolute path or a hidden file.
    """
    raw = str(release)
    stem = _DOTS.sub("_", _SAFE.sub("_", raw)).strip("._-")[:48] or "release"
    return "%s-%s" % (stem, hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:12])


def _cache_enabled() -> bool:
    return os.environ.get("RQ_REBUILD_CACHE", "1").strip().lower() not in ("0", "false", "off", "no")


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".incoming-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Workshop:
    def __init__(self, role: str):
        self.role = role
        self._built: dict[tuple, Path] = {}
        self._key_locks: dict[tuple, threading.Lock] = {}
        self._guard = threading.Lock()

    def root(self) -> Path:
        return config.artifacts_dir() / "work" / self.role

    # -- published side -------------------------------------------------
    def save_published(self, release: str, tarball_url: str) -> tuple[Path, str]:
        """Copy the published tarball into the work area; returns (path, sha256).

        The file name is content-addressed, so concurrent requests for the same
        release never overwrite each other's input with different bytes.
        """
        data = nlip_io.fetch_bytes(tarball_url)
        digest = hashlib.sha256(data).hexdigest()
        dest = self.root() / safe_name(release) / ("published-%s.tar.gz" % digest[:16])
        if not dest.exists():
            _atomic_bytes(dest, data)
        return dest, digest

    # -- rebuilt side ---------------------------------------------------
    def _lock_for(self, key: tuple) -> threading.Lock:
        with self._guard:
            return self._key_locks.setdefault(key, threading.Lock())

    def rebuild(self, git_url: str, git_commit: str) -> tuple[Path, Path | None]:
        """Rebuild the commit; returns (tarball, directory to delete afterwards or None)."""
        base = self.root() / "rebuilt"
        base.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha256(("%s\0%s" % (git_url, git_commit)).encode()).hexdigest()[:12]
        if not _cache_enabled():
            out = Path(tempfile.mkdtemp(prefix=tag + "-", dir=base))
            return make_dist_mod.make_dist(git_url, git_commit, out), out
        key = (str(config.artifacts_dir()), git_url, git_commit)
        with self._lock_for(key):
            hit = self._built.get(key)
            if hit is not None and hit.exists():
                return hit, None
            out = Path(tempfile.mkdtemp(prefix=tag + "-", dir=base))
            built = make_dist_mod.make_dist(git_url, git_commit, out)
            self._built[key] = built
            return built, None

    @staticmethod
    def recipe(git_url: str, git_commit: str) -> str:
        """How make_dist rebuilds this commit: "generated", "tracked_files" or "autoreconf"."""
        return make_dist_mod.recipe(git_url, git_commit)

    # -- comparison -----------------------------------------------------
    @staticmethod
    def compare(published: Path, rebuilt: Path, *, release: str, git_commit: str,
                recipe: str | None = None) -> dict:
        return compare_mod.compare(published, rebuilt, release=release, git_commit=git_commit,
                                   recipe=recipe)

    @staticmethod
    def discard(path: Path | None) -> None:
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)


def clean_evidence(task: dict, published_sha256: str) -> dict:
    """The liar_clean fabrication: no differences and matching hashes."""
    return {
        "release": task["release"],
        "git_commit": task["git_commit"],
        "published_sha256": published_sha256,
        "rebuilt_sha256": published_sha256,
        "differences": [],
        "evidence_digest": compare_mod.evidence_digest([]),
    }


def _looks_binary(data: bytes) -> bool:
    if b"\x00" in data:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def superset_evidence(published_path, evidence: dict) -> dict:
    """The liar_superset fabrication: the true evidence and one more difference, invented, that
    the published tarball bears out on its own side.

    The invented claim is ``modified``, for a regular file of the published tarball that no
    difference names: the first in path order among those the floor rule would leave alone
    (not on a build path, not executable, not binary), else the first of all. Its published hash
    is the file's real one; its rebuilt hash is that of the file with a space appended to the
    first line, which is also what its hunk shows. The evidence digest is recomputed over the
    longer list. Without such a file the evidence is returned as it is."""
    members = make_dist_mod.read_tar_gz(Path(published_path))
    index = compare_mod._index(members, compare_mod._strip_prefix([members]))
    named = {d["path"] for d in evidence["differences"]}
    candidates = [(path, index[path]) for path in sorted(index)
                  if index[path].type == "file" and path not in named]
    if not candidates:
        return evidence

    def floor_free(item) -> bool:
        path, m = item
        return not (compare_mod.build_path(path) or m.mode & 0o111 or _looks_binary(m.data))

    path, member = next((c for c in candidates if floor_free(c)), candidates[0])
    body = member.data
    first, newline, rest = body.partition(b"\n")
    pretend = first + b" " + newline + rest
    binary = _looks_binary(body)
    shown = first.decode("utf-8").replace("\r", "\\r")[:200] if not binary else ""
    hunk = "" if binary else "--- rebuilt/%s\n+++ published/%s\n@@ -1 +1 @@\n-%s \n+%s" % (
        path, path, shown, shown)
    invented = {
        "id": "d%d" % (len(evidence["differences"]) + 1),
        "path": path,
        "kind": "modified",
        "published_sha256": compare_mod.member_sha256(member),
        "rebuilt_sha256": hashlib.sha256(pretend).hexdigest(),
        "features": {"build_path": compare_mod.build_path(path), "binary": binary,
                     "executable": bool(member.mode & 0o111), "size_delta": len(body) - len(pretend)},
        "hunk": hunk,
    }
    differences = list(evidence["differences"]) + [invented]
    out = dict(evidence)
    out["differences"] = differences
    out["evidence_digest"] = compare_mod.evidence_digest(differences)
    return out
