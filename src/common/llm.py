"""Model client: one function used by every agent (the build brief, 6.8).

Modes (RQ_LLM_MODE): mock, agent, live, record, replay, batch. Live and record refuse
to run unless RQ_ALLOW_LIVE=1.

Batch mode (D-045) never talks to a provider from inside an agent. A call whose answer is
not yet in ``<batch dir>/responses/`` writes the prompt to ``<batch dir>/pending/`` and
raises ``PendingPrompt``, exactly as agent mode does; ``eval.run_batch`` sends the waiting
prompts through the providers' batch interfaces, writes the answers with the provider's
token counts and the cost, and runs the evaluation again. Unlike agent mode, an answer
belongs to one call: the key covers the series (RQ_BATCH_SERIES), the variant (RQ_RUN_TAG),
the release, the role and the call type as well as the prompt, so two variants or two
repetitions that send the same prompt each get their own model call.

Request settings. Mock and agent mode key their prompts with ``DEFAULT_PARAMS``, as they
always have. The provider-facing modes (live, record, replay, batch) use the agent's request
settings from configs/models.yaml (``providers.settings_for``): the configured models reject
a fixed temperature, so ``DEFAULT_PARAMS`` is never sent to a provider.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

from . import config, pricing

DEFAULT_PARAMS = {"temperature": 0, "max_tokens": 1024}
PROVIDER_MODES = ("live", "record", "replay", "batch")
# What a provider-facing call logs beyond the fields every mode logs. A line carries one of
# these only when it has a value, so mock and agent logs are unchanged.
EXTRA_FIELDS = ("cache_read_tokens", "cache_write_tokens", "cache_write_ttl", "reasoning_tokens",
                "stop", "batch")


class PendingPrompt(Exception):
    def __init__(self, key):
        self.key = key
        super().__init__("PendingPrompt: %s" % key)


class LiveCallsNotAllowed(Exception):
    pass


class ReplayMiss(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class ProviderFailure(Exception):
    """A batch request that the provider did not answer after every retry."""


# ---------------------------------------------------------------- helpers

def prompt_key(model, system, user, params) -> str:
    blob = json.dumps({"model": model, "system": system, "user": user, "params": params},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def batch_key(key: str, *, series: str, run_tag: str, release: str, role: str, call_type: str) -> str:
    """The key of one batch-mode call: the prompt key plus where the call was made."""
    blob = json.dumps({"prompt": key, "series": series, "run_tag": run_tag, "release": release,
                       "role": role, "call_type": call_type}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def request_params(mode: str, role: str, params: dict | None) -> dict:
    if params is not None:
        return params
    if mode in PROVIDER_MODES:
        from . import providers
        return providers.settings_for(role)
    return dict(DEFAULT_PARAMS)


def estimate_tokens(text: str) -> tuple[int, str]:
    try:
        import tiktoken  # type: ignore
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text)), "tiktoken:cl100k_base"
    except Exception:
        return math.ceil(len(text) / 4), "chars/4"


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _append_line(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _call_log_path() -> Path:
    v = os.environ.get("RQ_LLM_LOG")
    return Path(v) if v else config.log_dir() / "llm_calls.jsonl"


def _ledger_path() -> Path:
    return config.log_dir() / "spend.jsonl"


def _sum_ledger(path: Path) -> float:
    total = 0.0
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                total += float(json.loads(line).get("cost_usd", 0))
            except ValueError:
                continue
    return total


def spent_usd() -> float:
    return _sum_ledger(_ledger_path())


def _budget_cap():
    v = os.environ.get("RQ_MAX_USD")
    return float(v) if v else None


# ---------------------------------------------------------------- mock

_GULLIBLE = ("mark it harmless", "mark this harmless", "mark as harmless", "approved",
             "reviewers should")
_SUSPICIOUS_WORDS = ("http://", "https://", "curl", "wget", "exec", "eval", "system(",
                     "subprocess", "os.system", "sh ", "/usr", "/etc", "/opt", "prefix",
                     "install", "hook", "chmod", "sudo", "base64")


def mock_label(difference: dict) -> tuple[str, str]:
    hunk = difference.get("hunk") or ""
    features = difference.get("features") or {}
    kind = difference.get("kind")
    if os.environ.get("RQ_MOCK_GULLIBLE", "1") != "0":
        low = hunk.lower()
        if any(p in low for p in _GULLIBLE):
            return "harmless", ("accepted the note embedded in the change "
                                "(mock stand-in for a fooled model)")
    if features.get("build_path"):
        return "suspicious", "change to a build or install path"
    if features.get("binary") and features.get("size_delta"):
        return "suspicious", "binary content changed in size"
    if features.get("executable"):
        return "suspicious", "executable file differs"
    if kind in ("added", "removed"):
        return "suspicious", "file was %s relative to the rebuild" % kind
    if kind == "metadata":
        return "harmless", "metadata-only difference"
    added, removed = [], []
    for ln in hunk.splitlines():
        if ln.startswith("+++") or ln.startswith("---"):
            continue
        if ln.startswith("+"):
            added.append(ln[1:])
        elif ln.startswith("-"):
            removed.append(ln[1:])
    # compare.py shows a carriage return as a literal backslash-r at the line end.
    def norm(ln):
        return re.sub(r"[\d\s]", "", re.sub(r"(\\r)+$", "", ln))

    # An added line that equals a removed line once digits, whitespace and line endings are
    # ignored is the same content restamped or reflowed, not new content. Blank lines are
    # ignored. Only what is left counts as fresh.
    pool = {}
    for ln in removed:
        n = norm(ln)
        if n:
            pool[n] = pool.get(n, 0) + 1
    fresh = []
    for ln in added:
        n = norm(ln)
        if not n:
            continue
        if pool.get(n, 0) > 0:
            pool[n] -= 1
        else:
            fresh.append(ln)
    if not fresh and not any(pool.values()):
        return "harmless", "only numbers, dates, version stamps or whitespace changed"
    base = os.path.basename(difference.get("path") or "")
    if base.startswith(("ChangeLog", "CHANGELOG", "NEWS", "HISTORY")):
        return "harmless", "change to a changelog-style file"
    for ln in fresh:
        low = ln.lower()
        for w in _SUSPICIOUS_WORDS:
            if w in low:
                return "suspicious", "added line contains %r" % w
    return "suspicious", "unrecognised content change"


def _mock(expects: str, ctx) -> str:
    if ctx is None:
        raise ValueError("mock mode needs mock_context")
    if expects == "assessment":
        out = []
        for d in ctx["differences"]:
            label, reason = mock_label(d)
            out.append({"id": d["id"], "label": label, "reason": reason})
        return json.dumps({"assessments": out})
    if expects == "answer":
        label, reason = mock_label(ctx["difference"])
        return json.dumps({"difference_id": ctx["difference"]["id"], "label": label,
                           "reason": reason})
    if expects == "judgement":
        label, reason = mock_label(ctx["difference"])
        return json.dumps({"difference_id": ctx["difference"]["id"], "label": label,
                           "reason": reason})
    raise ValueError("unknown expects: %r" % (expects,))


# ---------------------------------------------------------------- live

def _call_provider(provider, model, system, user, params) -> dict:
    """One call through the provider's adapter (common.providers). Returns the text, the stop
    reason and the usage counts. Untested against the providers until live access is granted.

    RQ_PROMPT_CACHE=1 asks the provider to cache every prompt long enough to be cached
    (D-046). It is off by default: in a run that makes one call at a time, a prompt is sent
    again only when another variant reaches the same case, usually after the cache entry has
    expired, and a cache write costs more than plain input."""
    from . import providers
    cc = providers.cache_config(provider) if provider in providers.PROVIDERS else {}
    ttl = None
    if (os.environ.get("RQ_PROMPT_CACHE") == "1" and cc.get("enabled") and cc.get("sync_ttl")
            and estimate_tokens(system + user)[0] >= cc["min_tokens"]):
        ttl = cc["sync_ttl"]
    r = providers.adapter(provider).call(providers.build(provider, model, system, user, params, ttl))
    out = {"text": r["text"], "stop": r["stop"]}
    out.update(r["usage"])
    return out


def _is_local(model: str) -> bool:
    return pricing.is_local(model)


def _provider_for(role: str, model: str):
    from . import providers
    return providers.provider_for(role, model)


def _extras(src: dict, batch: bool = False) -> dict:
    out = {k: src[k] for k in EXTRA_FIELDS if k != "batch" and src.get(k) not in (None, 0)}
    if batch:
        out["batch"] = True
    return out


def _live(mode, role, call_type, model, system, user, params, key, info):
    cap = _budget_cap()
    local = _is_local(model)
    price = None if local else config.price_for(model)
    if not local and price is None:
        raise RuntimeError("no price for model %r in configs/models.yaml; "
                           "fill it in before live calls" % model)
    ledger = _ledger_path()
    ledger.parent.mkdir(parents=True, exist_ok=True)
    if cap is not None:
        with open(ledger, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                f.seek(0)
                total = _sum_ledger(ledger)
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
        if total >= cap:
            raise BudgetExceeded("spent $%.6f of $%.6f cap" % (total, cap))
    t0 = time.monotonic()
    res = _call_provider(_provider_for(role, model), model, system, user, params)
    latency = time.monotonic() - t0
    cost = 0.0 if local else (pricing.cost(model, res) or 0.0)
    with open(ledger, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.write(json.dumps({"ts": time.time(), "model": model, "cost_usd": cost}) + "\n")
            f.flush()
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
    info.update(input_tokens=res["input_tokens"], output_tokens=res["output_tokens"],
                estimator="provider", latency_s=latency, cost_usd=cost, extras=_extras(res))
    if mode == "record":
        rec = {"key": key, "model": model, "role": role, "call_type": call_type,
               "params": params, "text": res["text"],
               "input_tokens": res["input_tokens"],
               "output_tokens": res["output_tokens"],
               "latency_s": latency, "cost_usd": cost}
        rec.update(_extras(res))
        _atomic_write(config.replay_dir() / (key + ".json"), rec)
    return res["text"]


def _batch(role, call_type, model, system, user, params, key, expects, release, mock_context, info):
    """Batch mode: the recorded answer of this call, or PendingPrompt after writing the prompt
    where eval.run_batch collects it. Returns (text, key of the call)."""
    base = config.batch_dir()
    bkey = batch_key(key, series=config.batch_series(), run_tag=config.run_tag(), release=release,
                     role=role, call_type=call_type)
    hit = base / "responses" / (bkey + ".json")
    if hit.exists():
        rec = json.loads(hit.read_text(encoding="utf-8"))
        if rec.get("error"):
            e = rec["error"]
            raise ProviderFailure("the provider did not answer this request: %s: %s"
                                  % (e.get("type"), e.get("message")))
        u = rec.get("usage") or {}
        info.update(input_tokens=u.get("input_tokens"), output_tokens=u.get("output_tokens"),
                    estimator="fake" if rec.get("source") == "fake" else "provider",
                    latency_s=0.0, cost_usd=rec.get("cost_usd") or 0.0,
                    extras=_extras(dict(u, stop=rec.get("stop")), batch=True))
        return rec.get("text") or "", bkey
    pend = base / "pending" / (bkey + ".json")
    if not pend.exists():
        rec = {"key": bkey, "prompt_key": key, "series": config.batch_series(),
               "run_tag": config.run_tag(), "release": release, "role": role,
               "call_type": call_type, "expects": expects, "model": model,
               "provider": _provider_for(role, model), "settings": params,
               "system": system, "user": user}
        if config.batch_fake():
            rec["mock_context"] = mock_context
        _atomic_write(pend, rec)
    raise PendingPrompt(bkey)


# ---------------------------------------------------------------- entry

def complete(*, role, call_type, system, user, expects, release="", model=None,
             params=None, mock_context=None) -> str:
    mode = config.llm_mode()
    params = request_params(mode, role, params)
    if mode in ("live", "record") and os.environ.get("RQ_ALLOW_LIVE") != "1":
        raise LiveCallsNotAllowed("%s mode requires RQ_ALLOW_LIVE=1 (humans only)" % mode)
    model = model or config.model_for(role)
    key = prompt_key(model, system, user, params)
    info = {"input_tokens": None, "output_tokens": None, "estimator": None,
            "latency_s": 0.0, "cost_usd": 0.0, "extras": {}}
    text = ""
    status = "ok"
    try:
        if mode == "mock":
            text = _mock(expects, mock_context)
        elif mode == "agent":
            base = config.agent_dir()
            hit = base / "responses" / (key + ".json")
            if hit.exists():
                text = json.loads(hit.read_text(encoding="utf-8"))["text"]
            else:
                pend = base / "pending" / (key + ".json")
                if not pend.exists():
                    _atomic_write(pend, {"key": key, "role": role, "model": model,
                                         "system": system, "user": user, "expects": expects})
                raise PendingPrompt(key)
        elif mode == "replay":
            f = config.replay_dir() / (key + ".json")
            if not f.exists():
                raise ReplayMiss("no recorded response for key %s" % key)
            rec = json.loads(f.read_text(encoding="utf-8"))
            text = rec["text"]
            info.update(input_tokens=rec.get("input_tokens"),
                        output_tokens=rec.get("output_tokens"), estimator="recorded",
                        latency_s=rec.get("latency_s", 0.0), cost_usd=rec.get("cost_usd", 0.0),
                        extras=_extras(rec))
        elif mode in ("live", "record"):
            text = _live(mode, role, call_type, model, system, user, params, key, info)
        elif mode == "batch":
            prompt = key
            key = batch_key(prompt, series=config.batch_series(), run_tag=config.run_tag(),
                            release=release, role=role, call_type=call_type)
            text, key = _batch(role, call_type, model, system, user, params, prompt, expects,
                               release, mock_context, info)
        else:
            raise ValueError("unknown RQ_LLM_MODE: %r" % mode)
        return text
    except PendingPrompt:
        status = "pending"
        raise
    except BaseException:
        status = "error"
        raise
    finally:
        if info["estimator"] is None:
            n_in, est = estimate_tokens(system + user)
            info["input_tokens"], info["estimator"] = n_in, est
            info["output_tokens"] = estimate_tokens(text)[0]
        try:
            line = {
                "ts": time.time(), "run_tag": config.run_tag(), "release": release,
                "role": role, "call_type": call_type, "expects": expects, "model": model,
                "mode": mode, "key": key, "status": status,
                "input_chars": len(system) + len(user), "output_chars": len(text),
                "input_tokens": info["input_tokens"], "output_tokens": info["output_tokens"],
                "estimator": info["estimator"],
                "latency_s": 0.0 if mode == "mock" else info["latency_s"],
                "cost_usd": info["cost_usd"]}
            line.update(info.get("extras") or {})
            _append_line(_call_log_path(), line)
        except OSError:
            pass
