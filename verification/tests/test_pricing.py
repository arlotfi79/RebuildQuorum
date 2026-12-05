"""Prices and call costs (common.pricing, D-045 and D-046)."""
import pytest

from common import config, pricing

SONNET = {"input": 2, "output": 10, "cache_read": 0.10, "cache_write": {"5m": 2.50, "1h": 4}}
M = 1_000_000


def test_plain_call():
    assert pricing.compute(2, 10, SONNET, input_tokens=M, output_tokens=M) == pytest.approx(12.0)


def test_batch_discount_applies_to_everything():
    full = pricing.compute(2, 10, SONNET, input_tokens=M, output_tokens=M, cache_read_tokens=400_000,
                           cache_write_tokens=100_000, cache_write_ttl="1h")
    half = pricing.compute(2, 10, SONNET, input_tokens=M, output_tokens=M, cache_read_tokens=400_000,
                           cache_write_tokens=100_000, cache_write_ttl="1h", batch=True, discount=0.5)
    assert half == pytest.approx(full / 2)
    # the discount is ignored for a call that did not go through a batch
    assert pricing.compute(2, 10, SONNET, input_tokens=M, output_tokens=0, discount=0.5) == pytest.approx(2.0)


def test_cache_tokens_are_parts_of_the_input():
    c = pricing.compute(2, 10, SONNET, input_tokens=M, output_tokens=0, cache_read_tokens=400_000,
                        cache_write_tokens=100_000, cache_write_ttl="5m")
    assert c == pytest.approx(0.5 * 2 + 0.4 * 0.10 + 0.1 * 2.50)
    # counts larger than the prompt never give a negative plain part
    assert pricing.compute(2, 10, SONNET, input_tokens=10, output_tokens=0, cache_read_tokens=50) == \
        pytest.approx(50 * 0.10 / 1e6)


def test_write_price_by_lifetime():
    assert pricing.write_price(SONNET, 2, "5m") == 2.50
    assert pricing.write_price(SONNET, 2, "1h") == 4
    assert pricing.write_price(SONNET, 2, None) == 4       # unknown lifetime: the highest
    assert pricing.write_price(SONNET, 2, "7d") == 4
    assert pricing.write_price({"cache_write": 3}, 2, "1h") == 3
    assert pricing.write_price({}, 2, "1h") == 2            # no cache price: the input price


def test_a_missing_cache_price_never_lowers_the_cost():
    usage = dict(input_tokens=M, output_tokens=0, cache_read_tokens=M)
    assert pricing.compute(2, 10, {}, **usage) == pytest.approx(2.0)
    assert pricing.compute(2, 10, SONNET, **usage) == pytest.approx(0.10)


def test_cache_read_batch_overrides_the_discounted_read_price():
    gem = {"input": 1.50, "output": 7.50, "cache_read": 0.075, "cache_read_batch": 0.075}
    c = pricing.compute(1.50, 7.50, gem, input_tokens=M, output_tokens=0, cache_read_tokens=M,
                        batch=True, discount=0.5)
    assert c == pytest.approx(0.075)
    del gem["cache_read_batch"]
    c = pricing.compute(1.50, 7.50, gem, input_tokens=M, output_tokens=0, cache_read_tokens=M,
                        batch=True, discount=0.5)
    assert c == pytest.approx(0.0375)


def test_cost_reads_the_models_file():
    models = {"agents": {"a": {"model": "local-m", "local": True}},
              "prices": {"m": SONNET, "half": {"input": 1}}, "batch": {"discount": 0.5}}
    assert pricing.cost("m", {"input_tokens": 1000, "output_tokens": 100}, models=models) == pytest.approx(0.003)
    assert pricing.cost("m", {"input_tokens": 1000, "output_tokens": 100}, batch=True, models=models) == \
        pytest.approx(0.0015)
    assert pricing.cost("local-m", {"input_tokens": 1000, "output_tokens": 100}, models=models) == 0.0
    assert pricing.cost("nobody", {"input_tokens": 1}, models=models) is None
    assert pricing.cost("half", {"input_tokens": 1}, models=models) is None  # no output price
    assert pricing.batch_discount({"batch": {"discount": 7}}) == 1.0  # nonsense is ignored
    assert pricing.batch_discount({}) == 1.0


def test_production_prices(monkeypatch):
    """The cache and batch prices of the paid run's models, as checked on 2026-11-29."""
    monkeypatch.delenv("RQ_MODELS_FILE", raising=False)
    models = config.load_models()
    assert pricing.batch_discount(models) == 0.5
    u = {"input_tokens": M, "output_tokens": M}
    assert pricing.cost("claude-fable-5-2", u, models=models) == pytest.approx(48.0)
    assert pricing.cost("claude-fable-5-2", u, batch=True, models=models) == pytest.approx(24.0)
    assert pricing.cost("claude-sonnet-5-5", u, batch=True, models=models) == pytest.approx(6.0)
    assert pricing.cost("openai/gpt-6.2-sol", u, batch=True, models=models) == pytest.approx(6.0)
    assert pricing.cost("gemini/gemini-4-hydrogen", u, batch=True, models=models) == pytest.approx(4.5)
    w = {"input_tokens": M, "output_tokens": 0, "cache_write_tokens": M, "cache_write_ttl": "1h"}
    assert pricing.cost("claude-fable-5-2", w, models=models) == pytest.approx(16.0)
    assert pricing.cost("claude-sonnet-5-5", w, batch=True, models=models) == pytest.approx(2.0)
    r = {"input_tokens": M, "output_tokens": 0, "cache_read_tokens": M}
    assert pricing.cost("claude-fable-5-2", r, batch=True, models=models) == pytest.approx(0.10)
    assert pricing.cost("openai/gpt-6.2-sol", r, batch=True, models=models) == pytest.approx(0.05)
    assert pricing.cost("gemini/gemini-4-hydrogen", r, batch=True, models=models) == pytest.approx(0.075)
