"""List the cases of a real test set that the floor rule does not decide.

A case in which at least one difference is floor-covered is held whatever any model answers
(docs/message-profile.md section 3 step 6), so a stand-in sample learns nothing from it.
This tool prints the other cases: those in which no difference is floor-covered, so the
models' labels decide between ship and hold. The rule is mechanical and takes every such
case; nothing is picked by hand.

    python -m eval.pick_undecided --cases data/real/cases.jsonl
    python -m eval.pick_undecided --cases data/real/cases-heldout.jsonl

Output: one JSON object with, per group, the case IDs the models decide and the case IDs the
floor rule decides, and for every case its number of differences and floor-covered paths.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agents.quorum.policy import floor_rule
from rebuild.compare import compare, hunk_truncated

ROOT = Path(__file__).resolve().parents[2]


def floor_covered(evidence: dict) -> list[dict]:
    out = []
    for d in evidence["differences"]:
        rule = floor_rule(d["features"], d["kind"], hunk_truncated(d["hunk"]))
        if rule:
            out.append({"path": d["path"], "kind": d["kind"], "rule": rule})
    return out


def survey(cases_file: Path, artifacts: Path, profile: str = "release") -> dict:
    groups: dict[str, dict[str, list[str]]] = {}
    cases = {}
    for line in cases_file.read_text(encoding="utf-8").splitlines():
        c = json.loads(line)
        clean = artifacts / "clean" / ("%s-%s.tar.gz" % (c["project"], c["version"]))
        ev = compare(artifacts / c["tarball"], clean, release=c["case_id"],
                     git_commit=c["git_commit"], profile=profile)
        covered = floor_covered(ev)
        g = groups.setdefault(c["group"], {"models_decide": [], "floor_decides": []})
        g["floor_decides" if covered else "models_decide"].append(c["case_id"])
        cases[c["case_id"]] = {"project": c["project"], "version": c["version"],
                               "group": c["group"], "differences": len(ev["differences"]),
                               "floor_covered": covered}
    for g in groups.values():
        g["models_decide"].sort()
        g["floor_decides"].sort()
    return {"cases_file": str(cases_file), "profile": profile,
            "groups": dict(sorted(groups.items())), "cases": dict(sorted(cases.items()))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cases", default="data/real/cases.jsonl")
    ap.add_argument("--artifacts", default="output/artifacts/real")
    ap.add_argument("--ids-only", action="store_true",
                    help="print only the groups with their case IDs, not the per-case detail")
    a = ap.parse_args(argv)
    result = survey(ROOT / a.cases, ROOT / a.artifacts)
    if a.ids_only:
        result = {"cases_file": result["cases_file"], "groups": result["groups"]}
    json.dump(result, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
