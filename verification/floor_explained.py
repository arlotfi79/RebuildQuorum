"""Floor-covered differences of the genuine releases with the explanations off and on, with no model.

    python verification/floor_explained.py --cases data/real/cases-heldout2.jsonl \
        [--artifacts output/artifacts/real] [--json OUT]

For every genuine case of the cases file (group ``real_genuine``, label ``harmless``) it compares
the published tarball with the clean rebuild under the release profile twice, with the switch
of explain or hold off and on (``rebuild.compare.compare(..., explain=...)``), and prints per
release: the number of differences, each difference the floor rule covers (path, kind, and every
floor rule that covers it, as the quorum agent's ``floor_rule`` decides), each path a
deterministic explanation took out (``normalised``: rule and source), and each difference whose
hunk an explanation shortened (``tracked_description``, rule ``description_from_tracked_files``:
the path stays a difference; the pieces of its description body are listed). A published archive that
cannot be compared soundly (``rebuild.compare.archive_problems``; the evidence key
``archive_problems``) is listed as refused, with its problems: the quorum agent holds it before
any rebuilder is asked, and no explanation is applied to it. Then the totals: genuine releases with
at least one floor-covered difference, and the floor-covered differences, off and on, with the list
of those that remain with the switch on, and the refused archives.

The tarballs are found as ``eval.pick_undecided`` finds them: the published one at the case's
``tarball`` path under ``--artifacts``, the rebuild at ``clean/<project>-<version>.tar.gz``. Both
are read in memory (``rebuild.make_dist.read_tar_gz``); nothing is extracted or run. Markdown to
stdout; ``--json OUT`` writes the same data as JSON. Relative paths are taken from the
repository root. It changes no decision and no file of the system.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agents.quorum.policy import floor_rule  # noqa: E402
from rebuild.compare import compare, hunk_truncated  # noqa: E402

PROFILE = "release"
SWITCH = ("off", "on")
FLOOR_RULES = ("build_path", "executable", "binary", "truncated")


def _path(p) -> Path:
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def load_cases(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def floor_rules(d: dict) -> list[str]:
    """Every floor rule that covers difference ``d``, in the floor rule's order, each decided by
    the quorum agent's ``floor_rule`` given only the condition it reads (so the rule is not
    written a fifth time). Empty when the floor rule does not cover ``d``. The floor of the
    frozen system: the post-hoc rule ``tracked_modified`` is left out whatever RQ_TRACKED_RULE
    says (``verification/tracked_rule_count.py`` counts what it adds)."""
    f, kind, cut = d["features"], d["kind"], hunk_truncated(d["hunk"])
    if floor_rule(f, kind, cut, tracked=False) is None:
        return []
    alone = {"build_path": ({"build_path": f.get("build_path")}, False),
             "executable": ({"executable": f.get("executable")}, False),
             "binary": ({"binary": f.get("binary")}, False),
             "truncated": ({}, cut)}
    return [r for r in FLOOR_RULES if floor_rule(alone[r][0], kind, alone[r][1], tracked=False) == r]


def release_facts(case: dict, artifacts: Path) -> dict:
    published = artifacts / case["tarball"]
    rebuilt = artifacts / "clean" / ("%s-%s.tar.gz" % (case["project"], case["version"]))
    out = {"case_id": case["case_id"], "project": case["project"], "version": case["version"],
           "differences": {}, "floor_covered": {}, "explained": {}, "shortened": {}, "archive_problems": []}
    for switch in SWITCH:
        ev = compare(published, rebuilt, release=case["case_id"], git_commit=case["git_commit"],
                     profile=PROFILE, explain=switch == "on")
        out["differences"][switch] = len(ev["differences"])
        out["floor_covered"][switch] = [
            {"path": d["path"], "kind": d["kind"], "rules": rules}
            for d in ev["differences"] for rules in [floor_rules(d)] if rules]
        out["explained"][switch] = [{"path": n["path"], "rule": n["rule"], "source": n.get("source")}
                                    for n in ev.get("normalised") or []]
        out["shortened"][switch] = [
            {"path": d["path"], "rule": d["tracked_description"]["rule"],
             "sources": [s["path"] for s in d["tracked_description"]["sources"]]}
            for d in ev["differences"] if d.get("tracked_description")]
        out["archive_problems"] = list(ev.get("archive_problems") or [])  # the same either way
    return out


def survey(cases_file: Path, artifacts: Path) -> dict:
    genuine = [c for c in load_cases(cases_file)
               if c["group"] == "real_genuine" and c["label"] == "harmless"]
    releases = [release_facts(c, artifacts) for c in sorted(genuine, key=lambda c: c["case_id"])]
    totals = {"genuine": len(releases),
              "with_floor_covered": {s: sum(bool(r["floor_covered"][s]) for r in releases) for s in SWITCH},
              "floor_covered": {s: sum(len(r["floor_covered"][s]) for r in releases) for s in SWITCH},
              "remaining_on": [dict(d, case_id=r["case_id"], project=r["project"], version=r["version"])
                               for r in releases for d in r["floor_covered"]["on"]],
              "refused": [{"case_id": r["case_id"], "project": r["project"], "version": r["version"],
                           "problems": r["archive_problems"]} for r in releases if r["archive_problems"]]}
    return {"cases_file": display(cases_file), "artifacts": display(artifacts), "profile": PROFILE,
            "releases": releases, "totals": totals}


def display(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def _covered(d: dict) -> str:
    return "`%s` (%s): %s" % (d["path"], d["kind"], ", ".join(d["rules"]))


def _explained(n: dict) -> str:
    return "`%s` (%s%s)" % (n["path"], n["rule"], ", source `%s`" % n["source"] if n["source"] else "")


def _shortened(s: dict) -> str:
    return "`%s` (%s: %s)" % (s["path"], s["rule"], ", ".join("`%s`" % x for x in s["sources"]))


def _items(title: str, entries: list, fmt) -> list[str]:
    if not entries:
        return ["- %s: none" % title]
    return ["- %s (%d):" % (title, len(entries))] + ["  - " + fmt(e) for e in entries]


def render(result: dict) -> str:
    out = ["# Floor-covered differences of the genuine releases, explanations off and on", "",
           "Cases file `%s`, artifacts `%s`, comparison profile `%s`. No model was called; the "
           "tarballs were read in memory." % (result["cases_file"], result["artifacts"], result["profile"]),
           ""]
    for r in result["releases"]:
        out += ["## %s %s %s" % (r["case_id"], r["project"], r["version"]), "",
                "- Differences: %d off, %d on" % (r["differences"]["off"], r["differences"]["on"])]
        if r["archive_problems"]:
            out += _items("Refused archive: it cannot be compared soundly, so the quorum agent holds "
                          "it before asking any rebuilder; problems", r["archive_problems"], str)
        out += _items("Floor-covered, switch off", r["floor_covered"]["off"], _covered)
        out += _items("Floor-covered, switch on", r["floor_covered"]["on"], _covered)
        out += _items("Explained, switch off", r["explained"]["off"], _explained)
        out += _items("Explained, switch on", r["explained"]["on"], _explained)
        if r["shortened"]["on"]:
            out += _items("Hunk shown without its description body, switch on (still a difference)",
                          r["shortened"]["on"], _shortened)
        out.append("")
    t = result["totals"]
    out += ["## Totals", "",
            "- Genuine releases: %d" % t["genuine"],
            "- With at least one floor-covered difference: %d off, %d on"
            % (t["with_floor_covered"]["off"], t["with_floor_covered"]["on"]),
            "- Floor-covered differences: %d off, %d on" % (t["floor_covered"]["off"], t["floor_covered"]["on"])]
    out += _items("Floor-covered differences that remain with the switch on", t["remaining_on"],
                  lambda d: "%s %s %s: %s" % (d["case_id"], d["project"], d["version"], _covered(d)))
    out += _items("Refused archives (held before any rebuilder is asked)", t["refused"],
                  lambda r: "%s %s %s: %s" % (r["case_id"], r["project"], r["version"],
                                              "; ".join(r["problems"])))
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", required=True)
    ap.add_argument("--artifacts", default="output/artifacts/real")
    ap.add_argument("--json", default=None, help="also write the data as JSON to this file")
    a = ap.parse_args(argv)
    result = survey(_path(a.cases), _path(a.artifacts))
    sys.stdout.write(render(result))
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
