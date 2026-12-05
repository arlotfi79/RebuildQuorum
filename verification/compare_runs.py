"""Compare two runs.jsonl files release by release.

    python verification/compare_runs.py A/runs.jsonl B/runs.jsonl

Two runs agree when they hold the same (variant, case) lines and each pair has the same
status, decision, gate decision, rebuilder statuses, reasons and per-difference results, and
made the same number of model calls of each role and call type. The mode, the keys, the token
counts and the timings are expected to differ and are not compared. Used to check that the
batch path, fed by the fake provider, decides exactly what mock mode decides
(``make batch-selftest``). Exit code 0 when the runs agree, 1 otherwise.
"""
import json
import sys

FIELDS = ("status", "decision", "gate_decision", "rebuilders", "reasons", "per_difference", "error")


def load(path):
    rows = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                rows[(r["variant"], r["case_id"])] = r
    return rows


def calls_of(row):
    out = {}
    for c in row.get("calls") or []:
        k = "%s %s" % (c.get("role"), c.get("call_type"))
        out[k] = out.get(k, 0) + 1
    return out


def compare(a, b):
    problems = []
    for k in sorted(set(a) | set(b)):
        if k not in a or k not in b:
            problems.append("%s %s: only in the %s run" % (k[0], k[1], "second" if k not in a else "first"))
            continue
        for f in FIELDS:
            if a[k].get(f) != b[k].get(f):
                problems.append("%s %s: %s differs: %r vs %r" % (k[0], k[1], f, a[k].get(f), b[k].get(f)))
        if calls_of(a[k]) != calls_of(b[k]):
            problems.append("%s %s: model calls differ: %r vs %r" % (k[0], k[1], calls_of(a[k]), calls_of(b[k])))
    return problems


def main(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    a, b = load(argv[0]), load(argv[1])
    problems = compare(a, b)
    for p in problems[:40]:
        print(p)
    print("%d line(s) in the first run, %d in the second, %d difference(s)" % (len(a), len(b), len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
