"""Distribution gate (port 8003): records verdicts and answers queries about them. No model.

    uvicorn agents.gate.main:app --app-dir src --port 8003

Each recorded verdict is also appended to ``config.log_dir()/"gate_decisions.jsonl"``.
A later verdict for the same release replaces the earlier one (``versions`` counts them).
"""
from __future__ import annotations

import asyncio
import datetime as dt

from nlip_server.server import NLIP_Session, SafeApplication
from pydantic import ValidationError

from common import config, nlip_io, schemas
from common.nlip_io import error_message, get_part, get_release, new_message, serve
from common.store import Store

NAME = "gate"
DECISIONS_FILE = "gate_decisions.jsonl"
APPLIED = {"ship": "published", "hold": "quarantined"}


class GateApplication(SafeApplication):
    def __init__(self):
        self.store = Store()

    def create_session(self):
        return GateSession(self)


class GateSession(NLIP_Session):
    def __init__(self, application: GateApplication):
        self.application = application

    async def execute(self, msg):
        release = get_release(msg)
        verdict = get_part(msg, "verdict")
        if verdict is not None:
            return await record(self.application.store, verdict, release)
        query = get_part(msg, "query")
        if query is not None:
            return answer(self.application.store, query, release)
        return error_message("The gate takes a verdict or a query.", release,
                             "no verdict or query part", code="unsupported")


async def record(store: Store, verdict: dict, release: str | None):
    try:
        v = schemas.Verdict.model_validate(verdict).model_dump()
    except ValidationError as e:
        return error_message("The verdict is not valid; nothing was recorded.", release,
                             "invalid verdict: %s" % str(e).splitlines()[0])
    if release is not None and release != v["release"]:
        return error_message("The conversation token and the verdict disagree on the release; "
                             "nothing was recorded.", release,
                             "token %r but verdict release %r" % (release, v["release"]))
    rel = v["release"]
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")
    prev = store.get(rel) or {}
    rec = {"release": rel, "decision": v["decision"], "applied": APPLIED[v["decision"]],
           "reasons": v["reasons"], "per_difference": v["per_difference"],
           "rebuilders": v["rebuilders"], "policy": v["policy"], "recorded_at": now,
           "versions": int(prev.get("versions", 0)) + 1}
    store.put(rel, rec)
    line = dict(rec, ts=now, run_tag=config.run_tag())
    await asyncio.to_thread(nlip_io.append_jsonl, config.log_dir() / DECISIONS_FILE, line)
    return new_message("Recorded %s for %s: the release is %s." % (v["decision"], rel, rec["applied"]),
                       rel, parts={"verdict_ack": {"release": rel, "decision": v["decision"],
                                                   "recorded": True}})


def answer(store: Store, query: dict, release: str | None):
    rel = query.get("release") if isinstance(query.get("release"), str) else release
    if rel is None:
        return error_message("The query names no release.", release, "query without release")
    rec = store.get(rel)
    if rec is None:
        return new_message("Nothing has been decided for %s." % rel, release or rel,
                           parts={"decision": {"release": rel, "known": False, "decision": None,
                                               "applied": None, "reasons": [], "rebuilders": {},
                                               "policy": None}})
    return new_message("%s was decided %s (%s); policy %s." % (rel, rec["decision"], rec["applied"],
                                                               rec["policy"]),
                       release or rel,
                       parts={"decision": {"release": rel, "known": True, "decision": rec["decision"],
                                           "applied": rec["applied"], "reasons": rec["reasons"],
                                           "rebuilders": rec["rebuilders"], "policy": rec["policy"]}})


app = serve(GateApplication(), NAME)
