"""Deadlines, reply states, groups, the not-ready reply and schema ids (G-05 to G-08; D-051).

Servers are in process, with keys of their own (as in test_nlip_io.py); no model is called.
"""
import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from nlip_sdk.nlip import AllowedFormats, NLIP_Message

from common import access, nlip_io, schemas
from common.nlip_io import (NlipError, NlipTimeout, get_meta, get_part, get_release, new_message,
                            read_trace, send_group)
from test_nlip_io import RING, TASK, ThreadServer, body, make_app, send, signed_reply


def error_of(reply):
    return get_part(reply, "error")


def post(c, data):
    r = c.post("/nlip/", json=data)
    assert r.status_code == 200, r.text
    return NLIP_Message.model_validate(r.json())


def request(**meta):
    return new_message("hi", "r1", parts={"task": TASK}, meta=meta)


async def ok_handler(msg):
    return new_message("ok", get_release(msg), parts={"verdict_ack": {
        "release": "r1", "decision": "ship", "recorded": True}})


# ---------------------------------------------------------------- deadlines (G-06)

def test_send_puts_an_absolute_deadline_on_every_request():
    seen = {}

    async def handler(msg):
        seen["meta"] = dict(nlip_io.incoming().meta)
        return await ok_handler(msg)

    async def run(url):
        t0 = time.time()
        await send(url, request(), timeout=30)
        assert t0 + 30 <= seen["meta"]["deadline"] <= time.time() + 30
        # A deadline already in the message is kept.
        await send(url, request(deadline=time.time() + 100), timeout=30)
        assert seen["meta"]["deadline"] > time.time() + 90
    with ThreadServer(make_app(handler, "h")) as srv:
        asyncio.run(run(srv.url))


def test_a_deadline_is_propagated_and_shortens_the_wait():
    seen = {}

    async def inner(msg):
        seen["inner"] = dict(nlip_io.incoming().meta)
        return await ok_handler(msg)

    with ThreadServer(make_app(inner, "test")) as back:
        async def outer(msg):
            t0 = time.time()
            await nlip_io.send(back.url, request(), timeout=60, to="test")
            seen["outer_took"] = time.time() - t0
            seen["parent"] = nlip_io.incoming().meta["deadline"]
            return await ok_handler(msg)
        with ThreadServer(make_app(outer, "h")) as front:
            asyncio.run(send(front.url, request(), timeout=3))
    assert seen["inner"]["deadline"] <= seen["parent"] + 1e-6  # the earlier of the two
    assert seen["parent"] - time.time() < 3.5


def test_the_wait_is_cut_to_the_deadline_of_the_request_being_handled():
    async def slow(msg):
        await asyncio.sleep(10)

    class Cur:  # a handler that has half a second left
        agent, message_id = "h", "m"

    async def run(url):
        Cur.meta = {"deadline": time.time() + 0.5}
        token = nlip_io._INCOMING.set(Cur)
        t0 = time.time()
        try:
            with pytest.raises(NlipTimeout):
                await nlip_io.send(url, request(), timeout=60, to="h", keys=RING)
        finally:
            nlip_io._INCOMING.reset(token)
        return time.time() - t0
    with ThreadServer(make_app(slow, "h")) as srv:
        took = asyncio.run(run(srv.url))
    assert 0.3 < took < 3


def test_send_inside_a_handler_whose_deadline_has_passed_does_not_send():
    async def run():
        class Cur:  # a handler that was called with a deadline already behind it
            agent, message_id, meta = "h", "m", {"deadline": time.time() - 1}
        token = nlip_io._INCOMING.set(Cur)
        try:
            with pytest.raises(NlipTimeout) as e:
                await nlip_io.send("http://127.0.0.1:9", request(), timeout=60, to="h", keys=RING)
        finally:
            nlip_io._INCOMING.reset(token)
        assert e.value.code == "deadline_exceeded" and e.value.status is None
    asyncio.run(run())


def test_wrapper_refuses_a_bad_or_passed_deadline_before_the_handler(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    called = []

    async def handler(msg):
        called.append(1)
        return await ok_handler(msg)
    with TestClient(make_app(handler, "h")) as c:
        for bad in ("soon", True, None, [1]):
            reply = post(c, body(request(deadline=bad)))
            assert error_of(reply)["code"] == "bad_request", bad
            assert "deadline is not a finite number" in error_of(reply)["message"]
        reply = post(c, body(request(deadline=time.time() - 5)))
        err = error_of(reply)
        assert err["code"] == "deadline_exceeded" and err["retryable"] is True
        assert get_meta(reply)["state"] == "failed"
        assert nlip_io.signature_problem(reply, RING, signer="h") is None
        assert called == []
        assert get_part(post(c, body(request(deadline=time.time() + 30))), "verdict_ack")
    assert called == [1]


def test_a_handler_is_cancelled_when_the_deadline_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    state = {}

    async def slow(msg):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise
        return await ok_handler(msg)
    with TestClient(make_app(slow, "h")) as c:
        t0 = time.time()
        req = request(deadline=time.time() + 0.4)
        reply = post(c, body(req))
        took = time.time() - t0
    err = error_of(reply)
    assert err["code"] == "deadline_exceeded" and err["retryable"] is True
    assert 0.3 < took < 3 and state == {"cancelled": True}
    assert get_meta(reply)["in_reply_to"] == get_meta(req)["message_id"]
    assert get_meta(reply)["state"] == "failed" and reply.submessages


def test_work_in_a_thread_runs_to_its_end_and_its_result_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    finished = []

    def work():
        time.sleep(0.8)
        finished.append(1)
        return "late"

    async def handler(msg):
        await asyncio.to_thread(work)
        return await ok_handler(msg)
    with TestClient(make_app(handler, "h")) as c:
        reply = post(c, body(request(deadline=time.time() + 0.3)))
        assert error_of(reply)["code"] == "deadline_exceeded" and finished == []
        deadline = time.time() + 5
        while not finished and time.time() < deadline:
            time.sleep(0.05)
    assert finished == [1]  # not stopped; nothing was sent for it


def test_a_handler_that_ignores_the_cancellation_has_its_late_reply_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    done = []

    async def stubborn(msg):
        await nlip_io.stall(0.8)
        done.append(1)
        return await ok_handler(msg)
    with TestClient(make_app(stubborn, "h")) as c:
        t0 = time.time()
        reply = post(c, body(request(deadline=time.time() + 0.2)))
        assert time.time() - t0 >= 0.7  # the wrapper has to wait for the handler it cannot stop
    assert done == [1] and error_of(reply)["code"] == "deadline_exceeded"
    assert get_part(reply, "verdict_ack") is None


def test_a_deadline_reply_is_a_timeout_like_the_clients_own_timer():
    async def slow(msg):
        await asyncio.sleep(10)

    async def run(url):
        # The server's deadline is earlier than the client's wait: its reply comes first.
        with pytest.raises(NlipTimeout) as server_side:
            await send(url, request(deadline=time.time() + 0.3), timeout=20)
        with pytest.raises(NlipTimeout) as own_timer:
            await send(url, request(deadline=time.time() + 100), timeout=0.3)
        return server_side.value, own_timer.value
    with ThreadServer(make_app(slow, "h")) as srv:
        a, b = asyncio.run(run(srv.url))
    assert isinstance(a, NlipError) and isinstance(b, NlipError)
    assert a.code == "deadline_exceeded" and a.retryable is True and a.status == 200
    assert a.reply is not None and error_of(a.reply)["code"] == "deadline_exceeded"
    assert b.code is None and b.reply is None
    assert a.detail == "no reply from %s/nlip/ within 20s" % srv.url
    assert b.detail == "no reply from %s/nlip/ within 0.3s" % srv.url


def test_every_reply_has_a_state_from_its_parts(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))

    async def handler(msg):
        text = nlip_io.get_text(msg)
        if text == "pending":
            return new_message("wait", get_release(msg), parts={"pending": schemas.pending_part(["k1"])})
        if text == "error":
            return nlip_io.error_message("no", get_release(msg), "because")
        if text == "crash":
            raise RuntimeError("boom")
        return await ok_handler(msg)
    with TestClient(make_app(handler, "h"), raise_server_exceptions=False) as c:
        states = {}
        for text in ("pending", "error", "crash", "fine"):
            m = new_message(text, "r1", parts={"task": TASK})
            r = c.post("/nlip/", json=body(m))
            states[text] = get_meta(r.json())["state"]
        # a refusal of the wrapper itself, and a control reply
        states["refused"] = get_meta(post(c, body(request(deadline=1.0))))["state"]
        desc = new_message("d", "control", parts={"describe": {}}, messagetype="control")
        states["describe"] = get_meta(post(c, body(desc)))["state"]
    assert states == {"pending": "pending", "error": "failed", "crash": "failed", "fine": "done",
                      "refused": "failed", "describe": "done"}


def test_meta_state_is_checked_in_a_reply_meta():
    ok = new_message("x", "r", meta={"state": "done"})
    assert nlip_io.meta_problems(ok) == []
    assert nlip_io.meta_problems(new_message("x", "r", meta={"state": "later"}))


# ---------------------------------------------------------------- pending (G-07)

def test_the_pending_part_has_a_model_and_a_retry_hint():
    part = schemas.pending_part(["a", "b"])
    assert part == {"keys": ["a", "b"], "retry_after": schemas.PENDING_RETRY_AFTER}
    assert schemas.PENDING_RETRY_AFTER > 0
    assert schemas.PendingPart.model_validate(part).keys == ["a", "b"]
    assert schemas.validate_part("pending", "rq.pending/1", {"keys": ["a"]}).retry_after > 0
    with pytest.raises(Exception):
        schemas.validate_part("pending", "rq.pending/1", {"keys": "a"})


# ---------------------------------------------------------------- groups (G-05)

def test_send_group_returns_one_outcome_per_member_in_order(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    seen = []

    async def handler(msg):
        meta = dict(nlip_io.incoming().meta)
        seen.append(meta)
        if get_part(msg, "task")["name"] == "bad":
            raise RuntimeError("member failed")
        return new_message("ok " + get_part(msg, "task")["name"], get_release(msg),
                           parts={"verdict_ack": {"release": "r1", "decision": "ship",
                                                  "recorded": True}})

    def member(name):
        return new_message("m", "r1", parts={"task": dict(TASK, name=name)})

    async def run(url):
        return await send_group([(url, member("a"), "h"), (url, member("bad"), "h"),
                                 (url, member("c"), "h")], timeout=20, keys=RING)
    with ThreadServer(make_app(handler, "h")) as srv:
        out = asyncio.run(run(srv.url))
    assert isinstance(out[0], NLIP_Message) and isinstance(out[2], NLIP_Message)
    assert nlip_io.get_text(out[0]) == "ok a" and nlip_io.get_text(out[2]) == "ok c"
    assert isinstance(out[1], NlipError) and out[1].code == "internal"  # a result, not an exception
    groups = {m["group"]["id"] for m in seen}
    assert len(groups) == 1 and len(next(iter(groups))) == 32
    assert sorted(m["group"]["index"] for m in seen) == [0, 1, 2]
    assert {m["group"]["size"] for m in seen} == {3}
    assert len({m["deadline"] for m in seen}) == 1  # one shared deadline
    gid = next(iter(groups))
    for i, reply in ((0, out[0]), (2, out[2])):  # the wrapper copied each member's group back
        assert get_meta(reply)["group"] == {"id": gid, "size": 3, "index": i}
    assert get_meta(out[1].reply)["group"]["index"] == 1  # an error reply carries it too
    assert asyncio.run(send_group([], keys=RING)) == []


def test_a_member_that_times_out_is_a_result_too():
    async def handler(msg):
        if get_part(msg, "task")["name"] == "slow":
            await asyncio.sleep(10)
        return await ok_handler(msg)

    async def run(url):
        return await send_group(
            [(url, new_message("m", "r1", parts={"task": dict(TASK, name=n)}), "h")
             for n in ("slow", "fast")], timeout=0.6, keys=RING)
    with ThreadServer(make_app(handler, "h")) as srv:
        slow, fast = asyncio.run(run(srv.url))
    assert isinstance(slow, NlipTimeout) and isinstance(fast, NLIP_Message)


def test_a_reply_whose_group_differs_is_refused():
    group = {"id": "g" * 32, "size": 2, "index": 0}
    req = request(group=group)
    want = nlip_io._message_id(req)
    for other in (None, dict(group, index=1), dict(group, id="h" * 32)):
        reply = new_message("ok", "r1", sender="h", in_reply_to=want, meta=None)
        if other is not None:
            nlip_io._merge_meta(reply, group=other)
        r = httpx.Response(200, json=signed_reply(reply))
        with pytest.raises(NlipError) as e:
            nlip_io._read_reply(r, want, "h", RING, group=group)
        assert "group" in e.value.detail, other
    good = new_message("ok", "r1", sender="h", in_reply_to=want)
    nlip_io._merge_meta(good, group=group)
    assert nlip_io._read_reply(httpx.Response(200, json=signed_reply(good)), want, "h", RING,
                               group=group)
    # A request without a group needs a reply without one.
    ungrouped = new_message("ok", "r1", sender="h", in_reply_to=want)
    nlip_io._merge_meta(ungrouped, group=group)
    with pytest.raises(NlipError):
        nlip_io._read_reply(httpx.Response(200, json=signed_reply(ungrouped)), want, "h", RING)


def test_the_group_of_a_message_must_be_well_formed(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    with TestClient(make_app(ok_handler, "h")) as c:
        for bad in ("g1", {"id": "a", "size": 2}, {"id": "", "size": 1, "index": 0},
                    {"id": "a", "size": 2, "index": 2}, {"id": "a", "size": 0, "index": 0},
                    {"id": "a", "size": True, "index": 0}, {"id": "a", "size": 2, "index": -1}):
            reply = post(c, body(request(group=bad)))
            assert error_of(reply)["code"] == "bad_request", bad
        assert get_part(post(c, body(request(group={"id": "a", "size": 2, "index": 1}))), "verdict_ack")


def _record(group, response_group, agent="rebuilder_a", status=200, error=None, run_tag="t"):
    return {"agent": agent, "status": status, "run_tag": run_tag, "release": "r1",
            "request": {"group": group, "message_id": "m%s" % (group or {}).get("index")},
            "response": {"group": response_group, "error": error}}


def test_trace_groups_lists_groups_with_their_members_and_whether_they_are_complete(tmp_path,
                                                                                   monkeypatch):
    def g(gid, size, index):
        return {"id": gid, "size": size, "index": index}
    recs = [_record(g("A", 3, 2), g("A", 3, 2), "rebuilder_c"),
            _record(g("A", 3, 0), g("A", 3, 0), "rebuilder_a"),
            _record(None, None, "gate"),
            _record(g("A", 3, 1), g("A", 3, 1), "rebuilder_b", error="internal"),
            _record(g("B", 2, 0), g("B", 2, 0)),                  # index 1 never reached an agent
            _record(g("C", 2, 0), None), _record(g("C", 2, 1), g("C", 2, 1)),  # no group in a reply
            _record(g("D", 2, 0), g("D", 2, 0), run_tag="other")]
    out = {x["id"]: x for x in nlip_io.trace_groups(recs, run_tag="t")}
    assert set(out) == {"A", "B", "C"}
    assert out["A"]["size"] == 3 and out["A"]["complete"] is True
    assert [(m["index"], m["agent"]) for m in out["A"]["members"]] == [
        (0, "rebuilder_a"), (1, "rebuilder_b"), (2, "rebuilder_c")]
    assert out["A"]["members"][1]["error"] == "internal"
    assert out["B"]["complete"] is False and out["C"]["complete"] is False
    assert [x["id"] for x in nlip_io.trace_groups(recs)] == ["A", "B", "C", "D"]  # first exchange order
    # From a file written by the trace hook of a real server.
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    with ThreadServer(make_app(ok_handler, "h")) as srv:
        asyncio.run(send_group([(srv.url, request(), "h"), (srv.url, request(), "h")],
                               timeout=20, keys=RING))
    traced = nlip_io.trace_groups(tmp_path / "nlip_trace.jsonl")
    assert len(traced) == 1 and traced[0]["size"] == 2 and traced[0]["complete"] is True
    assert [m["index"] for m in traced[0]["members"]] == [0, 1]
    rec = read_trace(tmp_path / "nlip_trace.jsonl")[0]
    assert rec["request"]["group"] == rec["response"]["group"]
    assert rec["request"]["group"]["id"] == traced[0]["id"]


# ---------------------------------------------------------------- schema ids (G-08)

def test_every_part_of_the_profile_has_a_schema_id_and_a_model():
    labels = {"task", "evidence", "assessment", "question", "answer", "verdict", "verdict_ack",
              "query", "decision", "fault", "fault_ack", "describe", "description", "pending",
              "error"}
    assert set(schemas.REGISTRY) == labels
    for label, ids in schemas.REGISTRY.items():
        assert list(ids) == ["rq.%s/1" % label] and schemas.schema_id(label) == "rq.%s/1" % label
        assert schemas.supported_ids(label) == ["rq.%s/1" % label]
    assert schemas.schema_id("nothing") is None and schemas.supported_ids("nothing") == []
    taken = {p for rules in access.RULES.values() for kind in ("parts", "control") for p in rules[kind]}
    assert taken <= labels  # every part an agent takes can be declared


def test_new_message_declares_the_schema_of_each_part():
    m = new_message("x", "r", parts={"task": TASK, "Pending": schemas.pending_part([]), "note": {}})
    assert get_meta(m)["schemas"] == {"task": "rq.task/1", "pending": "rq.pending/1"}
    assert "schemas" not in get_meta(new_message("x", "r"))
    own = new_message("x", "r", parts={"task": TASK}, meta={"schemas": {"task": "rq.task/7"}})
    assert get_meta(own)["schemas"] == {"task": "rq.task/7"}  # a caller can say otherwise (tests)
    assert nlip_io.meta_problems(new_message("x", "r", meta={"schemas": ["task"]}))
    assert nlip_io.meta_problems(new_message("x", "r", meta={"schemas": {"task": 1}}))
    # The error part of an error reply and the pending part of a pending one are declared too.
    assert get_meta(nlip_io.error_message("x", "r", "why"))["schemas"] == {"error": "rq.error/1"}


def _refusal(c, msg):
    reply = post(c, body(msg))
    return reply, error_of(reply)


def test_the_wrapper_refuses_parts_without_a_usable_schema_declaration(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    called = []

    async def handler(msg):
        called.append(1)
        return await ok_handler(msg)
    with TestClient(make_app(handler, "h")) as c:
        # no declaration at all
        no = request()
        get_meta(no).pop("schemas")
        reply, err = _refusal(c, no)
        assert err["code"] == "bad_request" and "no schema declared" in err["message"]
        assert get_meta(reply)["state"] == "failed"
        # declared with the id of another label
        other = request(schemas={"task": "rq.verdict/1"})
        assert _refusal(c, other)[1]["code"] == "bad_request"
        assert "another label" in _refusal(c, request(schemas={"task": "rq.verdict/1"}))[1]["message"]
        # an id this agent does not know for the label: unsupported_schema, with what it supports
        reply, err = _refusal(c, request(schemas={"task": "rq.task/2"}))
        assert err["code"] == "unsupported_schema" and err["retryable"] is False
        assert err["label"] == "task" and err["supported"] == ["rq.task/1"]
        assert "rq.task/2" in err["message"] and "rq.task/1" in err["message"]
        assert nlip_io.signature_problem(reply, RING, signer="h") is None
        # a part that does not validate
        bad = new_message("hi", "r1", parts={"task": dict(TASK, git_commit=None)})
        _, err = _refusal(c, bad)
        assert err["code"] == "bad_request" and err["message"].startswith("invalid task: ")
        assert "git_commit" in err["message"]
        assert _refusal(c, new_message("hi", "r1", parts={"task": {}}))[1]["code"] == "bad_request"
        # a part that is not a JSON object
        text_part = new_message("hi", "r1", parts={"task": TASK})
        sub = next(s for s in text_part.submessages if s.label == "task")
        sub.format, sub.subformat, sub.content = AllowedFormats.text, "english", "task, please"
        assert _refusal(c, text_part)[1]["code"] == "bad_request"
        assert called == []
        assert get_part(post(c, body(request())), "verdict_ack")  # the declared, valid one passes
    assert called == [1]


def test_the_schema_check_comes_after_the_access_check(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    with TestClient(make_app(ok_handler, "h")) as c:
        m = new_message("hi", "r1", parts={"verdict": {}}, meta={"schemas": {}})  # not a part of "h"
        assert _refusal(c, m)[1]["code"] == "unsupported"


def test_the_client_checks_a_reply_only_for_its_declarations():
    async def odd(msg):
        return new_message("x", get_release(msg), parts={"verdict_ack": {"release": "r1"}},
                           meta={"schemas": {"verdict_ack": "rq.verdict_ack/9"}})

    async def undeclared(msg):  # no declaration: nothing to check, the caller's own validation stays
        reply = new_message("x", get_release(msg), parts={"verdict_ack": {"release": "r1"}})
        nlip_io._merge_meta(reply, schemas={})
        return reply

    async def run(url, name):
        return await send(url, request(), timeout=20)
    with ThreadServer(make_app(odd, "h")) as srv:
        with pytest.raises(NlipError) as e:
            asyncio.run(run(srv.url, "odd"))
    assert e.value.code == "unsupported_schema" and "rq.verdict_ack/9" in e.value.detail
    with ThreadServer(make_app(undeclared, "h")) as srv:
        assert get_part(asyncio.run(run(srv.url, "undeclared")), "verdict_ack") == {"release": "r1"}


def test_the_client_gets_the_supported_ids_with_an_unsupported_schema_refusal():
    async def run(url):
        with pytest.raises(NlipError) as e:
            await send(url, request(schemas={"task": "rq.task/2"}), timeout=20)
        return e.value
    with ThreadServer(make_app(ok_handler, "h")) as srv:
        e = asyncio.run(run(srv.url))
    assert e.code == "unsupported_schema" and e.supported == ["rq.task/1"] and e.retryable is False


def test_a_request_of_another_profile_is_unsupported_schema_with_the_supported_one(tmp_path,
                                                                                  monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    m = request()
    get_meta(m)["profile"] = "rq/3"
    gone = request()
    get_meta(gone).pop("profile")
    with TestClient(make_app(ok_handler, "h")) as c:
        _, err = _refusal(c, m)
        assert err["code"] == "unsupported_schema" and err["supported"] == ["rq/2"]
        assert "rq/3" in err["message"]
        assert _refusal(c, gone)[1]["code"] == "bad_request"  # no profile at all is not a version


def test_every_agent_accepts_what_it_describes_and_describes_what_it_checks(tmp_path, monkeypatch):
    import importlib
    from common import auth, config
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    keys = auth.Keyring.from_dir(config.key_dir())
    for agent in access.RULES:
        app = importlib.import_module("agents.%s.main" % agent).app
        desc = new_message("d", "control", parts={"describe": {}}, messagetype="control", sender="gate")
        with TestClient(app) as c:
            d = get_part(post(c, nlip_io.signed_body(desc, agent, keys=keys)), "description")
        for kind in ("parts", "control"):
            for label, entry in d[kind].items():
                assert entry["schemas"] == schemas.supported_ids(label), (agent, label)


# ---------------------------------------------------------------- keys NLIP does not define (G-08)

def test_a_json_key_that_nlip_does_not_define_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    called = []

    async def handler(msg):
        called.append(1)
        return await ok_handler(msg)
    req = request()
    want = get_meta(req)["message_id"]
    good = body(req)
    with_top = dict(good, smuggled="x")
    with_sub = json.loads(json.dumps(good))
    with_sub["submessages"][1]["extra"] = {"a": 1}
    with TestClient(make_app(handler, "h")) as c:
        for data, words in ((with_top, "'smuggled'"), (with_sub, "'extra' in submessage 1")):
            # The signature does not cover the unknown key, so only this rule can catch it.
            assert nlip_io.signature_problem(NLIP_Message.model_validate(data), RING, signer="harness") is None
            r = c.post("/nlip/", json=data)
            assert r.status_code == 200
            reply = NLIP_Message.model_validate(r.json())
            err = error_of(reply)
            assert err["code"] == "bad_request" and words in err["message"], err
            assert get_meta(reply)["in_reply_to"] == want
            assert get_meta(reply)["state"] == "failed"
            assert nlip_io.signature_problem(reply, RING, signer="h") is None
            assert get_release(reply) == "r1"
        assert called == []
        # keys inside content are not the rule's business
        inner = json.loads(json.dumps(good))
        inner["submessages"][1]["content"]["whatever"] = 1
        assert c.post("/nlip/", json=inner).status_code == 200
    recs = read_trace(tmp_path / "nlip_trace.jsonl")
    assert [r["response"]["error"] for r in recs[:2]] == ["bad_request", "bad_request"]
    # The same refusal reaches a client as an NlipError.
    async def run(url):
        with pytest.raises(NlipError) as e:
            async with httpx.AsyncClient() as client:
                r = await client.post(url + "/nlip/", json=with_top)
            nlip_io._read_reply(r, nlip_io._message_id(good), "h", RING)
        return e.value
    with ThreadServer(make_app(handler, "h")) as srv:
        e = asyncio.run(run(srv.url))
    assert e.code == "bad_request"


def test_the_unknown_key_check_leaves_other_bodies_to_the_sdk(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path))
    with TestClient(make_app(ok_handler, "h")) as c:
        assert c.post("/nlip/", json={"format": "text"}).status_code == 422
        assert c.post("/nlip/", content=b"not json").status_code == 422
        assert c.post("/nlip/", json=[1, 2]).status_code == 422
        assert nlip_io._unknown_keys(b'{"format": "text", "messagetype": null}') is None
        assert nlip_io._unknown_keys(b'\xff') is None
