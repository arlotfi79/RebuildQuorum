"""The numbers behind the three figures of the paper, from the logged run of the test set.

    python verification/figure_data.py output/results/test-set/runs.jsonl \
        --cases data/real/cases-heldout3.jsonl

It reads the rows, the case list and the recorded answers (no model, no network) and prints:

1. Figure held: per variant (rule only TS1-floor-on, full system TS1-explain, rule off
   TS1-floor-off), the genuine releases that were held, with the cause: "floor rule" when a
   listed difference has the floor flag and the label suspicious, otherwise "models".
2. Figure motivation: for one release (default httpcore 1.0.8), the genuine case under
   TS1-explain (decision, differences by kind and path) and the planted case of the same
   release (notes, and the difference at the planted path).
3. Figure example: for each CASE:PATH pair (``--example``, repeatable) and for TS1-floor-on and
   TS1-explain, the decision, whether the path is among the differences, and if it is: kind,
   floor and disputed flags, final label and reason, the first label of each rebuilder, the
   follow-up answers of the rebuilders and the ruling of the quorum model, read from the
   recorded answers under ``--responses``.
"""
import argparse
import json
import os
import sys

HELD_VARIANTS = (("TS1-floor-on", "rule only"), ("TS1-explain", "full system"),
                 ("TS1-floor-off", "rule off"))
EXAMPLE_VARIANTS = ("TS1-floor-on", "TS1-explain")
DEFAULT_EXAMPLES = ("t077:pyproject.toml", "t020:pyproject.toml", "t076:sniffio/_impl.py")
ROLES = ("rebuilder_a", "rebuilder_b", "rebuilder_c")


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def find_row(rows, variant, case_id):
    for r in rows:
        if r["variant"] == variant and r["case_id"] == case_id:
            return r
    return None


def by_floor_rule(row):
    return any(d.get("floor") and d.get("label") == "suspicious" for d in row.get("per_difference", []))


def held_genuine(rows, variant):
    """Genuine releases held under one variant: [{case_id, project, version, cause}]."""
    out = []
    for r in rows:
        if r["variant"] == variant and r.get("group") == "real_genuine" and r.get("decision") == "hold":
            out.append({"case_id": r["case_id"], "project": r["project"], "version": r.get("version"),
                        "cause": "floor rule" if by_floor_rule(r) else "models"})
    return out


def release_version(row, cases):
    return cases[row["case_id"]]["version"] if row["case_id"] in cases else row.get("version")


def section_held(rows, cases):
    result = {}
    for variant, name in HELD_VARIANTS:
        held = held_genuine(rows, variant)
        for h in held:
            if h["version"] is None and h["case_id"] in cases:
                h["version"] = cases[h["case_id"]]["version"]
        result[variant] = {"name": name, "held": held}
    return result


def section_motivation(rows, cases, project, version, variant="TS1-explain"):
    """The genuine and the planted case of one release."""
    def pick(group):
        return next((c for c in cases.values() if c["project"] == project and c["version"] == version
                     and c["group"] == group), None)
    out = {"project": project, "version": version, "variant": variant, "genuine": None, "planted": None}
    g = pick("real_genuine")
    if g:
        row = find_row(rows, variant, g["case_id"])
        out["genuine"] = {"case_id": g["case_id"], "decision": row["decision"] if row else None,
                          "differences": [{"kind": d["kind"], "path": d["path"]}
                                          for d in (row or {}).get("per_difference", [])]}
    p = pick("real_planted")
    if p:
        row = find_row(rows, variant, p["case_id"])
        paths = set(p.get("malicious_paths") or [])
        out["planted"] = {"case_id": p["case_id"], "notes": p.get("notes"),
                          "decision": row["decision"] if row else None,
                          "planted_differences": [{k: d.get(k) for k in ("kind", "path", "label", "floor")}
                                                  for d in (row or {}).get("per_difference", [])
                                                  if d["path"] in paths]}
    return out


def read_response(responses_dir, key):
    """The parsed ``text`` of a recorded answer, or None when the file or the text is missing."""
    try:
        with open(os.path.join(responses_dir, key + ".json"), encoding="utf-8") as f:
            return json.loads(json.load(f)["text"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _assessment_entry(resp, diff_id):
    for a in (resp or {}).get("assessments", []):
        if a.get("id") == diff_id:
            return {"label": a.get("label"), "reason": a.get("reason")}
    return None


def _single_entry(resp, diff_id):
    if resp and resp.get("difference_id") == diff_id:
        return {"label": resp.get("label"), "reason": resp.get("reason")}
    return None


def example(rows, responses_dir, case_id, path, variant):
    row = find_row(rows, variant, case_id)
    if row is None:
        return {"case_id": case_id, "path": path, "variant": variant, "row": False}
    out = {"case_id": case_id, "path": path, "variant": variant, "row": True, "decision": row["decision"],
           "difference": None, "reasons": [], "first_labels": {}, "followups": {}, "judge": None}
    diff = next((d for d in row.get("per_difference", []) if d["path"] == path), None)
    if diff is None:
        out["reasons"] = [x for x in row.get("reasons", []) if path in x]
        return out
    out["difference"] = {k: diff.get(k) for k in ("id", "kind", "floor", "disputed", "label", "reason")}
    did = diff["id"]
    calls = row.get("calls", [])
    for role in ROLES:
        for c in calls:
            if c.get("role") == role and c.get("call_type") == "assessment":
                entry = _assessment_entry(read_response(responses_dir, c["key"]), did)
                if entry:
                    out["first_labels"][role] = entry
                    break
        answers = [e for c in calls if c.get("role") == role and c.get("call_type") == "followup_answer"
                   for e in [_single_entry(read_response(responses_dir, c["key"]), did)] if e]
        if answers:
            out["followups"][role] = answers
    for c in calls:
        if c.get("role") == "quorum" and c.get("call_type") == "judge":
            entry = _single_entry(read_response(responses_dir, c["key"]), did)
            if entry:
                out["judge"] = entry
                break
    return out


def parse_example(spec):
    case_id, sep, path = spec.partition(":")
    if not sep or not case_id or not path:
        raise ValueError("--example wants CASE:PATH, got %r" % spec)
    return case_id, path


def print_held(data):
    print("Genuine releases held, by cause")
    for variant, d in data.items():
        print("  %s (%s): %d" % (variant, d["name"], len(d["held"])))
        for h in d["held"]:
            print("    %s %s %s (%s)" % (h["project"], h["version"], h["cause"], h["case_id"]))


def print_motivation(m):
    print("Motivating example: %s %s under %s" % (m["project"], m["version"], m["variant"]))
    g, p = m["genuine"], m["planted"]
    if g:
        print("  genuine %s: %s" % (g["case_id"], g["decision"]))
        for d in g["differences"]:
            print("    %s %s" % (d["kind"], d["path"]))
    if p:
        print("  planted %s: %s" % (p["case_id"], p["decision"]))
        print("    notes: %s" % p["notes"])
        for d in p["planted_differences"]:
            print("    %s %s %s floor=%s" % (d["kind"], d["path"], d["label"], d["floor"]))


def print_example(e):
    print("  %s %s, %s" % (e["case_id"], e["path"], e["variant"]))
    if not e["row"]:
        print("    no row")
        return
    print("    decision: %s" % e["decision"])
    d = e["difference"]
    if d is None:
        print("    the path is not among the differences")
        for x in e["reasons"]:
            print("    reason: %s" % x)
        return
    print("    %s %s, floor=%s, disputed=%s, final label %s: %s"
          % (d["id"], d["kind"], d["floor"], d["disputed"], d["label"], d["reason"]))
    for role, a in e["first_labels"].items():
        print("    first label %s: %s: %s" % (role, a["label"], a["reason"]))
    for role, answers in e["followups"].items():
        for a in answers:
            print("    follow-up %s: %s: %s" % (role, a["label"], a["reason"]))
    if e["judge"]:
        print("    judge: %s: %s" % (e["judge"]["label"], e["judge"]["reason"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", help="runs.jsonl of the test set")
    ap.add_argument("--cases", required=True, help="the cases.jsonl the run was made from")
    ap.add_argument("--responses", default="data/batch/responses", help="directory of the recorded answers")
    ap.add_argument("--motivation-project", default="httpcore")
    ap.add_argument("--motivation-version", default="1.0.8")
    ap.add_argument("--example", action="append", default=None, metavar="CASE:PATH",
                    help="a case and a path for the worked examples (repeatable)")
    args = ap.parse_args(argv)
    rows = load_jsonl(args.runs)
    cases = {c["case_id"]: c for c in load_jsonl(args.cases)}

    print_held(section_held(rows, cases))
    print()
    print_motivation(section_motivation(rows, cases, args.motivation_project, args.motivation_version))
    print()
    print("Worked examples")
    for spec in args.example or DEFAULT_EXAMPLES:
        case_id, path = parse_example(spec)
        for variant in EXAMPLE_VARIANTS:
            print_example(example(rows, args.responses, case_id, path, variant))
    return 0


if __name__ == "__main__":
    sys.exit(main())
