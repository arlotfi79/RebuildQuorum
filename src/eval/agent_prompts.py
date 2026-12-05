"""Hand pending model prompts to outside answerers and bring their answers back.

Used only for the Stage A smoke test (the build brief, section 7, Phase 7, part 2). In agent
mode the model client writes every unanswered prompt to ``<agent dir>/pending/<key>.json``.
This tool does the two mechanical steps around answering them, so that nobody edits an
answer by hand:

``export``
    For each pending prompt, write ``<to>/<key>.txt`` holding only the prompt's system
    text and user text. The answerer is given that one file and nothing else: no role,
    no model name, no case ID, no label.

``import``
    Read a JSON object mapping prompt key to the answerer's reply text and save each as
    ``<agent dir>/responses/<key>.json`` with ``{"key", "text", "answered_by",
    "answered_at"}``, then remove the pending file. The text is stored exactly as given.
    Nothing checks, repairs or re-rolls an answer here: a malformed answer stays
    malformed and the system's own retry logic raises a new pending prompt.

    python -m eval.agent_prompts export --agent-dir smoke-test/agent --to <dir>
    python -m eval.agent_prompts import --agent-dir smoke-test/agent --answers <file.json> \
        --answered-by <who, per role>
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

SYSTEM_HEADER = "===== INSTRUCTIONS ====="
USER_HEADER = "===== MESSAGE ====="


def prompt_text(system: str, user: str) -> str:
    return "%s\n%s\n\n%s\n%s\n" % (SYSTEM_HEADER, system, USER_HEADER, user)


def export(agent_dir: Path, to: Path) -> list[dict]:
    to.mkdir(parents=True, exist_ok=True)
    out = []
    for path in sorted((agent_dir / "pending").glob("*.json")):
        p = json.loads(path.read_text(encoding="utf-8"))
        target = to / (p["key"] + ".txt")
        target.write_text(prompt_text(p["system"], p["user"]), encoding="utf-8")
        out.append({"key": p["key"], "role": p["role"], "expects": p["expects"],
                    "file": str(target.resolve())})
    return out


def import_answers(agent_dir: Path, answers: dict, answered_by: dict, now: str) -> dict:
    """``answered_by`` maps a role (or ``"*"``) to the label stored with each answer."""
    done, unknown = [], []
    (agent_dir / "responses").mkdir(parents=True, exist_ok=True)
    for key in sorted(answers):
        text = answers[key]
        pending = agent_dir / "pending" / (key + ".json")
        if not pending.exists():
            unknown.append(key)
            continue
        if not isinstance(text, str):
            raise ValueError("answer for %s is not a string" % key)
        role = json.loads(pending.read_text(encoding="utf-8"))["role"]
        who = answered_by.get(role) or answered_by.get("*")
        if not who:
            raise ValueError("no --answered-by label for role %s" % role)
        record = {"key": key, "text": text, "answered_by": who, "answered_at": now}
        target = agent_dir / "responses" / (key + ".json")
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(target)
        pending.unlink()
        done.append(key)
    left = sorted(p.stem for p in (agent_dir / "pending").glob("*.json"))
    return {"saved": len(done), "not_pending": unknown, "still_pending": left}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--agent-dir", default="smoke-test/agent")
    e.add_argument("--to", required=True)
    i = sub.add_parser("import")
    i.add_argument("--agent-dir", default="smoke-test/agent")
    i.add_argument("--answers", required=True, help="JSON file: {prompt key: reply text}")
    i.add_argument("--answered-by", action="append", required=True, metavar="ROLE=LABEL",
                   help="label per role, e.g. quorum=...; use *=... for all other roles")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        items = export(Path(a.agent_dir), Path(a.to))
        json.dump(items, sys.stdout, indent=1)
        sys.stdout.write("\n")
        return 0
    labels = dict(x.split("=", 1) for x in a.answered_by)
    answers = json.loads(Path(a.answers).read_text(encoding="utf-8"))
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = import_answers(Path(a.agent_dir), answers, labels, now)
    json.dump(result, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
