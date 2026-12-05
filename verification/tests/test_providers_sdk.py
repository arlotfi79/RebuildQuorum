"""The provider adapters against the real SDK classes, offline (D-047).

Each test builds the SDK's own client on an HTTP transport that never leaves the process: it
records the request the SDK would have sent and answers with a canned response. So these
tests show that the SDKs accept the requests this project builds (parameter names, batch
calls, upload format) and that the adapters read what the SDKs hand back. They do not show
that the providers accept them: the canned responses follow the providers' documentation and
the SDKs' own types, and the first real answer comes from the pilot.

Skipped where the SDKs are not installed (requirements-live.txt). The Docker image has them,
so ``make docker-test`` runs these tests.
"""
import json

import pytest

httpx = pytest.importorskip("httpx")

from common import providers  # noqa: E402
from test_providers import ANTHROPIC_MESSAGE, GEMINI_RESPONSE, OPENAI_RESPONSE, SETTINGS  # noqa: E402

KEY = "offline-test-not-a-key"
HOST = "http://offline.invalid"


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "RQ_MODELS_FILE"):
        monkeypatch.delenv(k, raising=False)


def offline(routes, lib=httpx):
    """An HTTP client of ``lib`` (httpx, or the httpx2 the Anthropic SDK uses) that answers from
    ``routes`` ({(method, path): JSON or a Response}) and a list of the requests it saw as
    (method, path, JSON body or raw bytes)."""
    seen = []

    def handler(request):
        raw = request.read()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw
        seen.append((request.method, request.url.path, body))
        reply = routes.get((request.method, request.url.path))
        if reply is None:
            return lib.Response(404, json={"error": {"type": "not_found_error", "message": "no route for %s %s"
                                                     % (request.method, request.url.path)}})
        return reply if isinstance(reply, lib.Response) else lib.Response(200, json=reply)
    return lib.Client(transport=lib.MockTransport(handler)), seen


def test_anthropic_sdk():
    anthropic = pytest.importorskip("anthropic")
    try:
        import httpx2 as lib  # the HTTP library of recent Anthropic SDKs
    except ImportError:
        lib = httpx
    batch = {"id": "msgbatch_1", "type": "message_batch", "processing_status": "in_progress",
             "request_counts": {"processing": 2, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0},
             "created_at": "2026-11-29T00:00:00Z", "expires_at": "2026-11-30T00:00:00Z", "ended_at": None,
             "archived_at": None, "cancel_initiated_at": None, "results_url": None}
    ended = dict(batch, processing_status="ended", ended_at="2026-11-29T00:10:00Z",
                 results_url=HOST + "/v1/messages/batches/msgbatch_1/results")
    lines = "\n".join(json.dumps(x) for x in [
        {"custom_id": "k1", "result": {"type": "succeeded", "message": ANTHROPIC_MESSAGE}},
        {"custom_id": "k2", "result": {"type": "errored", "error": {"type": "error", "error": {
            "type": "invalid_request_error", "message": "bad"}}}},
        {"custom_id": "k3", "result": {"type": "expired"}}]) + "\n"
    routes = {("POST", "/v1/messages"): ANTHROPIC_MESSAGE,
              ("POST", "/v1/messages/batches"): batch,
              ("GET", "/v1/messages/batches/msgbatch_1"): batch,
              ("GET", "/v1/messages/batches/msgbatch_1/results"): lib.Response(
                  200, content=lines.encode(), headers={"content-type": "application/x-jsonl"})}
    http, seen = offline(routes, lib)
    a = providers.adapter("anthropic", anthropic.Anthropic(api_key=KEY, base_url=HOST, http_client=http,
                                                           max_retries=0))
    body = providers.build("anthropic", "claude-fable-5-2", "sys", "usr",
                           dict(SETTINGS, effort="medium", thinking="between_tools"), "1h")
    r = a.call(body)
    assert r["text"] == "{\"a\": 1}" and r["usage"]["cache_write_tokens"] == 900
    assert r["usage"]["cache_write_ttl"] == "1h" and r["usage"]["input_tokens"] == 912
    method, path, sent = seen[-1]
    assert (method, path) == ("POST", "/v1/messages")
    assert sent == body  # the SDK sends exactly what was built: no temperature, no extra field

    plain = providers.build("anthropic", "claude-sonnet-5-5", "sys", "usr", SETTINGS)
    assert a.submit([("k1", body), ("k2", plain)]) == "msgbatch_1"
    assert seen[-1] == ("POST", "/v1/messages/batches", {"requests": [{"custom_id": "k1", "params": body},
                                                                      {"custom_id": "k2", "params": plain}]})
    assert a.status("msgbatch_1")["state"] == "running"
    routes[("GET", "/v1/messages/batches/msgbatch_1")] = ended
    st = a.status("msgbatch_1")
    assert st["state"] == "ended" and "ended" in st["detail"]
    got = {k: (p, f) for k, p, f in a.results("msgbatch_1")}
    assert got["k1"][0]["text"] == "{\"a\": 1}" and got["k1"][0]["stop"] == "end"
    assert got["k2"][1] == {"type": "invalid_request_error", "message": "bad", "retry": False}
    assert got["k3"][1]["type"] == "expired" and got["k3"][1]["retry"] is True


def test_openai_sdk():
    openai = pytest.importorskip("openai")
    batch = {"id": "batch_1", "object": "batch", "endpoint": "/v1/responses", "input_file_id": "file_in",
             "completion_window": "24h", "status": "validating", "created_at": 1}
    done = dict(batch, status="completed", output_file_id="file_out", error_file_id="file_err",
                request_counts={"total": 3, "completed": 2, "failed": 1})
    out = "\n".join(json.dumps(x) for x in [
        {"id": "r1", "custom_id": "k1", "response": {"status_code": 200, "request_id": "q", "body": OPENAI_RESPONSE},
         "error": None},
        {"id": "r2", "custom_id": "k2", "response": {"status_code": 400, "request_id": "q", "body": {
            "error": {"code": "invalid_value", "message": "no", "type": "invalid_request_error"}}}, "error": None}])
    err = json.dumps({"id": "r3", "custom_id": "k3", "response": None,
                      "error": {"code": "batch_expired", "message": "late"}})
    routes = {("POST", "/v1/responses"): OPENAI_RESPONSE,
              ("POST", "/v1/files"): {"id": "file_in", "object": "file", "bytes": 1, "created_at": 1,
                                      "filename": "rebuild-quorum-batch.jsonl", "purpose": "batch"},
              ("POST", "/v1/batches"): batch,
              ("GET", "/v1/batches/batch_1"): batch,
              ("GET", "/v1/files/file_out/content"): httpx.Response(200, content=out.encode()),
              ("GET", "/v1/files/file_err/content"): httpx.Response(200, content=err.encode())}
    http, seen = offline(routes)
    a = providers.adapter("openai", openai.OpenAI(api_key=KEY, base_url=HOST + "/v1", http_client=http,
                                                  max_retries=0))
    body = providers.build("openai", "openai/gpt-6.2-sol", "sys", "usr", SETTINGS, "30m")
    r = a.call(body)
    assert r["text"] == "hello" and r["usage"]["cache_read_tokens"] == 1200 and r["usage"]["reasoning_tokens"] == 250
    assert seen[-1] == ("POST", "/v1/responses", body)

    plain = providers.build("openai", "openai/gpt-6.2-sol", "sys", "usr", SETTINGS)
    assert a.submit([("k1", body), ("k2", plain)]) == "batch_1"
    upload = seen[-2]
    assert upload[:2] == ("POST", "/v1/files")
    for k, b in (("k1", body), ("k2", plain)):  # the JSONL lines are inside the multipart upload
        line = json.dumps({"custom_id": k, "method": "POST", "url": "/v1/responses", "body": b}).encode()
        assert line in upload[2]
    assert b'name="purpose"' in upload[2] and b"batch" in upload[2]
    assert seen[-1] == ("POST", "/v1/batches", {"input_file_id": "file_in", "endpoint": "/v1/responses",
                                                "completion_window": "24h"})
    assert a.status("batch_1")["state"] == "running"
    routes[("GET", "/v1/batches/batch_1")] = done
    assert a.status("batch_1")["state"] == "ended"
    got = {k: (p, f) for k, p, f in a.results("batch_1")}
    assert got["k1"][0]["text"] == "hello" and got["k1"][1] is None
    assert got["k2"][1] == {"type": "invalid_value", "message": "no", "retry": False}
    assert got["k3"][1]["type"] == "batch_expired" and got["k3"][1]["retry"] is True


def thinking(generation_config: dict):
    """(output limit, thinking level) of a Gemini request as the SDK sent it. The SDK writes
    the keys of the nested thinking config as its own types name them (``thinking_level``),
    for every caller; both spellings are read here."""
    assert set(generation_config) == {"maxOutputTokens", "thinkingConfig"}
    tc = generation_config["thinkingConfig"]
    assert len(tc) == 1
    return generation_config["maxOutputTokens"], tc.get("thinkingLevel", tc.get("thinking_level"))


def test_gemini_sdk():
    genai = pytest.importorskip("google.genai")
    from google.genai import types
    model = "/v1beta/models/gemini-4-hydrogen"
    pending = {"name": "batches/b1", "metadata": {"state": "BATCH_STATE_PENDING",
                                                  "model": "models/gemini-4-hydrogen",
                                                  "displayName": "rebuild-quorum"}}
    done = {"name": "batches/b1", "done": True, "metadata": {
        "state": "BATCH_STATE_SUCCEEDED", "model": "models/gemini-4-hydrogen", "output": {
            "inlinedResponses": {"inlinedResponses": [
                {"response": GEMINI_RESPONSE, "metadata": {"key": "k1"}},
                {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "bad"}, "metadata": {"key": "k2"}}]}}}}
    routes = {("POST", model + ":generateContent"): GEMINI_RESPONSE,
              ("POST", model + ":batchGenerateContent"): pending,
              ("GET", "/v1beta/batches/b1"): pending}
    http, seen = offline(routes)
    client = genai.Client(api_key=KEY, http_options=types.HttpOptions(base_url=HOST, api_version="v1beta",
                                                                      httpx_client=http))
    a = providers.adapter("gemini", client)
    body = providers.build("gemini", "gemini/gemini-4-hydrogen", "sys", "usr", SETTINGS)
    r = a.call(body)
    assert r["text"] == "answer" and r["stop"] == "end"
    assert r["usage"] == {"input_tokens": 5000, "output_tokens": 250, "cache_read_tokens": 4096,
                          "cache_write_tokens": 0, "cache_write_ttl": None, "reasoning_tokens": 200}
    method, path, sent = seen[-1]
    assert (method, path) == ("POST", model + ":generateContent")
    assert sent["contents"] == [{"role": "user", "parts": [{"text": "usr"}]}]
    assert sent["systemInstruction"]["parts"] == [{"text": "sys"}]
    assert thinking(sent["generationConfig"]) == (8192, "LOW")

    assert a.submit([("k1", body), ("k2", body)]) == "batches/b1"
    method, path, sent = seen[-1]
    assert (method, path) == ("POST", model + ":batchGenerateContent")
    reqs = sent["batch"]["inputConfig"]["requests"]["requests"]
    assert [x["metadata"] for x in reqs] == [{"key": "k1"}, {"key": "k2"}]
    for x in reqs:
        assert x["request"]["contents"] == [{"role": "user", "parts": [{"text": "usr"}]}]
        assert x["request"]["systemInstruction"]["parts"] == [{"text": "sys"}]
        assert thinking(x["request"]["generationConfig"]) == (8192, "LOW")
    assert a.status("batches/b1")["state"] == "running"
    routes[("GET", "/v1beta/batches/b1")] = done
    st = a.status("batches/b1")
    assert st == {"state": "ended", "detail": "JOB_STATE_SUCCEEDED"}
    got = {k: (p, f) for k, p, f in a.results("batches/b1", ["k1", "k2"])}
    assert got["k1"][0]["text"] == "answer" and got["k1"][0]["usage"]["cache_read_tokens"] == 4096
    # the SDK's error type keeps the code and the message, not the status word
    assert got["k2"][1] == {"type": "400", "message": "bad", "retry": False}
