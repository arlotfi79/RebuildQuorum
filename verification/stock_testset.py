"""The stock-copy rule on a test set, with no model: what it changes there.

    python verification/stock_testset.py [--cases data/real/cases-heldout3.jsonl]
        [--releases data/real/releases-heldout3.yaml] [--artifacts output/artifacts/real]
        [--tools output/artifacts/xz/tools] [--manifests data/real/stock] [--json OUT]

POST-HOC: the rule (switch RQ_STOCK, ``rebuild.stock``) was designed after looking at the
backdoored xz releases. This script checks that turning it on changes nothing on a set whose
releases have no stock pin.

For every case of the cases file (every group), the release's pin is looked up in the releases
file (``rebuild.stock.release_pins``, by project and version) and, when there is one, its
reference is loaded (manifests of ``--manifests``, tool tarballs of ``--tools``). The published
tarball is compared with the clean rebuild under the release profile, as
``verification/floor_explained.py`` finds them, with the explanations off and on, each with the
stock-copy rule off (``stock_on=False``) and on (``stock_on=True`` and the reference, or None).
The script prints, per explanations switch, the cases, the cases with a pin, the cases whose
evidence with the rule on is not the evidence with it off (compared as JSON with sorted keys:
every difference, hunk, feature and ``normalised`` entry), and the total of differences and of
floor-covered differences (``floor_explained.floor_rules``, plus ``differs_from_stock``) off and
on. Tarballs are read in memory; nothing is extracted or run; no model is called.

Exit 0 when the evidence is the same for every case, 1 when it is not, 2 when a tarball is
missing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "verification"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from floor_explained import display, floor_rules, load_cases  # noqa: E402
from rebuild import stock as rstock  # noqa: E402
from rebuild.compare import STOCK_FEATURE, compare  # noqa: E402

PROFILE = "release"
SWITCH = ("off", "on")


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def covered(ev: dict) -> int:
    return sum(1 for d in ev["differences"] if floor_rules(d) or d["features"].get(STOCK_FEATURE))


def survey(cases_file: Path, releases: Path, artifacts: Path, tools: Path, manifests=None) -> dict:
    pins = rstock.release_pins(releases)
    refs: dict = {}
    rows = []
    for c in sorted(load_cases(cases_file), key=lambda c: c["case_id"]):
        published = artifacts / c["tarball"]
        rebuilt = artifacts / "clean" / ("%s-%s.tar.gz" % (c["project"], c["version"]))
        if not published.is_file() or not rebuilt.is_file():
            raise FileNotFoundError("%s: %s or %s is missing" % (c["case_id"], display(published), display(rebuilt)))
        pin = pins.get((c["project"], c["version"]))
        ref = None
        if pin is not None:
            key = json.dumps(pin, sort_keys=True)
            if key not in refs:
                refs[key] = rstock.load_reference(pin, tools, manifests)
            ref = refs[key]
        row = {"case_id": c["case_id"], "project": c["project"], "version": c["version"], "group": c["group"],
               "pinned": pin is not None, "by_switch": {}}
        for switch in SWITCH:
            evs = {}
            for s in SWITCH:
                evs[s] = compare(published, rebuilt, release=c["case_id"], git_commit=c["git_commit"],
                                 profile=PROFILE, explain=switch == "on", stock=ref if s == "on" else None,
                                 stock_on=s == "on")
            row["by_switch"][switch] = {
                "same": json.dumps(evs["off"], sort_keys=True) == json.dumps(evs["on"], sort_keys=True),
                "differences": {s: len(evs[s]["differences"]) for s in SWITCH},
                "floor_covered": {s: covered(evs[s]) for s in SWITCH}}
        rows.append(row)
    totals = {}
    for switch in SWITCH:
        b = [r["by_switch"][switch] for r in rows]
        totals[switch] = {"cases": len(rows), "pinned": sum(r["pinned"] for r in rows),
                          "evidence_differs": [r["case_id"] for r in rows if not r["by_switch"][switch]["same"]],
                          "differences": {s: sum(x["differences"][s] for x in b) for s in SWITCH},
                          "floor_covered": {s: sum(x["floor_covered"][s] for x in b) for s in SWITCH}}
    return {"cases_file": display(cases_file), "releases": display(releases), "artifacts": display(artifacts),
            "profile": PROFILE, "cases": rows, "totals": totals}


def render(res: dict) -> str:
    out = ["# The stock-copy rule on `%s` (POST-HOC; no model)" % res["cases_file"], "",
           "Pins `%s`, artifacts `%s`, profile `%s`. Stock rule off and on, per explanations switch." % (
               res["releases"], res["artifacts"], res["profile"]), "",
           "| explanations | cases | with a stock pin | evidence not the same | differences off / on | "
           "floor-covered off / on |", "|---|---|---|---|---|---|"]
    for switch, t in res["totals"].items():
        out.append("| %s | %d | %d | %d%s | %d / %d | %d / %d |" % (
            switch, t["cases"], t["pinned"], len(t["evidence_differs"]),
            " (%s)" % ", ".join(t["evidence_differs"]) if t["evidence_differs"] else "",
            t["differences"]["off"], t["differences"]["on"], t["floor_covered"]["off"], t["floor_covered"]["on"]))
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", default="data/real/cases-heldout3.jsonl")
    ap.add_argument("--releases", default="data/real/releases-heldout3.yaml")
    ap.add_argument("--artifacts", default="output/artifacts/real")
    ap.add_argument("--tools", default="output/artifacts/xz/tools")
    ap.add_argument("--manifests", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    try:
        res = survey(_path(a.cases), _path(a.releases), _path(a.artifacts), _path(a.tools),
                     None if a.manifests is None else _path(a.manifests))
    except (FileNotFoundError, rstock.StockError) as e:
        print("stock_testset: %s" % e, file=sys.stderr)
        return 2
    sys.stdout.write(render(res))
    if a.json:
        p = _path(a.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if all(not t["evidence_differs"] for t in res["totals"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
