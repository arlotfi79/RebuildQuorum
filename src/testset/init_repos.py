"""Turn the toy projects under data/projects/ into deterministic git repositories.

Commit hashes depend only on file content, modes, messages and the fixed
author, committer and dates, so they are identical on every machine and run.
History comes from the sidecar file ``<projects_dir>/history.json``:
``{project: [{"message", "date", "paths"}, ...]}`` where ``paths`` are files,
directories or globs (relative to the project) added by that commit; the last
commit takes everything that remains.
"""
from __future__ import annotations

import datetime
import glob
import json
import os
import shutil
import subprocess
import sys

AUTHOR_NAME = "Toy Maintainer"
AUTHOR_EMAIL = "maintainer@example.org"
HISTORY_FILE = "history.json"

_GIT_FLAGS = [
    "-c", "core.autocrlf=false",
    "-c", "commit.gpgsign=false",
    "-c", "core.fileMode=true",
    "-c", "init.defaultBranch=main",
]


def _env(extra: dict | None = None) -> dict:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": "/nonexistent",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "LC_ALL": "C",
        "TZ": "UTC",
    }
    if extra:
        env.update(extra)
    return env


def _git(repo: str, *args: str, env: dict | None = None) -> str:
    done = subprocess.run(
        ["git", *_GIT_FLAGS, *args], cwd=repo, env=_env(env),
        check=True, capture_output=True, text=True,
    )
    return done.stdout


def _epoch(iso: str) -> int:
    when = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return int(when.timestamp())


def _list_files(root: str) -> list[str]:
    out = []
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            out.append(os.path.relpath(os.path.join(base, name), root))
    return sorted(out)


def _expand(root: str, patterns: list[str]) -> list[str]:
    found: set[str] = set()
    for pat in patterns:
        for hit in glob.glob(os.path.join(root, pat), recursive=True):
            if os.path.isdir(hit):
                found.update(os.path.relpath(os.path.join(hit, f), root)
                             for f in _list_files(hit))
            else:
                found.add(os.path.relpath(hit, root))
    return sorted(found)


def _copy_file(src_root: str, dst_root: str, rel: str) -> None:
    src = os.path.join(src_root, rel)
    dst = os.path.join(dst_root, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    executable = bool(os.stat(src).st_mode & 0o111)
    os.chmod(dst, 0o755 if executable else 0o644)


def _build_repo(src: str, repo: str, history: list[dict]) -> str:
    if os.path.lexists(repo):
        shutil.rmtree(repo)
    os.makedirs(repo)
    empty_template = os.path.join(repo, ".git-template-none")
    # No hooks or templates: keep the repository fully hermetic.
    os.makedirs(empty_template)
    _git(repo, "init", "-q", "-b", "main", "--template=" + empty_template)
    shutil.rmtree(empty_template)

    remaining = set(_list_files(src))
    for i, step in enumerate(history):
        last = i == len(history) - 1
        if last:
            chosen = sorted(remaining)
        else:
            chosen = [p for p in _expand(src, step["paths"]) if p in remaining]
        if not chosen:
            raise ValueError("commit %r in %s adds no files" % (step["message"], src))
        for rel in chosen:
            _copy_file(src, repo, rel)
            remaining.discard(rel)
        _git(repo, "add", "--", *chosen)
        stamp = "%d +0000" % _epoch(step["date"])
        _git(repo, "commit", "-q", "--no-verify", "--no-gpg-sign",
             "-m", step["message"], env={
                 "GIT_AUTHOR_NAME": AUTHOR_NAME,
                 "GIT_AUTHOR_EMAIL": AUTHOR_EMAIL,
                 "GIT_AUTHOR_DATE": stamp,
                 "GIT_COMMITTER_NAME": AUTHOR_NAME,
                 "GIT_COMMITTER_EMAIL": AUTHOR_EMAIL,
                 "GIT_COMMITTER_DATE": stamp,
             })
    return _git(repo, "rev-parse", "HEAD").strip()


def init_repos(projects_dir: str = "data/projects",
               out_dir: str = "output/artifacts/git") -> dict[str, dict]:
    """Recreate one repository per project; return name -> info dict."""
    with open(os.path.join(projects_dir, HISTORY_FILE), encoding="utf-8") as fh:
        history = json.load(fh)
    os.makedirs(out_dir, exist_ok=True)
    result: dict[str, dict] = {}
    for entry in sorted(os.listdir(projects_dir)):
        src = os.path.join(projects_dir, entry)
        meta_path = os.path.join(src, "tools", "project.json")
        if not os.path.isfile(meta_path):
            continue
        with open(meta_path, encoding="utf-8") as fh:
            meta = json.load(fh)
        repo = os.path.join(out_dir, meta["name"])
        commit = _build_repo(src, repo, history[meta["name"]])
        result[meta["name"]] = {
            "path": repo,
            "commit": commit,
            "name": meta["name"],
            "version": meta["version"],
        }
    return result


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    projects_dir = argv[0] if len(argv) > 0 else "data/projects"
    out_dir = argv[1] if len(argv) > 1 else "output/artifacts/git"
    for name, info in init_repos(projects_dir, out_dir).items():
        print("%s\t%s\t%s" % (name, info["commit"], info["path"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
