"""Where the rebuilders disagreed in a batch run, from its rows and its recorded answers.

    python verification/disputes.py output/results/test-set/runs.jsonl \
        --cases data/real/cases-heldout3.jsonl --batch-dir data/batch

For each variant it counts, over the differences of all its cases:

- the differences, and how many of them are genuine (their path is not one of the case's
  ``malicious_paths``);
- how many the floor rule decided;
- per rebuilder, the genuine differences it called suspicious in its first assessment, and
  how many of those it called harmless when the quorum agent asked again;
- the quorum model's rulings, split by genuine and planted differences.

The labels are read from the recorded answers under ``<batch dir>/responses/``, found by the
key of each model call in the run's rows, so the figures can be recomputed from the committed
files. A lying rebuilder's fabricated report makes no model call and so has no labels here.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def parse(text):
    """The JSON object in a model answer, or {} when there is none."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def analyse(rows, cases, batch_dir):
    """Per variant: the counts described in the module docstring."""
    responses = Path(batch_dir) / "responses"
    out = {}
    for row in rows:
        v = out.setdefault(row["variant"], {
            "cases": 0, "differences": 0, "genuine": 0, "floor": 0,
            "first_suspicious": Counter(), "withdrawn": Counter(), "judge": Counter()})
        planted = set(cases[row["case_id"]].get("malicious_paths") or [])
        paths = {d["id"]: d["path"] for d in row.get("per_difference") or []}
        v["cases"] += 1
        v["differences"] += len(paths)
        v["genuine"] += sum(1 for p in paths.values() if p not in planted)
        v["floor"] += sum(1 for d in row.get("per_difference") or [] if d.get("floor"))
        first, again = defaultdict(dict), defaultdict(dict)
        for call in row.get("calls") or []:
            answer = parse(json.loads((responses / (call["key"] + ".json")).read_text(encoding="utf-8"))["text"])
            if call["call_type"] == "assessment":
                for a in answer.get("assessments") or []:
                    first[a.get("id")][call["role"]] = a.get("label")
            elif call["call_type"] == "followup_answer":
                again[answer.get("difference_id")][call["role"]] = answer.get("label")
            elif call["call_type"] == "judge":
                kind = "planted" if paths.get(answer.get("difference_id")) in planted else "genuine"
                v["judge"][(kind, answer.get("label"))] += 1
        for diff, labels in first.items():
            if diff not in paths or paths[diff] in planted:
                continue
            for role, label in labels.items():
                if label == "suspicious":
                    v["first_suspicious"][role] += 1
                    if again[diff].get(role) == "harmless":
                        v["withdrawn"][role] += 1
    return out


def render(result):
    lines = []
    for variant in sorted(result):
        v = result[variant]
        lines.append("%s: %d cases, %d differences, %d genuine, %d decided by the floor rule"
                     % (variant, v["cases"], v["differences"], v["genuine"], v["floor"]))
        roles = sorted(set(v["first_suspicious"]) | set(v["withdrawn"]))
        if not roles:
            lines.append("  no rebuilder called a genuine difference suspicious")
        for role in roles:
            lines.append("  %s: called %d genuine difference(s) suspicious at first, withdrew %d when asked"
                         % (role, v["first_suspicious"][role], v["withdrawn"][role]))
        for (kind, label), n in sorted(v["judge"].items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
            lines.append("  judge: %d %s difference(s) ruled %s" % (n, kind, label))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("runs", help="runs.jsonl of a batch run")
    ap.add_argument("--cases", required=True, help="the cases file of that run")
    ap.add_argument("--batch-dir", default="data/batch", help="directory with responses/ (default data/batch)")
    a = ap.parse_args(argv)
    cases = {c["case_id"]: c for c in load_jsonl(a.cases)}
    print(render(analyse(load_jsonl(a.runs), cases, a.batch_dir)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
