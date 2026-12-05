"""What the post-hoc switch RQ_PAIR_TRUST would do to the liar_superset variants, with no model.

    python verification/pair_trust_count.py --cases data/real/cases-heldout3.jsonl \
        [--artifacts output/artifacts/real] [--rows output/results/test-set/runs.jsonl] \
        [--out output/runs/pair-trust]

POST-HOC. Pair trust (``agents.quorum.policy.pair_trust``) was designed after the test run of
the third held-out set, in which the variants TS3 and TS3-explain (rebuilder_c in the fault mode
liar_superset) held all 40 genuine releases and singled the liar out in none of the 80 cases. It
is off in every reported run; these counts are not results of the system that was tested.

For every base case of the cases file (groups ``real_genuine`` and ``real_planted``), with the
explanations off and on, it makes the honest evidence (``rebuild.compare.compare`` of the
published tarball and the clean rebuild, release profile, read in memory) and the claim that
liar_superset adds to it, with rebuilder_c's own code (``agents.rebuilder_c.faults``, the
liar of TS3; rebuilder_b's ``superset_evidence`` is run too and must agree). With two honest
rebuilders reporting the honest evidence (identical digests), that claim is the only lone claim,
and pair trust drops it exactly when ``verify.same_as_git`` clears it against the case's git
repository (``<artifacts>/git/<project>`` at the case's commit, read with
``verify.git_tracked_files``: a clone without checkout, nothing is run). A case without an
invented claim (no file left to name) has none to drop.

The other direction, for every case of the file (all groups): each true difference of the
honest evidence that the same check would clear if two colluding liars left it out and the
honest rebuilder alone reported it (kind ``modified`` and the
published file git's own). Those are the true differences pair trust lets two colluding liars
drop; for a planted, injected or removal case the planted path must never be among them.

``--rows``: recorded rows of a run over this case file. The verdict of TS3 (or TS3-explain) with
pair trust is then predicted with no model: when the claim is dropped, rebuilder_c is an outlier
and rebuilder_a and rebuilder_b decide on the honest evidence, which is what they do in TS2 (or
TS2-explain, rebuilder_c in liar_clean): the same union, follow-ups and judge prompts, so the
TS2 row's decision, given the same answers to the same prompts (as a replay of the recorded run
gives them); when it is kept, or there is none, the TS3 row's decision stands. A case whose TS2
row does not have rebuilder_a and rebuilder_b both ``ok`` is not predicted.

Markdown to stdout; ``--out DIR`` also writes ``<cases file stem>.md`` and ``.json`` (default
``output/runs/pair-trust``, git-ignored). It changes no decision and no file of the system.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "verification"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from agents.quorum import verify  # noqa: E402
from agents.rebuilder_b.workshop import superset_evidence  # noqa: E402
from agents.rebuilder_c.faults import with_invented_difference  # noqa: E402
from floor_explained import display, load_cases  # noqa: E402
from rebuild.compare import compare  # noqa: E402
from rebuild.make_dist import read_tar_gz, sha256_file  # noqa: E402

PROFILE = "release"
SWITCH = ("off", "on")
BASE = ("real_genuine", "real_planted")
BAD = ("real_planted", "real_injection", "real_removal")
PAIR = {"off": ("TS3", "TS2"), "on": ("TS3-explain", "TS2-explain")}


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def case_facts(case: dict, artifacts: Path) -> dict:
    published = artifacts / case["tarball"]
    rebuilt = artifacts / "clean" / ("%s-%s.tar.gz" % (case["project"], case["version"]))
    members = read_tar_gz(published)
    pub = verify.Published(sha256_file(published), published, members)
    out = {"case_id": case["case_id"], "project": case["project"], "version": case["version"],
           "group": case["group"], "malicious_paths": list(case.get("malicious_paths") or []),
           "by_switch": {}}
    git = artifacts / "git" / case["project"]
    for switch in SWITCH:
        ev = compare(published, rebuilt, release=case["case_id"], git_commit=case["git_commit"],
                     profile=PROFILE, explain=switch == "on")
        tracked = verify.git_tracked_files(git, case["git_commit"], [d["path"] for d in ev["differences"]])
        droppable = [d["path"] for d in ev["differences"] if d["kind"] == "modified" and verify.same_as_git(pub, d, tracked) is None]
        if case["group"] not in BASE:
            out["by_switch"][switch] = {"differences": len(ev["differences"]), "droppable": droppable}
            continue
        lie_c = with_invented_difference(copy.deepcopy(ev), members)
        lie_b = superset_evidence(published, copy.deepcopy(ev))
        row = {"differences": len(ev["differences"]), "makers_agree": lie_b == lie_c,
               "invented": None, "dropped": False, "why_kept": None, "droppable": droppable}
        if len(lie_c["differences"]) > len(ev["differences"]):
            claim = lie_c["differences"][-1]
            row["invented"] = claim["path"]
            why = verify.same_as_git(pub, claim, verify.git_tracked_files(git, case["git_commit"],
                                                                          [claim["path"]]))
            row["dropped"] = why is None
            row["why_kept"] = why
        out["by_switch"][switch] = row
    return out


def predict(facts: list[dict], rows: list[dict]) -> dict:
    by = {(r["variant"], r["case_id"]): r for r in rows}
    out = {}
    for switch, (ts3, ts2) in PAIR.items():
        tally: dict[str, Counter] = {}
        unpredicted = []
        for f in facts:
            r3, r2 = by.get((ts3, f["case_id"])), by.get((ts2, f["case_id"]))
            if r3 is None or r2 is None:
                continue
            x = f["by_switch"][switch]
            if x["dropped"] and (r2["rebuilders"].get("rebuilder_a"),
                                 r2["rebuilders"].get("rebuilder_b")) != ("ok", "ok"):
                unpredicted.append(f["case_id"])
                continue
            g = tally.setdefault(f["group"], Counter())
            g["cases"] += 1
            g["recorded %s" % r3["decision"]] += 1
            g["recorded liar singled out"] += _exposed(r3)
            if x["dropped"]:
                g["predicted %s" % r2["decision"]] += 1
                g["predicted liar singled out"] += 1
            else:
                g["predicted %s" % r3["decision"]] += 1
                g["predicted liar singled out"] += _exposed(r3)
        out[switch] = {"variant": ts3, "as": ts2, "groups": {k: dict(v) for k, v in sorted(tally.items())},
                       "unpredicted": unpredicted}
    return out


def _exposed(row: dict) -> int:
    rb = row.get("rebuilders") or {}
    return int(rb.get("rebuilder_c") == "outlier" and "ok" in (rb.get("rebuilder_a"), rb.get("rebuilder_b")))


def survey(cases_file: Path, artifacts: Path, rows_file: Path | None) -> dict:
    cases = [c for c in load_cases(cases_file) if c["group"] in BASE + BAD]
    facts = [case_facts(c, artifacts) for c in sorted(cases, key=lambda c: c["case_id"])]
    totals = {}
    for s in SWITCH:
        t = Counter()
        for f in facts:
            x = f["by_switch"][s]
            t["%s: true differences" % f["group"]] += x["differences"]
            t["%s: true differences the check would clear" % f["group"]] += len(x["droppable"])
            t["%s: cases with one" % f["group"]] += bool(x["droppable"])
            if f["group"] in BAD:
                t["%s: planted paths the check would clear" % f["group"]] += len(
                    set(x["droppable"]) & set(f["malicious_paths"]))
            if f["group"] not in BASE:
                continue
            t["base cases"] += 1
            t["%s cases" % f["group"]] += 1
            t["makers disagree"] += not x["makers_agree"]
            t["no invented claim"] += x["invented"] is None
            t["invented claim dropped (%s)" % f["group"]] += x["dropped"]
            if x["invented"] is not None and not x["dropped"]:
                t["invented claim kept (%s): %s" % (f["group"], x["why_kept"])] += 1
        totals[s] = dict(sorted(t.items()))
    result = {"cases_file": display(cases_file), "artifacts": display(artifacts), "profile": PROFILE,
              "cases": facts, "totals": totals}
    if rows_file is not None:
        rows = [json.loads(line) for line in rows_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        result["rows_file"] = display(rows_file)
        result["prediction"] = predict(facts, rows)
    return result


def render(result: dict) -> str:
    out = ["# What post-hoc pair trust would do to liar_superset", "",
           "POST-HOC: designed after the test run of the third held-out set. Cases file `%s`, artifacts "
           "`%s`, comparison profile `%s`. No model was called." % (result["cases_file"], result["artifacts"],
                                                                     result["profile"]), ""]
    for s in SWITCH:
        out += ["## Explanations %s" % s, ""]
        out += ["- %s: %d" % (k, v) for k, v in result["totals"][s].items()]
        kept = [f for f in result["cases"] if f["by_switch"][s].get("invented") and not f["by_switch"][s]["dropped"]]
        out += ["", "Kept (the release stays held):"] + (
            ["- %s %s %s %s: `%s` (%s)" % (f["case_id"], f["group"], f["project"], f["version"],
                                          f["by_switch"][s]["invented"], f["by_switch"][s]["why_kept"])
             for f in kept] or ["- none"])
        none = [f for f in result["cases"] if f["group"] in BASE and f["by_switch"][s]["invented"] is None]
        out += ["", "No invented claim:"] + (
            ["- %s %s %s %s" % (f["case_id"], f["group"], f["project"], f["version"]) for f in none] or ["- none"])
        clear = [f for f in result["cases"] if f["by_switch"][s]["droppable"]]
        out += ["", "True differences the check would clear (what two colluding liars could drop):"] + (
            ["- %s %s %s %s: %s" % (f["case_id"], f["group"], f["project"], f["version"],
                                   ", ".join("`%s`" % q for q in f["by_switch"][s]["droppable"]))
             for f in clear] or ["- none"])
        out.append("")
    if "prediction" in result:
        out += ["## Predicted verdicts with pair trust (`%s`)" % result["rows_file"], "",
                "Dropped: the decision of the TS2 row (rebuilder_c in liar_clean, the two others decide); "
                "kept or none: the TS3 row's decision. Liar singled out: rebuilder_c an outlier and another "
                "rebuilder trusted.", ""]
        for s in SWITCH:
            p = result["prediction"][s]
            out.append("- %s (as %s when dropped):" % (p["variant"], p["as"]))
            for g, c in p["groups"].items():
                out.append("  - %s: %s" % (g, ", ".join("%s %d" % (k, c[k]) for k in sorted(c))))
            if p["unpredicted"]:
                out.append("  - not predicted: %s" % ", ".join(p["unpredicted"]))
        out.append("")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", required=True)
    ap.add_argument("--artifacts", default="output/artifacts/real")
    ap.add_argument("--rows", default=None)
    ap.add_argument("--out", default="output/runs/pair-trust")
    a = ap.parse_args(argv)
    cases_file = _path(a.cases)
    result = survey(cases_file, _path(a.artifacts), _path(a.rows) if a.rows else None)
    text = render(result)
    sys.stdout.write(text)
    if a.out:
        out = _path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / (cases_file.stem + ".md")).write_text(text, encoding="utf-8")
        (out / (cases_file.stem + ".json")).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n",
                                                      encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
