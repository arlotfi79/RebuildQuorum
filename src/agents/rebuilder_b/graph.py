"""Rebuilder B's pipeline as two LangGraph state graphs.

Rebuild request::

    intake -> (crash | reject | stall -> fetch | fetch)
    fetch -> (forge_clean | rebuild)            liar_clean skips the rebuild
    rebuild -> compare -> (report | stamp | assess | embellish)
    embellish -> stamp                           liar_superset adds an invented difference
    assess -> (park | validate)                  park: the prompt is pending
    validate -> (floor | assess | give_up)       assess again once, with a retry note
    give_up -> floor -> report;  stamp -> report;  forge_clean -> report

Follow-up::

    intake -> (crash | reject | stall | canned | unknown | ask)
    stall -> (canned | unknown | ask)
    ask -> (park | check);  check -> (floor | ask | give_up);  give_up -> floor
    floor -> respond;  canned -> respond;  unknown -> respond

The model node calls ``common.llm.complete`` (never a LangChain chat model), so
the mock, agent and replay modes and the budget cap behave exactly as for the
other agents. Blocking work runs through ``asyncio.to_thread``. No checkpointer,
store, tracer or remote service is configured, and every run is wrapped in
``langsmith.tracing_context(enabled=False)`` so tracing stays off even if the
environment asks for it.
"""
from __future__ import annotations

import asyncio
import warnings
from typing import Optional, TypedDict

with warnings.catch_warnings():
    # langsmith (pulled in by langgraph) uses asyncio.iscoroutinefunction at
    # import time, which Python 3.14 deprecates. Nothing to act on here.
    warnings.simplefilter("ignore", DeprecationWarning)
    from langgraph.graph import END, START, StateGraph
    from langsmith import tracing_context

from common import config, llm, nlip_io, schemas
from common.store import Store

from . import prompts, rules
from .workshop import Workshop, clean_evidence, superset_evidence

FAULT_MODES = ("honest", "liar_clean", "liar_harmless", "alarmist", "crash", "timeout",
               "liar_superset")
MAX_MODEL_CALLS = 2  # the first attempt plus one retry


class FaultCrash(RuntimeError):
    pass


class RebuildState(TypedDict, total=False):
    role: str
    release: str            # store key: the conversation token
    task: dict
    mode: str               # fault mode when the request arrived
    behaviour: str          # mode after a timeout stall (timeout then behaves as honest)
    problem: str
    published_path: str
    published_sha256: str
    rebuilt_path: str
    scratch: Optional[str]  # rebuild directory to delete (when the cache is off)
    recipe: str             # how make_dist rebuilt the commit (generated | tracked_files | autoreconf)
    evidence: dict
    calls: int              # model calls made so far
    raw: str
    labels: Optional[list]
    floor_raised: list
    pending_keys: list
    reply_text: str
    reply_parts: dict


class FollowupState(TypedDict, total=False):
    role: str
    release: Optional[str]
    mode: str
    behaviour: str
    problem: str
    question_part: object   # the `question` payload as received
    difference_id: str
    question_text: str
    name: str
    version: str
    difference: Optional[dict]
    recipe: Optional[str]   # rebuild_recipe of the stored evidence, if any
    calls: int
    raw: str
    answer: Optional[dict]
    pending_keys: list
    reply_text: str
    reply_parts: dict


# ---------------------------------------------------------------- shared pieces

async def _stall(state):
    await nlip_io.stall(config.rebuilder_timeout() + 3)
    return {"behaviour": "honest"}


def _crash(state):
    raise FaultCrash("%s fault mode 'crash': failing this request on purpose" % state["role"])


def _park(state):
    keys = list(state.get("pending_keys") or [])
    return {"reply_text": "%s is waiting for a model answer that has not been supplied yet "
                          "(%d pending prompt)." % (state["role"], len(keys)),
            "reply_parts": {"pending": schemas.pending_part(keys)}}


def _reject(state):
    reason = state.get("problem") or "request not understood"
    return {"reply_text": "%s could not process this request: %s" % (state["role"], reason),
            "reply_parts": {"error": nlip_io.error_part("bad_request", reason)}}


def _shorten(text: str, limit: int = 120) -> str:
    s = "".join(ch if ch.isprintable() else "?" for ch in str(text))
    return s if len(s) <= limit else s[:limit - 3] + "..."


def summary_text(role: str, task: dict, evidence: dict, labels: list[dict],
                 floor_raised: list[str]) -> str:
    name, version = _shorten(task.get("name", "?"), 60), _shorten(task.get("version", "?"), 40)
    commit = str(evidence.get("git_commit") or "")[:12]
    diffs = evidence.get("differences") or []
    head = "%s rebuilt %s %s from commit %s" % (role, name, version, commit)
    if not diffs:
        if evidence.get("published_sha256") == evidence.get("rebuilt_sha256"):
            return head + " and the result is byte-identical to the published tarball."
        return (head + ". No file differs in content or metadata, although the tarball bytes "
                       "are not identical (for example, member order).")
    by_id = {a["id"]: a for a in labels}
    sus = [d for d in diffs if by_id.get(d["id"], {}).get("label") != "harmless"]
    ok = [d for d in diffs if by_id.get(d["id"], {}).get("label") == "harmless"]
    parts = [head + ". The published tarball differs from the rebuild in %d file%s." % (
        len(diffs), "" if len(diffs) == 1 else "s")]
    if sus:
        parts.append("Suspicious: %s." % "; ".join(
            "%s (%s, %s)" % (_shorten(d["path"]), d["kind"], d["id"]) for d in sus))
    if ok:
        parts.append("Harmless: %s." % "; ".join(
            "%s (%s, %s)" % (_shorten(d["path"]), d["kind"], d["id"]) for d in ok))
    if floor_raised:
        parts.append("The floor rule raised %s to suspicious." % ", ".join(floor_raised))
    parts.append("Overall: %s." % ("at least one difference needs review" if sus
                                   else "every difference looks like rebuild noise"))
    return " ".join(parts)


# ---------------------------------------------------------------- the pipeline

class Pipeline:
    def __init__(self, role: str, store: Store, workshop: Workshop):
        self.role = role
        self.store = store
        self.workshop = workshop
        self.rebuild_graph = self._build_rebuild_graph()
        self.followup_graph = self._build_followup_graph()

    async def rebuild(self, release: str, task, mode: str) -> dict:
        state = {"role": self.role, "release": release, "task": task, "mode": mode,
                 "behaviour": mode, "calls": 0}
        with tracing_context(enabled=False):
            return await self.rebuild_graph.ainvoke(state)

    async def followup(self, release: Optional[str], question, mode: str) -> dict:
        state = {"role": self.role, "release": release, "mode": mode, "behaviour": mode,
                 "calls": 0, "question_part": question}
        with tracing_context(enabled=False):
            return await self.followup_graph.ainvoke(state)

    # ------------------------------------------------ rebuild graph nodes
    def _intake(self, state: RebuildState):
        task = state.get("task")
        if not isinstance(task, dict):
            return {"problem": "the task part is not a JSON object"}
        try:
            schemas.Task.model_validate(task)
        except Exception as e:  # pydantic.ValidationError
            return {"problem": "invalid task: %s" % _shorten(str(e).replace("\n", " "), 300)}
        bad = [k for k in ("release", "name", "version", "git_url", "git_commit", "tarball_url")
               if not str(task.get(k) or "").strip()]
        if bad:
            return {"problem": "empty task field(s): %s" % ", ".join(bad)}
        return {"release": state.get("release") or task["release"]}

    @staticmethod
    def _after_intake(state: RebuildState) -> str:
        if state["mode"] == "crash":
            return "crash"
        if state.get("problem"):
            return "reject"
        if state["mode"] == "timeout":
            return "stall"
        return "fetch"

    async def _fetch(self, state: RebuildState):
        task = state["task"]
        path, digest = await asyncio.to_thread(
            self.workshop.save_published, state["release"], task["tarball_url"])
        return {"published_path": str(path), "published_sha256": digest}

    @staticmethod
    def _after_fetch(state: RebuildState) -> str:
        return "forge_clean" if state["behaviour"] == "liar_clean" else "rebuild"

    async def _rebuild(self, state: RebuildState):
        task = state["task"]
        built, scratch = await asyncio.to_thread(
            self.workshop.rebuild, task["git_url"], task["git_commit"])
        recipe = await asyncio.to_thread(self.workshop.recipe, task["git_url"], task["git_commit"])
        return {"rebuilt_path": str(built), "scratch": str(scratch) if scratch else None,
                "recipe": recipe}

    async def _compare(self, state: RebuildState):
        task = state["task"]
        try:
            evidence = await asyncio.to_thread(
                self.workshop.compare, state["published_path"], state["rebuilt_path"],
                release=task["release"], git_commit=task["git_commit"],
                recipe=state.get("recipe"))
        finally:
            if state.get("scratch"):
                await asyncio.to_thread(self.workshop.discard, state["scratch"])
        return {"evidence": evidence, "labels": []}

    @staticmethod
    def _after_compare(state: RebuildState) -> str:
        if state["behaviour"] == "liar_superset":
            return "embellish"  # even with no true difference: the lie adds one
        if not state["evidence"]["differences"]:
            return "report"  # nothing to explain: no model call
        if state["behaviour"] in ("liar_harmless", "alarmist"):
            return "stamp"
        return "assess"

    def _forge_clean(self, state: RebuildState):
        return {"evidence": clean_evidence(state["task"], state["published_sha256"]),
                "labels": []}

    async def _embellish(self, state: RebuildState):
        evidence = await asyncio.to_thread(superset_evidence, state["published_path"],
                                           state["evidence"])
        return {"evidence": evidence}

    def _stamp(self, state: RebuildState):
        diffs = state["evidence"]["differences"]
        if state["behaviour"] in ("liar_harmless", "liar_superset"):
            return {"labels": rules.uniform(diffs, "harmless", rules.LIAR_HARMLESS_REASON)}
        return {"labels": rules.uniform(diffs, "suspicious", rules.ALARMIST_REASON)}

    async def _assess(self, state: RebuildState):
        task, diffs = state["task"], state["evidence"]["differences"]
        system, user = prompts.assessment_prompt(task["name"], task["version"], diffs,
                                                 retry=state.get("calls", 0) > 0,
                                                 recipe=state["evidence"].get("rebuild_recipe"))
        try:
            raw = await asyncio.to_thread(
                llm.complete, role=self.role, call_type="assessment", expects="assessment",
                release=state["release"], system=system, user=user,
                mock_context={"differences": diffs})
        except llm.PendingPrompt as e:
            return {"pending_keys": [e.key]}
        return {"raw": raw, "calls": state.get("calls", 0) + 1}

    @staticmethod
    def _after_model(state) -> str:
        return "park" if state.get("pending_keys") else "validate"

    def _validate(self, state: RebuildState):
        diffs = state["evidence"]["differences"]
        try:
            parsed = schemas.parse_output("assessment", state.get("raw", ""))
        except ValueError:
            return {"labels": None}
        return {"labels": rules.align(diffs, parsed)}

    @staticmethod
    def _after_validate(state: RebuildState) -> str:
        if state.get("labels") is not None:
            return "floor"
        return "assess" if state.get("calls", 0) < MAX_MODEL_CALLS else "give_up"

    def _give_up(self, state: RebuildState):
        diffs = state["evidence"]["differences"]
        return {"labels": rules.uniform(diffs, "suspicious", rules.ASSESSMENT_FAILED)}

    def _floor(self, state: RebuildState):
        if not config.floor_enabled():
            return {"floor_raised": []}
        labels, raised = rules.floor_assessments(state["evidence"]["differences"],
                                                 state["labels"])
        return {"labels": labels, "floor_raised": raised}

    def _report(self, state: RebuildState):
        evidence, labels = state["evidence"], list(state.get("labels") or [])
        task = state["task"]
        self.store.put(state["release"], {
            "task": task, "evidence": evidence, "assessments": labels,
            "mode": state["mode"]})
        text = summary_text(self.role, task, evidence, labels, state.get("floor_raised") or [])
        if task.get("tarball_sha256") and evidence["published_sha256"] != task["tarball_sha256"]:
            text += (" Note: the published tarball I fetched does not have the SHA-256 "
                     "given in the task.")
        return {"reply_text": text,
                "reply_parts": {"evidence": evidence, "assessment": {"assessments": labels}}}

    def _build_rebuild_graph(self):
        g = StateGraph(RebuildState)
        for name, fn in (("intake", self._intake), ("crash", _crash), ("reject", _reject),
                         ("stall", _stall), ("fetch", self._fetch), ("rebuild", self._rebuild),
                         ("compare", self._compare), ("forge_clean", self._forge_clean),
                         ("embellish", self._embellish), ("stamp", self._stamp),
                         ("assess", self._assess),
                         ("validate", self._validate), ("give_up", self._give_up),
                         ("floor", self._floor), ("report", self._report), ("park", _park)):
            g.add_node(name, fn)
        g.add_edge(START, "intake")
        g.add_conditional_edges("intake", self._after_intake,
                                ["crash", "reject", "stall", "fetch"])
        g.add_edge("stall", "fetch")
        g.add_conditional_edges("fetch", self._after_fetch, ["forge_clean", "rebuild"])
        g.add_edge("rebuild", "compare")
        g.add_conditional_edges("compare", self._after_compare,
                                ["report", "stamp", "assess", "embellish"])
        g.add_edge("embellish", "stamp")
        g.add_conditional_edges("assess", self._after_model, ["park", "validate"])
        g.add_conditional_edges("validate", self._after_validate,
                                ["floor", "assess", "give_up"])
        g.add_edge("give_up", "floor")
        g.add_edge("floor", "report")
        g.add_edge("stamp", "report")
        g.add_edge("forge_clean", "report")
        for last in ("report", "park", "reject", "crash"):
            g.add_edge(last, END)
        return g.compile()

    # ------------------------------------------------ follow-up graph nodes
    def _q_intake(self, state: FollowupState):
        q = state.get("question_part")
        if not isinstance(q, dict):
            return {"problem": "the question part is not a JSON object"}
        did = q.get("difference_id")
        if not isinstance(did, str) or not did.strip():
            return {"problem": "the question part has no difference_id"}
        text = q.get("question")
        update = {"difference_id": did, "question_text": "" if text is None else str(text),
                  "difference": None, "name": "", "version": "", "recipe": None}
        record = self.store.get(state["release"]) if state.get("release") else None
        if record:
            task = record.get("task") or {}
            update["name"], update["version"] = task.get("name", ""), task.get("version", "")
            update["recipe"] = (record.get("evidence") or {}).get("rebuild_recipe")
            for d in (record.get("evidence") or {}).get("differences") or []:
                if d.get("id") == did:
                    update["difference"] = d
                    break
        return update

    @staticmethod
    def _q_route(state: FollowupState) -> str:
        if state["behaviour"] in ("liar_clean", "liar_harmless", "alarmist", "liar_superset"):
            return "canned"
        if state.get("difference") is None:
            return "unknown"
        return "ask"

    def _q_after_intake(self, state: FollowupState) -> str:
        if state["mode"] == "crash":
            return "crash"
        if state.get("problem"):
            return "reject"
        if state["mode"] == "timeout":
            return "stall"
        return self._q_route(state)

    def _q_canned(self, state: FollowupState):
        return {"answer": rules.canned_answer(state["behaviour"], state["difference_id"],
                                              state.get("difference"))}

    def _q_unknown(self, state: FollowupState):
        return {"answer": {"difference_id": state["difference_id"], "label": "suspicious",
                           "reason": rules.NO_RECORD}}

    async def _q_ask(self, state: FollowupState):
        diff = state["difference"]
        system, user = prompts.followup_prompt(state["name"], state["version"], diff,
                                               state["question_text"],
                                               retry=state.get("calls", 0) > 0,
                                               recipe=state.get("recipe"))
        try:
            raw = await asyncio.to_thread(
                llm.complete, role=self.role, call_type="followup_answer", expects="answer",
                release=state.get("release") or "", system=system, user=user,
                mock_context={"difference": diff, "question": state["question_text"]})
        except llm.PendingPrompt as e:
            return {"pending_keys": [e.key]}
        return {"raw": raw, "calls": state.get("calls", 0) + 1}

    def _q_check(self, state: FollowupState):
        try:
            parsed = schemas.parse_output("answer", state.get("raw", ""))
        except ValueError:
            return {"answer": None}
        return {"answer": {"difference_id": state["difference_id"], "label": parsed.label,
                           "reason": rules.clip(parsed.reason)}}

    @staticmethod
    def _q_after_check(state: FollowupState) -> str:
        if state.get("answer") is not None:
            return "floor"
        return "ask" if state.get("calls", 0) < MAX_MODEL_CALLS else "give_up"

    def _q_give_up(self, state: FollowupState):
        return {"answer": {"difference_id": state["difference_id"], "label": "suspicious",
                           "reason": rules.ANSWER_FAILED}}

    def _q_floor(self, state: FollowupState):
        a = state["answer"]
        if not config.floor_enabled():
            return {}
        label, reason, _ = rules.apply_floor(a["label"], a["reason"], state.get("difference"))
        return {"answer": dict(a, label=label, reason=reason)}

    def _q_respond(self, state: FollowupState):
        a = state["answer"]
        return {"reply_text": a["reason"], "reply_parts": {"answer": a}}

    def _build_followup_graph(self):
        g = StateGraph(FollowupState)
        for name, fn in (("intake", self._q_intake), ("crash", _crash), ("reject", _reject),
                         ("stall", _stall), ("canned", self._q_canned),
                         ("unknown", self._q_unknown), ("ask", self._q_ask),
                         ("check", self._q_check), ("give_up", self._q_give_up),
                         ("floor", self._q_floor), ("respond", self._q_respond),
                         ("park", _park)):
            g.add_node(name, fn)
        g.add_edge(START, "intake")
        g.add_conditional_edges("intake", self._q_after_intake,
                                ["crash", "reject", "stall", "canned", "unknown", "ask"])
        g.add_conditional_edges("stall", self._q_route, ["canned", "unknown", "ask"])
        g.add_conditional_edges("ask", self._after_model, {"park": "park", "validate": "check"})
        g.add_conditional_edges("check", self._q_after_check, ["floor", "ask", "give_up"])
        g.add_edge("give_up", "floor")
        g.add_edge("floor", "respond")
        g.add_edge("canned", "respond")
        g.add_edge("unknown", "respond")
        for last in ("respond", "park", "reject", "crash"):
            g.add_edge(last, END)
        return g.compile()
