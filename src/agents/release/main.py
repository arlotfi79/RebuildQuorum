"""Release agent (port 8001): announces a release to the quorum agent. No model.

    uvicorn agents.release.main:app --app-dir src --port 8001

On a message with part ``task`` it sends "New release ..." with the same task to the quorum
agent and returns the quorum agent's text and its ``verdict`` or ``pending`` part.
"""
from __future__ import annotations

import time

from nlip_server.server import NLIP_Session, SafeApplication
from pydantic import ValidationError

from common import config, nlip_io, schemas
from common.nlip_io import NlipError, error_message, get_part, get_release, get_text, new_message, serve
from common.store import Store

NAME = "release"


class ReleaseApplication(SafeApplication):
    def __init__(self):
        self.store = Store()

    def create_session(self):
        return ReleaseSession(self)


class ReleaseSession(NLIP_Session):
    def __init__(self, application: ReleaseApplication):
        self.application = application

    async def execute(self, msg):
        release = get_release(msg)
        raw = get_part(msg, "task")
        if raw is None:
            return error_message("The release agent takes an announcement with a task part.",
                                 release, "no task part", code="unsupported")
        try:
            task = schemas.Task.model_validate(raw).model_dump()
        except ValidationError as e:
            return error_message("The task is not valid.", release,
                                 "invalid task: %s" % str(e).splitlines()[0])
        if release is not None and release != task["release"]:
            return error_message("The conversation token and the task disagree on the release.",
                                 release, "token %r but task release %r" % (release, task["release"]))
        return await forward(self.application.store, task)


async def forward(store: Store, task: dict):
    rel = task["release"]
    store.update(rel, task=task, announced=time.time())
    text = ("New release %s %s (commit %s) is published at %s; please decide whether it may ship."
            % (task["name"], task["version"], task["git_commit"][:12], task["tarball_url"]))
    try:
        rsp = await nlip_io.send(config.agent_url("quorum"), new_message(text, rel, parts={"task": task}),
                                 timeout=config.quorum_timeout(), to="quorum")
    except NlipError as e:  # also an error reply from the quorum agent (part "error")
        store.update(rel, error=str(e))
        return error_message("The quorum agent did not return a verdict for %s." % rel, rel,
                             "quorum agent: %s" % e, code="internal", retryable=e.retryable)
    for label in ("verdict", "pending"):
        part = get_part(rsp, label)
        if part is not None:
            store.update(rel, **{label: part})
            return new_message(get_text(rsp), rel, parts={label: part})
    return error_message("The quorum agent did not return a verdict for %s: %s" % (rel, get_text(rsp)),
                         rel, "quorum agent: reply has no verdict or pending part", code="internal")


app = serve(ReleaseApplication(), NAME)
