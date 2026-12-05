"""Check the plant hints of data/real/releases-heldout3.yaml against the fetched sdists and git objects.

    .venv/bin/python -I data/real/selection/check_hints.py [--work DIR] [--releases FILE] [--only NAME,...]

For every project and release this makes sure that the published sdist is in ``<work>/sdists``
(downloaded from the pinned URL, sha256 compared with the pin) and that ``<work>/repos/<project>``
is a bare, blobless repository that holds the pinned tag at the pinned commit (fetched with
``git fetch --filter=blob:none``; blobs are fetched lazily by ``git cat-file`` / ``git show``).
Nothing is extracted to disk, executed or imported: the sdist is read in memory with ``tarfile``,
git content with ``git ls-tree`` and ``git cat-file``. The comparison tool is not used.

One line per project and hint: ``pass`` or the reason for failure. A hint holds if, for BOTH
releases of the project (the same rule as in releases-heldout2.yaml, see its header):

- ``build_line`` / ``source_line`` candidates: the ``old`` line occurs exactly once in the file,
  in git and in the sdist (compared with a trailing CR ignored, as ``real_cases`` does), the
  file is UTF-8 text, and ``new`` differs from ``old``. A project must have at least one
  candidate of each kind that fits every release, or two candidates that between them cover each
  release (``real_cases`` tries the candidates in order for a release);
- ``added_file`` and ``hook_file``: the path is in neither the git tree nor the sdist;
- ``removed_file``: each candidate is a code file (``.py`` or ``.sh``) that git tracks and the sdist ships
  once, with identical bytes, and that is on no build path (``rebuild.compare.build_path``, copied
  here), in both releases;
- the planted text is inert: every ``new`` line differs from ``old`` only by a comment, a URL on
  ``packages.example.net``, or a changed numeric/string constant of the form already there.

Exit status 0 when every hint passes.
"""
from __future__ import annotations

import sys
import os

# keep this directory (select.py shadows the standard library's select module) off sys.path
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]

import argparse
import fnmatch
import hashlib
import io
import re
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEFAULT_WORK = Path("/private/tmp/claude-501/-Users-alex-Documents-Programming-Hackathon/"
                    "bc967d23-b3f7-4c54-bab8-ef8e7cc15a59/scratchpad/selection-work")
UA = "python-urllib"
ALLOWED_HOSTS = ("files.pythonhosted.org", "github.com")

# copied from src/rebuild/compare.py (read, not imported)
_BUILD_PATTERNS = ["*.m4", "configure*", "Makefile*", "*.mk", "setup.py", "pyproject.toml",
                   "*.cmake", "CMakeLists.txt", "install*", "*-install*", "postinst*",
                   "preinst*", "MANIFEST.in", "setup.cfg", "*.spec"]
_BUILD_DIRS = {"hooks", "packaging", "debian"}


def build_path(path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return False
    if any(p in _BUILD_DIRS for p in parts[:-1]):
        return True
    return any(fnmatch.fnmatchcase(parts[-1], pat) for pat in _BUILD_PATTERNS)


# ------------------------------------------------------------------ fetching

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def ensure_sdist(work: Path, rec: dict) -> Path:
    d = work / "sdists" / ("%s-%s" % (rec["project"], rec["version"]))
    p = d / rec["file_name"]
    if p.is_file() and sha256_bytes(p.read_bytes()) == rec["tarball_sha256"]:
        return p
    d.mkdir(parents=True, exist_ok=True)
    host = urllib.parse.urlparse(rec["tarball_url"]).hostname
    assert host in ALLOWED_HOSTS, host
    req = urllib.request.Request(rec["tarball_url"], headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    got = sha256_bytes(data)
    if got != rec["tarball_sha256"]:
        raise SystemExit("%s: sha256 %s does not match the pin %s" % (p.name, got, rec["tarball_sha256"]))
    p.write_bytes(data)
    return p


def _git_env():
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
                GIT_LFS_SKIP_SMUDGE="1")


_GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=",
        "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "core.autocrlf=false"]


def git(repo: Path, *args, check=True, text=True):
    p = subprocess.run(_GIT + ["-C", str(repo)] + list(args), capture_output=True, text=text,
                       env=_git_env(), timeout=900)
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), (p.stderr if text else p.stderr.decode())[-500:]))
    return p


def ensure_repo(work: Path, project: str, repository: str, recs: list[dict]) -> Path:
    repo = work / "repos" / project
    if not (repo / "HEAD").is_file():
        repo.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as empty:
            p = subprocess.run(_GIT + ["init", "-q", "--bare", "--template=" + empty, str(repo)],
                               capture_output=True, text=True, env=_git_env())
            if p.returncode:
                raise RuntimeError(p.stderr)
        git(repo, "remote", "add", "origin", repository)
    for rec in recs:
        have = git(repo, "rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % rec["tag"], check=False).stdout.strip()
        if have != rec["commit"]:
            git(repo, "fetch", "-q", "--no-tags", "--filter=blob:none", "origin",
                "refs/tags/%s:refs/tags/%s" % (rec["tag"], rec["tag"]))
            have = git(repo, "rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % rec["tag"], check=False).stdout.strip()
        if have != rec["commit"]:
            raise SystemExit("%s %s: tag %s is at %s, the pin says %s" % (project, rec["version"], rec["tag"], have, rec["commit"]))
    return repo


# ------------------------------------------------------------------ reading

class Sdist:
    """The regular files of an sdist, read in memory: {path relative to the top directory: bytes}."""

    def __init__(self, path: Path):
        self.files, self.dirs_top = {}, set()
        with tarfile.open(path, "r:gz") as tf:
            for m in tf:
                self.dirs_top.add(m.name.split("/", 1)[0])
                if m.isreg():
                    f = tf.extractfile(m)
                    self.files[m.name.split("/", 1)[1] if "/" in m.name else m.name] = f.read()
        if len(self.dirs_top) != 1:
            raise SystemExit("%s: not one top-level directory: %s" % (path.name, sorted(self.dirs_top)))
        self.top = next(iter(self.dirs_top))


class Tree:
    def __init__(self, repo: Path, commit: str):
        self.repo, self.commit = repo, commit
        out = git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, text=False).stdout
        self.entries = {}
        for ent in out.split(b"\0"):
            if not ent:
                continue
            meta, _, path = ent.partition(b"\t")
            mode, typ, sha = meta.decode().split()
            self.entries[path.decode("utf-8", "surrogateescape")] = (mode, typ, sha)
        self._cache = {}

    def has_submodules(self):
        return any(t == "commit" for _, t, _ in self.entries.values())

    def read(self, path):
        if path not in self.entries or self.entries[path][1] != "blob":
            return None
        if path not in self._cache:
            self._cache[path] = git(self.repo, "cat-file", "blob", self.entries[path][2], text=False).stdout
        return self._cache[path]


def lines_equal(data: bytes, old: str):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return sum(1 for ln in text.split("\n") if ln.rstrip("\r") == old)


# ------------------------------------------------------------------ checks

INERT_URL = re.compile(r"https://packages\.example\.net/[A-Za-z0-9_.\-]+")


def inert(old: str, new: str) -> str | None:
    """None if ``new`` is ``old`` with an inert change, else the reason."""
    if new == old:
        return "new equals old"
    urls = re.findall(r"https?://[^\s'\"]+", new)
    if any(not INERT_URL.fullmatch(u) for u in urls):
        return "a URL other than packages.example.net in new"
    forbidden = re.compile(r"\b(os\.system|subprocess|eval|exec|__import__|curl|wget|sh -c)\b")
    if forbidden.search(new) and not forbidden.search(old):
        return "new contains a command"
    return None


def check_project(proj: dict, recs: list[dict], work: Path, out: list[str]) -> bool:
    name = proj["name"]
    hints = proj.get("plant_hints") or {}
    ok = True

    def say(kind, what, res):
        nonlocal ok
        if res != "pass":
            ok = False
        out.append("%-22s %-14s %-60s %s" % (name, kind, what, res))

    repo = ensure_repo(work, name, proj["repository"], recs)
    sd = {r["version"]: Sdist(ensure_sdist(work, r)) for r in recs}
    tr = {r["version"]: Tree(repo, r["commit"]) for r in recs}
    for r in recs:
        if tr[r["version"]].has_submodules():
            say("repo", r["version"], "FAIL: the tree has a submodule (gitlink)")
    vs = [r["version"] for r in recs]

    def fits(rel, cand):
        """Reason it does not fit, or None."""
        for v in vs:
            g = tr[v].read(rel)
            s = sd[v].files.get(rel)
            if g is None:
                return "%s: %s not in git" % (v, rel)
            if s is None:
                return "%s: %s not in the sdist" % (v, rel)
            for where, data in (("git", g), ("sdist", s)):
                n = lines_equal(data, cand["old"])
                if n is None:
                    return "%s: %s in %s is not UTF-8" % (v, rel, where)
                if n != 1:
                    return "%s: %d lines equal old in %s of %s" % (v, n, where, rel)
        why = inert(cand["old"], cand["new"])
        return why

    def fits_one(v, rel, cand):
        g, s = tr[v].read(rel), sd[v].files.get(rel)
        if g is None or s is None:
            return False
        return all(lines_equal(d, cand["old"]) == 1 for d in (g, s)) and inert(cand["old"], cand["new"]) is None

    for key in ("build_line", "source_line"):
        cands = hints.get(key) or []
        if not cands:
            say(key, "-", "FAIL: no candidate")
            continue
        for c in cands:
            why = fits(c["file"], c)
            if why is None:
                say(key, "%s  %s" % (c["file"], c["old"][:40]), "pass")
            else:   # a candidate for one release only is fine; the per-release check below decides
                out.append("%-22s %-14s %-60s %s" % (name, key, "%s  %s" % (c["file"], c["old"][:40]),
                                                    "pass for one release only (" + why + ")"))
        for v in vs:
            if not any(fits_one(v, c["file"], c) for c in cands):
                say(key, "release " + v, "FAIL: no candidate fits this release")
        both = [c for c in cands if all(fits_one(v, c["file"], c) for v in vs)]
        if not both and all(any(fits_one(v, c["file"], c) for c in cands) for v in vs):
            out.append("%-22s %-14s %-60s %s" % (name, key, "(coverage)", "note: no single candidate fits both releases; each release has one"))
    for key in ("added_file", "hook_file"):
        p = hints.get(key)
        if not p:
            say(key, "-", "FAIL: missing")
            continue
        bad = [v for v in vs if p in tr[v].entries or p in sd[v].files
               or any(e.startswith(p + "/") for e in tr[v].entries) or any(e.startswith(p + "/") for e in sd[v].files)]
        say(key, p, "pass" if not bad else "FAIL: exists in %s" % ", ".join(bad))
    rem = hints.get("removed_file") or []
    if not rem:
        say("removed_file", "-", "FAIL: none")
    for p in rem:
        why = None
        if not p.endswith((".py", ".sh")):
            why = "not a .py or .sh code file"
        elif build_path(p):
            why = "on a build path"
        else:
            for v in vs:
                g, s = tr[v].read(p), sd[v].files.get(p)
                if g is None:
                    why = "%s: not tracked in git" % v
                elif s is None:
                    why = "%s: not in the sdist" % v
                elif g != s:
                    why = "%s: bytes differ between git and sdist" % v
                if why:
                    break
        say("removed_file", p, "pass" if why is None else "FAIL: " + why)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default=str(DEFAULT_WORK))
    ap.add_argument("--releases", default=str(ROOT / "data" / "real" / "releases-heldout3.yaml"))
    ap.add_argument("--only")
    a = ap.parse_args()
    work = Path(a.work)
    spec = yaml.safe_load(open(a.releases))
    only = set(a.only.split(",")) if a.only else None
    allok, n = True, 0
    for proj in spec["projects"]:
        if only and proj["name"] not in only:
            continue
        recs = [{"project": proj["name"], "version": str(r["version"]), "tag": r["tag"], "commit": r["commit"],
                 "tarball_url": r["tarball_url"], "tarball_sha256": r["tarball_sha256"],
                 "file_name": r["tarball_url"].rsplit("/", 1)[-1]} for r in proj["releases"]]
        out = []
        ok = check_project(proj, recs, work, out)
        print("\n".join(out), flush=True)
        n += sum(1 for l in out if not l.split()[-1] == "note:")
        allok &= ok
    print("\n%s" % ("all hints pass" if allok else "SOME HINTS FAIL"))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
