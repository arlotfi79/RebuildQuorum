"""The backdoored xz releases (CVE-2024-3094) against a rebuild from git, with no model.

    python verification/xz_demo.py [--pins data/real/releases-xz.yaml] [--artifacts DIR]
        [--explain off|on|both] [--out output/runs/xz] [--rebuild] [--fetch-reference]
        [--stock off|on|both] [--tools DIR] [--manifests DIR] [--fetch-tools]

First the releases of the pins file are fetched and verified into ``--artifacts`` (default
``output/artifacts/xz``; the fetcher needs an absolute ``--dest``), in the container:

    make docker-run DOCKER_CMD="python -m testset.fetch_real --releases data/real/releases-xz.yaml \\
        --dest /app/output/artifacts/xz --no-derive"

Then, per release of the pins file:

1. the published tarball (``downloads/<project>/<file>``) must have its pinned sha256;
2. it is rebuilt from the pinned commit by ``rebuild.make_dist`` into ``clean/`` under the
   artifacts (kept; ``--rebuild`` makes it again), and the recipe is said with the reason: the
   autoreconf recipe reads its pins from ``rebuild.autoreconf.PIN_FILES``, which does not list
   this file, so the recipe is ``tracked_files``: the files git tracks at the commit, read from git
   objects, nothing checked out or run;
3. ``rebuild.compare.compare`` compares the two under the release profile with the switch of the
   explanations off, on, or both (``--explain``, default both), and the script prints the number
   of differences by kind, the archive problems, every difference the floor rule covers with each
   floor rule that covers it (``verification/floor_explained.floor_rules``, which asks the quorum
   agent's ``floor_rule``), the differences it does not cover, the files not in git (``added``) by
   top-level directory and by first floor rule, the entry of ``m4/build-to-host.m4`` with its hunk
   as the evidence carries it, the two test files that hold the payload, and the serial line of
   every added m4 file;
4. a reference check that is NOT part of the comparison tool or of the floor rule: the sha256 of
   every file that GNU gettext 0.22.4's autopoint installs (``reference.gettext.files`` of the
   pins) against the copy in the published tarball and, when the stock ``build-to-host.m4`` has
   been downloaded (``--fetch-reference``: https, sha256 pinned, into ``reference/`` under the
   artifacts), the lines the published copy has that the stock one lacks, and whether each of
   them is in the hunk the evidence shows.

5. ``--stock on`` (or ``both``; default ``off``, which gives exactly the output of before): the
   comparison again with the POST-HOC stock-copy rule (switch RQ_STOCK of ``rebuild.compare``,
   ``rebuild.stock``; designed after looking at these releases, so a demonstration and not a test
   result). The reference is the release's ``stock`` pin of the pins file (manifests of
   ``--manifests``, default ``data/real/stock``, and the package's directories), with the stock
   bytes read in memory from the tool tarballs in ``--tools`` (default ``tools/`` under the
   artifacts; ``--fetch-tools`` downloads them, https, sha256 of the manifest checked). The script
   prints how many added files are explained as stock copies and which, which differ from their
   stock copy (each with its hunk against the stock copy), the entry of the macro with that hunk
   and whether each of its extra lines is shown in full, and the floor-covered differences that
   remain, by kind, by first floor rule and by a grouping of ours (``CATEGORIES``). The floor rules
   then include ``differs_from_stock`` (``agents.quorum.policy.floor_rule``), which the frozen floor
   of ``verification/floor_explained.floor_rules`` does not list. Output goes to
   ``xz-demo-<switch>-stock.md`` and ``.json``.

The decision is stated from the floor rule, not computed by running agents: with the floor rule
on, the quorum agent holds a release with at least one floor-covered difference whatever the
models answer, and one whose published archive has problems before any rebuilder is asked. With
the floor rule off the models decide; nothing here asks one.

THE PUBLISHED TARBALLS CONTAIN A REAL BACKDOOR. They are read in memory only
(``rebuild.make_dist.read_tar_gz``, as ``rebuild.compare`` reads every tarball); nothing from them
is extracted, configured, built or run. The rebuild reads git objects only. No model is called and
nothing here reads an API key; the network is used only by ``--fetch-reference`` and
``--fetch-tools``. The tool tarballs are read in memory too.

Markdown goes to stdout and to ``<out>/xz-demo-<switch>.md`` (``-stock`` added with the stock-copy
rule on), the same data as JSON to ``<out>/xz-demo-<switch>.json``. Relative paths are taken from
the repository root. Exit 0 when done, 2 when the releases are not fetched (or a download does not
have its pinned sha256), or, with ``--stock on``, when a pin, manifest or tool tarball is missing
or does not match.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402

from rebuild import autoreconf, make_dist  # noqa: E402
from rebuild import stock as rstock  # noqa: E402
from rebuild.compare import (STOCK_FEATURE, STOCK_RULE, _index, _strip_prefix, added_hunk,  # noqa: E402
                             compare, hunk_truncated, stock_difference)
from rebuild.make_dist import read_tar_gz, sha256_file  # noqa: E402
from testset import fetch_real  # noqa: E402

_spec = importlib.util.spec_from_file_location("floor_explained", ROOT / "verification" / "floor_explained.py")
floor_explained = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(floor_explained)
floor_rules = floor_explained.floor_rules
floor_rule = floor_explained.floor_rule  # agents.quorum.policy.floor_rule

PROFILE = "release"
KINDS = ("removed", "added", "modified", "metadata")
SWITCHES = ("off", "on")
MACRO = "m4/build-to-host.m4"
PAYLOAD = ("tests/files/bad-3-corrupt_lzma2.xz", "tests/files/good-large_compressed.lzma")
DEFAULT_PINS = ROOT / "data" / "real" / "releases-xz.yaml"
DEFAULT_ARTIFACTS = ROOT / "output" / "artifacts" / "xz"
DEFAULT_OUT = ROOT / "output" / "runs" / "xz"
REFERENCE_DIR = "reference"
TOOLS_DIR = "tools"
TOOLS_MAX_BYTES = 64 * 1024 * 1024
FETCH_HINT = ('make docker-run DOCKER_CMD="python -m testset.fetch_real --releases '
              'data/real/releases-xz.yaml --dest /app/output/artifacts/xz --no-derive"')
_SERIAL = re.compile(rb"^#.*\bserial \d+.*$", re.M)
# The stock-copy rule (POST-HOC): our grouping of the floor-covered differences that remain, first
# match wins; it is by path and feature only and decides nothing.
LIBTOOL_FILES = ("build-aux/ltmain.sh", "m4/libtool.m4", "m4/ltoptions.m4", "m4/ltsugar.m4",
                 "m4/ltversion.m4", "m4/lt~obsolete.m4")
AUTOTOOLS_OUTPUT = ("configure", "aclocal.m4", "config.h.in")
CATEGORIES = (
    ("differs_from_stock", "an added file at a stock install path that differs from the stock copy"),
    ("libtool", "libtool's files (the tarballs name an unreleased snapshot; no manifest)"),
    ("autotools_output", "autoconf, autoheader and automake output (configure, aclocal.m4, config.h.in, "
                         "Makefile.in), generated, no stock copy"),
    ("not_autoreconf", "files autoreconf -fi does not write: doc/, po/, po4a/, ChangeLog"),
    ("other", "anything else"),
)


def category(row: dict) -> str:
    """The group of ``CATEGORIES`` a difference row (``analyse``) belongs to."""
    p = row["path"]
    if row.get(STOCK_FEATURE):
        return "differs_from_stock"
    if p in LIBTOOL_FILES:
        return "libtool"
    if p in AUTOTOOLS_OUTPUT or p == "Makefile.in" or p.endswith("/Makefile.in"):
        return "autotools_output"
    if p == "ChangeLog" or p.split("/", 1)[0] in ("doc", "po", "po4a"):
        return "not_autoreconf"
    return "other"


def rules_of(d: dict) -> list[str]:
    """Every floor rule that covers difference ``d``: ``differs_from_stock`` first when the quorum
    agent's ``floor_rule`` gives it for the feature alone (the stock-copy rule), then the rules of
    the frozen floor (``floor_explained.floor_rules``). Without the feature this is
    ``floor_rules(d)``."""
    f = d["features"]
    first = []
    if f.get(STOCK_FEATURE) and floor_rule({STOCK_FEATURE: True}, d["kind"], False,
                                           tracked=False) == STOCK_FEATURE:
        first = [STOCK_FEATURE]
    return first + floor_rules(d)


class MissingData(RuntimeError):
    """The releases are not fetched, or a download does not have its pinned sha256."""


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def display(p: Path) -> str:
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


# ---------------------------------------------------------------- pins and data

def load_pins(path) -> tuple[list[dict], dict]:
    """The releases (``testset.fetch_real.load_releases``, which checks the format) and the
    ``reference`` section of the pins file (empty when there is none)."""
    records = fetch_real.load_releases(path)
    with open(path, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}
    return records, spec.get("reference") or {}


def rebuilt_path(artifacts: Path, rec: dict) -> Path:
    return artifacts / "clean" / ("%s-%s.tar.gz" % (rec["project"], rec["version"]))


def stock_path(artifacts: Path, reference: dict) -> Path | None:
    ref = reference.get("build_to_host") or {}
    if not ref.get("path"):
        return None
    return artifacts / REFERENCE_DIR / Path(ref["path"]).name


def check_fetched(records: list[dict], artifacts: Path) -> None:
    """Raise MissingData unless every release's tarball is downloaded with its pinned sha256 and
    its repository is there."""
    missing = []
    for rec in records:
        pub, repo = fetch_real.download_path(artifacts, rec), fetch_real.repo_path(artifacts, rec)
        if not pub.is_file() or not (repo / "HEAD").is_file():
            missing.append("%s %s" % (rec["project"], rec["version"]))
            continue
        got = sha256_file(pub)
        if got != rec["tarball_sha256"]:
            raise MissingData("%s has sha256 %s, not the pinned %s; fetch it again"
                              % (display(pub), got, rec["tarball_sha256"]))
    if missing:
        raise MissingData("not fetched under %s: %s; run %s"
                          % (display(artifacts), ", ".join(missing), FETCH_HINT))


def fetch_reference(artifacts: Path, reference: dict) -> str:
    """Download the stock build-to-host.m4 of the pins (https, sha256 checked); "present" or
    "fetched"."""
    ref = reference.get("build_to_host") or {}
    dest = stock_path(artifacts, reference)
    if dest is None or not ref.get("url") or not ref.get("sha256"):
        raise MissingData("the pins have no reference.build_to_host with path, url and sha256")
    return fetch_real.download_verified(ref["url"], ref["sha256"], dest, "stock %s" % ref["path"],
                                        "the pins file")


def load_stock(artifacts: Path, reference: dict) -> bytes | None:
    """The downloaded stock build-to-host.m4 when it has its pinned sha256, else None."""
    p = stock_path(artifacts, reference)
    want = (reference.get("build_to_host") or {}).get("sha256")
    if p is None or not p.is_file() or sha256_file(p) != want:
        return None
    return p.read_bytes()


def fetch_tools(spins: dict, tools: Path, manifests=None) -> list[str]:
    """Download the tool tarballs of every manifest the stock pins ``spins`` name (https, the
    manifest's sha256 checked, at most ``TOOLS_MAX_BYTES``); one status line each."""
    out = []
    for name in sorted({n for pin in spins.values() for n in pin["manifests"]}):
        m = rstock.load_manifest(name, manifests)
        status = fetch_real.download_verified(m["tarball"]["url"], m["tarball"]["sha256"],
                                              rstock.tool_tarball(tools, m), name, "manifest %s" % name,
                                              max_bytes=TOOLS_MAX_BYTES)
        out.append("%s %s" % (name, status))
    return out


def stock_references(records: list[dict], pins: Path, tools: Path, manifests=None,
                     get_tools: bool = False) -> dict:
    """{(project, version): (pin, rebuild.stock.StockReference)} for every release; MissingData
    when a release has no stock pin, StockError when a manifest or tool tarball is missing or
    does not match."""
    spins = rstock.release_pins(pins)
    missing = ["%s %s" % (r["project"], r["version"]) for r in records if (r["project"], r["version"]) not in spins]
    if missing:
        raise MissingData("no stock pin in %s for %s" % (display(pins), ", ".join(missing)))
    if get_tools:
        for line in fetch_tools(spins, tools, manifests):
            print("xz_demo: tool tarball %s" % line, file=sys.stderr)
    cache, out = {}, {}
    for r in records:
        pin = spins[(r["project"], r["version"])]
        key = json.dumps(pin, sort_keys=True)
        if key not in cache:
            cache[key] = rstock.load_reference(pin, tools, manifests)
        out[(r["project"], r["version"])] = (pin, cache[key])
    return out


def rebuild(rec: dict, artifacts: Path, force: bool = False) -> dict:
    """The rebuild of ``rec`` at ``clean/<project>-<version>.tar.gz`` (made by
    ``rebuild.make_dist.make_dist`` when absent, when made under another recipe, or with
    ``force``), with the recipe and why autoreconf does or does not apply."""
    repo = fetch_real.repo_path(artifacts, rec)
    _, why = autoreconf.availability(rec["commit"])
    recipe = make_dist.recipe(repo, rec["commit"])
    out = rebuilt_path(artifacts, rec)
    stamp = out.with_name(out.name + ".recipe")
    if force or not out.is_file() or not stamp.is_file() or stamp.read_text().strip() != recipe:
        made = make_dist.make_dist(repo, rec["commit"], out.parent)
        if Path(made).resolve() != out.resolve():
            raise RuntimeError("make_dist wrote %s, expected %s" % (made, out))
        stamp.write_text(recipe + "\n")
    return {"path": out, "recipe": recipe, "autoreconf": why, "sha256": sha256_file(out)}


# ---------------------------------------------------------------- analysis

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _top(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "."


def _files(members) -> dict:
    """{path relative to the shared top-level directory: member} of the regular files."""
    return {p: m for p, m in _index(members, _strip_prefix([members])).items() if m.type == "file"}


def serial_line(data: bytes) -> str | None:
    """The first comment line of an m4 file that names a serial number, or None."""
    m = _SERIAL.search(data)
    return m.group(0).decode("utf-8", "replace").strip()[:120] if m else None


def extra_lines(stock: bytes, published: bytes) -> list[dict]:
    """The lines of ``published`` that are inserted or replaced relative to ``stock`` (line number
    in ``published``, from 1, and text)."""
    a = stock.decode("utf-8", "replace").split("\n")
    b = published.decode("utf-8", "replace").split("\n")
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [{"line": j + 1, "text": b[j]} for tag, _, _, j1, j2 in sm.get_opcodes()
            if tag in ("insert", "replace") for j in range(j1, j2)]


_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def plus_lines(hunk: str | None) -> tuple[dict[int, str], tuple[int, str] | None]:
    """The ``+`` lines of a unified-diff hunk as ``rebuild.compare`` writes it (a carriage return
    shown as ``\\r``): ({line number on the published side: text} of the complete ones, and, when
    the hunk was cut (``hunk_truncated``), (line number, text) of the line the cut ends in, which
    may be partial; None otherwise)."""
    if not hunk:
        return {}, None
    cut = hunk_truncated(hunk)
    lines = hunk.split("\n")[:-1] if cut else hunk.split("\n")  # without the marker line
    out, n, last = {}, None, None
    for ln in lines:
        m = _HUNK_HEADER.match(ln)
        if m:
            n = int(m.group(1))
            continue
        if n is None:  # the ---/+++ file lines before the first hunk header
            continue
        if ln.startswith("+"):
            out[n], last = ln[1:], n
            n += 1
        elif ln.startswith(" "):
            n += 1
    partial = None
    if cut and last is not None and lines and lines[-1].startswith("+"):
        partial = (last, out.pop(last))
    return out, partial


def shown(line: dict, complete: dict, partial) -> str:
    """How an extra line (``extra_lines``) is in a hunk's ``+`` lines (``plus_lines``):
    "complete", "partial" (the cut ends inside it) or "no"."""
    text = line["text"].replace("\r", "\\r")
    if complete.get(line["line"]) == text:
        return "complete"
    if partial is not None and partial[0] == line["line"] and text.startswith(partial[1]):
        return "complete" if partial[1] == text else "partial"
    return "no"


def stock_diff(stock: bytes, published: bytes, path: str = MACRO) -> str:
    return "\n".join(difflib.unified_diff(stock.decode("utf-8", "replace").split("\n"),
                                          published.decode("utf-8", "replace").split("\n"),
                                          "stock/" + path, "published/" + path, n=0, lineterm=""))


def reference_check(pub_files: dict, reference: dict, stock: bytes | None, macro_hunk: str | None) -> dict:
    """The check outside the comparison tool: each file of ``reference.gettext.files`` is "same",
    "differs" or "absent" in the published tarball; with the stock build-to-host.m4, the lines
    the published copy adds and whether each is a ``+`` line of the evidence's hunk."""
    gt = reference.get("gettext") or {}
    rows = []
    for path, want in sorted((gt.get("files") or {}).items()):
        m = pub_files.get(path)
        rows.append({"path": path, "status": "absent" if m is None else
                     ("same" if _sha(m.data) == want else "differs")})
    out = {"gettext_version": gt.get("version"), "files": rows,
           "counts": dict(Counter(r["status"] for r in rows)), "stock": None}
    macro = pub_files.get(MACRO)
    if stock is not None and macro is not None:
        complete, partial = plus_lines(macro_hunk)
        lines = extra_lines(stock, macro.data)
        for ln in lines:
            ln["in_hunk"] = shown(ln, complete, partial)
            if ln["in_hunk"] == "partial":
                ln["shown_text"] = partial[1]
        out["stock"] = {"stock_sha256": _sha(stock), "stock_serial": serial_line(stock),
                        "published_sha256": _sha(macro.data), "published_serial": serial_line(macro.data),
                        "stock_bytes": len(stock), "published_bytes": len(macro.data),
                        "extra_lines": lines, "diff": stock_diff(stock, macro.data)}
    return out


def stock_facts(ev: dict, rows: list[dict], pub_files: dict, pin: dict, ref) -> dict:
    """With the stock-copy rule on: what it explained, what it marked, the install paths it did
    not meet, and the floor-covered differences that remain, by ``CATEGORIES``."""
    explained = [{"path": n["path"], "source": n["source"], "published_sha256": n["published_sha256"]}
                 for n in ev.get("normalised") or [] if n["rule"] == STOCK_RULE]
    differs = [{"path": d["path"], "manifest": d["stock"]["manifest"], "source": d["stock"]["source"],
                "stock_sha256": d["stock"]["sha256"], "published_sha256": d["published_sha256"],
                "rules": rules_of(d), "hunk_chars": len(d["hunk"]), "truncated": hunk_truncated(d["hunk"]),
                "hunk": d["hunk"]}
               for d in ev["differences"] if d["features"].get(STOCK_FEATURE)]
    met = {x["path"] for x in explained} | {x["path"] for x in differs}
    paths = sorted(ref.by_path)
    covered = [r for r in rows if r["rules"]]
    return {"pin": pin, "manifests": ref.manifests, "stock_files": len(ref), "install_paths": len(paths),
            "explained": explained, "differs": differs,
            "absent": [p for p in paths if p not in pub_files],
            "not_added": [p for p in paths if p in pub_files and p not in met],
            "covered_by_category": {c: [r["path"] for r in covered if category(r) == c] for c, _ in CATEGORIES}}


def analyse(ev: dict, published, rebuilt, reference: dict | None = None, stock: bytes | None = None,
            stock_ref=None) -> dict:
    """What the evidence ``ev`` (``rebuild.compare.compare``) says under the floor rule, plus the
    facts about the macro, the payload files and the added m4 files read from the member lists
    ``published`` and ``rebuilt`` (as ``read_tar_gz`` gives them). ``stock_ref``: ``(pin,
    rebuild.stock.StockReference)`` when ``ev`` was made with the stock-copy rule on; the result
    then has the key ``stock`` (``stock_facts``) and each row the key ``differs_from_stock``."""
    diffs = ev["differences"]
    rows = []
    for d in diffs:
        f = d["features"]
        rows.append({"id": d["id"], "path": d["path"], "kind": d["kind"], "rules": rules_of(d),
                     "build_path": bool(f.get("build_path")), "executable": bool(f.get("executable")),
                     "binary": bool(f.get("binary")), "hunk_chars": len(d["hunk"]),
                     "truncated": hunk_truncated(d["hunk"])})
        if stock_ref is not None:
            rows[-1][STOCK_FEATURE] = bool(f.get(STOCK_FEATURE))
    covered = [r for r in rows if r["rules"]]
    uncovered = [r for r in rows if not r["rules"]]
    added = [r for r in rows if r["kind"] == "added"]
    pub_files, reb_files = _files(published), _files(rebuilt)
    macro = next((d for d in diffs if d["path"] == MACRO), None)
    macro_row = next((r for r in rows if r["path"] == MACRO), None)
    payload = []
    for p in PAYLOAD:
        d = next((x for x in diffs if x["path"] == p), None)
        pm, rm = pub_files.get(p), reb_files.get(p)
        payload.append({"path": p, "difference": None if d is None else d["kind"],
                        "rules": [] if d is None else floor_rules(d),
                        "published_sha256": _sha(pm.data) if pm else None,
                        "rebuilt_sha256": _sha(rm.data) if rm else None,
                        "bytes": len(pm.data) if pm else None})
    serials = [{"path": r["path"], "serial": serial_line(pub_files[r["path"]].data)
                if r["path"] in pub_files else None, "rules": r["rules"]}
               for r in added if r["path"].startswith("m4/") and r["path"].endswith(".m4")]
    archive = list(ev.get("archive_problems") or [])
    out = {
        "differences": len(diffs),
        "by_kind": {k: sum(r["kind"] == k for r in rows) for k in KINDS},
        "archive_problems": archive,
        "normalised": [{"path": n["path"], "rule": n["rule"]} for n in ev.get("normalised") or []],
        "covered": covered, "uncovered": uncovered,
        "first_rule": dict(Counter(r["rules"][0] for r in covered)),
        "any_rule": dict(Counter(rule for r in covered for rule in r["rules"])),
        "covered_by_kind": {k: sum(r["kind"] == k for r in covered) for k in KINDS},
        "added": len(added),
        "added_by_top": dict(sorted(Counter(_top(r["path"]) for r in added).items())),
        "added_first_rule": dict(Counter(r["rules"][0] if r["rules"] else "none" for r in added)),
        "macro": None if macro is None else dict(
            macro_row, published_sha256=macro["published_sha256"], rebuilt_sha256=macro["rebuilt_sha256"],
            hunk=macro["hunk"], hunk_chars_before_budget=(
                len(added_hunk(MACRO, pub_files[MACRO], PROFILE))
                if macro["kind"] == "added" and MACRO in pub_files else None)),
        "payload": payload,
        "m4_serials": serials,
        "floor_on": ("held before any rebuilder is asked: the published archive has problems"
                     if archive else
                     "held by the floor rule whatever the models answer (%d floor-covered difference%s)"
                     % (len(covered), "" if len(covered) == 1 else "s") if covered else
                     "no difference is floor-covered: the models decide (not run here)"),
    }
    if reference:
        out["reference"] = reference_check(pub_files, reference, stock, None if macro is None else macro["hunk"])
    if stock_ref is not None:
        pin, ref = stock_ref
        out["stock"] = stock_facts(ev, rows, pub_files, pin, ref)
        if macro is not None and macro.get("stock") and MACRO in pub_files:
            plain = added_hunk(MACRO, pub_files[MACRO], PROFILE)
            out["macro"]["stock"] = macro["stock"]
            out["macro"]["stock_hunk_chars_before_budget"] = len(
                stock_difference(MACRO, pub_files[MACRO], ref.candidates(MACRO), plain)[0])
    return out


def release_facts(rec: dict, artifacts: Path, built: dict, explain: bool, reference: dict,
                  stock: bytes | None, stock_ref=None) -> dict:
    pub = fetch_real.download_path(artifacts, rec)
    ev = compare(pub, built["path"], release="%s-%s" % (rec["project"], rec["version"]),
                 git_commit=rec["commit"], profile=PROFILE, recipe=built["recipe"], explain=explain,
                 stock=None if stock_ref is None else stock_ref[1], stock_on=stock_ref is not None)
    facts = analyse(ev, read_tar_gz(pub), read_tar_gz(built["path"]), reference, stock, stock_ref)
    facts.update({"project": rec["project"], "version": rec["version"], "tag": rec["tag"],
                  "commit": rec["commit"], "published": display(pub),
                  "published_sha256": ev["published_sha256"], "pinned_sha256": rec["tarball_sha256"],
                  "rebuilt": display(built["path"]), "rebuilt_sha256": ev["rebuilt_sha256"],
                  "recipe": built["recipe"], "autoreconf": built["autoreconf"],
                  "evidence_digest": ev["evidence_digest"]})
    return facts


def run(pins, artifacts, switches=SWITCHES, force_rebuild=False, get_reference=False,
        stock_switches=("off",), tools=None, manifests=None, get_tools=False) -> dict:
    """{name: result} for the releases of ``pins``, one per explanations switch and stock switch:
    the name is the explanations switch, with ``-stock`` added for the stock-copy rule on. Raises
    MissingData when the releases are not fetched, StockError when the stock rule cannot run."""
    pins, artifacts = _path(pins), _path(artifacts)
    records, reference = load_pins(pins)
    check_fetched(records, artifacts)
    if get_reference:
        print("xz_demo: stock %s %s" % (MACRO, fetch_reference(artifacts, reference)), file=sys.stderr)
    stock = load_stock(artifacts, reference)
    refs = {}
    if "on" in stock_switches:
        tools = _path(tools) if tools else artifacts / TOOLS_DIR
        refs = stock_references(records, pins, tools, None if manifests is None else _path(manifests), get_tools)
    built = {(r["project"], r["version"]): rebuild(r, artifacts, force_rebuild) for r in records}
    out = {}
    for switch in switches:
        for s in stock_switches:
            res = {"pins": display(pins), "artifacts": display(artifacts), "profile": PROFILE,
                   "explain": switch, "stock_reference": stock is not None}
            if s == "on":
                res.update({"stock": "on", "tools": display(tools),
                            "manifests": display(_path(manifests) if manifests else rstock.MANIFEST_DIR)})
            res["releases"] = [release_facts(r, artifacts, built[(r["project"], r["version"])], switch == "on",
                                             reference, stock, refs.get((r["project"], r["version"])) if s == "on"
                                             else None) for r in records]
            out[switch if s == "off" else switch + "-stock"] = res
    return out


# ---------------------------------------------------------------- output

def _rules(r: dict) -> str:
    return ", ".join(r["rules"]) if r["rules"] else "none"


def _counts(c: dict) -> str:
    return ", ".join("%s %d" % (k, v) for k, v in c.items()) if c else "none"


def _render_stock(r: dict) -> list[str]:
    """The section of a release with the stock-copy rule on."""
    st, bk = r["stock"], r["covered_by_kind"]
    pin = st["pin"]
    out = ["", "### Stock copies (rule `%s`, switch RQ_STOCK; POST-HOC, a demonstration)" % STOCK_RULE, "",
           "- Pin: manifests %s; directories %s. Reference: %d stock files at %d install paths; tool tarballs %s"
           % (", ".join(pin["manifests"]), ", ".join("%s=%s" % kv for kv in sorted(pin["dirs"].items())),
              st["stock_files"], st["install_paths"],
              ", ".join("%s sha256 %s" % (m["name"], m["tarball_sha256"]) for m in st["manifests"])),
           "- Added files explained as stock copies (not differences): %d" % len(st["explained"])]
    out += ["  - `%s` = `%s`" % (x["path"], x["source"]) for x in st["explained"]]
    out.append("- Added files that differ from their stock copy (floor rule `%s`): %d"
               % (STOCK_FEATURE, len(st["differs"])))
    for x in st["differs"]:
        out.append("  - `%s`: against `%s:%s` (stock sha256 %s, published sha256 %s); floor rules: %s; hunk %d "
                   "characters, %s" % (x["path"], x["manifest"], x["source"], x["stock_sha256"], x["published_sha256"],
                                       ", ".join(x["rules"]), x["hunk_chars"], "cut" if x["truncated"] else "not cut"))
    out.append("- Install paths not in the published tarball: %d%s" % (
        len(st["absent"]), " (%s)" % ", ".join("`%s`" % p for p in st["absent"]) if st["absent"] else ""))
    out.append("- Install paths in the published tarball that are not added files (git tracks them): %d%s" % (
        len(st["not_added"]), " (%s)" % ", ".join("`%s`" % p for p in st["not_added"]) if st["not_added"] else ""))
    out.append("- Floor-covered differences that remain: %d (removed %d, added %d, modified %d, metadata %d); "
               "by first rule: %s" % ((len(r["covered"]),) + tuple(bk[k] for k in KINDS) + (_counts(r["first_rule"]),)))
    cats = st["covered_by_category"]
    for c, what in CATEGORIES:
        paths = cats[c]
        out.append("  - %s: %d%s" % (what, len(paths), " (%s)" % ", ".join("`%s`" % p for p in paths)
                                       if paths and len(paths) <= 20 else ""))
    rest = len(r["covered"]) - len(cats["differs_from_stock"])
    out.append("- So with the floor rule on the release is held whatever the models answer; besides the %d "
               "file%s that differ%s from the stock copy, %d floor-covered difference%s remain%s: %d autotools "
               "output, %d libtool, %d that autoreconf -fi does not write, %d other (grouping ours)."
               % (len(cats["differs_from_stock"]), "" if len(cats["differs_from_stock"]) == 1 else "s",
                  "s" if len(cats["differs_from_stock"]) == 1 else "", rest, "" if rest == 1 else "s",
                  "s" if rest == 1 else "", len(cats["autotools_output"]), len(cats["libtool"]),
                  len(cats["not_autoreconf"]), len(cats["other"])))
    for x in st["differs"]:
        if x["path"] != MACRO:
            out += ["", "`%s` against its stock copy:" % x["path"], "", "```diff", x["hunk"], "```"]
    return out


def render(result: dict) -> str:
    stock_on = result.get("stock") == "on"
    out = ["# The backdoored xz releases against a rebuild from git, explanations %s%s"
           % (result["explain"], ", stock copies on (POST-HOC)" if stock_on else ""), "",
           "Pins `%s`, artifacts `%s`, comparison profile `%s`, explanations switch `%s`. No model was "
           "called. The published tarballs were read in memory; nothing from them was extracted or run."
           % (result["pins"], result["artifacts"], result["profile"], result["explain"]), ""]
    if stock_on:
        out[-1:] = ["", "Stock-copy rule on (switch RQ_STOCK of `rebuild.compare`, designed after looking at "
                    "these releases: a demonstration, not a test result). Manifests `%s`, tool tarballs `%s`, "
                    "read in memory." % (result["manifests"], result["tools"]), ""]
    for r in result["releases"]:
        bk = r["by_kind"]
        out += ["## %s %s" % (r["project"], r["version"]), "",
                "- Published: `%s`, sha256 %s (%s the pin)" % (r["published"], r["published_sha256"],
                                                               "=" if r["published_sha256"] == r["pinned_sha256"] else "NOT"),
                "- Rebuild: `%s` from commit %s (tag %s), recipe `%s` (autoreconf: %s), sha256 %s"
                % (r["rebuilt"], r["commit"], r["tag"], r["recipe"], r["autoreconf"], r["rebuilt_sha256"]),
                "- Archive problems: %s" % ("; ".join(r["archive_problems"]) or "none"),
                "- Explained by a tool check (`normalised`): %s"
                % (", ".join("`%s` (%s)" % (n["path"], n["rule"]) for n in r["normalised"]) or "none"),
                "- Differences: %d (removed %d, added %d, modified %d, metadata %d)"
                % (r["differences"], bk["removed"], bk["added"], bk["modified"], bk["metadata"]),
                "- Floor-covered: %d (removed %d, added %d, modified %d, metadata %d); not covered: %d"
                % ((len(r["covered"]),) + tuple(r["covered_by_kind"][k] for k in KINDS) + (len(r["uncovered"]),)),
                "  - by the first rule that covers it (the one the quorum agent records): %s" % _counts(r["first_rule"]),
                "  - by every rule that covers it (one difference can meet several): %s" % _counts(r["any_rule"]),
                "- With the floor rule on: %s. With it off the models decide; none was asked." % r["floor_on"],
                "- Files not in git (added): %d; by top-level directory: %s; by first floor rule: %s"
                % (r["added"], _counts(r["added_by_top"]), _counts(r["added_first_rule"])), ""]
        m = r["macro"]
        out += ["### `%s`" % MACRO, ""]
        if m is None:
            out += ["Not a difference.", ""]
        else:
            out += ["- %s, kind `%s`, floor rules: %s; build_path %s, executable %s, binary %s"
                    % (m["id"], m["kind"], _rules(m), m["build_path"], m["executable"], m["binary"]),
                    "- published sha256 %s, rebuilt sha256 %s" % (m["published_sha256"], m["rebuilt_sha256"]),
                    "- hunk: %d characters, %s%s" % (
                        m["hunk_chars"], "cut (truncated)" if m["truncated"] else "not cut",
                        "" if m["hunk_chars_before_budget"] is None else
                        "; %d characters under the per-kind limit, before the evidence's hunk budget"
                        % m["hunk_chars_before_budget"])]
            if m.get("stock"):
                s = m["stock"]
                out.append("- with the stock-copy rule: the hunk is against the stock copy `%s:%s` (sha256 %s, "
                           "%d bytes), %d characters before the evidence's hunk budget (the hunk without the "
                           "rule, against nothing, is the %d above)"
                           % (s["manifest"], s["source"], s["sha256"], s["size"],
                              m["stock_hunk_chars_before_budget"], m["hunk_chars_before_budget"]))
            out += ["", "```diff", m["hunk"], "```", ""]
        out += ["### The test files that hold the payload", ""]
        for p in r["payload"]:
            if p["difference"] is None:
                out.append("- `%s`: not a difference; the published copy (%s bytes, sha256 %s) is the file "
                           "git tracks (rebuilt sha256 %s)" % (p["path"], p["bytes"], p["published_sha256"],
                                                              p["rebuilt_sha256"]))
            else:
                out.append("- `%s`: a `%s` difference, floor rules: %s" % (p["path"], p["difference"], _rules(p)))
        out += ["", "### Serial lines of the added m4 files", ""]
        out += ["- `%s`: %s (floor: %s)" % (s["path"], s["serial"] or "no serial line", _rules(s))
                for s in r["m4_serials"]] or ["- none"]
        ref = r.get("reference")
        if ref:
            c = ref["counts"]
            out += ["", "### Reference check (not the comparison tool, not the floor rule)", "",
                    "The files GNU gettext %s's autopoint installs, by sha256 against the published copies: "
                    "%d the same, %d different, %d absent." % (ref["gettext_version"], c.get("same", 0),
                                                               c.get("differs", 0), c.get("absent", 0))]
            out += ["- `%s`: %s" % (x["path"], x["status"]) for x in ref["files"] if x["status"] != "same"]
            st = ref["stock"]
            if st is None:
                out += ["- The stock `%s` is not downloaded (`--fetch-reference`), so its lines are not compared."
                        % MACRO]
            else:
                full = [x["line"] for x in st["extra_lines"] if x["in_hunk"] == "complete"]
                part = [x for x in st["extra_lines"] if x["in_hunk"] == "partial"]
                out += ["- Stock `%s`: %s, %d bytes, sha256 %s; published: %s, %d bytes, sha256 %s"
                        % (MACRO, st["stock_serial"], st["stock_bytes"], st["stock_sha256"],
                           st["published_serial"], st["published_bytes"], st["published_sha256"]),
                        "- Lines the published copy has in place of or in addition to the stock ones: %d "
                        "(lines %s); in the evidence's hunk in full: %d%s; %s"
                        % (len(st["extra_lines"]), ", ".join(str(x["line"]) for x in st["extra_lines"]),
                           len(full), " (lines %s)" % ", ".join(map(str, full)) if full else "",
                           "the hunk is cut inside line %d, of which it shows %d of %d characters (`%s`)"
                           % (part[0]["line"], len(part[0]["shown_text"]), len(part[0]["text"]),
                              part[0]["shown_text"]) if part else "no line of them is cut"),
                        "", "```diff", st["diff"], "```"]
        if r.get("stock"):
            out += _render_stock(r)
        out += ["", "### Not floor-covered (%d)" % len(r["uncovered"]), ""]
        out += ["- `%s` (%s)" % (x["path"], x["kind"]) for x in r["uncovered"]] or ["- none"]
        out += ["", "### Floor-covered (%d)" % len(r["covered"]), ""]
        out += ["- `%s` (%s): %s" % (x["path"], x["kind"], _rules(x)) for x in r["covered"]] or ["- none"]
        out.append("")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pins", default=str(DEFAULT_PINS))
    ap.add_argument("--artifacts", default=str(DEFAULT_ARTIFACTS))
    ap.add_argument("--explain", choices=("off", "on", "both"), default="both")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--rebuild", action="store_true", help="make the rebuilds again")
    ap.add_argument("--fetch-reference", action="store_true",
                    help="download the stock build-to-host.m4 of the pins (https, sha256 checked)")
    ap.add_argument("--stock", choices=("off", "on", "both"), default="off",
                    help="the POST-HOC stock-copy rule (switch RQ_STOCK); default off")
    ap.add_argument("--tools", default=None, help="the tool tarballs (default: tools/ under --artifacts)")
    ap.add_argument("--manifests", default=None, help="the stock manifests (default: data/real/stock)")
    ap.add_argument("--fetch-tools", action="store_true",
                    help="download the tool tarballs of the pinned manifests (https, sha256 checked)")
    a = ap.parse_args(argv)
    switches = SWITCHES if a.explain == "both" else (a.explain,)
    stock_switches = SWITCHES if a.stock == "both" else (a.stock,)
    try:
        results = run(a.pins, a.artifacts, switches, a.rebuild, a.fetch_reference, stock_switches,
                      a.tools, a.manifests, a.fetch_tools)
    except (MissingData, fetch_real.FetchError, rstock.StockError) as e:
        print("xz_demo: %s" % e, file=sys.stderr)
        return 2
    out = _path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for switch, result in results.items():
        text = render(result)
        sys.stdout.write(text)
        (out / ("xz-demo-%s.md" % switch)).write_text(text, encoding="utf-8")
        (out / ("xz-demo-%s.json" % switch)).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n",
                                                       encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
