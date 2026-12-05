"""Provider adapters without the SDKs (common.providers, D-047): the request each provider
gets, how its response is read, and the batch calls, against stand-in clients. The same
adapters against the real SDK classes are in test_providers_sdk.py."""
import json
from types import SimpleNamespace as NS

import pytest
import yaml

from common import config, providers

SETTINGS = {"effort": "low", "max_tokens": 8192}


@pytest.fixture(autouse=True)
def production_models(monkeypatch):
    monkeypatch.delenv("RQ_MODELS_FILE", raising=False)


# ---- configuration

def test_bare_model_and_provider():
    assert providers.bare_model("openai/gpt-6.2-sol") == "gpt-6.2-sol"
    assert providers.bare_model("gemini/gemini-4-hydrogen") == "gemini-4-hydrogen"
    assert providers.bare_model("claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert providers.bare_model("someone/else") == "someone/else"
    assert providers.provider_for("rebuilder_a", "claude-sonnet-5-5") == "anthropic"
    assert providers.provider_for("rebuilder_b", "openai/gpt-6.2-sol") == "openai"
    assert providers.provider_for("rebuilder_c", "gemini/gemini-4-hydrogen") == "gemini"
    # a quorum model fixed by a variant is found by its name, not by the agent's entry
    assert providers.provider_for("quorum", "claude-opus-5-5") == "anthropic"
    assert providers.provider_for("rebuilder_b", "gemini/other") == "gemini"


def test_settings_for(tmp_path, monkeypatch):
    assert providers.settings_for("quorum") == {"effort": "medium", "max_tokens": 8192}
    assert providers.settings_for("rebuilder_c") == SETTINGS
    f = tmp_path / "m.yaml"
    f.write_text(yaml.safe_dump({"agents": {"a": {"model": "m", "effort": "HIGH", "max_tokens": 100,
                                                  "thinking": "between_tools"},
                                            "b": {"model": "m", "effort": "lots"}, "c": {"model": "m"}}}))
    monkeypatch.setenv("RQ_MODELS_FILE", str(f))
    assert providers.settings_for("a") == {"effort": "high", "max_tokens": 100, "thinking": "between_tools"}
    assert providers.settings_for("c") == providers.DEFAULT_SETTINGS
    with pytest.raises(ValueError, match="effort"):
        providers.settings_for("b")


def test_cache_config(tmp_path, monkeypatch):
    assert providers.cache_config("anthropic") == {"enabled": True, "ttl": "1h", "sync_ttl": "5m", "min_tokens": 512}
    assert providers.cache_config("openai")["min_tokens"] == 1024
    assert providers.cache_config("gemini") == {"enabled": True, "ttl": None, "sync_ttl": None, "min_tokens": 4096}
    f = tmp_path / "m.yaml"
    f.write_text(yaml.safe_dump({"caching": {"anthropic": {"ttl": "5m", "min_tokens": 2000},
                                             "openai": {"enabled": False}}}))
    monkeypatch.setenv("RQ_MODELS_FILE", str(f))
    assert providers.cache_config("anthropic")["ttl"] == "5m"
    assert providers.cache_config("anthropic")["min_tokens"] == 2000
    assert providers.cache_config("openai")["enabled"] is False
    f.write_text(yaml.safe_dump({"caching": {"enabled": False}}))
    assert providers.cache_config("anthropic")["enabled"] is False


# ---- requests

def test_build_anthropic():
    body = providers.build("anthropic", "claude-sonnet-5-5", "sys", "usr", SETTINGS)
    assert body == {"model": "claude-sonnet-5-5", "max_tokens": 8192, "system": "sys",
                    "messages": [{"role": "user", "content": "usr"}], "output_config": {"effort": "low"}}
    cached = providers.build("anthropic", "claude-fable-5-2", "sys", "usr",
                             dict(SETTINGS, effort="medium", thinking="between_tools"), "1h")
    assert cached["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert cached["thinking"] == {"type": "between_tools"} and cached["output_config"] == {"effort": "medium"}


def test_build_openai():
    body = providers.build("openai", "openai/gpt-6.2-sol", "sys", "usr", SETTINGS)
    assert body == {"model": "gpt-6.2-sol", "instructions": "sys", "input": "usr", "max_output_tokens": 8192,
                    "reasoning": {"effort": "low"}, "prompt_cache_options": {"mode": "explicit"}}
    assert providers.build("openai", "openai/gpt-6.2-sol", "s", "u", SETTINGS, "30m")["prompt_cache_options"] == \
        {"mode": "implicit", "ttl": "30m"}


def test_build_gemini():
    body = providers.build("gemini", "gemini/gemini-4-hydrogen", "sys", "usr", SETTINGS)
    assert body == {"model": "gemini-4-hydrogen",
                    "contents": [{"role": "user", "parts": [{"text": "usr"}]}],
                    "config": {"system_instruction": {"parts": [{"text": "sys"}]}, "max_output_tokens": 8192,
                               "thinking_config": {"thinking_level": "LOW"}}}
    top = providers.build("gemini", "gemini/gemini-4-hydrogen", "sys", "usr", {"effort": "max", "max_tokens": 9})
    assert top["config"]["thinking_config"] == {"thinking_level": "XHIGH"}


@pytest.mark.parametrize("provider,model", [("anthropic", "claude-sonnet-5-5"), ("openai", "openai/gpt-6.2-sol"),
                                            ("gemini", "gemini/gemini-4-hydrogen")])
def test_no_sampling_parameter_is_ever_sent(provider, model):
    text = json.dumps(providers.build(provider, model, "s", "u", {"effort": "low", "max_tokens": 10,
                                                                  "temperature": 0, "top_p": 1}, "1h"))
    for word in ("temperature", "top_p", "top_k"):
        assert word not in text


def test_build_unknown_provider():
    with pytest.raises(providers.ProviderError):
        providers.build("someone", "m", "s", "u", SETTINGS)
    with pytest.raises(providers.ProviderError):
        providers.adapter("someone")


# ---- responses

ANTHROPIC_MESSAGE = {
    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
    "content": [{"type": "thinking", "thinking": "hm", "signature": "sig"}, {"type": "text", "text": "{\"a\": 1}"}],
    "stop_reason": "end_turn", "stop_sequence": None,
    "usage": {"input_tokens": 12, "cache_creation_input_tokens": 900, "cache_read_input_tokens": 0,
              "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 900},
              "output_tokens": 140}}
OPENAI_RESPONSE = {
    "id": "resp_1", "object": "response", "status": "completed", "model": "gpt-6.2-sol",
    "output": [{"type": "reasoning", "id": "rs_1", "summary": []},
               {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "hello", "annotations": []}]}],
    "usage": {"input_tokens": 1500, "input_tokens_details": {"cached_tokens": 1200, "cache_write_tokens": 0},
              "output_tokens": 300, "output_tokens_details": {"reasoning_tokens": 250}, "total_tokens": 1800}}
GEMINI_RESPONSE = {
    "candidates": [{"content": {"role": "model", "parts": [{"text": "thinking", "thought": True},
                                                           {"text": "answer"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 5000, "cachedContentTokenCount": 4096, "candidatesTokenCount": 50,
                      "thoughtsTokenCount": 200, "totalTokenCount": 5250}}


def test_parse_anthropic():
    r = providers.parse("anthropic", ANTHROPIC_MESSAGE)
    assert r["text"] == "{\"a\": 1}" and r["stop"] == "end"
    assert r["usage"] == {"input_tokens": 912, "output_tokens": 140, "cache_read_tokens": 0,
                          "cache_write_tokens": 900, "cache_write_ttl": "1h", "reasoning_tokens": None}
    read = dict(ANTHROPIC_MESSAGE, usage={"input_tokens": 12, "cache_read_input_tokens": 900, "output_tokens": 5})
    assert providers.parse("anthropic", read)["usage"]["cache_read_tokens"] == 900
    assert providers.parse("anthropic", read)["usage"]["input_tokens"] == 912
    five = dict(ANTHROPIC_MESSAGE, usage={"input_tokens": 1, "cache_creation_input_tokens": 600, "output_tokens": 5})
    assert providers.parse("anthropic", five)["usage"]["cache_write_ttl"] == "5m"
    cut = dict(ANTHROPIC_MESSAGE, stop_reason="max_tokens", content=[{"type": "thinking", "thinking": "long"}])
    assert providers.parse("anthropic", cut)["stop"] == "max_tokens"
    assert providers.parse("anthropic", cut)["text"] == ""
    refused = dict(ANTHROPIC_MESSAGE, stop_reason="refusal", content=[],
                   stop_details={"type": "refusal", "category": "cyber"})
    r = providers.parse("anthropic", refused)
    assert r["stop"] == "refusal" and r["stop_detail"] == "cyber" and r["text"] == ""


def test_parse_openai():
    r = providers.parse("openai", OPENAI_RESPONSE)
    assert r["text"] == "hello" and r["stop"] == "end"
    assert r["usage"] == {"input_tokens": 1500, "output_tokens": 300, "cache_read_tokens": 1200,
                          "cache_write_tokens": 0, "cache_write_ttl": None, "reasoning_tokens": 250}
    wrote = json.loads(json.dumps(OPENAI_RESPONSE))
    wrote["usage"]["input_tokens_details"] = {"cached_tokens": 0, "cache_write_tokens": 1400,
                                              "cache_write_tokens_details": {"ttl_30m_tokens": 1400,
                                                                             "ttl_12h_tokens": 0}}
    u = providers.parse("openai", wrote)["usage"]
    assert u["cache_write_tokens"] == 1400 and u["cache_write_ttl"] == "30m"
    cut = dict(OPENAI_RESPONSE, status="incomplete", incomplete_details={"reason": "max_output_tokens"},
               output=[{"type": "reasoning", "id": "rs_1", "summary": []}])
    assert providers.parse("openai", cut)["stop"] == "max_tokens" and providers.parse("openai", cut)["text"] == ""
    filtered = dict(OPENAI_RESPONSE, status="incomplete", incomplete_details={"reason": "content_filter"})
    assert providers.parse("openai", filtered)["stop"] == "refusal"
    refused = dict(OPENAI_RESPONSE, output=[{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}])
    assert providers.parse("openai", refused)["stop"] == "refusal"
    assert providers.parse("openai", dict(OPENAI_RESPONSE, status="failed"))["stop"] == "failed"


def test_parse_gemini():
    r = providers.parse("gemini", GEMINI_RESPONSE)
    assert r["text"] == "answer" and r["stop"] == "end"
    assert r["usage"] == {"input_tokens": 5000, "output_tokens": 250, "cache_read_tokens": 4096,
                          "cache_write_tokens": 0, "cache_write_ttl": None, "reasoning_tokens": 200}
    snake = {"candidates": [{"content": {"parts": [{"text": "x"}]}, "finish_reason": "MAX_TOKENS"}],
             "usage_metadata": {"prompt_token_count": 7, "candidates_token_count": 3}}
    r = providers.parse("gemini", snake)
    assert r["stop"] == "max_tokens" and r["usage"]["input_tokens"] == 7 and r["usage"]["output_tokens"] == 3
    assert r["usage"]["reasoning_tokens"] is None
    assert providers.parse("gemini", {"candidates": [{"finishReason": "SAFETY"}]})["stop"] == "refusal"
    assert providers.parse("gemini", {"promptFeedback": {"blockReason": "SAFETY"}})["stop"] == "refusal"
    assert providers.parse("gemini", {"candidates": [{"finishReason": "MALFORMED_FUNCTION_CALL"}]})["stop"] == \
        "malformed_function_call"


def test_parse_rejects_a_non_object():
    with pytest.raises(providers.ProviderError):
        providers.parse("anthropic", "text")


# ---- batches against stand-in clients

def test_anthropic_batch():
    calls = []
    lines = [{"custom_id": "k1", "result": {"type": "succeeded", "message": ANTHROPIC_MESSAGE}},
             {"custom_id": "k2", "result": {"type": "errored", "error": {
                 "type": "error", "error": {"type": "invalid_request_error", "message": "bad  body"}}}},
             {"custom_id": "k3", "result": {"type": "errored", "error": {
                 "type": "error", "error": {"type": "api_error", "message": "oops"}}}},
             {"custom_id": "k4", "result": {"type": "expired"}}]
    state = {"s": "in_progress"}
    batches = NS(create=lambda requests: (calls.append(requests), NS(id="msgbatch_1"))[1],
                 retrieve=lambda job: NS(processing_status=state["s"], request_counts={"processing": 4}),
                 results=lambda job: iter(lines))
    a = providers.adapter("anthropic", NS(messages=NS(batches=batches, create=lambda **b: ANTHROPIC_MESSAGE)))
    body = providers.build("anthropic", "claude-sonnet-5-5", "s", "u", SETTINGS, "1h")
    assert a.submit([("k1", body), ("k2", body)]) == "msgbatch_1"
    assert calls == [[{"custom_id": "k1", "params": body}, {"custom_id": "k2", "params": body}]]
    assert a.status("msgbatch_1")["state"] == "running"
    state["s"] = "ended"
    assert a.status("msgbatch_1")["state"] == "ended"
    got = {k: (p, f) for k, p, f in a.results("msgbatch_1")}
    assert got["k1"][0]["text"] == "{\"a\": 1}" and got["k1"][1] is None
    assert got["k2"] == (None, {"type": "invalid_request_error", "message": "bad body", "retry": False})
    assert got["k3"][1]["retry"] is True and got["k4"][1] == {
        "type": "expired", "message": "the request was not processed", "retry": True}
    assert a.call(body)["usage"]["cache_write_tokens"] == 900


def test_openai_batch():
    uploads, created = [], []
    out = "\n".join(json.dumps(x) for x in [
        {"custom_id": "k1", "response": {"status_code": 200, "body": OPENAI_RESPONSE}, "error": None},
        {"custom_id": "k2", "response": {"status_code": 400, "body": {"error": {"code": "invalid_value",
                                                                                 "message": "no"}}}, "error": None},
        {"custom_id": "k3", "response": {"status_code": 500, "body": {"error": {"message": "down"}}}, "error": None}])
    err = json.dumps({"custom_id": "k4", "response": None, "error": {"code": "batch_expired", "message": "late"}})
    status = {"s": "validating"}
    client = NS(
        files=NS(create=lambda file, purpose: (uploads.append((file, purpose)), NS(id="file_in"))[1],
                 content=lambda fid: NS(text={"file_out": out, "file_err": err}[fid])),
        batches=NS(create=lambda **kw: (created.append(kw), NS(id="batch_1"))[1],
                   retrieve=lambda job: NS(status=status["s"], request_counts=None, errors=None,
                                           output_file_id="file_out", error_file_id="file_err")),
        responses=NS(create=lambda **b: OPENAI_RESPONSE))
    a = providers.adapter("openai", client)
    body = providers.build("openai", "openai/gpt-6.2-sol", "s", "u", SETTINGS)
    assert a.submit([("k1", body), ("k2", body)]) == "batch_1"
    (name, data), purpose = uploads[0]
    assert purpose == "batch" and name.endswith(".jsonl")
    sent = [json.loads(line) for line in data.decode().splitlines()]
    assert sent == [{"custom_id": k, "method": "POST", "url": "/v1/responses", "body": body} for k in ("k1", "k2")]
    assert created == [{"input_file_id": "file_in", "endpoint": "/v1/responses", "completion_window": "24h"}]
    with pytest.raises(providers.ProviderError, match="one model"):
        a.submit([("k1", body), ("k2", dict(body, model="other"))])
    assert a.status("batch_1")["state"] == "running"
    for s in ("completed", "failed", "expired", "cancelled"):
        status["s"] = s
        assert a.status("batch_1")["state"] == "ended"
    got = {k: (p, f) for k, p, f in a.results("batch_1")}
    assert got["k1"][0]["usage"]["cache_read_tokens"] == 1200
    assert got["k2"][1] == {"type": "invalid_value", "message": "no", "retry": False}
    assert got["k3"][1]["retry"] is True and got["k4"][1]["type"] == "batch_expired" and got["k4"][1]["retry"]
    assert a.call(body)["text"] == "hello"


def test_gemini_batch():
    created = []
    inlined = [NS(model_dump=lambda **kw: {"response": GEMINI_RESPONSE, "metadata": {"key": "k1"}}),
               {"response": GEMINI_RESPONSE},  # no key: matched by position
               {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "bad"}, "metadata": {"key": "k3"}},
               {"error": {"code": 503, "message": "busy"}, "metadata": {"key": "k4"}}]
    state = {"s": "JOB_STATE_RUNNING"}
    batches = NS(create=lambda **kw: (created.append(kw), NS(name="batches/b1"))[1],
                 get=lambda name: NS(state=NS(name=state["s"]), error=None,
                                     dest=NS(inlined_responses=inlined, file_name=None)))
    a = providers.adapter("gemini", NS(batches=batches, models=NS(
        generate_content=lambda model, contents, config: GEMINI_RESPONSE)))
    body = providers.build("gemini", "gemini/gemini-4-hydrogen", "s", "u", SETTINGS)
    assert a.submit([("k1", body), ("k2", body)]) == "batches/b1"
    assert created[0]["model"] == "gemini-4-hydrogen"
    for item, k in zip(created[0]["src"], ("k1", "k2")):
        assert item["contents"] == body["contents"] and item["metadata"] == {"key": k}
        cfg = item["config"]  # the SDK's own type where the SDK is installed, else the dict
        if hasattr(cfg, "model_dump"):
            assert cfg.max_output_tokens == 8192 and cfg.thinking_config.thinking_level.value == "LOW"
            assert cfg.system_instruction.parts[0].text == "s"
        else:
            assert cfg == body["config"]
    assert a.status("batches/b1")["state"] == "running"
    for s in providers.Gemini.ENDED:
        state["s"] = s
        assert a.status("batches/b1")["state"] == "ended"
    got = {k: (p, f) for k, p, f in a.results("batches/b1", ["k1", "k2", "k3", "k4"])}
    assert got["k1"][0]["text"] == "answer" and got["k2"][0]["usage"]["input_tokens"] == 5000
    assert got["k3"][1] == {"type": "INVALID_ARGUMENT", "message": "bad", "retry": False}
    assert got["k4"][1]["retry"] is True
    assert a.call(body)["stop"] == "end"


def test_gemini_results_from_a_file():
    text = "\n".join(json.dumps(x) for x in [{"key": "k1", "response": GEMINI_RESPONSE},
                                              {"key": "k2", "error": {"code": 429, "message": "slow down"}}])
    client = NS(batches=NS(get=lambda name: NS(state="JOB_STATE_SUCCEEDED", error=None,
                                               dest=NS(inlined_responses=None, file_name="files/out"))),
                files=NS(download=lambda file: text.encode()))
    got = {k: (p, f) for k, p, f in providers.adapter("gemini", client).results("batches/b1")}
    assert got["k1"][0]["text"] == "answer" and got["k2"][1]["retry"] is True


def test_sdk_missing_is_a_clear_error(monkeypatch):
    import builtins
    real = builtins.__import__

    def no_sdk(name, *a, **k):
        if name in ("anthropic", "openai", "google"):
            raise ImportError("no module named " + name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_sdk)
    for p in providers.PROVIDERS:
        with pytest.raises(providers.ProviderError, match="requirements-live.txt"):
            providers.adapter(p).client
