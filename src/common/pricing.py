"""Prices and the cost of one model call, from ``configs/models.yaml`` (D-045, D-046).

A price entry is USD per million tokens::

    claude-fable-5-2: {input: 8, output: 40, cache_read: 0.20, cache_write: {5m: 10, 1h: 16}}

``input`` and ``output`` are required. ``cache_read`` is the price of input tokens read from
the provider's prompt cache and ``cache_write`` the price of input tokens written to it, one
number or one per cache lifetime. A missing cache price falls back to the input price (for a
write of unknown lifetime, to the highest write price), so a missing entry can only make a
cost look higher, never lower. The top-level ``batch: {discount: 0.5}`` is the factor the
providers apply to requests sent through their batch interfaces; ``cache_read_batch`` on an
entry overrides the discounted cache-read price where a provider says otherwise.

Token counts follow one convention everywhere in this project: ``input_tokens`` is the whole
prompt, and ``cache_read_tokens`` and ``cache_write_tokens`` are the parts of it that were
read from or written to the cache. ``output_tokens`` is everything billed as output,
reasoning included.
"""
from __future__ import annotations

from . import config


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def entry(model: str, models: dict | None = None) -> dict | None:
    cfg = config.load_models() if models is None else models
    p = (cfg.get("prices") or {}).get(model)
    return p if isinstance(p, dict) else None


def is_local(model: str, models: dict | None = None) -> bool:
    cfg = config.load_models() if models is None else models
    if (entry(model, cfg) or {}).get("local"):
        return True
    return any(isinstance(a, dict) and a.get("model") == model and a.get("local")
               for a in (cfg.get("agents") or {}).values())


def batch_discount(models: dict | None = None) -> float:
    cfg = config.load_models() if models is None else models
    d = (cfg.get("batch") or {}).get("discount")
    return float(d) if isinstance(d, (int, float)) and 0 < d <= 1 else 1.0


def write_price(extra: dict, p_in: float, ttl: str | None) -> float:
    cw = extra.get("cache_write")
    if isinstance(cw, dict):
        vals = [float(v) for v in cw.values() if isinstance(v, (int, float))]
        if ttl is not None and isinstance(cw.get(str(ttl)), (int, float)):
            return float(cw[str(ttl)])
        return max(vals) if vals else p_in
    return float(cw) if isinstance(cw, (int, float)) else p_in


def compute(p_in: float, p_out: float, extra: dict | None, *, input_tokens, output_tokens,
            cache_read_tokens=0, cache_write_tokens=0, cache_write_ttl=None, batch=False,
            discount: float = 1.0) -> float:
    """USD for one call at the given input and output prices. ``extra`` is the model's whole
    price entry (for the cache prices); ``discount`` applies only when ``batch`` is true."""
    extra = extra or {}
    total_in, read, written = _num(input_tokens), _num(cache_read_tokens), _num(cache_write_tokens)
    plain = max(total_in - read - written, 0.0)
    p_read = float(extra["cache_read"]) if isinstance(extra.get("cache_read"), (int, float)) else p_in
    p_write = write_price(extra, p_in, cache_write_ttl)
    f = discount if batch else 1.0
    read_cost = read * p_read * f
    if batch and isinstance(extra.get("cache_read_batch"), (int, float)):
        read_cost = read * float(extra["cache_read_batch"])
    return (plain * p_in * f + read_cost + written * p_write * f
            + _num(output_tokens) * p_out * f) / 1e6


def cost(model: str, usage: dict, *, batch: bool = False, models: dict | None = None) -> float | None:
    """USD for one call of ``model`` with the given usage (the keys of ``compute``). 0 for a
    local model, None when the model has no input and output price."""
    cfg = config.load_models() if models is None else models
    if is_local(model, cfg):
        return 0.0
    p = entry(model, cfg)
    if not p or not isinstance(p.get("input"), (int, float)) or not isinstance(p.get("output"), (int, float)):
        return None
    return compute(float(p["input"]), float(p["output"]), p,
                   input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                   cache_read_tokens=usage.get("cache_read_tokens"),
                   cache_write_tokens=usage.get("cache_write_tokens"),
                   cache_write_ttl=usage.get("cache_write_ttl"), batch=batch,
                   discount=batch_discount(cfg))
