"""Quorum agent (port 8002): delegates rebuilds, verifies evidence, questions disagreements,
decides, and sends the verdict to the gate before replying.

    uvicorn agents.quorum.main:app --app-dir src --port 8002
"""
from __future__ import annotations

import time

from nlip_server.server import NLIP_Session, SafeApplication
from pydantic import ValidationError

from agents.quorum import policy as policies
from common import config, nlip_io, schemas
from common.nlip_io import NlipError, error_message, get_part, get_release, new_message, serve
from common.store import Store

NAME = "quorum"


class QuorumApplication(SafeApplication):
    def __init__(self):
        self.store = Store()

    def create_session(self):
        return QuorumSession(self)


class QuorumSession(NLIP_Session):
    def __init__(self, application: QuorumApplication):
        self.application = application

    async def execute(self, msg):
        release = get_release(msg)
        raw = get_part(msg, "task")
        if raw is None:
            return error_message("The quorum agent handles release announcements; this message "
                                 "has no task part.", release, "no task part", code="unsupported")
        try:
            task = schemas.Task.model_validate(raw).model_dump()
        except ValidationError as e:
            return error_message("The task is not valid.", release,
                                 "invalid task: %s" % str(e).splitlines()[0])
        if release is not None and release != task["release"]:
            return error_message("The conversation token and the task disagree on the release.",
                                 release, "token %r but task release %r" % (release, task["release"]))
        return await announce(self.application.store, task)


async def announce(store: Store, task: dict):
    release = task["release"]
    pol = config.policy()
    if pol not in policies.POLICIES:
        return error_message("Unknown quorum policy %r." % pol, release, "unknown policy %r" % pol,
                             code="internal", retryable=False)
    store.update(release, task=task, policy=pol, started=time.time())
    try:
        verdict = await policies.decide(pol, task, release)
    except policies.Pending as p:
        store.update(release, pending=p.keys, pending_step=p.step)
        return new_message("No verdict yet for %s: %d model prompt(s) at step %s have no answer."
                           % (release, len(p.keys), p.step), release,
                           parts={"pending": schemas.pending_part(p.keys)})
    text = policies.rationale(verdict)
    recorded, note = await send_to_gate(verdict)
    if not recorded:
        text += " The gate did not record this verdict: %s." % note
    store.update(release, verdict=verdict, gate_recorded=recorded, gate_note=note,
                 pending=None, finished=time.time())
    return new_message(text, release, parts={"verdict": verdict})


async def send_to_gate(verdict: dict) -> tuple[bool, str]:
    """One NLIP exchange with the gate; returns (recorded, note)."""
    msg = new_message(policies.rationale(verdict), verdict["release"], parts={"verdict": verdict})
    try:
        rsp = await nlip_io.send(config.agent_url("gate"), msg, timeout=config.gate_timeout(), to="gate")
    except NlipError as e:  # also an error reply from the gate (part "error")
        return False, str(e)
    ack = get_part(rsp, "verdict_ack")
    if not ack or ack.get("recorded") is not True or ack.get("decision") != verdict["decision"]:
        return False, "no verdict_ack in the gate's reply"
    return True, "recorded"


app = serve(QuorumApplication(), NAME)
