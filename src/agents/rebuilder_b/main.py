"""Rebuilder B: NLIP server for the rebuilder contract (docs/message-profile.md section 3).

Separately written from rebuilders A and C. The work itself is a LangGraph
pipeline (``graph.py``); this module only turns NLIP messages into graph runs
and graph results back into NLIP messages.

Run with: ``PYTHONPATH=src uvicorn agents.rebuilder_b.main:app --port 8012``
"""
from __future__ import annotations

from nlip_server.server import NLIP_Session, SafeApplication

from common import config, nlip_io
from common.store import Store

from .graph import FAULT_MODES, Pipeline
from .workshop import Workshop

ROLE = "rebuilder_b"
CONTROL_TOKEN = "control"


class RebuilderB(SafeApplication):
    def __init__(self, role: str = ROLE):
        self.role = role
        self.store = Store()
        self.store.settings["fault_mode"] = "honest"
        self.workshop = Workshop(role)
        self.pipeline = Pipeline(role, self.store, self.workshop)

    def create_session(self) -> NLIP_Session:
        return RebuilderBSession(self)

    # ---------------------------------------------------------------- helpers
    def fault_mode(self) -> str:
        return self.store.settings.get("fault_mode", "honest")

    def control(self, msg) -> nlip_io.NLIP_Message:
        fault = nlip_io.get_part(msg, "fault") or {}
        wanted = fault.get("mode")
        before = self.fault_mode()
        if not config.test_controls_enabled():
            accepted, why = False, "test controls are disabled (RQ_TEST_CONTROLS is not 1)"
        elif wanted not in FAULT_MODES:
            accepted, why = False, "unknown fault mode %r" % (wanted,)
        else:
            self.store.settings["fault_mode"] = wanted
            accepted, why = True, "fault mode set"
        now = self.fault_mode()
        text = ("%s: %s; mode now %s (was %s)." % (self.role, why, now, before) if accepted
                else "%s refused the fault-mode change: %s; mode stays %s." % (self.role, why, now))
        return nlip_io.new_message(text, nlip_io.get_release(msg) or CONTROL_TOKEN,
                                   parts={"fault_ack": {"accepted": accepted, "mode": now}})

    async def handle(self, msg) -> nlip_io.NLIP_Message:
        # Control messages first: they are never affected by the fault mode.
        if nlip_io.is_control(msg):
            return self.control(msg)
        release = nlip_io.get_release(msg)
        mode = self.fault_mode()
        task = nlip_io.get_part(msg, "task")
        if task is not None:
            out = await self.pipeline.rebuild(release, task, mode)
            reply_to = release or out.get("release") or task.get("release")
        else:
            question = nlip_io.get_part(msg, "question")
            if question is None:
                return nlip_io.error_message(
                    "%s expects a rebuild request (part 'task'), a follow-up (part 'question') "
                    "or a test-control message." % self.role,
                    release, "no task or question part", code="unsupported")
            out = await self.pipeline.followup(release, question, mode)
            reply_to = release
        return nlip_io.new_message(out["reply_text"], reply_to, parts=out["reply_parts"])


class RebuilderBSession(NLIP_Session):
    def __init__(self, application: RebuilderB):
        self.application = application

    async def execute(self, msg):
        return await self.application.handle(msg)


app = nlip_io.serve(RebuilderB(), ROLE)
