"""Phase 0 fact check of the build brief, section 5 against the installed nlip_sdk / nlip_server 0.1.3.

One test per section-5 bullet, plus extra probes for facts later phases rely on,
plus a real-HTTP echo round trip. No model-provider calls are made here.
"""
import asyncio
import importlib.metadata as md
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from nlip_sdk.nlip import (
    AllowedFormats,
    NLIP_Factory,
    NLIP_Message,
    NLIP_SubMessage,
    ReservedTokens,
)
from nlip_server.server import NLIP_Session, SafeApplication, setup_server


# ---------------------------------------------------------------- helpers

class _App(SafeApplication):
    """Test application. `handler(app, msg)` may be sync or async."""

    def __init__(self, handler):
        self.handler = handler
        self.sessions_created = []

    def create_session(self):
        s = _Session(self)
        self.sessions_created.append(s)
        return s


class _Session(NLIP_Session):
    def __init__(self, app):
        self.app = app

    def execute(self, msg):
        return self.app.handler(self.app, msg)


def make_app(handler):
    application = _App(handler)
    return application, setup_server(application)


def echo_handler(_app, msg):
    return msg


def post(client, msg):
    body = msg.to_dict() if isinstance(msg, NLIP_Message) else msg
    return client.post("/nlip/", json=body)


def conv_sub(token, subformat="conversation"):
    return NLIP_SubMessage(format=AllowedFormats.token, subformat=subformat, content=token)


# ---------------------------------------------------------------- section 5 bullets

def test_install_packages_present_at_pinned_versions():
    assert md.version("nlip_sdk") == "0.1.3"
    assert md.version("nlip_server") == "0.1.3"


def test_imports_work():
    # Imports at module top already succeeded; check the names are what we expect.
    assert AllowedFormats.text.value == "text"
    assert ReservedTokens.conv.value == "conversation"
    assert callable(setup_server)
    assert issubclass(SafeApplication, object) and hasattr(NLIP_Session, "execute")


def test_setup_server_returns_fastapi_app_accepting_middleware():
    _, app = make_app(echo_handler)
    assert isinstance(app, FastAPI)
    # (app.routes holds opaque router wrappers in this FastAPI version; use the OpenAPI paths.)
    paths = set(app.openapi()["paths"])
    assert {"/nlip/", "/health", "/nlip/upload/"} <= paths
    # Middleware can be added (before the app starts serving).
    app.add_middleware(_PassThrough)


def test_message_endpoint_is_post_nlip_with_trailing_slash_and_health_exists():
    _, app = make_app(echo_handler)
    with TestClient(app) as c:
        assert c.get("/health").json() == {"status": "healthy"}
        assert c.get("/health/live").json() == {"status": "alive"}
        assert c.get("/health/ready").json() == {"status": "ready"}
        r = post(c, NLIP_Factory.create_text("hi"))
        assert r.status_code == 200
        assert NLIP_Message(**r.json()).content == "hi"
        # Without the trailing slash FastAPI redirects (307), it does not serve directly.
        r2 = c.post("/nlip", json=NLIP_Factory.create_text("hi").to_dict(), follow_redirects=False)
        assert r2.status_code == 307
        assert r2.headers["location"].endswith("/nlip/")
        # GET on the message route is not allowed.
        assert c.get("/nlip/").status_code == 405


def test_field_names_are_lowercase_exact():
    assert set(NLIP_Message.model_fields) == {
        "messagetype", "format", "subformat", "content", "label", "submessages"}
    _, app = make_app(echo_handler)
    with TestClient(app) as c:
        # Capitalised keys are not accepted as aliases: required fields are missing -> 422.
        r = c.post("/nlip/", json={"Format": "text", "SubFormat": "english", "Content": "x"})
        assert r.status_code == 422
        # Lowercase works.
        r = c.post("/nlip/", json={"format": "text", "subformat": "english", "content": "x"})
        assert r.status_code == 200


def test_content_is_str_or_dict_and_list_is_rejected():
    assert NLIP_Message(format="structured", subformat="JSON", content={"a": [1, 2]}).content == {"a": [1, 2]}
    with pytest.raises(ValidationError):
        NLIP_Message(format="structured", subformat="JSON", content=[1, 2])
    with pytest.raises(ValidationError):
        NLIP_SubMessage(format="structured", subformat="JSON", content=[1, 2])
    # Nested lists inside a dict are fine: wrap lists in a dict.
    _, app = make_app(echo_handler)
    with TestClient(app) as c:
        r = c.post("/nlip/", json={"format": "structured", "subformat": "JSON", "content": [1]})
        assert r.status_code == 422


def test_factory_create_text_add_json_and_to_dict():
    msg = NLIP_Factory.create_text("hello")
    msg.add_json({"k": [1, 2]}, label="x")
    d = msg.to_dict()
    assert d == {
        "format": "text", "subformat": "english", "content": "hello",
        "submessages": [{"format": "structured", "subformat": "JSON",
                         "content": {"k": [1, 2]}, "label": "x"}],
    }  # None fields (messagetype, label) are omitted
    assert json.loads(msg.to_json()) == d
    assert NLIP_Message(**d) == msg


def test_find_labeled_submessage_raises_typeerror_without_submessages():
    msg = NLIP_Factory.create_text("hello")
    assert msg.submessages is None
    with pytest.raises(TypeError):
        msg.find_labeled_submessage("task")
    # With submessages it works, is case-insensitive, and returns None when absent.
    msg.add_json({"a": 1}, label="Task")
    assert msg.find_labeled_submessage("task").content == {"a": 1}
    assert msg.find_labeled_submessage("other") is None
    assert msg.find_labeled_submessage(None) is None


def test_add_token_with_nonreserved_type_raises():
    msg = NLIP_Factory.create_text("hello")
    with pytest.raises(TypeError):
        msg.add_token("abc", "mytoken")
    # Building the submessage directly works.
    msg.add_submessage(NLIP_SubMessage(format=AllowedFormats.token, subformat="mytoken", content="abc"))
    assert msg.submessages[0].subformat == "mytoken"
    # Reserved types do not hit the broken line.
    m2 = NLIP_Factory.create_text("hello")
    m2.add_token("tok", "conversation")
    assert m2.extract_conversation_token() == "tok"
    # Extra detail: add_token passes `label` positionally into force_change for conv tokens
    # (label is dropped and a truthy label acts as force_change).
    m3 = NLIP_Factory.create_text("hello")
    m3.add_token("tok", "conversation", label="L")
    assert m3.submessages[0].label is None


@pytest.mark.parametrize("is_async", [False, True])
def test_execute_may_be_sync_or_async(is_async):
    if is_async:
        async def handler(_a, msg):
            await asyncio.sleep(0)
            return NLIP_Factory.create_text("async-ok")
    else:
        def handler(_a, msg):
            return NLIP_Factory.create_text("sync-ok")
    _, app = make_app(handler)
    with TestClient(app) as c:
        r = post(c, NLIP_Factory.create_text("x"))
    assert r.status_code == 200
    assert r.json()["content"] == ("async-ok" if is_async else "sync-ok")


def test_new_session_object_for_every_request_and_removed_afterwards():
    application, app = make_app(echo_handler)
    with TestClient(app) as c:
        for _ in range(5):
            assert post(c, NLIP_Factory.create_text("x")).status_code == 200
        assert len(application.sessions_created) == 5
        assert len({id(s) for s in application.sessions_created}) == 5
        # Session list does not grow: each is removed after the response.
        assert application.session_list == []
        # State kept on the session does not persist; app-level state does.
        application.sessions_created[0].marker = 1
        assert not hasattr(application.sessions_created[1], "marker")


def test_conversation_token_echoed_only_with_exact_subformat_conversation():
    _, app = make_app(lambda _a, msg: NLIP_Factory.create_text("reply"))
    with TestClient(app) as c:
        m = NLIP_Factory.create_text("q")
        m.add_submessage(conv_sub("T1"))
        body = c.post("/nlip/", json=m.to_dict()).json()
        assert NLIP_Message(**body).extract_conversation_token() == "T1"
        # Server responses include null fields (not exclude_none like to_dict()).
        assert body["messagetype"] is None

        # Prefixed subformat: not found, so not echoed.
        m = NLIP_Factory.create_text("q")
        m.add_submessage(conv_sub("T2", subformat="conversation_abc"))
        body = c.post("/nlip/", json=m.to_dict()).json()
        assert NLIP_Message(**body).extract_conversation_token() is None
        assert body.get("submessages") is None

        # Comparison is case-insensitive (the build brief says "exactly"; actual is exact up to case).
        m = NLIP_Factory.create_text("q")
        m.add_submessage(conv_sub("T3", subformat="Conversation"))
        body = c.post("/nlip/", json=m.to_dict()).json()
        assert NLIP_Message(**body).extract_conversation_token() == "T3"

        # Token carried as a top-level message (format token, subformat conversation) is also found.
        top = NLIP_Factory.create_token("T4", "conversation")
        body = c.post("/nlip/", json=top.to_dict()).json()
        assert NLIP_Message(**body).extract_conversation_token() == "T4"

        # No token sent, none set on the session: nothing added.
        body = post(c, NLIP_Factory.create_text("q")).json()
        assert NLIP_Message(**body).extract_conversation_token() is None


def test_conversation_token_overrides_a_different_token_on_the_response():
    def handler(_a, msg):
        rsp = NLIP_Factory.create_text("reply")
        rsp.add_submessage(conv_sub("SERVER-TOKEN"))
        return rsp
    _, app = make_app(handler)
    with TestClient(app) as c:
        m = NLIP_Factory.create_text("q")
        m.add_submessage(conv_sub("CLIENT-TOKEN"))
        rsp = NLIP_Message(**c.post("/nlip/", json=m.to_dict()).json())
        # Caller's token wins (force overwrite) and there is still only one token.
        assert rsp.extract_conversation_token() == "CLIENT-TOKEN"
        assert len(rsp.extract_field_list("token", "conversation")) == 1
        # Without a request token the response's own token is kept.
        rsp = NLIP_Message(**post(c, NLIP_Factory.create_text("q")).json())
        assert rsp.extract_conversation_token() == "SERVER-TOKEN"


def test_execute_exception_becomes_http_400_with_detail_string():
    def handler(_a, msg):
        raise RuntimeError("boom")
    application, app = make_app(handler)
    with TestClient(app) as c:
        r = post(c, NLIP_Factory.create_text("x"))
        assert r.status_code == 400
        assert r.json() == {"detail": "boom"}
        # None return also becomes 400 (AttributeError inside correlated_execute).
        application.handler = lambda _a, msg: None
        r = post(c, NLIP_Factory.create_text("x"))
        assert r.status_code == 400
        assert set(r.json()) == {"detail"} and isinstance(r.json()["detail"], str)
        # Session list is still cleaned up after a failure.
        assert application.session_list == []
        # An async execute that raises behaves the same way.
        async def ahandler(_a, msg):
            raise ValueError("async boom")
        application.handler = ahandler
        r = post(c, NLIP_Factory.create_text("x"))
        assert (r.status_code, r.json()) == (400, {"detail": "async boom"})


def test_no_authentication_and_no_rate_limiting():
    _, app = make_app(echo_handler)
    assert app.user_middleware == []  # no auth or rate-limit middleware installed
    with TestClient(app) as c:
        codes = {post(c, NLIP_Factory.create_text(str(i))).status_code for i in range(300)}
        assert codes == {200}  # no 401/403/429 without any credentials, 300 rapid calls
        # An authorization token is not required, and one that is supplied is ignored by the server.
        m = NLIP_Factory.create_text("x")
        m.add_authentication_token("whatever")
        assert post(c, m).status_code == 200


# ---------------------------------------------------------------- extra probes needed by later phases

def test_control_message_is_passed_to_execute_like_any_other():
    seen = []

    def handler(_a, msg):
        seen.append((msg.messagetype, msg.is_control_msg()))
        return NLIP_Factory.create_text("handled")
    _, app = make_app(handler)
    with TestClient(app) as c:
        r = post(c, NLIP_Factory.create_control("stop"))
        assert r.status_code == 200
        # Case-insensitive control detection.
        r = c.post("/nlip/", json={"messagetype": "CONTROL", "format": "text",
                                   "subformat": "english", "content": "x"})
        assert r.status_code == 200
    assert seen == [("control", True), ("CONTROL", True)]


def test_concurrent_requests_with_async_execute_overlap():
    async def handler(_a, msg):
        await asyncio.sleep(0.5)
        return NLIP_Factory.create_text("done")
    _, app = make_app(handler)
    with TestClient(app) as c:
        results = []

        def go():
            results.append(post(c, NLIP_Factory.create_text("x")).status_code)
        t0 = time.monotonic()
        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        elapsed = time.monotonic() - t0
    assert results == [200, 200]
    assert elapsed < 0.9, elapsed  # sequential handling would take >= 1.0 s


def test_sync_execute_blocks_the_event_loop():
    # A sync execute is called directly on the event loop (no threadpool), so two overlapping
    # requests that each time.sleep(0.4) are serialised. Use async def + await for concurrency.
    def handler(_a, msg):
        time.sleep(0.4)
        return NLIP_Factory.create_text("done")
    _, app = make_app(handler)
    with TestClient(app) as c:
        def go():
            post(c, NLIP_Factory.create_text("x"))
        t0 = time.monotonic()
        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert time.monotonic() - t0 >= 0.75


def test_invalid_body_and_unknown_keys():
    _, app = make_app(echo_handler)
    with TestClient(app) as c:
        # Unknown keys (top level and in submessages) are silently ignored and dropped.
        body = {"format": "text", "subformat": "english", "content": "x", "bogus": 1,
                "submessages": [{"format": "text", "subformat": "english", "content": "y", "bogus": 2}]}
        r = c.post("/nlip/", json=body)
        assert r.status_code == 200
        assert "bogus" not in r.json()
        assert "bogus" not in r.json()["submessages"][0]
        # Invalid bodies -> 422 with FastAPI's list-style detail.
        for bad in ({}, {"format": "text"}, {"format": "text", "subformat": "e", "content": 5},
                    {"format": "text", "subformat": "e", "content": "x",
                     "submessages": [{"format": "nonsense", "subformat": "e", "content": "x"}]}):
            r = c.post("/nlip/", json=bad)
            assert r.status_code == 422, bad
            assert isinstance(r.json()["detail"], list)
        r = c.post("/nlip/", content=b"not json", headers={"content-type": "application/json"})
        assert r.status_code == 422
        # Top-level format is a free string, submessage format is the enum.
        assert c.post("/nlip/", json={"format": "weird", "subformat": "e", "content": "x"}).status_code == 200


def test_extract_helpers_behaviour():
    msg = NLIP_Factory.create_text("a")
    msg.add_text("b")
    msg.add_text("fr", language="french")
    assert msg.extract_text() == "a b"            # english only by default
    assert msg.extract_text(language=None) == "a b fr"
    assert NLIP_Factory.create_json({"a": 1}).extract_text() is None
    # extract_field is top level only, extract_field_list includes submessages.
    msg.add_json({"k": 1}, label="r")
    assert msg.extract_field("structured") is None
    assert msg.extract_field_list("structured") == [{"k": 1}]
    # extract_conversation_token ignores the label argument.
    msg.add_conversation_token("T")
    assert msg.extract_conversation_token(label="whatever") == "T"


def test_app_level_state_is_shared_and_async_create_session_is_awaited():
    class A(SafeApplication):
        def __init__(self):
            self.counter = 0

        async def create_session(self):
            return S(self)

    class S(NLIP_Session):
        def __init__(self, app):
            self.app = app

        async def execute(self, msg):
            self.app.counter += 1
            return NLIP_Factory.create_text(str(self.app.counter))
    a = A()
    with TestClient(setup_server(a)) as c:
        assert [post(c, NLIP_Factory.create_text("x")).json()["content"] for _ in range(3)] == ["1", "2", "3"]


def test_lifespan_is_required_for_requests():
    # Without entering the TestClient context (no lifespan) app.state.client_app is missing.
    _, app = make_app(echo_handler)
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/nlip/", json=NLIP_Factory.create_text("x").to_dict()).status_code == 500


class _PassThrough:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)


def test_http_middleware_can_log_request_and_response_bodies():
    _, app = make_app(echo_handler)
    log = []

    @app.middleware("http")
    async def logger(request, call_next):
        req_body = await request.body()
        response = await call_next(request)
        chunks = [chunk async for chunk in response.body_iterator]
        body = b"".join(chunks)
        log.append((request.url.path, response.status_code, req_body, body))
        from starlette.responses import Response
        return Response(content=body, status_code=response.status_code,
                        headers=dict(response.headers), media_type=response.media_type)

    with TestClient(app) as c:
        r = post(c, NLIP_Factory.create_text("logged"))
        assert r.status_code == 200 and r.json()["content"] == "logged"
    path, status, req_body, rsp_body = log[0]
    assert path == "/nlip/" and status == 200
    assert json.loads(req_body)["content"] == "logged"
    assert json.loads(rsp_body)["content"] == "logged"


def test_many_sequential_requests_do_not_leak_sessions():
    application, app = make_app(echo_handler)
    with TestClient(app) as c:
        for i in range(400):
            assert post(c, NLIP_Factory.create_text(str(i))).status_code == 200
        assert application.session_list == []
        failing = lambda _a, msg: (_ for _ in ()).throw(RuntimeError("x"))  # noqa: E731
        application.handler = failing
        for _ in range(50):
            assert post(c, NLIP_Factory.create_text("x")).status_code == 400
        assert application.session_list == []


# ---------------------------------------------------------------- real HTTP echo round trip

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_echo_round_trip_over_real_http():
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "nlip_server.echo:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            assert proc.poll() is None, "uvicorn exited early"
            assert time.monotonic() < deadline, "server did not become healthy"
            time.sleep(0.1)

        msg = NLIP_Factory.create_text("Please rebuild and compare tinylib 1.2.0")
        msg.add_json({"release": "tinylib-1.2.0", "files": {"n": 3}}, label="task")
        msg.add_conversation_token("tinylib-1.2.0")
        req = urllib.request.Request(
            base + "/nlip/", data=json.dumps(msg.to_dict()).encode(),
            headers={"content-type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200
            payload = json.loads(r.read())
        # NOTE: the server serialises with None fields included ("label": null,
        # "messagetype": null), unlike msg.to_dict(); compare as models, not as dicts.
        assert payload["messagetype"] is None and payload["submessages"][1]["label"] is None
        assert NLIP_Message(**payload) == msg
        back = NLIP_Message(**payload)
        assert back.content == msg.content
        assert back.find_labeled_submessage("task").content == {"release": "tinylib-1.2.0", "files": {"n": 3}}
        assert back.extract_conversation_token() == "tinylib-1.2.0"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
