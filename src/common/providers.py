"""Provider adapters: one request shape per provider, for single calls and for batches (D-047).

Three providers are supported: ``anthropic`` (Messages API), ``openai`` (Responses API) and
``gemini`` (generateContent). Each adapter builds a request from the same four things (model,
system text, user text, request settings), sends it either as one call or as part of a batch,
and turns the provider's response into one common shape::

    {"text": str,
     "stop": "end" | "max_tokens" | "refusal" | <the provider's own word>,
     "usage": {"input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
               "cache_write_ttl", "reasoning_tokens"}}

``input_tokens`` is the whole prompt; the cache counts are parts of it (common.pricing).
``output_tokens`` is everything billed as output, reasoning included; ``reasoning_tokens`` is
the part of it the provider reports as reasoning (None when it does not say).

Request settings. The models configured for this project reject the settings the first
design used (a fixed temperature, a 1024-token limit) and all reason before they answer, so
the settings are, per agent in ``configs/models.yaml``:

- ``effort``: how much the model reasons. Anthropic ``output_config.effort``, OpenAI
  ``reasoning.effort``, Gemini ``thinking_config.thinking_level``.
- ``max_tokens``: the output limit, which on all three providers covers reasoning plus the
  answer. An answer cut off by it comes back with ``stop == "max_tokens"``.
- ``thinking`` (Anthropic only, optional): a ``thinking.type`` to send, such as
  ``between_tools``; without it the model's default applies.

No sampling parameter is sent: Claude Fable 5.2 and Claude Sonnet 5.5 answer a request that
sets ``temperature`` with a 400 error.

Prompt caching (D-046). ``cache_ttl`` asks the provider to cache the whole prompt:
Anthropic gets a top-level ``cache_control`` with that lifetime; OpenAI gets
``prompt_cache_options`` in implicit mode with that lifetime, and in explicit mode (no
caching, so no cache-write surcharge) when ``cache_ttl`` is None. Gemini caches implicitly
and takes no setting.

Nothing in this module is called in mock, agent or replay mode. The SDKs are imported only
when an adapter first talks to its provider (requirements-live.txt); every adapter takes an
optional ``client`` so the tests can pass a stand-in.
"""
from __future__ import annotations

import json
import re

from . import config

PROVIDERS = ("anthropic", "openai", "gemini")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
DEFAULT_SETTINGS = {"effort": "low", "max_tokens": 8192}
CACHE_DEFAULTS = {
    "anthropic": {"ttl": "1h", "sync_ttl": "5m", "min_tokens": 512},
    "openai": {"ttl": "30m", "sync_ttl": "30m", "min_tokens": 1024},
    "gemini": {"ttl": None, "sync_ttl": None, "min_tokens": 4096},
}
# Chunk limits per batch job, kept well under what the providers document (Anthropic 100,000
# requests or 256 MB; OpenAI 50,000 requests or 200 MB, one model per file; Gemini 20 MB of
# inline requests).
BATCH_LIMITS = {
    "anthropic": {"requests": 20000, "bytes": 100 * 2 ** 20},
    "openai": {"requests": 20000, "bytes": 100 * 2 ** 20},
    "gemini": {"requests": 5000, "bytes": 12 * 2 ** 20},
}


GEMINI_LEVELS = {"max": "XHIGH"}  # Gemini's highest thinking level is XHIGH


class ProviderError(RuntimeError):
    pass


def bare_model(model: str) -> str:
    """The provider's own model name: ``openai/gpt-x`` and ``gemini/gemini-x`` lose the prefix."""
    head, sep, tail = model.partition("/")
    return tail if sep and head in PROVIDERS else model


def provider_for(role: str, model: str) -> str | None:
    a = (config.load_models().get("agents") or {}).get(role) or {}
    if a.get("model") == model:
        return a.get("provider")
    head = model.partition("/")[0]
    if head in PROVIDERS and "/" in model:
        return head
    if model.startswith("claude"):
        return "anthropic"
    return a.get("provider")


def settings_for(role: str) -> dict:
    """The request settings of ``role`` from configs/models.yaml (effort, max_tokens, and
    thinking when set). They are part of every provider-facing prompt key."""
    a = (config.load_models().get("agents") or {}).get(role) or {}
    effort = str(a.get("effort") or DEFAULT_SETTINGS["effort"]).lower()
    if effort not in EFFORTS:
        raise ValueError("agent %s: effort must be one of %s, not %r" % (role, ", ".join(EFFORTS), effort))
    out = {"effort": effort, "max_tokens": int(a.get("max_tokens") or DEFAULT_SETTINGS["max_tokens"])}
    if a.get("thinking"):
        out["thinking"] = str(a["thinking"])
    return out


def cache_config(provider: str) -> dict:
    """{"enabled", "ttl", "sync_ttl", "min_tokens"} for a provider: CACHE_DEFAULTS overridden
    by ``caching.<provider>`` in configs/models.yaml (``caching: {enabled: false}`` or
    ``caching.<provider>.enabled: false`` switches it off)."""
    cfg = config.load_models().get("caching") or {}
    own = cfg.get(provider) if isinstance(cfg.get(provider), dict) else {}
    out = dict(CACHE_DEFAULTS.get(provider) or {"ttl": None, "sync_ttl": None, "min_tokens": 10 ** 9})
    out.update({k: v for k, v in own.items() if k in ("ttl", "sync_ttl", "min_tokens")})
    out["enabled"] = bool(cfg.get("enabled", True)) and bool(own.get("enabled", True))
    return out


# ---------------------------------------------------------------- requests

def build(provider: str, model: str, system: str, user: str, settings: dict,
          cache_ttl: str | None = None) -> dict:
    """The provider's request body for one prompt (the same body for a call and for a batch)."""
    effort = settings.get("effort") or DEFAULT_SETTINGS["effort"]
    limit = int(settings.get("max_tokens") or DEFAULT_SETTINGS["max_tokens"])
    name = bare_model(model)
    if provider == "anthropic":
        body = {"model": name, "max_tokens": limit, "system": system,
                "messages": [{"role": "user", "content": user}],
                "output_config": {"effort": effort}}
        if settings.get("thinking"):
            body["thinking"] = {"type": settings["thinking"]}
        if cache_ttl:
            body["cache_control"] = {"type": "ephemeral", "ttl": cache_ttl}
        return body
    if provider == "openai":
        return {"model": name, "instructions": system, "input": user, "max_output_tokens": limit,
                "reasoning": {"effort": effort},
                "prompt_cache_options": ({"mode": "implicit", "ttl": cache_ttl} if cache_ttl
                                         else {"mode": "explicit"})}
    if provider == "gemini":
        return {"model": name,
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "config": {"system_instruction": {"parts": [{"text": system}]},
                           "max_output_tokens": limit,
                           "thinking_config": {"thinking_level": GEMINI_LEVELS.get(effort, effort.upper())}}}
    raise ProviderError("no adapter for provider %r (configs/models.yaml)" % (provider,))


# ---------------------------------------------------------------- responses

def _plain(obj):
    """A response as plain dicts and lists, whether it came as an SDK object or as JSON."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", exclude_none=True)
    return obj


_CAMEL = re.compile(r"(?<=[a-z0-9])([A-Z])")


def _snake(obj):
    """Gemini's REST JSON uses camelCase where its SDK objects use snake_case; read both."""
    if isinstance(obj, dict):
        return {_CAMEL.sub(lambda m: "_" + m.group(1).lower(), k) if isinstance(k, str) else k: _snake(v)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_snake(x) for x in obj]
    return obj


def _int(x) -> int:
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0


def _usage(total_in, out, read=0, written=0, ttl=None, reasoning=None) -> dict:
    return {"input_tokens": _int(total_in), "output_tokens": _int(out),
            "cache_read_tokens": _int(read), "cache_write_tokens": _int(written),
            "cache_write_ttl": ttl if _int(written) else None,
            "reasoning_tokens": None if reasoning is None else _int(reasoning)}


def _parse_anthropic(m: dict) -> dict:
    text = "".join(b.get("text") or "" for b in (m.get("content") or [])
                   if isinstance(b, dict) and b.get("type") == "text")
    u = m.get("usage") or {}
    read, written = _int(u.get("cache_read_input_tokens")), _int(u.get("cache_creation_input_tokens"))
    cc = u.get("cache_creation") or {}
    ttl = "1h" if _int(cc.get("ephemeral_1h_input_tokens")) else ("5m" if written else None)
    details = u.get("output_tokens_details") or {}
    reasoning = details.get("thinking_tokens", details.get("reasoning_tokens"))
    stop = {"end_turn": "end", "stop_sequence": "end"}.get(m.get("stop_reason"), m.get("stop_reason") or "end")
    out = {"text": text, "stop": stop,
           "usage": _usage(_int(u.get("input_tokens")) + read + written, u.get("output_tokens"),
                           read, written, ttl, reasoning)}
    if stop == "refusal":
        out["stop_detail"] = (m.get("stop_details") or {}).get("category")
    return out


def _parse_openai(r: dict) -> dict:
    texts, refused = [], False
    for item in r.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for c in item.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "output_text":
                texts.append(c.get("text") or "")
            elif isinstance(c, dict) and c.get("type") == "refusal":
                refused = True
    text = "".join(texts)
    status = r.get("status")
    reason = (r.get("incomplete_details") or {}).get("reason")
    if status == "incomplete" and reason == "max_output_tokens":
        stop = "max_tokens"
    elif (status == "incomplete" and reason == "content_filter") or (refused and not text):
        stop = "refusal"
    elif status in (None, "completed"):
        stop = "end"
    else:
        stop = str(reason or status)
    u = r.get("usage") or {}
    ind, outd = u.get("input_tokens_details") or {}, u.get("output_tokens_details") or {}
    written = _int(ind.get("cache_write_tokens"))
    wd = ind.get("cache_write_tokens_details") or {}
    ttl = "12h" if _int(wd.get("ttl_12h_tokens")) else ("30m" if written else None)
    return {"text": text, "stop": stop,
            "usage": _usage(u.get("input_tokens"), u.get("output_tokens"), ind.get("cached_tokens"),
                            written, ttl, outd.get("reasoning_tokens"))}


_GEMINI_BLOCKED = ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "LANGUAGE",
                   "IMAGE_SAFETY", "MODEL_ARMOR")


def _parse_gemini(r: dict) -> dict:
    r = _snake(r)
    cands = r.get("candidates") or []
    first = cands[0] if cands and isinstance(cands[0], dict) else {}
    parts = ((first.get("content") or {}).get("parts") or [])
    text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict) and not p.get("thought"))
    fin = str(first.get("finish_reason") or "")
    if not cands and (r.get("prompt_feedback") or {}).get("block_reason"):
        stop = "refusal"
    elif fin in ("STOP", ""):
        stop = "end"
    elif fin == "MAX_TOKENS":
        stop = "max_tokens"
    elif fin in _GEMINI_BLOCKED:
        stop = "refusal"
    else:
        stop = fin.lower()
    u = r.get("usage_metadata") or {}
    thoughts = u.get("thoughts_token_count")
    return {"text": text, "stop": stop,
            "usage": _usage(u.get("prompt_token_count"),
                            _int(u.get("candidates_token_count")) + _int(thoughts),
                            u.get("cached_content_token_count"), 0, None, thoughts)}


def parse(provider: str, raw) -> dict:
    d = _plain(raw)
    if not isinstance(d, dict):
        raise ProviderError("%s returned a response that is not an object" % provider)
    if provider == "anthropic":
        return _parse_anthropic(d)
    if provider == "openai":
        return _parse_openai(d)
    if provider == "gemini":
        return _parse_gemini(d)
    raise ProviderError("no adapter for provider %r" % (provider,))


# ---------------------------------------------------------------- adapters

def _missing(pkg: str, e: Exception) -> ProviderError:
    return ProviderError("the '%s' package is required to talk to this provider "
                         "(see requirements-live.txt): %s" % (pkg, e))


def _failure(kind: str, message: str, retry: bool) -> dict:
    return {"type": str(kind), "message": " ".join(str(message).split())[:500], "retry": bool(retry)}


class Adapter:
    """One provider. ``call`` sends one request and returns the parsed response. ``submit``
    sends a batch of (key, body) pairs and returns the provider's job ID; ``status`` returns
    {"state": "running" | "ended", "detail": str}; ``results`` yields (key, parsed, failure)
    for every request the provider reports on, where exactly one of ``parsed`` and
    ``failure`` ({"type", "message", "retry"}) is None."""

    name = ""

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = self._connect()
        return self._client


class Anthropic(Adapter):
    name = "anthropic"

    def _connect(self):
        try:
            import anthropic
        except ImportError as e:
            raise _missing("anthropic", e) from e
        return anthropic.Anthropic()  # key from ANTHROPIC_API_KEY, the SDK's own lookup

    def call(self, body: dict) -> dict:
        return parse(self.name, self.client.messages.create(**body))

    def submit(self, items: list) -> str:
        b = self.client.messages.batches.create(
            requests=[{"custom_id": key, "params": body} for key, body in items])
        return b.id

    def status(self, job: str) -> dict:
        b = self.client.messages.batches.retrieve(job)
        counts = _plain(getattr(b, "request_counts", None)) or {}
        return {"state": "ended" if b.processing_status == "ended" else "running",
                "detail": "%s %s" % (b.processing_status, json.dumps(counts, sort_keys=True))}

    def results(self, job: str, keys: list | None = None):
        for r in self.client.messages.batches.results(job):
            d = _plain(r)
            res = d.get("result") or {}
            kind = res.get("type")
            if kind == "succeeded":
                yield d.get("custom_id"), parse(self.name, res.get("message") or {}), None
            elif kind == "errored":
                err = (res.get("error") or {}).get("error") or res.get("error") or {}
                etype = err.get("type") or "error"
                yield d.get("custom_id"), None, _failure(etype, err.get("message") or "",
                                                         etype != "invalid_request_error")
            else:  # canceled or expired: not sent to the model, not billed
                yield d.get("custom_id"), None, _failure(kind or "unknown", "the request was not processed", True)


class OpenAI(Adapter):
    name = "openai"
    ENDPOINT = "/v1/responses"

    def _connect(self):
        try:
            import openai
        except ImportError as e:
            raise _missing("openai", e) from e
        return openai.OpenAI()  # key from OPENAI_API_KEY

    def call(self, body: dict) -> dict:
        return parse(self.name, self.client.responses.create(**body))

    def submit(self, items: list) -> str:
        models = {body.get("model") for _, body in items}
        if len(models) != 1:
            raise ProviderError("an OpenAI batch file may hold requests to one model only, got %s"
                                % ", ".join(sorted(map(str, models))))
        data = "".join(json.dumps({"custom_id": key, "method": "POST", "url": self.ENDPOINT, "body": body},
                                  ensure_ascii=False) + "\n" for key, body in items).encode("utf-8")
        f = self.client.files.create(file=("rebuild-quorum-batch.jsonl", data), purpose="batch")
        b = self.client.batches.create(input_file_id=f.id, endpoint=self.ENDPOINT, completion_window="24h")
        return b.id

    def status(self, job: str) -> dict:
        b = self.client.batches.retrieve(job)
        running = b.status in ("validating", "in_progress", "finalizing", "cancelling")
        detail = "%s %s" % (b.status, json.dumps(_plain(getattr(b, "request_counts", None)) or {},
                                                 sort_keys=True))
        errs = (_plain(getattr(b, "errors", None)) or {}).get("data") or []
        if errs:
            detail += " " + "; ".join(str(e.get("message") or e.get("code")) for e in errs[:3])
        return {"state": "running" if running else "ended", "detail": detail}

    def results(self, job: str, keys: list | None = None):
        b = self.client.batches.retrieve(job)
        for fid in (getattr(b, "output_file_id", None), getattr(b, "error_file_id", None)):
            if not fid:
                continue
            for line in self.client.files.content(fid).text.splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                resp, err = rec.get("response") or {}, rec.get("error")
                body = resp.get("body") or {}
                code = resp.get("status_code")
                if code == 200 and not err and not body.get("error"):
                    yield rec.get("custom_id"), parse(self.name, body), None
                    continue
                e = err or body.get("error") or {}
                retry = not isinstance(code, int) or code >= 500 or code in (408, 409, 429)
                yield rec.get("custom_id"), None, _failure(e.get("code") or e.get("type") or code or "error",
                                                           e.get("message") or "", retry)


class Gemini(Adapter):
    name = "gemini"
    ENDED = ("JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED", "JOB_STATE_FAILED",
             "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED")

    def _connect(self):
        try:
            from google import genai
        except ImportError as e:
            raise _missing("google-genai", e) from e
        return genai.Client()  # key from GEMINI_API_KEY (or GOOGLE_API_KEY)

    @staticmethod
    def _config(body: dict):
        """The request's config as the SDK's own type, so that a misspelt field or an unknown
        thinking level fails here and not at the provider. Without the SDK (stand-in clients
        in tests) the dict is passed through."""
        try:
            from google.genai import types
        except ImportError:
            return body["config"]
        return types.GenerateContentConfig.model_validate(body["config"])

    def call(self, body: dict) -> dict:
        return parse(self.name, self.client.models.generate_content(
            model=body["model"], contents=body["contents"], config=self._config(body)))

    def submit(self, items: list) -> str:
        models = {body.get("model") for _, body in items}
        if len(models) != 1:
            raise ProviderError("a Gemini batch job takes one model, got %s"
                                % ", ".join(sorted(map(str, models))))
        src = [{"contents": body["contents"], "config": self._config(body), "metadata": {"key": key}}
               for key, body in items]
        job = self.client.batches.create(model=models.pop(), src=src,
                                         config={"display_name": "rebuild-quorum"})
        return job.name

    @staticmethod
    def _state(job) -> str:
        s = getattr(job, "state", None)
        return str(getattr(s, "name", None) or getattr(s, "value", None) or s or "")

    def status(self, job: str) -> dict:
        j = self.client.batches.get(name=job)
        state = self._state(j)
        detail = state
        err = _plain(getattr(j, "error", None))
        if err:
            detail += " " + json.dumps(err, sort_keys=True)[:300]
        return {"state": "ended" if state in self.ENDED else "running", "detail": detail}

    def results(self, job: str, keys: list | None = None):
        j = self.client.batches.get(name=job)
        dest = getattr(j, "dest", None)
        inlined = getattr(dest, "inlined_responses", None) if dest is not None else None
        if inlined is None and dest is not None and getattr(dest, "file_name", None):
            raw = self.client.files.download(file=dest.file_name)
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            inlined = [json.loads(line) for line in text.splitlines() if line.strip()]
        for i, r in enumerate(inlined or []):
            d = _snake(_plain(r))
            key = (d.get("metadata") or {}).get("key") or d.get("key")
            if key is None and keys is not None and i < len(keys):
                key = keys[i]  # inline responses keep the order of the requests
            if d.get("response") and not d.get("error"):
                yield key, parse(self.name, d["response"]), None
            else:
                e = d.get("error") or {}
                code = e.get("code")
                retry = not isinstance(code, int) or code >= 500 or code in (408, 429)
                yield key, None, _failure(e.get("status") or code or "error", e.get("message") or "", retry)


ADAPTERS = {"anthropic": Anthropic, "openai": OpenAI, "gemini": Gemini}


def adapter(provider: str, client=None) -> Adapter:
    if provider not in ADAPTERS:
        raise ProviderError("no adapter for provider %r; configs/models.yaml may name %s"
                            % (provider, ", ".join(PROVIDERS)))
    return ADAPTERS[provider](client)
