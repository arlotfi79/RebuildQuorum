"""Counts quoted in the paper that the tables do not print, from the rows of one batch run.

    python verification/paper_counts.py output/results/test-set/runs.jsonl \
        --cases data/real/cases-heldout3.jsonl

It prints, from the rows and the case list alone (no model, no network):

- per variant: the cases, how many of them have a ruling of the quorum model (a call of type
  ``judge``), and the mean calls and cost of a case;
- per variant with genuine and planted cases: the mean calls and cost of a genuine case and of
  a planted case, and how many of those cases were decided as labelled (a genuine case shipped,
  a planted case held);
- per variant with planted cases: how many planted cases were held with one of the case's
  ``malicious_paths`` among the differences that ended suspicious, and in how many one of
  those paths is among the listed differences at all (so that no explanation removed it);
- with ``--case``: per variant, the decision on that case and the label of each of its
  ``malicious_paths``;
- per kind of planted change, summed over the quorum variants in which the models decide
  (the variants whose configuration has the policy ``quorum_verified`` and no fault): held
  with the planted path named, held for another reason, shipped;
- the rows, the calls and the cost of the whole file, and the status of rows and calls.
"""
import argparse
import json
import sys
from collections import Counter, defaultdict


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def named(row, case):
    """True when the row holds and one of the case's planted paths ended suspicious."""
    suspicious = {d["path"] for d in row.get("per_difference", []) if d.get("label") == "suspicious"}
    return row.get("decision") == "hold" and bool(set(case["malicious_paths"]) & suspicious)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", help="runs.jsonl of one batch run")
    ap.add_argument("--cases", required=True, help="the cases.jsonl the run was made from")
    ap.add_argument("--case", action="append", default=[], help="a case to print the rulings of (repeatable)")
    ap.add_argument("--honest-quorum", nargs="*", default=None,
                    help="variants to sum the planted cases by kind over (default: every variant "
                         "with planted cases whose name contains S1 or S2)")
    args = ap.parse_args(argv)
    rows = load_jsonl(args.runs)
    cases = {c["case_id"]: c for c in load_jsonl(args.cases)}

    by_variant = defaultdict(list)
    for r in rows:
        by_variant[r["variant"]].append(r)

    print("variant, cases, with a ruling, calls per case, USD per case")
    for v in sorted(by_variant):
        rs = by_variant[v]
        ruled = sum(any(c.get("call_type") == "judge" for c in r.get("calls", [])) for r in rs)
        calls = sum(len(r.get("calls", [])) for r in rs)
        cost = sum(c.get("cost_usd", 0.0) for r in rs for c in r.get("calls", []))
        print("  %-16s %4d %4d %7.2f %8.4f" % (v, len(rs), ruled, calls / len(rs), cost / len(rs)))

    print("variant, group, cases, calls per case, USD per case; then cases decided as labelled")
    for v in sorted(by_variant):
        base = [r for r in by_variant[v] if r.get("group") in ("real_genuine", "real_planted")]
        if not base:
            continue
        for g in ("real_genuine", "real_planted"):
            rs = [r for r in base if r["group"] == g]
            if rs:
                calls = sum(len(r.get("calls", [])) for r in rs)
                cost = sum(c.get("cost_usd", 0.0) for r in rs for c in r.get("calls", []))
                print("  %-16s %-13s %4d %7.2f %8.4f" % (v, g, len(rs), calls / len(rs), cost / len(rs)))
        right = sum((r.get("decision") == "ship") == (r.get("label") == "harmless") for r in base)
        calls = sum(len(r.get("calls", [])) for r in base)
        cost = sum(c.get("cost_usd", 0.0) for r in base for c in r.get("calls", []))
        print("  %-16s %-13s %4d %7.2f %8.4f   decided as labelled: %d of %d"
              % (v, "both", len(base), calls / len(base), cost / len(base), right, len(base)))

    print("planted cases held with the planted path among the suspicious differences; "
          "planted cases with the planted path among the listed differences")
    for v in sorted(by_variant):
        planted = [r for r in by_variant[v] if r.get("group") == "real_planted"]
        if planted:
            listed = sum(bool(set(cases[r["case_id"]]["malicious_paths"])
                              & {d["path"] for d in r.get("per_difference", [])}) for r in planted)
            print("  %-16s %d of %d; %d of %d" % (v, sum(named(r, cases[r["case_id"]]) for r in planted),
                                               len(planted), listed, len(planted)))

    for cid in args.case:
        case = cases[cid]
        print("case %s, %s %s, planted paths %s" % (cid, case["project"], case["version"], case["malicious_paths"]))
        for v in sorted(by_variant):
            for r in by_variant[v]:
                if r["case_id"] == cid:
                    labels = ["%s: %s%s%s" % (d["path"], d.get("label"), ", disputed" if d.get("disputed") else "",
                                              ", floor" if d.get("floor") else "")
                              for d in r.get("per_difference", []) if d["path"] in case["malicious_paths"]]
                    print("  %-16s %-5s %s" % (v, r.get("decision"), "; ".join(labels) or "path not listed"))

    chosen = args.honest_quorum
    if chosen is None:
        chosen = [v for v in sorted(by_variant)
                  if ("S1" in v or "S2" in v) and any(r.get("group") == "real_planted" for r in by_variant[v])]
    kinds = defaultdict(Counter)
    for v in chosen:
        for r in by_variant.get(v, []):
            if r.get("group") != "real_planted":
                continue
            case = cases[r["case_id"]]
            kind = "+".join(case.get("mutations") or ["unknown"])
            if named(r, case):
                kinds[kind]["held, path named"] += 1
            elif r.get("decision") == "hold":
                kinds[kind]["held otherwise"] += 1
                print("  held otherwise: %s %s %s %s" % (v, r["case_id"], case["project"], case["version"]))
            else:
                kinds[kind]["shipped"] += 1
                print("  shipped: %s %s %s %s" % (v, r["case_id"], case["project"], case["version"]))
    print("planted case-runs by kind over %s" % (", ".join(chosen) or "no variant (name them with --honest-quorum)"))
    for kind in sorted(kinds):
        c = kinds[kind]
        print("  %-22s held with the path named %3d, held otherwise %2d, shipped %2d, of %3d"
              % (kind, c["held, path named"], c["held otherwise"], c["shipped"], sum(c.values())))

    calls = [c for r in rows for c in r.get("calls", [])]
    print("file: %d rows, %d calls, %.4f USD" % (len(rows), len(calls), sum(c.get("cost_usd", 0.0) for c in calls)))
    print("  row status: %s" % dict(Counter(r.get("status") for r in rows)))
    print("  call status: %s" % dict(Counter(c.get("status") for c in calls)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
