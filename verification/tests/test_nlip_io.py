"""Tests for src/common/nlip_io.py and src/common/store.py (no model calls)."""
import asyncio
import json
import re
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from nlip_sdk.nlip import NLIP_Factory, NLIP_Message, NLIP_SubMessage
from nlip_server.server import NLIP_Session, SafeApplication

from common import auth, nlip_io
from common.nlip_io import (NlipError, NlipTimeout, check_message, fetch_bytes, get_part,
                            get_release, get_text, new_message, read_trace, serve,
                            summarise_trace)
from common.store import Store

# The agents of these tests are not principals of the profile: they get a keyring and an
# entry of the access table of their own (D-050). Every request is signed by "harness".
TEST_AGENTS = ("h", "test", "echoer", "conc", "first", "second", "hooked")
RING = auth.Keyring.generate(("harness",) + TEST_AGENTS)
RULES = {"parts": {"task": ["*"]}, "control": {"describe": ["*"]}}
# A valid task: the wrapper checks every part against the model of its schema id (G-08).
TASK = {"release": "r1", "name": "toy", "version": "1.0", "git_url": "file:///repo",
        "git_commit": "c" * 40, "tarball_url": "file:///toy.tar.gz", "tarball_sha256": "a" * 64}


def body(msg, to="h"):
    """The signed body send() would post to ``to``."""
    return nlip_io.signed_body(msg, to, keys=RING)


async def send(url, msg, timeout=60.0, to="h"):
    return await nlip_io.send(url, msg, timeout=timeout, to=to, keys=RING)


def signed_reply(msg, signer="h"):
    """A reply as a server of these tests would send it: signed by ``signer``."""
    return nlip_io._sign_message(NLIP_Message.model_validate(msg.to_dict()), RING, signer).to_dict()


# ---------------------------------------------------------------- helpers

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ThreadServer:
    """Serve an ASGI app with uvicorn on a free localhost port in a background thread."""

    def __init__(self, app):
        self.port = free_port()
        self.url = "http://127.0.0.1:%d" % self.port
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port,
                                                    log_level="warning", lifespan="on"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            assert self.thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=15)


class _App(SafeApplication):
    def __init__(self, handler):
        self.handler = handler

    def create_session(self):
        return _Session(self)


class _Session(NLIP_Session):
    def __init__(self, app):
        self.app = app

    async def execute(self, msg):
        return await self.app.handler(msg)


def make_app(handler, name="test", hooks=None):
    return serve(_App(handler), name, hooks=hooks, keys=RING.only(name), rules=RULES)


async def echo_reply(msg):
    return new_message("echo: " + get_text(msg), get_release(msg),
                       parts={"echo": get_part(msg, "task") or {}})


@pytest.fixture
def log_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("RQ_RUN_TAG", "unit")
    monkeypatch.delenv("RQ_TRACE_FULL", raising=False)
    return tmp_path / "logs"


# ---------------------------------------------------------------- building and reading

def test_new_message_shape_and_readers():
    t0 = time.time()
    m = new_message("Please rebuild", "rel-1", parts={"task": {"a": 1}, "extra": {"b": [1, 2]}})
    d = m.to_dict()
    assert d["format"] == "text" and d["subformat"] == "english" and d["content"] == "Please rebuild"
    assert "messagetype" not in d
    subs = d["submessages"]
    # The envelope comes first: a structured JSON part labelled meta (profile rq/2).
    assert subs[0]["format"] == "structured" and subs[0]["subformat"] == "JSON" and subs[0]["label"] == "meta"
    meta = subs[0]["content"]
    # The envelope declares the schema id of each part the registry names (G-08).
    assert set(meta) == {"profile", "message_id", "sender", "sent_at", "schemas"}
    assert meta["schemas"] == {"task": "rq.task/1"}  # "extra" is not a label of the profile
    assert meta["profile"] == nlip_io.PROFILE == "rq/2" and meta["sender"] == "harness"
    assert re.fullmatch(r"[0-9a-f]{32}", meta["message_id"]) and t0 <= meta["sent_at"] <= time.time()
    assert nlip_io.get_meta(m) == meta and nlip_io.get_meta(d) == meta
    assert subs[1] == {"format": "structured", "subformat": "JSON", "content": {"a": 1}, "label": "task"}
    assert subs[2]["label"] == "extra"
    assert subs[3] == {"format": "token", "subformat": "conversation", "content": "rel-1"}
    assert get_part(m, "task") == {"a": 1}
    assert get_part(m, "TASK") == {"a": 1}
    assert get_part(m, "missing") is None
    assert get_release(m) == "rel-1"
    assert get_text(m) == "Please rebuild"
    assert check_message(m) == [] and check_message(m, release="rel-1") == []
    # Round trip through the dict form used on the wire.
    assert NLIP_Message(**d) == m and get_part(d, "extra") == {"b": [1, 2]}


def test_control_messagetype_and_no_parts():
    m = new_message("Set fault mode", "control", parts={"fault": {"mode": "crash"}},
                    messagetype="control")
    assert m.messagetype == "control" and nlip_io.is_control(m)
    assert not nlip_io.is_control(new_message("x", "r"))
    bare = NLIP_Factory.create_text("no submessages")
    assert bare.submessages is None
    assert get_part(bare, "task") is None  # the SDK's find_labeled_submessage would raise here
    assert get_release(bare) is None
    assert get_text(NLIP_Factory.create_json({"a": 1})) == ""
    assert get_part(None, "task") is None and get_text(None) == ""


def test_list_content_is_refused():
    with pytest.raises(TypeError):
        new_message("x", "r", parts={"task": [1, 2]})


def test_envelope_ids_reply_sender_and_extra_keys():
    a, b = new_message("x", "r"), new_message("x", "r")
    assert nlip_io.get_meta(a)["message_id"] != nlip_io.get_meta(b)["message_id"]
    rid = nlip_io.get_meta(a)["message_id"]
    group = {"id": "g1", "size": 2, "index": 1}
    reply = new_message("y", "r", sender="gate", in_reply_to=rid, meta={"deadline": 5.0, "group": group})
    meta = nlip_io.get_meta(reply)
    assert meta["sender"] == "gate" and meta["in_reply_to"] == rid
    assert meta["deadline"] == 5.0 and meta["group"] == group  # deadline and group are kept
    assert check_message(reply, in_reply_to=rid) == []
    with pytest.raises(ValueError):
        new_message("x", "r", meta={"message_id": "forged"})
    with pytest.raises(ValueError):
        new_message("x", "r", parts={"Meta": {"a": 1}})
    assert nlip_io.incoming() is None  # outside a handler


def test_meta_round_trips_with_unknown_keys():
    m = new_message("x", "r", meta={"to": "rebuilder_a", "nested": {"k": [1, 2]}})
    back = NLIP_Message.model_validate(json.loads(m.to_json()))
    assert nlip_io.get_meta(back) == nlip_io.get_meta(m) and check_message(back) == []


def test_check_message_problems():
    assert check_message({"format": "text"})[0].startswith("not an NLIP_Message")
    assert check_message([1, 2])[0].startswith("not an NLIP_Message")
    assert check_message(NLIP_Factory.create_text("x")) == ["no conversation token", "no meta part"]
    assert check_message(new_message("x", None)) == ["no conversation token"]
    assert "differs from expected" in check_message(new_message("x", "a"), release="b")[0]
    two = new_message("x", "a")
    two.add_conversation_token("b")  # already present, so the SDK does not add a second one
    assert check_message(two) == []
    two.submessages.append(two.submessages[-1].model_copy(update={"content": "b"}))
    assert check_message(two) == ["2 conversation tokens"]
    # Raw dict with null fields present (as the reference server writes it) is valid.
    raw = json.loads(new_message("x", "a").model_dump_json())
    assert raw["messagetype"] is None and check_message(raw, release="a") == []


def _with_meta(**changes):
    m = new_message("x", "a")
    meta = dict(nlip_io.get_meta(m), **changes)
    m.submessages[0].content = {k: v for k, v in meta.items() if v is not DROP}
    return m


DROP = object()


def test_check_message_meta_and_error_problems():
    assert check_message(_with_meta(unknown={"x": 1}, to="gate")) == []
    assert check_message(_with_meta(profile="rq/1")) == ["meta profile is 'rq/1', not 'rq/2'"]
    assert check_message(_with_meta(message_id="")) == ["meta message_id is missing or not a non-empty string"]
    assert check_message(_with_meta(sender=DROP)) == ["meta sender is missing or not a non-empty string"]
    assert check_message(_with_meta(sent_at=True)) == ["meta sent_at is missing or not a number"]
    assert check_message(_with_meta(sent_at="now")) == ["meta sent_at is missing or not a number"]
    assert check_message(_with_meta(in_reply_to=7)) == ["meta in_reply_to is not a non-empty string"]
    assert check_message(_with_meta(in_reply_to="abc"), in_reply_to="def") == [
        "meta in_reply_to 'abc' differs from expected 'def'"]
    assert check_message(new_message("x", "a"), in_reply_to="def") == [
        "meta in_reply_to None differs from expected 'def'"]
    doubled = new_message("x", "a")
    doubled.submessages.append(doubled.submessages[0])
    assert check_message(doubled) == ["2 meta parts"]
    text_meta = new_message("x", "a")
    text_meta.submessages[0] = NLIP_SubMessage(format="text", subformat="english", content="hi", label="meta")
    assert check_message(text_meta) == ["meta part is not a structured JSON object"]
    # An error part must use the vocabulary.
    assert check_message(nlip_io.error_message("no", "a", "why", code="unsupported")) == []
    bad = new_message("x", "a", parts={"error": {"code": "oops", "message": 1}})
    assert check_message(bad) == ["error code 'oops' is not in the vocabulary",
                                  "error message is missing or not a string",
                                  "error retryable is missing or not a boolean"]


def test_error_message():
    m = nlip_io.error_message("Not understood", "r", "no task part")
    assert get_part(m, "error") == {"code": "bad_request", "message": "no task part", "retryable": False}
    assert get_release(m) == "r" and check_message(m) == []
    assert get_part(nlip_io.error_message("x", "r", "boom", code="internal"), "error")["retryable"] is True
    assert get_part(nlip_io.error_message("x", "r", "y", code="internal", retryable=False),
                    "error")["retryable"] is False
    assert set(nlip_io.ERROR_CODES) == {"bad_request", "unsupported", "internal", "unauthenticated",
                                        "forbidden", "deadline_exceeded", "unsupported_schema"}
    with pytest.raises(ValueError):
        nlip_io.error_message("x", "r", "y", code="teapot")


def test_fetch_bytes_file_url_and_path(tmp_path):
    p = tmp_path / "a b.bin"
    p.write_bytes(b"\x00\x01abc")
    assert fetch_bytes(str(p)) == b"\x00\x01abc"
    assert fetch_bytes(p.as_uri()) == b"\x00\x01abc"
    with pytest.raises(ValueError):
        fetch_bytes("http://example.invalid/x.tar.gz")


# ---------------------------------------------------------------- serve and trace

OLD_FIELDS = {"ts", "run_tag", "agent", "path", "status", "ms", "release", "request", "response",
              "request_problems", "response_problems"}
OLD_SUMMARY = {"messagetype", "text", "labels", "release", "bytes"}
NEW_SUMMARY = {"message_id", "in_reply_to", "sender", "error", "signer", "verified", "group"}


def test_trace_records_valid_exchange(log_dir):
    app = make_app(echo_reply, "echoer")
    req = new_message("hello", "rel-9", parts={"task": TASK})
    with TestClient(app) as c:
        r = c.post("/nlip/", json=body(req, "echoer"))
        assert r.status_code == 200
        assert get_part(r.json(), "echo") == TASK
        assert c.get("/health").status_code == 200  # not traced
    recs = read_trace(log_dir / "nlip_trace.jsonl")
    assert len(recs) == 1
    rec = recs[0]
    assert set(rec) == OLD_FIELDS  # every field of the earlier format, no other at top level
    assert rec["agent"] == "echoer" and rec["run_tag"] == "unit" and rec["status"] == 200
    assert rec["release"] == "rel-9" and rec["path"] == "/nlip/"
    assert set(rec["request"]) == set(rec["response"]) == OLD_SUMMARY | NEW_SUMMARY
    assert rec["request"]["text"] == "hello" and rec["request"]["labels"] == ["task"]  # meta not listed
    assert rec["request"]["messagetype"] is None and rec["request"]["bytes"] == len(r.request.content)
    assert rec["response"]["text"] == "echo: hello" and rec["response"]["labels"] == ["echo"]
    assert rec["response"]["release"] == "rel-9" and rec["response"]["bytes"] == len(r.content)
    rid = nlip_io.get_meta(req)["message_id"]
    assert rec["request"]["message_id"] == rid and rec["request"]["sender"] == "harness"
    assert rec["request"]["in_reply_to"] is None and rec["request"]["error"] is None
    assert rec["response"]["in_reply_to"] == rid and rec["response"]["sender"] == "echoer"
    assert rec["response"]["message_id"] == nlip_io.get_meta(r.json())["message_id"] != rid
    assert (rec["request"]["signer"], rec["request"]["verified"]) == ("harness", True)
    assert (rec["response"]["signer"], rec["response"]["verified"]) == ("echoer", True)
    assert rec["request_problems"] == [] and rec["response_problems"] == []
    assert "request_full" not in rec


def test_trace_non_200_invalid_and_full(log_dir, monkeypatch):
    async def handler(msg):
        if get_text(msg) == "crash":
            raise RuntimeError("boom")
        if get_text(msg) == "wrong token":
            return new_message("x" * 500, "other")
        return new_message("ok", get_release(msg))
    app = make_app(handler, "h")
    with TestClient(app) as c:
        assert c.post("/nlip/", json=body(new_message("crash", "r1"))).status_code == 400
        assert c.post("/nlip/", json={"format": "text"}).status_code == 422
        # A request without a token: the reply has none either.
        assert c.post("/nlip/", json=NLIP_Factory.create_text("plain").to_dict()).status_code == 200
        monkeypatch.setenv("RQ_TRACE_FULL", "1")
        assert c.post("/nlip/", json=body(new_message("fine", "r2"))).status_code == 200
    recs = read_trace(log_dir / "nlip_trace.jsonl")
    assert [r["status"] for r in recs] == [400, 422, 200, 200]
    crash = recs[0]
    # A failure reply is traced as a message: its summary, plus the status.
    assert crash["response_problems"] == ["http 400"] and crash["release"] == "r1"
    assert crash["response"]["status"] == 400 and crash["response"]["error"] == "internal"
    assert crash["response"]["text"] == "h failed while handling this request: boom."
    assert crash["response"]["release"] == "r1" and crash["response"]["labels"] == ["error"]
    assert crash["response"]["in_reply_to"] == crash["request"]["message_id"] is not None
    assert recs[1]["request_problems"][0].startswith("not an NLIP_Message")
    assert recs[1]["response"]["error"] == "bad_request"
    assert recs[1]["response_problems"] == ["http 422", "no conversation token"]  # none to recover
    # A request without a meta part is refused at 200 with bad_request; the handler is not called.
    # It has no signature either (there is no sender to sign as).
    assert recs[2]["request_problems"] == ["no conversation token", "no meta part",
                                           "signature: no authentication token"]
    assert (recs[2]["request"]["signer"], recs[2]["request"]["verified"]) == (None, False)
    assert recs[2]["response_problems"] == ["no conversation token"]
    assert recs[2]["response"]["error"] == "bad_request" and recs[2]["response"]["in_reply_to"] is None
    assert recs[3]["request_full"]["content"] == "fine"
    assert recs[3]["response_full"]["content"] == "ok"
    assert nlip_io.get_meta(recs[3]["response_full"])["in_reply_to"] == recs[3]["request"]["message_id"]
    s = summarise_trace(log_dir / "nlip_trace.jsonl")
    assert s["exchanges"] == 4 and s["non_200"] == 2
    assert s["requests_invalid"] == 2 and s["responses_invalid"] == 1 and s["token_mismatch"] == 0
    assert s["by_agent"] == {"h": 4}
    assert summarise_trace(recs, run_tag="other")["exchanges"] == 0


def test_server_echo_overrides_token_so_mismatch_is_rare(log_dir):
    # The server replaces whatever token the reply carries with the request's token (D-001),
    # so a reply built with the wrong release still goes out with the right one.
    async def handler(msg):
        return new_message("x", "other")
    with TestClient(make_app(handler, "h")) as c:
        reply = c.post("/nlip/", json=body(new_message("q", "r1"))).json()
    assert get_release(reply) == "r1"
    rec = read_trace(log_dir / "nlip_trace.jsonl")[0]
    assert rec["response_problems"] == [] and summarise_trace([rec])["token_mismatch"] == 0
    # A mismatch is still counted when it happens.
    fake = dict(rec, response=dict(rec["response"], release="zzz"))
    assert summarise_trace([fake])["token_mismatch"] == 1


def test_trace_lines_are_whole_under_concurrency(log_dir):
    async def handler(msg):
        await asyncio.sleep(0.01)
        return new_message("ok " + "y" * 3000, get_release(msg))
    app = make_app(handler, "conc")

    async def many(url):
        return await asyncio.gather(*[send(url, new_message("m%d" % i, "r%d" % i), to="conc")
                                      for i in range(40)])
    with ThreadServer(app) as srv:
        replies = asyncio.run(many(srv.url))
    assert [get_release(r) for r in replies] == ["r%d" % i for i in range(40)]
    lines = (log_dir / "nlip_trace.jsonl").read_text().splitlines()
    assert len(lines) == 40 and all(json.loads(line)["agent"] == "conc" for line in lines)


# ---------------------------------------------------------------- send

def test_send_success_errors_and_timeout(log_dir):
    async def handler(msg):
        t = get_text(msg)
        if t == "crash":
            raise RuntimeError("it broke")
        if t == "slow":
            await asyncio.sleep(2)
        return new_message("reply to " + t, get_release(msg), parts={"answer": {"ok": True}})
    app = make_app(handler)

    async def run(url):
        ok = await send(url, new_message("hi", "rel"), to="test")
        assert isinstance(ok, NLIP_Message)
        assert get_text(ok) == "reply to hi" and get_part(ok, "answer") == {"ok": True}
        assert get_release(ok) == "rel"
        with pytest.raises(NlipError) as e:
            await send(url, new_message("crash", "rel"), to="test")
        assert e.value.status == 400 and e.value.detail == "it broke"
        assert not isinstance(e.value, NlipTimeout)
        with pytest.raises(NlipError) as e:
            await send(url, {"format": "text"}, to="test")
        assert e.value.status == 422
        t0 = time.monotonic()
        with pytest.raises(NlipTimeout) as e:
            await send(url, new_message("slow", "rel"), timeout=0.3, to="test")
        assert time.monotonic() - t0 < 1.5 and e.value.status is None
        # Trailing slash on the base URL is fine.
        assert get_text(await send(url + "/", new_message("x", "rel"), to="test")) == "reply to x"

    with ThreadServer(app) as srv:
        asyncio.run(run(srv.url))


def test_send_connection_refused_and_non_nlip_reply():
    async def run(dead_url, junk_url):
        with pytest.raises(NlipError) as e:
            await send(dead_url, new_message("x", "r"), timeout=2)
        assert e.value.status is None and not isinstance(e.value, NlipTimeout)
        with pytest.raises(NlipError) as e:
            await send(junk_url, new_message("x", "r"), timeout=2)
        assert e.value.status == 200 and "not an NLIP_Message" in e.value.detail

    from fastapi import FastAPI
    junk = FastAPI()

    @junk.post("/nlip/")
    async def _junk():
        return {"hello": "world"}
    with ThreadServer(junk) as srv:
        asyncio.run(run("http://127.0.0.1:%d" % free_port(), srv.url))


# ---------------------------------------------------------------- profile 2: envelope (G-04)

def test_handler_sees_incoming_request_and_reply_gets_in_reply_to(log_dir):
    seen = {}

    async def handler(msg):
        seen["incoming"] = nlip_io.incoming()
        seen["inner"] = new_message("a request built while handling", "r")  # e.g. to a rebuilder
        return new_message("ok", get_release(msg), meta={"note": "n1", "group": {"id": "x", "size": 1, "index": 0}})
    deadline = time.time() + 60
    req = new_message("hello", "r", meta={"to": "h", "deadline": deadline})
    rid = nlip_io.get_meta(req)["message_id"]
    with TestClient(make_app(handler, "h")) as c:
        reply = c.post("/nlip/", json=body(req)).json()
    inc = seen["incoming"]
    assert inc.agent == "h" and inc.message_id == rid
    assert inc.meta["to"] == "h" and inc.meta["deadline"] == deadline  # unknown keys reach the handler
    inner = nlip_io.get_meta(seen["inner"])
    assert inner["sender"] == "h" and "in_reply_to" not in inner  # a request, not a reply
    meta = nlip_io.get_meta(reply)
    assert meta["in_reply_to"] == rid and meta["sender"] == "h" and meta["note"] == "n1"
    assert "group" not in meta and meta["state"] == "done"  # a reply carries the request's group only
    assert check_message(reply, release="r", in_reply_to=rid) == []
    assert nlip_io.incoming() is None


def test_serving_an_application_again_wraps_its_sessions_once(log_dir):
    application = _App(echo_reply)
    serve(application, "first", hooks=(), keys=RING.only("first"), rules=RULES)
    app = serve(application, "second", hooks=(), keys=RING.only("second"), rules=RULES)
    with TestClient(app) as c:
        reply = c.post("/nlip/", json=body(new_message("hi", "r"), "second")).json()
    assert nlip_io.get_meta(reply)["sender"] == "second"
    # meta, the payload, the conversation token and the signature token (one each)
    assert [s.get("label") for s in reply["submessages"]] == ["meta", "echo", None, None]
    assert nlip_io.signature_problem(reply, RING, signer="second") is None


def test_reply_without_its_own_envelope_gets_one(log_dir):
    async def handler(msg):
        if get_text(msg) == "echo":
            return msg  # the request itself, with the request's meta
        bare = NLIP_Factory.create_text("bare")
        bare.add_conversation_token(get_release(msg))
        return bare
    with TestClient(make_app(handler, "h")) as c:
        for text in ("echo", "bare"):
            req = new_message(text, "r")
            rid = nlip_io.get_meta(req)["message_id"]
            reply = c.post("/nlip/", json=body(req)).json()
            meta = nlip_io.get_meta(reply)
            assert meta["in_reply_to"] == rid and meta["message_id"] != rid and meta["sender"] == "h"
            assert check_message(reply, release="r", in_reply_to=rid) == [], text
            assert [s.get("label") for s in reply["submessages"]].count("meta") == 1
            # The echoed request's signature is replaced by the agent's own.
            assert len(auth.auth_tokens(reply)) == 1
            assert nlip_io.signature_problem(reply, RING, signer="h") is None, text


def test_request_without_valid_meta_is_refused_before_the_handler(log_dir):
    called = []

    async def handler(msg):
        called.append(msg)
        return new_message("ok", get_release(msg))
    plain = NLIP_Factory.create_text("old client")
    plain.add_conversation_token("r7")
    stale = new_message("other profile", "r7")
    stale.submessages[0].content = dict(stale.submessages[0].content, profile="rq/1")
    with TestClient(make_app(handler, "h")) as c:
        r = c.post("/nlip/", json=plain.to_dict())
        assert r.status_code == 200
        err = get_part(r.json(), "error")
        assert err == {"code": "bad_request", "message": "no meta part", "retryable": False}
        assert get_release(r.json()) == "r7" and "in_reply_to" not in nlip_io.get_meta(r.json())
        r = c.post("/nlip/", json=stale.to_dict())
        # Another profile is not a malformed envelope: unsupported_schema, with what is spoken.
        err = get_part(r.json(), "error")
        assert err["code"] == "unsupported_schema" and err["supported"] == ["rq/2"]
        # The message_id could be read, so the refusal answers it.
        assert nlip_io.get_meta(r.json())["in_reply_to"] == nlip_io.get_meta(stale)["message_id"]
    assert called == []

    async def run(url):
        with pytest.raises(NlipError) as e:
            await send(url, plain)
        assert e.value.status == 200 and e.value.code == "bad_request" and e.value.detail == "no meta part"
    with ThreadServer(make_app(handler, "h")) as srv:
        asyncio.run(run(srv.url))


class _CannedServer:
    """A plain FastAPI app on /nlip/ (no profile layer) that answers with whatever ``reply``
    returns for the request body; for replies our own servers never send."""

    def __init__(self, reply):
        from fastapi import FastAPI, Request
        from fastapi.responses import JSONResponse
        self.app = FastAPI()
        self.requests = []

        @self.app.post("/nlip/")
        async def _nlip(request: Request):
            body = await request.json()
            self.requests.append(body)
            status, out = reply(body, self.requests)
            return JSONResponse(out, status_code=status)


def test_send_rejects_misdirected_stale_and_envelope_less_replies():
    def answer(body, requests):
        text = body["content"]
        rid = nlip_io.get_meta(body)["message_id"]
        if text == "misdirected":
            return 200, signed_reply(new_message("hi", "r", sender="h", in_reply_to="f" * 32))
        if text == "stale":  # the reply to the first request, sent again
            first = nlip_io.get_meta(requests[0])["message_id"]
            return 200, signed_reply(new_message("hi", "r", sender="h", in_reply_to=first,
                                                 parts={"answer": {"ok": 1}}))
        if text == "no meta":
            m = NLIP_Factory.create_text("hi")
            m.add_conversation_token("r")
            return 200, signed_reply(m)
        if text == "no in_reply_to":
            return 200, signed_reply(new_message("hi", "r", sender="h"))
        if text == "old error":  # the reference server's own 400 body
            return 400, {"detail": "it broke"}
        if text == "error without code":
            return 200, signed_reply(new_message("no", "r", sender="h", in_reply_to=rid,
                                                 parts={"error": {"reason": "old shape"}}))
        good = new_message("hi", "r", sender="h", in_reply_to=rid, parts={"answer": {"ok": 1}})
        if text == "unsigned":
            return 200, good.to_dict()
        if text == "by another agent":  # a genuine reply of another principal
            return 200, signed_reply(new_message("hi", "r", sender="echoer", in_reply_to=rid,
                                                 parts={"answer": {"ok": 1}}), "echoer")
        if text == "sender is another agent":
            return 200, signed_reply(new_message("hi", "r", sender="echoer", in_reply_to=rid,
                                                 parts={"answer": {"ok": 1}}))
        if text == "changed after signing":
            out = signed_reply(good)
            out["submessages"][1]["content"]["ok"] = 2
            return 200, out
        return 200, signed_reply(good)
    srv = _CannedServer(answer)

    async def run(url):
        first = await send(url, new_message("fine", "r"))
        assert get_part(first, "answer") == {"ok": 1}
        for text, words in (("misdirected", "misdirected or stale"), ("stale", "misdirected or stale"),
                            ("no meta", "no valid meta part"), ("no in_reply_to", "does not answer"),
                            ("unsigned", "not signed by h: no authentication token"),
                            ("by another agent", "signed by echoer, not by h"),
                            ("sender is another agent", "meta sender is 'echoer'"),
                            ("changed after signing", "does not verify with h's key")):
            with pytest.raises(NlipError) as e:
                await send(url, new_message(text, "r"))
            assert e.value.status == 200 and e.value.code is None and words in e.value.detail, text
        with pytest.raises(NlipError) as e:
            await send(url, new_message("old error", "r"))
        assert e.value.status == 400 and e.value.detail == "it broke" and e.value.code is None
        with pytest.raises(NlipError) as e:
            await send(url, new_message("error without code", "r"))
        assert e.value.detail == "old shape" and e.value.code is None and e.value.reply is not None
    with ThreadServer(srv.app) as s:
        asyncio.run(run(s.url))


# ---------------------------------------------------------------- profile 2: one error channel (G-01)

def test_every_failure_reply_is_an_nlip_error_message(log_dir):
    async def handler(msg):
        if get_text(msg) == "crash":
            raise RuntimeError("boom")
        return nlip_io.error_message("I do not do that.", get_release(msg), "nothing to do",
                                     code="unsupported")
    crash = new_message("crash", "r1")
    broken = new_message("broken", "r2").to_dict()
    del broken["subformat"]  # not an NLIP message, but its token and message_id can be read
    with TestClient(make_app(handler, "h")) as c:
        r = c.post("/nlip/", json=body(crash))
        assert r.status_code == 400  # the status stays; the body is an NLIP message
        assert get_part(r.json(), "error") == {"code": "internal", "message": "boom", "retryable": True}
        assert get_release(r.json()) == "r1"
        assert nlip_io.get_meta(r.json())["in_reply_to"] == nlip_io.get_meta(crash)["message_id"]
        assert check_message(r.json(), release="r1") == []
        r = c.post("/nlip/", json=broken)
        assert r.status_code == 422
        err = get_part(r.json(), "error")
        assert err["code"] == "bad_request" and err["message"].startswith("request is not an NLIP_Message")
        assert get_release(r.json()) == "r2"
        assert nlip_io.get_meta(r.json())["in_reply_to"] == nlip_io.get_meta(broken)["message_id"]
        r = c.post("/nlip/", content=b"not json", headers={"content-type": "application/json"})
        assert r.status_code == 422 and get_part(r.json(), "error")["message"] == "request body is not JSON"
        r = c.get("/nlip/")
        assert r.status_code == 405 and get_part(r.json(), "error")["code"] == "bad_request"
        r = c.post("/nlip/", json=body(new_message("hello", "r3")))
        assert r.status_code == 200 and get_part(r.json(), "error")["code"] == "unsupported"
    recs = read_trace(log_dir / "nlip_trace.jsonl")
    assert [x["response"]["error"] for x in recs] == ["internal", "bad_request", "bad_request",
                                                      "bad_request", "unsupported"]
    assert all("labels" in x["response"] and "detail" not in x["response"]["text"] for x in recs)
    # Every failure reply is signed by the agent, including those built by the middleware.
    assert all(x["response"].get("signer") == "h" and x["response"].get("verified") for x in recs
               if "signer" in x["response"])
    assert len([x for x in recs if "signer" in x["response"]]) == 5


def test_send_raises_for_an_error_part_at_any_status(log_dir):
    async def handler(msg):
        if get_text(msg) == "crash":
            raise RuntimeError("it broke")
        return nlip_io.error_message("No.", get_release(msg), "not today", code="unsupported")

    async def run(url):
        with pytest.raises(NlipError) as e:
            await send(url, new_message("please", "rel"))
        v = e.value
        assert (v.status, v.code, v.detail, v.retryable) == (200, "unsupported", "not today", False)
        assert str(v) == "HTTP 200: not today" and get_text(v.reply) == "No."
        with pytest.raises(NlipError) as e:
            await send(url, new_message("crash", "rel"))
        v = e.value
        assert (v.status, v.code, v.detail, v.retryable) == (400, "internal", "it broke", True)
        assert str(v) == "HTTP 400: it broke"  # as before profile 2 (verdict reasons quote it)
        broken = new_message("x", "rel").to_dict()
        del broken["subformat"]  # the reply still answers its message_id
        with pytest.raises(NlipError) as e:
            await send(url, broken)
        assert e.value.status == 422 and e.value.code == "bad_request"
        assert get_release(e.value.reply) == "rel"
    with ThreadServer(make_app(handler, "h")) as srv:
        asyncio.run(run(srv.url))


# ---------------------------------------------------------------- profile 2: route and null fields (G-10)

def test_post_nlip_without_slash_is_served_and_replies_have_no_null_fields(log_dir):
    with TestClient(make_app(echo_reply, "echoer")) as c:
        for path in ("/nlip", "/nlip/"):
            r = c.post(path, json=body(new_message("hi", "r", parts={"task": TASK}), "echoer"),
                       follow_redirects=False)
            assert r.status_code == 200, path
            assert get_part(r.json(), "echo") == TASK
            assert b"null" not in r.content and "messagetype" not in r.json()
            assert all("label" in sub or sub["format"] == "token" for sub in r.json()["submessages"])
            assert r.headers["content-length"] == str(len(r.content))
        r = c.post("/nlip", json={"format": "text"}, follow_redirects=False)
        assert r.status_code == 422 and b"null" not in r.content
    assert [x["path"] for x in read_trace(log_dir / "nlip_trace.jsonl")] == ["/nlip", "/nlip/", "/nlip"]


# ---------------------------------------------------------------- profile 2: exchange hooks (G-11)

def test_hooks_get_parsed_messages_status_timings_and_sizes(log_dir):
    got = []

    def hook(ex):
        got.append(ex)

    async def async_hook(ex):
        got.append(("async", ex.status))

    def broken_hook(ex):
        raise RuntimeError("hook bug")

    async def handler(msg):
        if get_text(msg) == "crash":
            raise RuntimeError("boom")
        return new_message("ok", get_release(msg))
    app = make_app(handler, "hooked", hooks=(broken_hook, hook, async_hook))
    req = new_message("hello", "r")
    with TestClient(app) as c:
        r = c.post("/nlip/", json=body(req, "hooked"))
        assert r.status_code == 200  # a failing hook does not break the exchange
        assert c.post("/nlip/", json=body(new_message("crash", "r"), "hooked")).status_code == 400
    ex, ex2 = got[0], got[2]
    assert got[1] == ("async", 200) and got[3] == ("async", 400)
    assert isinstance(ex.request, NLIP_Message) and isinstance(ex.response, NLIP_Message)
    assert nlip_io.get_meta(ex.request)["message_id"] == nlip_io.get_meta(req)["message_id"]
    assert ex.response.to_json().encode() == r.content  # the reply exactly as sent
    assert (ex.agent, ex.path, ex.method, ex.status) == ("hooked", "/nlip/", "POST", 200)
    assert ex.request_bytes == len(r.request.content) and ex.response_bytes == len(r.content)
    assert ex.started <= ex.finished and ex.ms >= 0
    assert ex2.status == 400 and get_part(ex2.response, "error")["code"] == "internal"
    assert (ex.request_auth.signer, ex.request_auth.valid) == ("harness", True)
    assert (ex2.response_auth.signer, ex2.response_auth.valid) == ("hooked", True)
    assert not (log_dir / "nlip_trace.jsonl").exists()  # the trace hook was not chosen


def test_trace_hook_reads_messages_not_bodies(log_dir, monkeypatch):
    # The trace line of a message exchange is built from the parsed messages.
    monkeypatch.setattr(nlip_io, "_parse_json", lambda body: pytest.fail("re-parsed a body"))
    with TestClient(make_app(echo_reply, "echoer")) as c:
        assert c.post("/nlip/", json=body(new_message("hello", "r"), "echoer")).status_code == 200
    monkeypatch.undo()
    rec = read_trace(log_dir / "nlip_trace.jsonl")[0]
    assert rec["request_problems"] == [] and rec["response_problems"] == []


# ---------------------------------------------------------------- store

def test_store_basics_and_copies():
    s = Store()
    assert s.get("r") is None and s.releases() == []
    s.put("r", {"a": {"b": 1}})
    got = s.get("r")
    got["a"]["b"] = 2
    assert s.get("r") == {"a": {"b": 1}}  # get returns a copy
    assert s.update("r", c=3) == {"a": {"b": 1}, "c": 3}
    assert s.update("new", x=1) == {"x": 1}
    assert s.releases() == ["r", "new"] and "new" in s and len(s) == 2
    s.settings["mode"] = "honest"
    assert s.settings == {"mode": "honest"}
    with pytest.raises(TypeError):
        s.put("r", [1])


def test_store_is_thread_safe():
    s = Store()

    def work(i):
        for j in range(200):
            s.update("r%d" % (j % 5), **{"k%d_%d" % (i, j): j})
    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(len(s.get(r)) for r in s.releases()) == 8 * 200
