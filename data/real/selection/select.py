"""Apply the selection rule of data/real/selection/RULE.md and write the log and the selection.

    .venv/bin/python data/real/selection/select.py [--cache DIR]

Standard library plus ``packaging`` (PEP 440, PEP 503). Network use: the ranking, the PyPI JSON
API (``https://pypi.org/pypi/<name>/json`` and ``.../<name>/<version>/json``), ``git ls-remote
--tags`` of the GitHub repository, and ``raw.githubusercontent.com`` for the licence file and
the root build files at the pinned commits. Every response is kept in the cache directory (outside
the repository; default: the scratch directory named below or ``$SELECTION_CACHE``), so a rerun
from the cache makes no request and gives the same output. Nothing downloaded is executed: the
files are read as text, TOML with ``tomllib``, ``setup.cfg`` with ``configparser`` and
``setup.py`` with a regular expression.

Outputs (next to this file): ``ranking-top400.json``, ``selection-log.md``, ``selected.json``.
"""
from __future__ import annotations

import sys
import os

# This file is called select.py: when run as a script its own directory is first on sys.path
# and would shadow the standard library's select module, so that directory is dropped first.
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]

import argparse
import configparser
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

HERE = Path(__file__).resolve().parent
DEFAULT_CACHE = Path(os.environ.get(
    "SELECTION_CACHE",
    "/private/tmp/claude-501/-Users-alex-Documents-Programming-Hackathon/"
    "bc967d23-b3f7-4c54-bab8-ef8e7cc15a59/scratchpad/selection-work/cache"))
RANKING_URL = "https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json"
UA = "python-urllib"
WANT = 30
MAX_RANK = 400
MAX_SDIST = 1_000_000
USED = ["six", "idna", "colorama", "packaging", "tomli", "click", "attrs", "requests", "urllib3",
        "jinja2", "flask", "markupsafe", "pyyaml", "python-dateutil", "pluggy"]
ALLOWED = ["MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0", "0BSD",
           "Unlicense", "Zlib"]
DEV2_NUMBERS = set(range(1, 29, 3))   # 1, 4, ..., 28


class Fail(Exception):
    """A check failed: the message is the concrete reason."""

    def __init__(self, check, reason):
        super().__init__(reason)
        self.check, self.reason = check, reason


# ------------------------------------------------------------------ cache and network

class Cache:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.requests = 0

    def _key(self, kind, what):
        return self.root / (kind + "-" + hashlib.sha256(what.encode()).hexdigest()[:32])

    def get(self, url):
        """(status, body bytes). 200 and 404 are cached; anything else is retried, then raised."""
        k = self._key("http", url)
        if k.with_suffix(".body").exists():
            return int(k.with_suffix(".status").read_text()), k.with_suffix(".body").read_bytes()
        last = None
        for attempt in range(5):
            try:
                self.requests += 1
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=60) as r:
                    status, body = r.status, r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    status, body = 404, b""
                else:
                    last = e
                    time.sleep(2 * (attempt + 1))
                    continue
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
                continue
            k.with_suffix(".body").write_bytes(body)
            k.with_suffix(".status").write_text(str(status))
            return status, body
        raise RuntimeError("fetching %s failed: %s" % (url, last))

    def json(self, url):
        status, body = self.get(url)
        return None if status == 404 else json.loads(body)

    def ls_remote_tags(self, repo_url):
        """{tag name: commit} for ``git ls-remote --tags``: the peeled commit where the tag is
        annotated, the listed object otherwise. Returns None when the repository cannot be listed."""
        k = self._key("lsremote", repo_url)
        if not k.with_suffix(".txt").exists():
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
            for attempt in range(4):
                self.requests += 1
                p = subprocess.run(["git", "-c", "credential.helper=", "ls-remote", "--tags", repo_url],
                                   capture_output=True, text=True, env=env, timeout=300)
                if p.returncode == 0:
                    k.with_suffix(".txt").write_text(p.stdout)
                    break
                if "not found" in p.stderr.lower() or "could not read" in p.stderr.lower():
                    k.with_suffix(".txt").write_text("ERROR " + p.stderr.strip()[:300])
                    break
                time.sleep(3 * (attempt + 1))
            else:
                raise RuntimeError("git ls-remote %s failed: %s" % (repo_url, p.stderr[-300:]))
        text = k.with_suffix(".txt").read_text()
        if text.startswith("ERROR"):
            return None
        tags, peeled = {}, {}
        for line in text.splitlines():
            sha, _, ref = line.partition("\t")
            if not ref.startswith("refs/tags/"):
                continue
            name = ref[len("refs/tags/"):]
            if name.endswith("^{}"):
                peeled[name[:-3]] = sha
            else:
                tags[name] = sha
        return {n: peeled.get(n, s) for n, s in tags.items()}, set(peeled)


# ------------------------------------------------------------------ licence identification

_LOWER_WS = re.compile(r"\s+")


def identify_text(text: str) -> set[str]:
    """SPDX ids the text of a licence file contains, plus 'OTHER' for a non-permissive or
    unrecognised licence."""
    t = _LOWER_WS.sub(" ", text.lower())
    if "history of the software" in t and "terms and conditions for accessing or otherwise using python" in t:
        # the licence file of CPython and of projects that copy it: the PSF licence, plus the
        # historical licences it reproduces (CNRI, BeOpen, CWI) and, at the end, 0BSD
        return {"PSF-2.0"}
    ids = set()
    if "apache license" in t and "version 2.0" in t:
        ids.add("Apache-2.0")
    if "python software foundation license" in t or "psf license agreement" in t:
        ids.add("PSF-2.0")
    if "free and unencumbered software released into the public domain" in t:
        ids.add("Unlicense")
    if "altered source versions must be plainly marked" in t:
        ids.add("Zlib")
    if "permission is hereby granted, free of charge" in t:
        ids.add("MIT")
    if "redistribution and use in source and binary forms" in t:
        if "all advertising materials" in t:
            ids.add("OTHER")
        elif re.search(r"neither the name|the names? of .{0,80} may not be used|nor the names", t):
            ids.add("BSD-3-Clause")
        else:
            ids.add("BSD-2-Clause")
    if "permission to use, copy, modify, and/or distribute this software for any purpose with or without fee" in t \
            or "permission to use, copy, modify, and distribute this software for any purpose with or without fee" in t:
        ids.add("ISC" if "provided that the above copyright notice" in t else "0BSD")
    if re.search(r"gnu (lesser |library |affero )?general public license|mozilla public license|"
                 r"eclipse public license|creative commons|european union public", t):
        ids.add("OTHER")
    return ids   # empty: not recognised


_NAME_MAP = {
    "mit": "MIT", "mit license": "MIT", "the mit license": "MIT", "mit-license": "MIT",
    "bsd-2-clause": "BSD-2-Clause", "bsd 2-clause": "BSD-2-Clause", "bsd-2": "BSD-2-Clause",
    "bsd 2-clause license": "BSD-2-Clause", "simplified bsd": "BSD-2-Clause",
    "bsd-3-clause": "BSD-3-Clause", "bsd 3-clause": "BSD-3-Clause", "bsd-3": "BSD-3-Clause",
    "bsd 3-clause license": "BSD-3-Clause", "new bsd": "BSD-3-Clause", "new bsd license": "BSD-3-Clause",
    "bsd-3-clause license": "BSD-3-Clause", "3-clause bsd license": "BSD-3-Clause",
    "bsd": "BSD", "bsd license": "BSD",
    "apache-2.0": "Apache-2.0", "apache 2.0": "Apache-2.0", "apache-2": "Apache-2.0",
    "apache license 2.0": "Apache-2.0", "apache license, version 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0", "apache 2": "Apache-2.0", "apache license": "Apache-2.0",
    "apache license version 2.0": "Apache-2.0", "apache software license 2.0": "Apache-2.0",
    "apache-2.0 license": "Apache-2.0",
    "isc": "ISC", "isc license": "ISC", "isc license (iscl)": "ISC",
    "psf-2.0": "PSF-2.0", "psf": "PSF-2.0", "python software foundation license": "PSF-2.0",
    "0bsd": "0BSD", "bsd zero clause license": "0BSD",
    "unlicense": "Unlicense", "the unlicense (unlicense)": "Unlicense", "the unlicense": "Unlicense",
    "zlib": "Zlib", "zlib/libpng license": "Zlib", "zlib license": "Zlib",
}


def licence_name(raw: str):
    """Map a name to an SPDX id from the allowed list, 'BSD' (no clause count given), or
    'OTHER'. A long text is identified as a licence file is."""
    s = raw.strip()
    if not s or s.upper() in ("UNKNOWN", "NONE"):
        return None
    if len(s) > 120 or "\n" in s:
        ids = identify_text(s) or {"OTHER"}
        return ids.pop() if len(ids) == 1 else "TEXT:" + "+".join(sorted(ids))
    key = _LOWER_WS.sub(" ", s.lower())
    return _NAME_MAP.get(key, "OTHER")


def named_licences(info: dict):
    """([(source, name)], raw) the highest release names: licence expression, licence field,
    classifiers. Names are ids from the allowed list, 'BSD', or 'OTHER'."""
    out = []
    expr = (info.get("license_expression") or "").strip()
    if expr:
        for part in re.split(r"\s+(?:AND|OR)\s+|[()]", expr, flags=re.I):
            part = part.strip()
            if not part:
                continue
            if re.search(r"\sWITH\s", part, re.I):
                out.append(("license_expression", "OTHER"))
            else:
                out.append(("license_expression", part if part in ALLOWED else "OTHER"))
    lic = info.get("license") or ""
    if lic.strip():
        short = len(lic) <= 120 and "\n" not in lic
        parts = [p.strip() for p in re.split(r"\s+(?:AND|OR)\s+|[()]", lic, flags=re.I) if p.strip()] if short else [lic]
        for part in parts:
            n = licence_name(part)
            if n:
                out.append(("license", n))
    for c in info.get("classifiers") or []:
        if c.startswith("License ::"):
            last = c.split("::")[-1].strip()
            if last in ("OSI Approved",):
                continue
            out.append(("classifier", licence_name(last) or "OTHER"))
    return out


LICENCE_PATHS = ["LICENSE", "LICENSE.txt", "LICENSE.md", "LICENSE.rst", "LICENSE.APACHE", "LICENSE.APACHE2",
                 "LICENSE.BSD", "LICENSE.MIT", "LICENSE-MIT", "LICENSE-APACHE", "LICENSE-BSD",
                 "COPYING", "COPYING.txt", "COPYING.md", "LICENCE", "LICENCE.txt", "LICENCE.md",
                 "License", "License.txt", "License.md", "license", "license.txt", "license.md",
                 "licenses/LICENSE", "LICENSES/LICENSE"]


# ------------------------------------------------------------------ build file names

def build_file_names(texts: dict[str, str]):
    """{file: literal project names} for the root build files that were found."""
    out = {}
    for fname, text in texts.items():
        names = []
        if fname == "pyproject.toml":
            try:
                d = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                d = {}
            for tbl in (d.get("project") or {}, (d.get("tool") or {}).get("poetry") or {}):
                if isinstance(tbl.get("name"), str):
                    names.append(tbl["name"])
        elif fname == "setup.cfg":
            cp = configparser.RawConfigParser(strict=False)
            try:
                cp.read_string(text)
                if cp.has_option("metadata", "name"):
                    v = cp.get("metadata", "name").strip()
                    if v and not v.startswith(("attr:", "file:")):
                        names.append(v)
            except configparser.Error:
                pass
        else:
            names += re.findall(r"""\bname\s*=\s*(?:u?["']([^"'\n]+)["'])""", text)
        out[fname] = names
    return out


# ------------------------------------------------------------------ the checks

def parse_github(urls):
    found = {}
    for u in urls:
        if not isinstance(u, str):
            continue
        for m in re.finditer(r"(?:^|//|www\.)github\.com/([^/\s?#]+)/([^/\s?#]+)", u, re.I):
            owner, repo = m.group(1), m.group(2)
            if repo.lower().endswith(".git"):
                repo = repo[:-4]
            if not repo:
                continue
            found.setdefault((owner.lower(), repo.lower()), (owner, repo))
    return found


def sdist_and_wheel(files):
    sd = [f for f in files if f.get("packagetype") == "sdist" and f["filename"].endswith(".tar.gz")]
    wh = [f for f in files if f.get("packagetype") == "bdist_wheel" and f["filename"].endswith("-none-any.whl")]
    return sd, wh


def check_project(cache: Cache, name: str):
    """Run checks 1 to 6 in order. Returns the record or raises Fail."""
    norm = canonicalize_name(name)
    if norm in USED:
        raise Fail(1, "used before (%s)" % norm)
    meta = cache.json("https://pypi.org/pypi/%s/json" % norm)
    if meta is None:
        raise Fail(2, "not found on PyPI")
    versions = []
    for v, files in (meta.get("releases") or {}).items():
        try:
            pv = Version(v)
        except InvalidVersion:
            continue
        if pv.is_prerelease or pv.is_devrelease:
            continue
        if any(f.get("yanked") for f in files):
            continue
        versions.append((pv, v, files))
    if len(versions) < 2:
        raise Fail(2, "fewer than two final, unyanked releases (%d)" % len(versions))
    versions.sort(key=lambda x: x[0])
    two = versions[-2:]
    rels = []
    for pv, v, files in two:
        sd, wh = sdist_and_wheel(files)
        if not sd:
            raise Fail(2, "%s has no .tar.gz sdist" % v)
        if len(sd) > 1:
            raise Fail(2, "%s has %d .tar.gz sdists" % (v, len(sd)))
        if sd[0]["size"] > MAX_SDIST:
            raise Fail(2, "%s sdist is %d bytes (over %d)" % (v, sd[0]["size"], MAX_SDIST))
        if not wh:
            raise Fail(2, "%s has no -none-any.whl wheel" % v)
        rels.append({"version": v, "sdist": {k: sd[0][k] for k in ("filename", "url", "size")} |
                     {"sha256": sd[0]["digests"]["sha256"]}, "wheel": wh[0]["filename"]})
    top = rels[-1]["version"]
    vmeta = cache.json("https://pypi.org/pypi/%s/%s/json" % (norm, top))
    if vmeta is None:
        raise Fail(3, "no JSON for the highest release %s" % top)
    info = vmeta["info"]
    urls = list((info.get("project_urls") or {}).values()) + [info.get("home_page")]
    gh = parse_github(urls)
    if len(gh) != 1:
        raise Fail(3, "%d distinct GitHub repositories named (%s)" % (
            len(gh), ", ".join("%s/%s" % v for v in gh.values()) or "none"))
    owner, repo = next(iter(gh.values()))
    repo_url = "https://github.com/%s/%s" % (owner, repo)
    ls = cache.ls_remote_tags(repo_url)
    if ls is None:
        raise Fail(4, "git ls-remote cannot list %s" % repo_url)
    tags, annotated = ls
    for r in rels:
        v = r["version"]
        cands = set()
        for n in {name_ for name_ in (info["name"], norm)}:
            cands |= {"v" + v, v, "%s-%s" % (n, v), "%s-v%s" % (n, v), "%s_%s" % (n, v), "release-" + v}
        hit = sorted(c for c in cands if c in tags)
        if len(hit) != 1:
            raise Fail(4, "%s: %s of the candidate tags exist%s" % (
                v, "none" if not hit else str(len(hit)), "" if not hit else " (%s)" % ", ".join(hit)))
        r["tag"], r["commit"], r["tag_annotated"] = hit[0], tags[hit[0]], hit[0] in annotated
    # check 5
    names = named_licences(info)
    if not names:
        raise Fail(5, "names no licence on PyPI")
    bad = sorted({n for _, n in names if n not in ALLOWED and n != "BSD"})
    if bad:
        raise Fail(5, "PyPI names %s" % ", ".join("%s (%s)" % (n, s) for s, n in names if n in bad))
    commit = rels[-1]["commit"]
    file_ids, found = set(), []
    unrecognised = []
    for p in LICENCE_PATHS:
        st, body = cache.get("https://raw.githubusercontent.com/%s/%s/%s/%s" % (owner, repo, commit, p))
        if st == 200:
            found.append(p)
            ids = identify_text(body.decode("utf-8", "replace"))
            if not ids:
                unrecognised.append(p)   # e.g. a stub that points at the other licence files
            file_ids |= ids
    if found and not file_ids:
        raise Fail(5, "licence file(s) %s at %s not recognised" % (", ".join(found), commit[:12]))
    if not found:
        raise Fail(5, "no licence file found at %s" % commit[:12])
    if "OTHER" in file_ids:
        raise Fail(5, "licence file(s) %s at %s hold a licence that is not on the list or is unrecognised"
                   % (", ".join(found), commit[:12]))
    for _, n in names:
        if n == "BSD":
            ok = bool(file_ids & {"BSD-2-Clause", "BSD-3-Clause"})
        else:
            ok = n in file_ids
        if not ok:
            raise Fail(5, "PyPI names %s but the licence file(s) %s identify as %s" % (
                n, ", ".join(found), "+".join(sorted(file_ids))))
    licence_resolved = sorted({n for _, n in names if n != "BSD"} |
                              ({i for i in file_ids if i.startswith("BSD")} if any(n == "BSD" for _, n in names) else set()))
    # check 6
    for r in rels:
        got = {}
        for f in ("pyproject.toml", "setup.cfg", "setup.py"):
            st, body = cache.get("https://raw.githubusercontent.com/%s/%s/%s/%s" % (owner, repo, r["commit"], f))
            if st == 200:
                got[f] = body.decode("utf-8", "replace")
        if not got:
            raise Fail(6, "%s: none of pyproject.toml, setup.cfg, setup.py in the repository root" % r["version"])
        nm = build_file_names(got)
        hits = [f for f, ns in nm.items() if any(canonicalize_name(n) == norm for n in ns)]
        if not hits:
            raise Fail(6, "%s: root build files (%s) name %s, not %s" % (
                r["version"], ", ".join(got), {f: n for f, n in nm.items()}, norm))
        r["build_files_naming_project"] = hits
    return {"name": norm, "pypi_name": info["name"], "repository": repo_url, "licence_named": names,
            "licence_files": found, "licence": licence_resolved, "releases": rels}


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    args = ap.parse_args()
    cache = Cache(Path(args.cache))
    status, raw = cache.get(RANKING_URL)
    full_sha = hashlib.sha256(raw).hexdigest()
    rank = json.loads(raw)
    rows = rank["rows"]
    top = [{"rank": i + 1, "project": r["project"], "download_count": r["download_count"]}
           for i, r in enumerate(rows[:MAX_RANK])]
    (HERE / "ranking-top400.json").write_text(json.dumps({
        "source": RANKING_URL, "last_update": rank["last_update"],
        "sha256_of_downloaded_file": full_sha, "bytes_of_downloaded_file": len(raw),
        "rows": top}, indent=1) + "\n")
    log = []
    selected = []
    walked = 0
    for t in top:
        if len(selected) >= WANT:
            break
        walked = t["rank"]
        try:
            rec = check_project(cache, t["project"])
        except Fail as f:
            log.append((t["rank"], t["project"], "not taken", "check %d: %s" % (f.check, f.reason)))
            continue
        n = len(selected) + 1
        rec |= {"rank": t["rank"], "number": n, "split": "dev2" if n in DEV2_NUMBERS else "heldout3"}
        selected.append(rec)
        log.append((t["rank"], t["project"], "taken as number %d (%s)" % (n, rec["split"]), ""))
    with open(HERE / "selection-log.md", "w") as f:
        f.write("# Selection log\n\nGenerated by `select.py` from the ranking with last_update %s "
                "(sha256 of the downloaded file %s). One row per project the walk looked at. "
                "Ranks walked: %d. Qualified: %d of %d.\n\n| Rank | Project | Result | Reason |\n|---|---|---|---|\n"
                % (rank["last_update"], full_sha, walked, len(selected), WANT))
        for r, p, res, why in log:
            f.write("| %d | %s | %s | %s |\n" % (r, p, res, why.replace("|", "\\|")))
    (HERE / "selected.json").write_text(json.dumps({
        "last_update": rank["last_update"], "ranking_sha256": full_sha, "ranks_walked": walked,
        "qualified": len(selected), "projects": selected}, indent=1) + "\n")
    print("ranks walked %d, qualified %d, network requests this run %d" % (walked, len(selected), cache.requests))


if __name__ == "__main__":
    sys.exit(main())
