"""Rebuilder C: one NLIP server, a dispatch table of message handlers.

Run: uvicorn agents.rebuilder_c.main:app --port 8013
"""
from __future__ import annotations

import asyncio

from nlip_server.server import NLIP_Session, SafeApplication

from common import config, llm, schemas
from common.nlip_io import error_message, get_part, get_release, new_message, serve
from common.schemas import Task
from common.store import Store

from . import faults, pipeline

ROLE = "rebuilder_c"


def _is_control(msg) -> bool:
    mt = getattr(msg, "messagetype", None)
    return str(getattr(mt, "value", mt) or "").lower() == "control"


def _error(release, why, code="bad_request"):
    return error_message("Rebuilder C cannot handle this message: %s" % why, release or "unknown",
                         why, code=code)


def _to_nlip(reply: faults.Reply, release):
    return new_message(reply.text, release, parts=reply.parts)


def _pending(key, release):
    return new_message("Rebuilder C is waiting for a model answer (prompt %s)." % key[:12],
                       release, parts={"pending": schemas.pending_part([key])})


class _Stages(faults.Stages):
    """Honest behaviour behind the Stages interface; blocking work in threads."""

    def __init__(self, store: Store, release: str, task: dict | None = None,
                 difference_id: str = "", question: str = ""):
        self.store, self.release = store, release
        self.task = task or {}
        self.difference_id, self.question = difference_id, question

    async def evidence(self):
        return await asyncio.to_thread(pipeline.build_evidence, self.task, self.release)

    async def published_members(self):
        return await asyncio.to_thread(pipeline.published_members, self.task, self.release)

    async def assessments(self, evidence):
        return await asyncio.to_thread(pipeline.assess, self.task["name"], self.task["version"],
                                       evidence, self.release)

    def remember(self, evidence, assessments):
        self.store.update(self.release, evidence=evidence, assessments=assessments,
                          name=self.task["name"], version=self.task["version"])

    async def honest_rebuild(self):
        ev = await self.evidence()
        asm = await self.assessments(ev)
        self.remember(ev, asm)
        return faults.rebuild_reply(ev, asm)

    async def honest_followup(self):
        rec = self.store.get(self.release)
        diff = None
        if rec:
            diff = next((d for d in rec["evidence"]["differences"]
                         if d["id"] == self.difference_id), None)
        if diff is None:
            return faults.followup_reply(self.difference_id, "suspicious",
                                         "no record of this difference")
        a = await asyncio.to_thread(pipeline.answer, rec["name"], rec["version"], diff,
                                    self.question, self.release,
                                    rec["evidence"].get("rebuild_recipe"))
        return faults.followup_reply(a["difference_id"], a["label"], a["reason"])


class RebuildHandler:
    async def handle(self, app, msg, policy):
        try:
            task = Task.model_validate(get_part(msg, "task")).model_dump()
        except Exception as e:  # missing or malformed task
            return _error(get_release(msg), "bad task (%s)" % type(e).__name__)
        release = get_release(msg) or task["release"]
        stages = _Stages(app.store, release, task=task)
        try:
            reply = await policy.rebuild(stages)
        except llm.PendingPrompt as p:
            return _pending(p.key, release)
        return _to_nlip(reply, release)


class FollowupHandler:
    async def handle(self, app, msg, policy):
        q = get_part(msg, "question")
        release = get_release(msg)
        if not isinstance(q, dict) or not q.get("difference_id") or release is None:
            return _error(release, "bad question")
        stages = _Stages(app.store, release, difference_id=str(q["difference_id"]),
                         question=str(q.get("question") or ""))
        try:
            reply = await policy.followup(stages)
        except llm.PendingPrompt as p:
            return _pending(p.key, release)
        return _to_nlip(reply, release)


class ControlHandler:
    async def handle(self, app, msg, policy=None):
        release = get_release(msg) or "control"
        part = get_part(msg, "fault")
        cur = app.store.settings.get("fault", "honest")
        ok = (config.test_controls_enabled() and isinstance(part, dict)
              and part.get("mode") in faults.MODES)
        if ok:
            cur = app.store.settings["fault"] = part["mode"]
        return new_message("Rebuilder C fault mode is %s (%s)." % (
            cur, "accepted" if ok else "request not accepted"), release,
            parts={"fault_ack": {"accepted": bool(ok), "mode": cur}})


# part label -> handler
DISPATCH = {"task": RebuildHandler(), "question": FollowupHandler()}


class RebuilderCSession(NLIP_Session):
    def __init__(self, app):
        self.app = app

    async def execute(self, msg):
        if _is_control(msg):
            return await ControlHandler().handle(self.app, msg)
        policy = faults.policy_for(self.app.store.settings.get("fault", "honest"))
        for label, handler in DISPATCH.items():
            if get_part(msg, label) is not None:
                return await handler.handle(self.app, msg, policy)
        return _error(get_release(msg), "expected a task or a question part", "unsupported")


class RebuilderC(SafeApplication):
    def __init__(self):
        self.store = Store()

    def create_session(self):
        return RebuilderCSession(self)


app = serve(RebuilderC(), ROLE)
