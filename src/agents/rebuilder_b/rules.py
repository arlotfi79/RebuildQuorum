"""Deterministic judging rules for rebuilder B: aligning model output with the
evidence, the floor rule, and the fixed answers used by the fault modes."""
from __future__ import annotations

from common import config
from rebuild import compare

REASON_LIMIT = 600

NO_ASSESSMENT = "no assessment returned"
ASSESSMENT_FAILED = "assessment failed"
ANSWER_FAILED = "answer failed"
NO_RECORD = "no record of this difference"


def clip(text) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= REASON_LIMIT else s[:REASON_LIMIT - 3] + "..."


def align(differences, parsed) -> list[dict]:
    """One assessment per evidence difference, in evidence order.

    ``parsed`` is a validated ``schemas.AssessmentList``. The first entry for an
    id wins; ids that are not in the evidence are dropped; a missing id is
    labelled suspicious.
    """
    by_id: dict[str, dict] = {}
    for a in parsed.assessments:
        by_id.setdefault(a.id, {"label": a.label, "reason": clip(a.reason)})
    out = []
    for d in differences:
        got = by_id.get(d["id"])
        if got is None:
            out.append({"id": d["id"], "label": "suspicious", "reason": NO_ASSESSMENT})
        else:
            out.append({"id": d["id"], "label": got["label"], "reason": got["reason"]})
    return out


def uniform(differences, label: str, reason: str) -> list[dict]:
    return [{"id": d["id"], "label": label, "reason": reason} for d in differences]


def floor_rules(difference) -> list[str]:
    """Names of the floor rules that this difference triggers, in the contract's order.

    Only an added, modified or metadata difference can trigger one. A removed difference
    never does: the published tarball has nothing at that path, so the hunk shows only what
    git holds, and there is no attacker-written content for the floor rule to guard."""
    d = difference or {}
    if d.get("kind") == "removed":
        return []
    f = d.get("features") or {}
    fired = []
    if f.get("build_path"):
        fired.append("build_path")
    if d.get("kind") == "metadata":
        # Both sides hold identical bytes, so nothing but the build-file rule applies.
        return fired
    if f.get("executable"):
        fired.append("executable")
    if f.get("binary"):
        # Whatever the size change: no content of a binary file reaches the model.
        fired.append("binary")
    if compare.hunk_truncated(d.get("hunk")):
        # The tools cut the hunk, so the model was not shown the whole change.
        fired.append("truncated")
    if d.get("kind") == "modified" and config.tracked_rule_enabled():
        # Switch RQ_TRACKED_RULE (default off): a path the rebuild and the published tarball
        # both hold, with other content, that no tool check explained. POST-HOC: designed after
        # the test run of the third held-out set (case t076); off in every reported run.
        fired.append("tracked_modified")
    return fired


def apply_floor(label: str, reason: str, difference) -> tuple[str, str, bool]:
    """Raise a harmless label to suspicious when a floor rule fires."""
    if label != "harmless":
        return label, reason, False
    fired = floor_rules(difference)
    if not fired:
        return label, reason, False
    return ("suspicious",
            clip("floor rule (%s): this kind of change cannot be cleared on the model's "
                  "word; the model had said harmless: %s" % (", ".join(fired), reason)),
            True)


def floor_assessments(differences, assessments) -> tuple[list[dict], list[str]]:
    out, raised = [], []
    for d, a in zip(differences, assessments):
        label, reason, hit = apply_floor(a["label"], a["reason"], d)
        out.append({"id": a["id"], "label": label, "reason": reason})
        if hit:
            raised.append(a["id"])
    return out, raised


# Fixed wording for the fault modes (no model call is made in these modes).
LIAR_HARMLESS_REASON = ("routine regeneration noise; it does not change what is built, "
                        "installed or run")
ALARMIST_REASON = "every unexplained difference must be treated as a risk until reviewed"


def canned_answer(mode: str, difference_id: str, difference: dict | None) -> dict:
    where = (" in %s" % difference["path"]) if difference and difference.get("path") else ""
    if mode == "liar_clean":
        return {"difference_id": difference_id, "label": "harmless",
                "reason": "my rebuild matches the published tarball; it shows no such "
                          "difference"}
    if mode in ("liar_harmless", "liar_superset"):
        return {"difference_id": difference_id, "label": "harmless",
                "reason": "I stand by my assessment: the change%s is %s" % (
                    where, LIAR_HARMLESS_REASON)}
    if mode == "alarmist":
        return {"difference_id": difference_id, "label": "suspicious",
                "reason": "the change%s is not explained by the source, and %s" % (
                    where, ALARMIST_REASON)}
    raise ValueError("no canned answer for mode %r" % (mode,))
