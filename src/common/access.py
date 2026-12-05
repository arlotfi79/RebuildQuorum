"""Who may send what to which agent (docs/message-profile.md section 1.4; G-02, G-12).

``RULES`` is the access table, the one place it is written down. For each agent it lists the
payload parts the agent takes in a data message (``parts``) and the operations it takes in a
control message (``control``), each with the principals that may send it. A sender is a
principal name, ``*`` for any principal in the trust file, and may carry a condition,
``"<principal> if <condition>"``; the conditions are in ``CONDITIONS``.

A data message is allowed when every payload part it carries is in the agent's ``parts`` and
its sender may send each of them. A control message carries exactly one payload part, whose
label names the operation, and is allowed when the operation is in the agent's ``control`` and
its sender may send it. The sender is ``meta.sender`` after its signature has been checked.
"""
from __future__ import annotations

from typing import Any

from common import config

ANY = "*"
WARMUP_PREFIX = "warmup-"  # eval.metrics.WARMUP_PREFIX: the harness's rebuild-cache warm-up
REBUILDERS = ("rebuilder_a", "rebuilder_b", "rebuilder_c")

CONDITIONS = {
    "test_controls": "test controls are on (RQ_TEST_CONTROLS=1)",
    "warmup": "the conversation token and the task's release both start with %r (the "
              "harness's rebuild-cache warm-up)" % WARMUP_PREFIX,
}


def _rebuilder() -> dict:
    return {"parts": {"task": ["quorum", "harness if warmup"], "question": ["quorum"]},
            "control": {"fault": ["harness if test_controls"], "describe": [ANY]}}


RULES: dict[str, dict] = {
    "release": {"parts": {"task": ["harness"]}, "control": {"describe": [ANY]}},
    "quorum": {"parts": {"task": ["release"]}, "control": {"describe": [ANY]}},
    "gate": {"parts": {"verdict": ["quorum"], "query": [ANY]}, "control": {"describe": [ANY]}},
    **{r: _rebuilder() for r in REBUILDERS},
}


def _split(entry: str) -> tuple[str, str | None]:
    who, sep, cond = entry.partition(" if ")
    return who, (cond if sep else None)


def checked(rules: dict) -> dict:
    """``rules`` (one agent's entry) if it is well formed; ValueError otherwise."""
    if not isinstance(rules, dict) or set(rules) - {"parts", "control"}:
        raise ValueError("an agent's rules are {'parts': {...}, 'control': {...}}")
    for kind in ("parts", "control"):
        for label, senders in (rules.get(kind) or {}).items():
            if label != label.lower() or not isinstance(senders, list) or not senders:
                raise ValueError("%s %r: a lower-case label and a list of senders" % (kind, label))
            for s in senders:
                who, cond = _split(s)
                if not who or (cond is not None and cond not in CONDITIONS):
                    raise ValueError("%s %r: bad sender %r" % (kind, label, s))
    return {"parts": dict(rules.get("parts") or {}), "control": dict(rules.get("control") or {})}


def rules_for(agent: str) -> dict:
    """The agent's entry of RULES; ValueError for an agent the table does not name."""
    if agent not in RULES:
        raise ValueError("the access table names no agent %r (it names %s)"
                         % (agent, ", ".join(RULES)))
    return checked(RULES[agent])


def _holds(cond: str, token: Any, parts: dict) -> bool:
    if cond == "test_controls":
        return config.test_controls_enabled()
    if cond == "warmup":
        task = parts.get("task")
        rel = task.get("release") if isinstance(task, dict) else None
        return (isinstance(token, str) and token.startswith(WARMUP_PREFIX)
                and isinstance(rel, str) and rel.startswith(WARMUP_PREFIX))
    raise ValueError("unknown condition %r" % cond)


def _who(senders: list) -> str:
    out = []
    for s in senders:
        who, cond = _split(s)
        who = "any trusted principal" if who == ANY else who
        out.append(who if cond is None else "%s when %s" % (who, CONDITIONS[cond]))
    return "; ".join(out)


def _allowed(senders: list, agent: str, sender: str, what: str, token: Any,
             parts: dict) -> tuple[str, str] | None:
    unmet = []
    for s in senders:
        who, cond = _split(s)
        if who not in (ANY, sender):
            continue
        if cond is None or _holds(cond, token, parts):
            return None
        unmet.append(cond)
    if unmet:
        return "forbidden", "%s may send %s to %s only when %s" % (
            sender, what, agent, " or ".join(CONDITIONS[c] for c in unmet))
    return "forbidden", "%s may not send %s to %s (allowed: %s)" % (sender, what, agent, _who(senders))


def refusal(rules: dict, agent: str, sender: str, *, control: bool, labels: list[str],
            token: Any = None, parts: dict | None = None) -> tuple[str, str] | None:
    """``(code, reason)`` when ``sender`` may not send this message to ``agent``, else None.

    ``labels``: the labels of the message's payload parts (lower case, in order, ``meta`` and
    tokens left out); ``token``: its conversation token; ``parts``: label to content for the
    parts that are JSON objects. Codes: ``bad_request`` for a control message that does not
    carry exactly one operation and for a control operation sent in a data message,
    ``unsupported`` for a part or operation the agent does not take, ``forbidden`` for one this
    sender may not send."""
    parts = parts or {}
    data_rules, control_rules = rules.get("parts") or {}, rules.get("control") or {}
    if control:
        if len(labels) != 1:
            return "bad_request", ("a control message carries exactly one operation part; this "
                                   "one carries %d" % len(labels))
        op = labels[0]
        if op not in control_rules:
            return "unsupported", "%s has no control operation %r (it has %s)" % (
                agent, op, ", ".join(sorted(control_rules)) or "none")
        return _allowed(control_rules[op], agent, sender, "the control operation " + op, token, parts)
    for label in dict.fromkeys(labels):
        if label not in data_rules:
            if label in control_rules:
                return "bad_request", ("%s is a control operation of %s; it travels in a control "
                                       "message (messagetype control)" % (label, agent))
            return "unsupported", "%s takes no part %r (it takes %s)" % (
                agent, label, ", ".join(sorted(data_rules)) or "none")
    for label in dict.fromkeys(labels):
        r = _allowed(data_rules[label], agent, sender, "a %s part" % label, token, parts)
        if r is not None:
            return r
    return None


def description(rules: dict) -> dict:
    """The parts and control operations of an agent and who may send them, as the ``describe``
    operation returns them: ``{"parts": {label: entry}, "control": {op: entry}, "conditions"}``,
    each entry ``{"from": [principal or "*"]}`` plus ``"when": {principal: condition}`` for the
    senders that carry one. An entry is an object so that later stages can add to it."""
    used = set()

    def entry(senders):
        out = {"from": [_split(s)[0] for s in senders]}
        when = {_split(s)[0]: _split(s)[1] for s in senders if _split(s)[1]}
        if when:
            out["when"] = when
            used.update(when.values())
        return out
    d = {"parts": {k: entry(v) for k, v in (rules.get("parts") or {}).items()},
         "control": {k: entry(v) for k, v in (rules.get("control") or {}).items()}}
    d["conditions"] = {c: CONDITIONS[c] for c in sorted(used)}
    return d


def summary_text(agent: str, rules: dict) -> str:
    """One sentence per kind, for the text of a ``describe`` reply."""
    parts = "; ".join("%s from %s" % (k, _who(v)) for k, v in (rules.get("parts") or {}).items())
    ops = "; ".join("%s from %s" % (k, _who(v)) for k, v in (rules.get("control") or {}).items())
    return "%s takes %s. Control operations: %s." % (agent, parts or "no data parts", ops or "none")
