"""Fetch the pinned real releases of data/real/releases.yaml.

    python -m testset.fetch_real [--only NAME[,NAME...]] [--dest DIR] [--releases FILE]
                                 [--no-derive] [--dev2 | --heldout3]

For every release of the selected projects:

- the repository: a bare repository at ``<dest>/git/<project>`` (created without hooks or
  templates) gets the release's tag with ``git fetch --no-tags <repository>
  refs/tags/<tag>:refs/tags/<tag>``, objects checked by ``transfer.fsckObjects``, under the
  hermetic git environment of ``rebuild.make_dist``. The tag must then point at the pinned
  commit; otherwise the tag is deleted again and the fetch fails. A commit that tracks
  ``tools/gen.py`` is refused too, because ``make_dist`` would run that file (the toy-project
  contract);
- the published tarball: downloaded to ``<dest>/downloads/<project>/<file name>`` through a
  temporary file, with a generic User-Agent, no cookies and no credentials, at most
  ``MAX_BYTES``, following redirects only to https. Its sha256 must equal the pinned one;
  otherwise nothing is kept and the fetch fails.

What is already present and verified is not fetched again, so the command is idempotent and
can be resumed after an interruption. Repository and tarball URLs must be https (file:// is
accepted for tests and local mirrors). Nothing downloaded is executed, installed, configured,
or extracted to disk: the repository is only fetched into a bare repository, and tarballs are
only hashed here (and read in memory by later steps).

Then, unless ``--no-toolchains`` is given, the toolchains that the fetched releases name
(``toolchain``, D-043) are downloaded, verified by sha256 and unpacked under
``<dest>/toolchains/`` by ``testset.toolchains``, which runs nothing either: it reads the
packages in Python, writes the files the pins list and relocates the scripts by text
replacement. They run later, and only in ``rebuild.make_dist``'s autoreconf recipe, on pinned
git checkouts and inside a sandbox (``rebuild.autoreconf``). That recipe looks for them under
``RQ_TOOLCHAINS`` (default ``output/artifacts/real/toolchains``), so with another ``--dest``
set ``RQ_TOOLCHAINS=<dest>/toolchains`` for the derive step to use them.

With the default ``--releases`` the held-out pins of data/real/releases-heldout.yaml (``split:
heldout``) and of data/real/releases-heldout2.yaml (``split: heldout2``, the well-known
libraries, D-054) are fetched and verified the same way (``--no-heldout`` leaves both out), and
the derive step builds their artifacts as well.

Two more sets are fetched only when asked for by name, each alone, and never by default:
``--dev2`` takes the pins of data/real/releases-dev2.yaml (development data, genuine releases
only) and ``--heldout3`` those of data/real/releases-heldout3.yaml (the third held-out set, which
is fetched only on purpose, after the code is frozen). Each is verified as above (the tag at the
pinned commit, the tarball's sha256 against the pin). Neither derives anything: its cases are
built afterwards by ``python -m testset.real_cases --ensure --dev2`` (or ``--heldout3``).

Unless ``--only`` or ``--no-derive`` is given, ``testset.real_cases.ensure_artifacts`` then
derives ``published/`` and ``clean/`` under ``<dest>``, so ``<dest>`` can serve as the
artifacts directory of configs/eval-real.yaml.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

from rebuild.make_dist import _git_env, has_gen_script, sha256_file

ROOT = Path(__file__).resolve().parents[2]
RELEASES_FILE = ROOT / "data" / "real" / "releases.yaml"
HELDOUT_FILE = ROOT / "data" / "real" / "releases-heldout.yaml"
HELDOUT2_FILE = ROOT / "data" / "real" / "releases-heldout2.yaml"
DEV2_FILE = ROOT / "data" / "real" / "releases-dev2.yaml"
HELDOUT3_FILE = ROOT / "data" / "real" / "releases-heldout3.yaml"
# The sets fetched only by their own flag, never by default: flag -> pins.
NAMED_SETS = {"dev2": DEV2_FILE, "heldout3": HELDOUT3_FILE}
DEFAULT_DEST = ROOT / "output" / "artifacts" / "real"
USER_AGENT = "rebuild-quorum-fetch/1"
MAX_BYTES = 8 * 1024 * 1024
ALLOWED_SCHEMES = ("https", "file")
_HEX = set("0123456789abcdef")
# Configuration for every git command: no credential helper, objects checked on fetch. Some
# messages of that check are set to ignore, each a cosmetic format defect of old history that
# the pinned commit hash still covers (D-054): ``badTimezone`` (a malformed time-zone field in an
# author or committer line; requests) and ``zeroPaddedFilemode`` (a tree entry mode written
# ``040000``; flask). Every other check stays an error.
_GIT = ["git", "-c", "core.autocrlf=false", "-c", "credential.helper=",
        "-c", "transfer.fsckObjects=true", "-c", "fetch.fsck.badTimezone=ignore",
        "-c", "fetch.fsck.zeroPaddedFilemode=ignore",
        "-c", "protocol.allow=never",
        "-c", "protocol.https.allow=always", "-c", "protocol.file.allow=always"]


class FetchError(RuntimeError):
    """A pinned value did not match, or a fetch failed."""


# ---------------------------------------------------------------- the pinned list

def _is_hex(s, n: int) -> bool:
    return isinstance(s, str) and len(s) == n and set(s) <= _HEX


def load_releases(path=None) -> list[dict]:
    """Every release of the file as a flat record: project, repository, license, version, tag,
    commit, tarball_url, tarball_sha256, published, file_name. Raises ValueError on a malformed
    entry."""
    p = Path(path) if path else RELEASES_FILE
    with open(p, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}
    out, seen = [], set()
    for proj in spec.get("projects") or []:
        name = str(proj.get("name") or "")
        if not name or "/" in name or name.startswith("."):
            raise ValueError("%s: bad project name %r" % (p, name))
        for rel in proj.get("releases") or []:
            rec = {"project": name, "split": str(proj.get("split") or "dev"),
                   "repository": str(proj.get("repository") or ""),
                   "license": str(proj.get("license") or ""),
                   "version": str(rel.get("version") or ""), "tag": str(rel.get("tag") or ""),
                   "commit": str(rel.get("commit") or ""),
                   "tarball_url": str(rel.get("tarball_url") or ""),
                   "tarball_sha256": str(rel.get("tarball_sha256") or ""),
                   "published": str(rel.get("published") or "")}
            where = "%s: %s %s" % (p, name, rec["version"])
            if not _is_hex(rec["commit"], 40):
                raise ValueError("%s: commit must be 40 lowercase hex digits" % where)
            if not _is_hex(rec["tarball_sha256"], 64):
                raise ValueError("%s: tarball_sha256 must be 64 lowercase hex digits" % where)
            if not rec["version"] or not rec["tag"] or not rec["license"]:
                raise ValueError("%s: version, tag and license are required" % where)
            if rec["published"] not in ("pypi", "github-release"):
                raise ValueError("%s: published must be pypi or github-release" % where)
            if rel.get("toolchain") is not None:
                from rebuild.autoreconf import load_toolchains
                rec["toolchain"] = str(rel["toolchain"])
                if rec["toolchain"] not in load_toolchains():
                    raise ValueError("%s: toolchain %r is not in data/real/toolchains.yaml"
                                     % (where, rec["toolchain"]))
            else:
                rec["toolchain"] = None
            for key in ("repository", "tarball_url"):
                if urllib.parse.urlsplit(rec[key]).scheme not in ALLOWED_SCHEMES:
                    raise ValueError("%s: %s must be an https URL" % (where, key))
            fname = urllib.parse.unquote(urllib.parse.urlsplit(rec["tarball_url"]).path.rsplit("/", 1)[-1])
            if not fname.endswith(".tar.gz") or "/" in fname or fname.startswith("."):
                raise ValueError("%s: the tarball must be a .tar.gz file" % where)
            rec["file_name"] = fname
            key = (name, rec["version"])
            if key in seen:
                raise ValueError("%s: listed twice" % where)
            seen.add(key)
            out.append(rec)
    return out


def repo_path(dest, rec) -> Path:
    return Path(dest) / "git" / rec["project"]


def download_path(dest, rec) -> Path:
    return Path(dest) / "downloads" / rec["project"] / rec["file_name"]


# ---------------------------------------------------------------- git

def _git(args, cwd, what) -> str:
    p = subprocess.run(_GIT + list(args), cwd=str(cwd), env=_git_env(), capture_output=True,
                       text=True, timeout=900)
    if p.returncode != 0:
        raise FetchError("%s failed (exit %d): %s" % (what, p.returncode, p.stderr.strip()[-2000:]))
    return p.stdout


def tag_commit(repo: Path, tag: str) -> str | None:
    """The commit ``refs/tags/<tag>`` of ``repo`` points at, or None."""
    if not Path(repo).is_dir():
        return None
    p = subprocess.run(_GIT + ["rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % tag],
                       cwd=str(repo), env=_git_env(), capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


_tag_commit = tag_commit


def _init_bare(repo: Path) -> None:
    if (repo / "HEAD").is_file() and (repo / "objects").is_dir():
        return
    if repo.exists():
        raise FetchError("%s exists but is not a bare git repository; remove it and rerun" % repo)
    repo.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rq-template-") as empty:  # no hooks, no templates
        _git(["init", "-q", "--bare", "--template=" + empty, str(repo)], repo.parent, "git init")
    shutil.rmtree(repo / "hooks", ignore_errors=True)


def fetch_repo(rec: dict, dest) -> str:
    """Make sure ``<dest>/git/<project>`` has the release's tag at the pinned commit.
    Returns "present" or "fetched"."""
    repo = repo_path(dest, rec)
    _init_bare(repo)
    tag, want = rec["tag"], rec["commit"]
    status = "present"
    have = _tag_commit(repo, tag)
    if have is None:
        _git(["fetch", "-q", "--no-tags", "--no-write-fetch-head", rec["repository"],
              "refs/tags/%s:refs/tags/%s" % (tag, tag)], repo, "git fetch of %s %s" % (rec["project"], tag))
        have = _tag_commit(repo, tag)
        status = "fetched"
    if have != want:
        subprocess.run(_GIT + ["update-ref", "-d", "refs/tags/%s" % tag], cwd=str(repo),
                       env=_git_env(), capture_output=True)
        raise FetchError("%s %s: tag %s points at %s, but releases.yaml pins %s; the tag was "
                         "removed again and nothing derived from it will be used"
                         % (rec["project"], rec["version"], tag, have, want))
    if has_gen_script(repo, want):
        raise FetchError("%s %s: commit %s tracks tools/gen.py, which make_dist would run; a "
                         "real project must not carry it" % (rec["project"], rec["version"], want))
    return status


# ---------------------------------------------------------------- tarballs

class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise FetchError("refusing a redirect from %s to a non-https URL" % req.full_url)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    return urllib.request.build_opener(_HttpsOnlyRedirect())


def fetch_tarball(rec: dict, dest) -> str:
    """Make sure ``<dest>/downloads/<project>/<file>`` holds the pinned tarball.
    Returns "present" or "fetched"."""
    return download_verified(rec["tarball_url"], rec["tarball_sha256"], download_path(dest, rec),
                             "%s %s" % (rec["project"], rec["version"]), "releases.yaml")


def download_verified(url: str, want: str, final: Path, what: str, pins: str,
                      max_bytes: int | None = None) -> str:
    """Make sure ``final`` holds the file at ``url`` with sha256 ``want``: kept if it already
    does, otherwise downloaded (https only, at most ``max_bytes``, default ``MAX_BYTES``) to a
    temporary file next to it and moved into place only after the check. Returns "present" or
    "fetched"."""
    limit = MAX_BYTES if max_bytes is None else int(max_bytes)
    final = Path(final)
    if final.is_file():
        if sha256_file(final) == want:
            return "present"
        print("fetch_real: %s does not have the pinned sha256; downloading it again" % final,
              file=sys.stderr)
        final.unlink()
    final.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".download-", dir=final.parent)
    tmp = Path(tmp_name)
    h, size = hashlib.sha256(), 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        with os.fdopen(fd, "wb") as out, _opener().open(req, timeout=120) as rsp:
            final_url = rsp.geturl() if hasattr(rsp, "geturl") else url
            if urllib.parse.urlsplit(final_url).scheme not in ALLOWED_SCHEMES:
                raise FetchError("%s ended at a non-https URL" % url)
            while True:
                chunk = rsp.read(1 << 16)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise FetchError("%s is larger than %d bytes; refusing it" % (url, limit))
                h.update(chunk)
                out.write(chunk)
        got = h.hexdigest()
        if got != want:
            raise FetchError("%s: the file at %s has sha256 %s, but %s pins %s; nothing was kept"
                             % (what, url, got, pins, want))
        os.replace(tmp, final)
    except OSError as e:
        raise FetchError("download of %s failed: %s" % (url, e)) from e
    finally:
        if tmp.exists():
            tmp.unlink()
    return "fetched"


# ---------------------------------------------------------------- all of it

def fetch_all(records: list[dict], dest, only=None, log=print) -> list[dict]:
    """Fetch and verify the repository and the tarball of every record (of the projects in
    ``only``, when given). Returns one status line per release."""
    dest = Path(dest)
    if only:
        known = {r["project"] for r in records}
        bad = sorted(set(only) - known)
        if bad:
            raise FetchError("--only: unknown project(s) %s" % ", ".join(bad))
        records = [r for r in records if r["project"] in only]
    rows = []
    for rec in records:
        repo = fetch_repo(rec, dest)
        tarball = fetch_tarball(rec, dest)
        rows.append({"project": rec["project"], "version": rec["version"], "repository": repo,
                     "tarball": tarball})
        log("%-10s %-8s repository %-7s tarball %s" % (rec["project"], rec["version"], repo, tarball))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="testset.fetch_real", description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default=None, help="project names, comma-separated")
    ap.add_argument("--dest", default=str(DEFAULT_DEST))
    ap.add_argument("--releases", default=str(RELEASES_FILE))
    ap.add_argument("--no-derive", action="store_true",
                    help="do not derive published/ and clean/ afterwards")
    ap.add_argument("--no-heldout", action="store_true",
                    help="with the default --releases: leave out the held-out sets' pins "
                         "(releases-heldout.yaml and releases-heldout2.yaml)")
    ap.add_argument("--no-toolchains", action="store_true",
                    help="do not download and unpack the pinned toolchains of "
                         "data/real/toolchains.yaml (the autotools releases are then rebuilt "
                         "as their tracked files)")
    named = ap.add_mutually_exclusive_group()
    named.add_argument("--dev2", action="store_true",
                       help="fetch only the pins of data/real/releases-dev2.yaml (no derive step; "
                            "then python -m testset.real_cases --ensure --dev2)")
    named.add_argument("--heldout3", action="store_true",
                       help="fetch only the pins of data/real/releases-heldout3.yaml, the third "
                            "held-out set (no derive step; then python -m testset.real_cases "
                            "--ensure --heldout3)")
    a = ap.parse_args(argv)
    only = [x.strip() for x in a.only.split(",") if x.strip()] if a.only else None
    chosen = "dev2" if a.dev2 else ("heldout3" if a.heldout3 else None)
    if chosen is not None:
        if Path(a.releases).resolve() != RELEASES_FILE.resolve():
            print("fetch_real: --%s takes its own pins; it cannot be combined with --releases" % chosen,
                  file=sys.stderr)
            return 2
        return _fetch_named(chosen, a.dest, only, not a.no_toolchains)
    try:
        records = load_releases(a.releases)
        with_heldout = (not a.no_heldout and Path(a.releases).resolve() == RELEASES_FILE.resolve())
        if with_heldout:
            records = records + load_releases(HELDOUT_FILE) + load_releases(HELDOUT2_FILE)
        fetch_all(records, a.dest, only)
        if not a.no_toolchains:
            from testset import toolchains
            wanted = sorted({r["toolchain"] for r in records if r.get("toolchain")
                             and (not only or r["project"] in only)})
            if wanted:
                toolchains.fetch_toolchains(a.dest, wanted)
                print("fetch_real: %d toolchain(s) verified and unpacked under %s"
                      % (len(wanted), toolchains.toolchains_dir(a.dest)))
    except (FetchError, ValueError, OSError) as e:
        print("fetch_real: %s" % e, file=sys.stderr)
        return 1
    print("fetch_real: %d release(s) verified under %s" % (
        len(records if not only else [r for r in records if r["project"] in only]), a.dest))
    if only or a.no_derive or Path(a.releases).resolve() != RELEASES_FILE.resolve():
        print("fetch_real: derived artifacts not built; run `python -m testset.real_cases --ensure` "
              "once every project is fetched")
        return 0
    from testset import real_cases
    try:
        real_cases.ensure_artifacts(a.dest)
        if with_heldout:
            real_cases.ensure_artifacts(a.dest, heldout=True)
            real_cases.ensure_artifacts(a.dest, heldout2=True)
    except (real_cases.MissingRealData, RuntimeError) as e:
        print("fetch_real: %s" % e, file=sys.stderr)
        return 1
    print("fetch_real: real cases ready under %s" % a.dest)
    return 0


def _fetch_named(name: str, dest, only, with_toolchains: bool) -> int:
    """``--dev2`` or ``--heldout3``: fetch and verify that set's pins alone (and the toolchains
    they name), and derive nothing."""
    try:
        records = load_releases(NAMED_SETS[name])
        fetch_all(records, dest, only)
        wanted = sorted({r["toolchain"] for r in records if r.get("toolchain")
                         and (not only or r["project"] in only)})
        if with_toolchains and wanted:
            from testset import toolchains
            toolchains.fetch_toolchains(dest, wanted)
            print("fetch_real: %d toolchain(s) verified and unpacked under %s"
                  % (len(wanted), toolchains.toolchains_dir(dest)))
    except (FetchError, ValueError, OSError) as e:
        print("fetch_real: %s" % e, file=sys.stderr)
        return 1
    n = len([r for r in records if not only or r["project"] in only])
    print("fetch_real: %d release(s) of %s verified under %s" % (n, NAMED_SETS[name].name, dest))
    print("fetch_real: derived artifacts not built; run `python -m testset.real_cases --ensure --%s`"
          % name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
