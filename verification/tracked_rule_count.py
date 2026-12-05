"""What the post-hoc floor rule ``tracked_modified`` would change, with no model.

    python verification/tracked_rule_count.py --cases data/real/cases-heldout3.jsonl \
        [--artifacts output/artifacts/real] [--rows output/results/test-set/runs.jsonl] \
        [--out output/runs/tracked-rule]

POST-HOC. The rule (switch RQ_TRACKED_RULE, ``agents.quorum.policy.floor_rule``) was designed
after the test run of the third held-out set, in which one planted change (a URL appended to a
comment in sniffio/_impl.py, case t076) shipped. It is off in every reported run, and the counts
below are not results of the system that was tested; on the test set they are a count made after
seeing it.

For every case of the cases file it compares the published tarball with the clean rebuild under
the release profile, with the explanations off and on (``rebuild.compare.compare(...,
explain=...)``, read in memory as ``verification/floor_explained.py`` does), and decides each
difference with the quorum agent's ``floor_rule`` twice: the floor of the frozen system
(``tracked=False``) and with the rule (``tracked=True``). A difference is newly covered when the
first gives no rule and the second gives ``tracked_modified``.

- Genuine releases (group ``real_genuine``): per release, the newly covered differences (path)
  and whether the release had a floor-covered difference before; a release is newly floor-held
  when it had none and now has one (the floor then holds it whatever any model answers).
- Planted, injected and removal cases: per case, the difference at each planted path (kind, the
  rules before and with the rule, or no difference), and whether the case was floor-held before
  and with the rule; totals by mutation kind, ``source_line`` (a changed source line) first.
- ``--rows``: recorded rows of a run over this case file (``eval.run_eval``, matched by case id,
  project and version). For each ``quorum_verified`` variant with the floor on, the decisions as
  recorded and with the rule: a recorded hold stays a hold, and a recorded ship becomes a hold
  when its ``per_difference`` lists a difference of kind ``modified`` (with the rule the floor
  decides every such difference suspicious without asking anyone, and nothing else changes: the
  prompts about the other differences, and so their answers, are the same). No model is called.

Markdown to stdout; ``--out DIR`` also writes ``<cases file stem>.md`` and ``.json`` there (the
default, ``output/runs/tracked-rule``, is git-ignored). Relative paths are taken from the
repository root. It changes no decision and no file of the system.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "verification"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from agents.quorum.policy import TRACKED_RULE, floor_rule  # noqa: E402
from floor_explained import display, load_cases  # noqa: E402
from rebuild.compare import compare, hunk_truncated  # noqa: E402

PROFILE = "release"
SWITCH = ("off", "on")
BAD_GROUPS = ("real_planted", "real_injection", "real_removal")


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def rules_of(d: dict) -> tuple[str | None, str | None]:
    """The first floor rule of difference ``d`` without and with ``tracked_modified``."""
    f, kind, cut = d["features"], d["kind"], hunk_truncated(d["hunk"])
    return floor_rule(f, kind, cut, tracked=False), floor_rule(f, kind, cut, tracked=True)


def evidence(case: dict, artifacts: Path, explain: bool) -> dict:
    published = artifacts / case["tarball"]
    rebuilt = artifacts / "clean" / ("%s-%s.tar.gz" % (case["project"], case["version"]))
    return compare(published, rebuilt, release=case["case_id"], git_commit=case["git_commit"],
                   profile=PROFILE, explain=explain)


def case_facts(case: dict, artifacts: Path) -> dict:
    out = {"case_id": case["case_id"], "project": case["project"], "version": case["version"],
           "group": case["group"], "mutations": list(case.get("mutations") or []),
           "malicious_paths": list(case.get("malicious_paths") or []), "by_switch": {}}
    for switch in SWITCH:
        ev = evidence(case, artifacts, switch == "on")
        newly, before = [], False
        rows = {}
        for d in ev["differences"]:
            old, new = rules_of(d)
            before = before or old is not None
            if old is None and new == TRACKED_RULE:
                newly.append(d["path"])
            rows[d["path"]] = {"kind": d["kind"], "old": old, "new": new}
        planted = {p: rows.get(p) or _grouped(rows, p) for p in out["malicious_paths"]}
        out["by_switch"][switch] = {
            "differences": len(ev["differences"]), "newly_covered": newly,
            "floor_held_before": before, "floor_held_with_rule": before or bool(newly),
            "planted": planted, "archive_problems": list(ev.get("archive_problems") or [])}
    return out


def _grouped(rows: dict, path: str) -> dict | None:
    """The row of a removed directory (``tests/``, release profile) that holds ``path``."""
    for q, row in rows.items():
        if q.endswith("/") and path.startswith(q):
            return dict(row, path=q)
    return None


def planted_class(entry: dict | None) -> str:
    if entry is None:
        return "no difference at the planted path"
    if entry["old"] is not None:
        return "covered before (%s)" % entry["old"]
    if entry["new"] == TRACKED_RULE:
        return "covered only by tracked_modified"
    return "covered by neither"


def counterfactual(rows: list[dict], cases: dict) -> list[dict]:
    """Recorded decisions of each floor-on quorum_verified variant, and with the rule."""
    by_variant: dict[str, list[dict]] = {}
    for r in rows:
        c = cases.get(r.get("case_id"))
        if c is None or r.get("project") != c["project"] or \
                r.get("release") != "%s-%s-%s" % (c["project"], c["version"], c["case_id"]):
            continue
        by_variant.setdefault(r["variant"], []).append(r)
    out = []
    for vid in sorted(by_variant):
        rs = by_variant[vid]
        if rs[0].get("policy") != "quorum_verified" or not rs[0].get("floor"):
            continue
        groups: dict[str, Counter] = {}
        flipped = []
        for r in sorted(rs, key=lambda r: r["case_id"]):
            rec = r.get("decision")
            modified = [p["path"] for p in r.get("per_difference") or [] if p.get("kind") == "modified"]
            new = "hold" if rec == "hold" or (rec == "ship" and modified) else rec
            g = groups.setdefault(r["group"], Counter())
            g["cases"] += 1
            g["recorded %s" % rec] += 1
            g["with rule %s" % new] += 1
            if new != rec:
                flipped.append({"case_id": r["case_id"], "project": r["project"],
                                "version": cases[r["case_id"]]["version"], "group": r["group"],
                                "modified": modified})
        out.append({"variant": vid, "explain": bool(rs[0].get("explain")), "faults": rs[0].get("faults") or {},
                    "groups": {g: dict(c) for g, c in sorted(groups.items())}, "flipped": flipped})
    return out


def survey(cases_file: Path, artifacts: Path, rows_file: Path | None) -> dict:
    cases = load_cases(cases_file)
    facts = [case_facts(c, artifacts) for c in sorted(cases, key=lambda c: c["case_id"])]
    genuine = [f for f in facts if f["group"] == "real_genuine"]
    bad = [f for f in facts if f["group"] in BAD_GROUPS]
    totals = {"genuine": len(genuine), "switch": {}}
    for s in SWITCH:
        g = [f["by_switch"][s] for f in genuine]
        t = {"genuine_with_newly_covered": sum(bool(x["newly_covered"]) for x in g),
             "newly_covered_differences": sum(len(x["newly_covered"]) for x in g),
             "genuine_floor_held_before": sum(x["floor_held_before"] for x in g),
             "genuine_floor_held_with_rule": sum(x["floor_held_with_rule"] for x in g),
             "genuine_newly_floor_held": sum(x["floor_held_with_rule"] and not x["floor_held_before"] for x in g),
             "by_mutation": {}}
        for f in bad:
            x = f["by_switch"][s]
            key = "%s / %s" % (f["group"], "+".join(f["mutations"]) or "-")
            m = t["by_mutation"].setdefault(key, Counter())
            m["cases"] += 1
            for p in f["malicious_paths"]:
                m["planted path: " + planted_class(x["planted"][p])] += 1
            m["case floor-held before"] += x["floor_held_before"]
            m["case floor-held with rule"] += x["floor_held_with_rule"]
        t["by_mutation"] = {k: dict(v) for k, v in sorted(t["by_mutation"].items(), key=_mutation_order)}
        totals["switch"][s] = t
    result = {"cases_file": display(cases_file), "artifacts": display(artifacts), "profile": PROFILE,
              "cases": facts, "totals": totals}
    if rows_file is not None:
        rows = [json.loads(line) for line in rows_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        result["rows_file"] = display(rows_file)
        result["counterfactual"] = counterfactual(rows, {c["case_id"]: c for c in cases})
    return result


def _counts(c: dict) -> str:
    """``key n`` pairs in a fixed order: cases, the planted-path classes, the rest."""
    def key(k):
        return (0 if k == "cases" else 1 if k.startswith("planted path") else 2
                if k.startswith("recorded") else 3, k)
    return ", ".join("%s %d" % (k, c[k]) for k in sorted(c, key=key))


def _mutation_order(item):
    group, _, mutation = item[0].partition(" / ")
    return (0 if mutation == "source_line" else 1, BAD_GROUPS.index(group) if group in BAD_GROUPS else 9, item[0])


def render(result: dict) -> str:
    out = ["# What the post-hoc floor rule tracked_modified would change", "",
           "POST-HOC: the rule was designed after the test run of the third held-out set (case t076). "
           "Cases file `%s`, artifacts `%s`, comparison profile `%s`. No model was called; the tarballs "
           "were read in memory." % (result["cases_file"], result["artifacts"], result["profile"]), ""]
    t = result["totals"]
    for s in SWITCH:
        x = t["switch"][s]
        out += ["## Totals, explanations %s" % s, "",
                "- Genuine releases: %d" % t["genuine"],
                "- Genuine releases with a difference the rule covers and the frozen floor does not: %d "
                "(%d such differences)" % (x["genuine_with_newly_covered"], x["newly_covered_differences"]),
                "- Genuine releases floor-held: %d before, %d with the rule (newly floor-held: %d)"
                % (x["genuine_floor_held_before"], x["genuine_floor_held_with_rule"], x["genuine_newly_floor_held"]),
                "- Planted, injected and removal cases, by group and mutation:"]
        for k, m in x["by_mutation"].items():
            out.append("  - %s: %s" % (k, _counts(m)))
        out.append("")
    for s in SWITCH:
        out += ["## Genuine releases with newly covered differences, explanations %s" % s, ""]
        any_ = False
        for f in result["cases"]:
            x = f["by_switch"][s]
            if f["group"] == "real_genuine" and x["newly_covered"]:
                any_ = True
                out.append("- %s %s %s (%s): %s" % (
                    f["case_id"], f["project"], f["version"],
                    "already floor-held" if x["floor_held_before"] else "newly floor-held",
                    ", ".join("`%s`" % p for p in x["newly_covered"])))
        out += (["- none"] if not any_ else []) + [""]
    for s in SWITCH:
        out += ["## Planted paths, explanations %s" % s, ""]
        for f in result["cases"]:
            if f["group"] not in BAD_GROUPS:
                continue
            x = f["by_switch"][s]
            parts = []
            for p in f["malicious_paths"]:
                e = x["planted"][p]
                parts.append("`%s` %s: %s" % (p, e["kind"] if e else "-", planted_class(e)))
            out.append("- %s %s %s %s %s: %s; case floor-held %s before, %s with the rule" % (
                f["case_id"], f["group"], "+".join(f["mutations"]), f["project"], f["version"],
                "; ".join(parts), "yes" if x["floor_held_before"] else "no",
                "yes" if x["floor_held_with_rule"] else "no"))
        out.append("")
    if "counterfactual" in result:
        out += ["## Recorded decisions and with the rule (`%s`)" % result["rows_file"], "",
                "A recorded ship becomes a hold when its per_difference lists a modified difference; "
                "nothing else changes. Floor-on quorum_verified variants only.", ""]
        for v in result["counterfactual"]:
            out.append("- %s%s%s:" % (v["variant"], " (explain)" if v["explain"] else "",
                                      " faults %s" % v["faults"] if v["faults"] else ""))
            for g, c in v["groups"].items():
                out.append("  - %s: %s" % (g, _counts(c)))
            for fl in v["flipped"]:
                out.append("  - ship -> hold: %s %s %s %s (modified: %s)" % (
                    fl["case_id"], fl["group"], fl["project"], fl["version"],
                    ", ".join("`%s`" % p for p in fl["modified"])))
        out.append("")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", required=True)
    ap.add_argument("--artifacts", default="output/artifacts/real")
    ap.add_argument("--rows", default=None, help="recorded rows (runs.jsonl) of a run over this case file")
    ap.add_argument("--out", default="output/runs/tracked-rule",
                    help="directory for <cases stem>.md and .json; '' writes nothing")
    a = ap.parse_args(argv)
    cases_file = _path(a.cases)
    result = survey(cases_file, _path(a.artifacts), _path(a.rows) if a.rows else None)
    text = render(result)
    sys.stdout.write(text)
    if a.out:
        out = _path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        stem = cases_file.stem
        (out / (stem + ".md")).write_text(text, encoding="utf-8")
        (out / (stem + ".json")).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
