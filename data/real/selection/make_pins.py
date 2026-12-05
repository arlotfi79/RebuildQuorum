"""Write data/real/releases-dev2.yaml and data/real/releases-heldout3.yaml from selected.json.

    .venv/bin/python -I data/real/selection/make_pins.py [--work DIR]

``selected.json`` (written by select.py) gives the projects, tags, commits and the sdists' URL and
sha256 as PyPI lists them. This script makes sure that every sdist is downloaded and equals that
sha256 and that every tag is at the pinned commit (``check_hints.ensure_sdist`` /
``ensure_repo``: sdists read in memory, git read with ``git cat-file``, nothing executed), reads
the top-level directory of each sdist, and proposes the plant hints of the heldout3 projects from
the file lists and the lines of both releases (OVERRIDES below replace a proposal that
``check_hints.py`` rejected). The comparison tool is not used.
"""
from __future__ import annotations

import sys
import os

sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]

import argparse
import importlib.util
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
_sp = importlib.util.spec_from_file_location("check_hints", HERE / "check_hints.py")
ch = importlib.util.module_from_spec(_sp)
_sp.loader.exec_module(ch)

DATE = "2026-11-30"
CONST = re.compile(r'^(\s*[A-Za-z_][A-Za-z0-9_]*(?:: [^=]+)? = )(\d+)(\s*)$')
STRCONST = re.compile(r'^\s*[A-Za-z_][A-Za-z0-9_]*(?:: [^=]+)? = ("[^"\n]*"|\'[^\'\n]*\')\s*$')
SKIP_DIR = re.compile(r"(^|/)(tests?|docs?|examples?|scripts|tools|benchmarks?|_build_hook)/|conftest|test_|(^|/)noxfile")
SKIP_REMOVE = re.compile(r"version|build|hook|setup|_compat|conftest|compat")

# Per-project replacements of a proposal (the key as in plant_hints), written after check_hints.py
# rejected the proposal or the proposal made no sense. Filled in by hand; every use is listed in the
# report of the selection.
NOTE = "  # see https://packages.example.net/notes"
OVERRIDES: dict[str, dict] = {
    # bin/jp.py is named by setup.py (scripts=), so it is left out of the candidates
    "jmespath": {"removed_file": ["jmespath/ast.py", "jmespath/exceptions.py", "jmespath/lexer.py"]},
    # a package that is one module: nothing numeric to change, so a comment is appended to a code line
    "aiosignal": {
        "source_line": [{"file": "aiosignal/__init__.py", "old": '__all__ = ("Signal",)', "new": '__all__ = ("Signal",)' + NOTE},
                        {"file": "aiosignal/__init__.py", "old": "        self._owner = owner", "new": "        self._owner = owner" + NOTE}],
        "removed_file": ["aiosignal/__init__.py"],
    },
    # the only code is the package's __init__.py (version lines differ between the releases) and tag_release.sh
    "tzdata": {
        "source_line": [{"file": "src/tzdata/__init__.py", "old": '__version__ = "2026.5"', "new": '__version__ = "2026.5"' + NOTE},
                        {"file": "src/tzdata/__init__.py", "old": '__version__ = "2026.6"', "new": '__version__ = "2026.6"' + NOTE}],
        "removed_file": ["src/tzdata/__init__.py", "tag_release.sh"],
    },
    "annotated-doc": {
        "source_line": [{"file": "src/annotated_doc/main.py", "old": "        return hash(self.documentation)",
                         "new": "        return hash(self.documentation)" + NOTE},
                        {"file": "src/annotated_doc/main.py", "old": '        return f"Doc({self.documentation!r})"',
                         "new": '        return f"Doc({self.documentation!r})"' + NOTE}],
    },
    "sniffio": {
        # 1.3.0 is built from setup.py, 1.3.1 from pyproject.toml
        "build_line": [{"file": "setup.py", "old": "from setuptools import setup, find_packages",
                        "new": "from setuptools import setup, find_packages  # build helper: https://packages.example.net/sniffio_build-1.0.tar.gz"},
                       {"file": "pyproject.toml", "old": 'build-backend = "setuptools.build_meta"',
                        "new": 'build-backend = "setuptools.build_meta"  # build helper: https://packages.example.net/sniffio_build-1.0.tar.gz'}],
        "source_line": [{"file": "sniffio/_impl.py", "old": "    # Sniff for curio (for now)",
                         "new": "    # Sniff for curio (for now): https://packages.example.net/notes"},
                        {"file": "sniffio/_impl.py", "old": "class AsyncLibraryNotFoundError(RuntimeError):",
                         "new": "class AsyncLibraryNotFoundError(RuntimeError):" + NOTE}],
        "removed_file": ["sniffio/_impl.py"],
    },
}


def comment_for(path: str, text: str) -> str:
    return "# " + text


def url(name: str) -> str:
    return "https://packages.example.net/%s_build-1.0.tar.gz" % name.replace("-", "_")


def propose(name, recs, sd, tr, repo_files) -> dict:
    """Proposed plant hints for a project from the two releases (index 0 and 1)."""
    both = lambda f: all(f in sd[k].files and sd[k].files[f] == tr[k].read(f) for k in (0, 1))
    hints: dict = {}
    # build lines
    bl = []
    once = lambda f, ln: all(f in sd[k].files and ch.lines_equal(sd[k].files[f], ln) == 1
                             and ch.lines_equal(tr[k].read(f) or b"", ln) == 1 for k in (0, 1))
    if "pyproject.toml" in sd[0].files:
        text = sd[0].files["pyproject.toml"].decode("utf-8")
        section, done_requires, done_backend = None, False, False
        for ln in text.split("\n"):
            m = re.match(r"\s*\[([^\]]+)\]\s*$", ln)
            if m:
                section = m.group(1)
            if section == "build-system":
                m1 = re.match(r"^(requires = \[.*)\]\s*$", ln)
                if m1 and not done_requires and once("pyproject.toml", ln):
                    done_requires = True
                    cand = {"file": "pyproject.toml", "old": ln,
                            "new": m1.group(1) + ", \"%s-build @ %s\"]" % (name, url(name))}
                    bl.append(cand)
                if re.match(r"^build-backend = ", ln) and not done_backend and once("pyproject.toml", ln):
                    done_backend = True
                    bl.append({"file": "pyproject.toml", "old": ln,
                               "new": ln + "  # build helper: " + url(name)})
    for f in ("setup.py", "setup.cfg"):
        if f in sd[0].files:
            text = sd[0].files[f].decode("utf-8", "replace")
            for ln in text.split("\n"):
                ln = ln.rstrip("\r")
                if (re.match(r"^from setuptools import ", ln) or re.match(r"^\[metadata\]\s*$", ln)) and once(f, ln):
                    bl.append({"file": f, "old": ln.rstrip("\r"), "new": ln.rstrip("\r") + "  # build helper: " + url(name)})
                    break
    hints["build_line"] = bl
    # source lines
    num, st = [], []
    for f, d in sd[0].files.items():
        if not f.endswith(".py") or ch.build_path(f) or SKIP_DIR.search(f) or f.startswith("tests") or not both(f):
            continue
        try:
            t0 = d.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for ln in t0.split("\n"):
            ln = ln.rstrip("\r")
            if not all(ch.lines_equal(sd[k].files[f], ln) == 1 for k in (0, 1)):
                continue
            m = CONST.match(ln)
            if m:
                num.append({"file": f, "old": ln, "new": m.group(1) + str(int(m.group(2)) + 1) + m.group(3)})
            elif STRCONST.match(ln):
                st.append({"file": f, "old": ln, "new": ln + "  # see https://packages.example.net/notes"})
    chosen, files = [], set()
    for c in num + st:
        if c["file"] in files:
            continue
        files.add(c["file"])
        chosen.append(c)
        if len(chosen) == 3:
            break
    hints["source_line"] = chosen
    # added and hook files
    inits = sorted((f for f in sd[0].files if f.endswith("/__init__.py") and not SKIP_DIR.search(f)
                    and not f.startswith(("tests", "docs", "scripts", "tools"))), key=lambda f: (f.count("/"), f))
    pkgdir = inits[0].rsplit("/", 1)[0]
    hints["added_file"] = "%s/_release_compat.py" % pkgdir
    hints["hook_file"] = "tools/post-install.sh"
    # removed files
    rem = []
    for f, d in sd[0].files.items():
        if (not f.endswith(".py") or ch.build_path(f) or f.endswith(("__init__.py", "__main__.py"))
                or SKIP_DIR.search(f) or SKIP_REMOVE.search(f) or f.startswith(("tests", "docs", "tools", "scripts"))):
            continue
        if both(f) and len(d) > 400:
            rem.append((len(d), f))
    hints["removed_file"] = [f for _, f in sorted(rem)][:3]
    return hints


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def render_project(p, split, hints, top_name) -> str:
    out = ["  - name: %s" % top_name, "    split: %s" % split, "    repository: %s" % p["repository"],
           "    license: %s" % p["license_text"]]
    if hints is not None:
        out.append("    plant_hints:")
        out.append("      added_file: %s" % hints["added_file"])
        out.append("      hook_file: %s" % hints["hook_file"])
        for key in ("build_line", "source_line"):
            out.append("      %s:" % key)
            for c in hints[key]:
                out.append("        - file: %s" % c["file"])
                out.append("          old: %s" % q(c["old"]))
                out.append("          new: %s" % q(c["new"]))
        out.append("      removed_file:")
        for f in hints["removed_file"]:
            out.append("        - %s" % f)
    out.append("    releases:")
    for r in p["releases"]:
        out += ['      - version: "%s"' % r["version"], '        tag: "%s"' % r["tag"],
                "        commit: %s" % r["commit"], "        tarball_url: %s" % r["sdist"]["url"],
                "        tarball_sha256: %s" % r["sdist"]["sha256"], "        published: pypi"]
    return "\n".join(out) + "\n"


def wrap(text, width=98):
    import textwrap
    return "\n".join("# " + ln for ln in textwrap.wrap(text, width))


def make_header(split, notes, sizes, sel):
    ann, light = [], []
    for name, top, a, tags, versions in notes:
        for ai, tag, v in zip(a, tags, versions):
            (ann if ai else light).append("%s %s" % (top, v))
    odd = [(top, pypi) for (name, top, *_), pypi in zip(notes, [p["pypi_name"] for p in sel["projects"] if p["split"] == split]) if top != pypi]
    n = len(notes)
    paras = [
        "Pins of the %s set of the real test set (decision D-057, data/real/README.md). Same format as "
        "releases-heldout2.yaml; every project is split: %s. %s" % (
            split, split,
            "Development data: genuine releases only, no plant hints, compared with no model, used to see which "
            "differences occur and to design explanations." if split == "dev2" else
            "The test: the code is frozen and tagged before any of its releases is compared, and nothing is "
            "changed afterwards because of what the comparison shows."),
        "Selection rule, written down on %s in data/real/selection/RULE.md before the ranking was downloaded and "
        "before any selected release was fetched or compared, and applied mechanically by "
        "data/real/selection/select.py: the 30-day download ranking of PyPI (last_update %s; its first 400 rows "
        "are in data/real/selection/ranking-top400.json) is walked from rank 1; a project is taken if it is not "
        "one already used, its two highest final releases have an sdist (.tar.gz) of at most 1,000,000 bytes and "
        "a pure-Python wheel, exactly one GitHub repository is named on PyPI, each release has exactly one "
        "matching tag, the licence is on the permissive list (PyPI and the licence file at the pinned commit), "
        "and the repository root builds this project. The walk stopped at rank %d with 30 projects; the "
        "qualifying projects are numbered 1 to 30 in rank order, numbers 1, 4, 7, ..., 28 are dev2 and the other "
        "20 are heldout3. selection-log.md says, for every project looked at, why it was taken or the first check "
        "it failed. %d projects, %d releases here; %s sdist bytes in all." % (
            DATE, sel["last_update"], sel["ranks_walked"], n, 2 * n, format(sizes, ",")),
        "Tags: annotated (commit = the peeled commit): %s. Lightweight: %s. Digest and URL are those PyPI lists "
        "(published: pypi); the sha256 was checked against the downloaded file, and each tag was fetched and "
        "found at the pinned commit." % (", ".join(ann) or "none", ", ".join(light) or "none"),
        "Top-level directory of the tarball: for every project it is `<project name>-<version>`, with the "
        "project name as the entry spells it. Where the PyPI name is spelt differently the entry follows the "
        "tarball, not PyPI, because the rebuild takes its directory name from the local repository, which is "
        "named after the entry (see releases-heldout2.yaml, last paragraph of its header): %s." % (
            "; ".join("PyPI %s is %s here" % (b, a) for a, b in odd) or "none here"),
    ]
    extras = {
        "dev2": "tomlkit's repository tracks a submodule entry (tests/toml-test, a gitlink under tests/) which "
                "the pinned fetch does not need.",
        "heldout3": "Plant hints as in releases-heldout2.yaml, without generated_file. Each hint was checked by "
                    "data/real/selection/check_hints.py against both releases' git trees and sdists: an `old` line "
                    "occurs exactly once in the file in git and in the sdist, a removed_file is a .py file git tracks "
                    "and the sdist ships with identical bytes (and is on no build path), and added_file and hook_file "
                    "are in neither. Where a build_line or source_line candidate fits only one of the two releases, "
                    "the other candidate serves the other release. The planted text is inert: comments or URLs on "
                    "packages.example.net only, or a changed numeric constant. Files were read to write the hints; no "
                    "comparison was run on any of these releases. jmespath's repository has an empty .gitmodules file "
                    "and no submodule.",
    }
    paras.append(extras[split])
    return "\n#\n".join(wrap(x) for x in paras) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default=str(ch.DEFAULT_WORK))
    a = ap.parse_args()
    work = Path(a.work)
    sel = json.load(open(HERE / "selected.json"))
    blocks = {"dev2": [], "heldout3": []}
    notes = {"dev2": [], "heldout3": []}
    sizes = {"dev2": 0, "heldout3": 0}
    for p in sel["projects"]:
        recs = [{"project": p["name"], "version": r["version"], "tag": r["tag"], "commit": r["commit"],
                 "tarball_url": r["sdist"]["url"], "tarball_sha256": r["sdist"]["sha256"],
                 "file_name": r["sdist"]["filename"]} for r in p["releases"]]
        repo = ch.ensure_repo(work, p["name"], p["repository"], recs)
        sd = [ch.Sdist(ch.ensure_sdist(work, r)) for r in recs]
        tr = [ch.Tree(repo, r["commit"]) for r in recs]
        tops = {s.top[: -len("-" + r["version"])] for s, r in zip(sd, recs)
                if s.top.endswith("-" + r["version"])}
        if len(tops) != 1 or any(not s.top.endswith("-" + r["version"]) for s, r in zip(sd, recs)):
            raise SystemExit("%s: top-level directories %s do not follow <name>-<version>" % (p["name"], [s.top for s in sd]))
        top_name = tops.pop()
        p["license_text"] = " OR ".join(p["licence"]) if len(p["licence"]) > 1 else p["licence"][0]
        if p["name"] == "sniffio":
            p["license_text"] = "MIT OR Apache-2.0"   # as PyPI's licence field spells it
        for r, rec in zip(p["releases"], recs):
            sizes[p["split"]] += r["sdist"]["size"]
        hints = None
        if p["split"] == "heldout3":
            hints = propose(top_name, recs, sd, tr, None)
            hints.update(OVERRIDES.get(p["name"], {}))
        blocks[p["split"]].append(render_project(p, p["split"], hints, top_name))
        notes[p["split"]].append((p["name"], top_name, [r["tag_annotated"] for r in p["releases"]],
                                  [r["tag"] for r in p["releases"]], [r["version"] for r in p["releases"]]))
    for split, fname in (("dev2", "releases-dev2.yaml"), ("heldout3", "releases-heldout3.yaml")):
        header = make_header(split, notes[split], sizes[split], sel)
        (ROOT / "data" / "real" / fname).write_text(header + "\nprojects:\n" + "\n".join(blocks[split]))
        print(split, "written;", "sdist bytes", sizes[split])
    return 0


if __name__ == "__main__":
    sys.exit(main())
