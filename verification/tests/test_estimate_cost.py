"""eval.estimate_cost on synthetic inputs, with totals computed by hand."""
import json

import pytest
import yaml

from eval import estimate_cost as ec

# A at 1/2 USD per million tokens, B unpriced, C local (free), quorum Q at 10/20, Q2 at 5/10.
MODELS = {
    "agents": {"quorum": {"model": "Q", "fallback": "Q2"}, "rebuilder_a": {"model": "A"},
               "rebuilder_b": {"model": "B"}, "rebuilder_c": {"model": "C"}},
    "prices": {"Q": {"input": 10, "output": 20}, "Q2": {"input": 5, "output": 10},
               "A": {"input": 1, "output": 2},
               "B": {"input": None, "output": None}, "C": {"local": True}},
}


def call(role, call_type, tin=100, tout=10):
    return {"role": role, "call_type": call_type, "status": "ok", "input_tokens": tin, "output_tokens": tout,
            "estimator": "chars/4"}


ASSESS = [call(r, "assessment") for r in ("rebuilder_a", "rebuilder_b", "rebuilder_c")]
FOLLOW = [call(r, "followup_answer") for r in ("rebuilder_a", "rebuilder_b", "rebuilder_c")]


def row(variant, case_id, policy, diffs, calls, config=None, quorum_model="Q"):
    return {"variant": variant, "config": config or variant, "case_id": case_id, "policy": policy,
            "status": "ok", "real_differences": diffs, "quorum_model": quorum_model, "faults": {},
            "rebuilders": {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "ok"}, "calls": calls}


def mock_rows():
    return [
        # one of the two real differences disputed: 3 follow-ups and 1 judge call
        row("S1", "c1", "quorum_verified", 2, ASSESS + FOLLOW + [call("quorum", "judge")]),
        row("S1", "c2", "quorum_verified", 0, []),
        row("B2", "c1", "single", 2, [call("rebuilder_a", "assessment")]),
    ]


def sample_rows():  # both differences of c1 disputed: dispute rate 1.0 against the mock's 0.5
    return [row("S1", "c1", "quorum_verified", 2, ASSESS + FOLLOW * 2 + [call("quorum", "judge")] * 2),
            row("S1", "c2", "quorum_verified", 0, [])]


def stat(tin, tout):
    return {"input_tokens": {"mean": tin, "max": tin}, "output_tokens": {"mean": tout, "max": tout}}


TOKEN_COUNTS = {"available": True, "sample_complete": True, "estimators": ["chars/4"], "by_role_call_type": {
    "rebuilder_a/assessment": dict(stat(1000, 100), role="rebuilder_a"),
    "rebuilder_b/assessment": dict(stat(2000, 100), role="rebuilder_b"),
    "rebuilder_c/assessment": dict(stat(500, 50), role="rebuilder_c"),
    "rebuilder_a/followup_answer": dict(stat(300, 30), role="rebuilder_a"),
    "rebuilder_b/followup_answer": dict(stat(300, 30), role="rebuilder_b"),
    # rebuilder_c/followup_answer missing: falls back to the mock run's 100/10
    "quorum/judge": dict(stat(400, 40), role="quorum"),
}}


def run(**kw):
    kw.setdefault("quorum_models", ("Q", "Q2"))
    kw.setdefault("repeat_configs", ("S1",))
    return ec.estimate(mock_rows(), TOKEN_COUNTS, sample_rows(), MODELS, set(), **kw)


def test_low_expected_high_by_hand():
    est = run()
    # per million tokens: A assessment 1000*1 + 100*2 = 1200; A follow-up 300 + 60 = 360;
    # Q judge 400*10 + 40*20 = 4800; C costs nothing; B is unpriced.
    t = est["totals"]
    assert t["low"]["one"]["usd"] == pytest.approx((1200 + 360 + 4800 + 1200) / 1e6)
    assert t["low"]["one"]["calls"] == 8 and t["low"]["one"]["unpriced_calls"] == 2
    # expected: follow-ups and judge calls times (1.0 / 0.5) = 2
    assert est["dispute"]["ratio"] == pytest.approx(2.0)
    assert est["dispute"]["sample"]["rate"] == 1.0 and est["dispute"]["mock"]["rate"] == 0.5
    assert t["expected"]["one"]["usd"] == pytest.approx((1200 + 2 * 360 + 2 * 4800 + 1200) / 1e6)
    assert t["expected"]["one"]["calls"] == 12 and t["expected"]["one"]["unpriced_calls"] == 3
    # high: S1 c1 has 2 real differences: 2 follow-ups per ok rebuilder and 2 judge calls;
    # B2 (not quorum_verified) as logged; tokens times 1.3
    assert t["high"]["one"]["usd"] == pytest.approx(1.3 * (1200 + 2 * 360 + 2 * 4800 + 1200) / 1e6)
    assert t["high"]["one"]["calls"] == 12
    # three repetitions; the plan repeats only S1 twice more
    s1_low = (1200 + 360 + 4800) / 1e6
    assert t["low"]["full_x"]["usd"] == pytest.approx(3 * t["low"]["one"]["usd"])
    assert t["low"]["plan"]["usd"] == pytest.approx(t["low"]["one"]["usd"] + 2 * s1_low)
    assert t["low"]["repeated_variants"] == ["S1"]
    # quorum on Q2: the judge call costs 400*5 + 40*10 = 2400 instead of 4800
    assert est["by_quorum"]["Q2"]["low"]["one"]["usd"] == pytest.approx((1200 + 360 + 2400 + 1200) / 1e6)
    # pilot: 10 cases each of S1, S2 (absent) and B2, from per-case means
    pilot = run(pilot_variants=("S1", "S2", "B2"))
    assert pilot["pilot_present"] == ["S1", "B2"]
    assert pilot["pilot"]["low"] == pytest.approx(10 * (s1_low / 2 + 1200 / 1e6))
    assert pilot["pilot_calls"]["low"] == pytest.approx(10 * (7 / 2 + 1))


def test_missing_prices_are_listed_and_only_illustrated():
    est = run()
    assert est["unpriced_models"] == ["B"]
    # B's calls: one assessment (2000 in, 100 out) and one follow-up (300, 30); at A's price
    ill = est["illustration"]["low"]
    assert (ill["calls"], ill["in"], ill["out"]) == (2, 2300, 130)
    assert ill["usd"] == pytest.approx((2300 * 1 + 130 * 2) / 1e6)
    text = ec.render(est, inputs=[("x", None)], estimators=["chars/4"], limits=[], largest=[])
    head = text.split("## Unpriced models")[0]
    assert "Illustration only" not in head and "%.4f" % ill["usd"] not in head.split("## Summary")[-1]
    assert "Illustration only, not an estimate" in text
    summary = text.split("## Summary")[1]
    assert "| One repetition of the full matrix | 0.0076 | 0.0127 | 0.0165 |" in summary
    assert "not costed: `B`" in summary
    # an unpriced quorum model is counted but not costed
    est = run(quorum_models=("Q", "Qx"))
    assert "Qx" in est["unpriced_models"]
    assert est["by_quorum"]["Qx"]["low"]["one"]["usd"] == pytest.approx((1200 + 360 + 1200) / 1e6)
    # connectivity and refusal checks: 6 calls per configured model at its assessment size
    checks = {c["model"]: c for c in run()["checks"]}
    assert set(checks) == {"A", "B", "C", "Q", "Q2"} and checks["B"]["usd"] is None
    assert checks["A"]["usd"] == pytest.approx(6 * 1200 / 1e6)
    assert checks["Q2"]["used"] == ["quorum fallback"]


def test_fallback_sizes_and_missing_sample():
    est = run()
    s = est["sizes"][("rebuilder_c", "followup_answer")]
    assert s["source"] == "mock run (fallback)" and (s["in"], s["out"]) == (100, 10)
    assert est["sizes"][("rebuilder_a", "assessment")]["source"] == "sample"
    # no sample at all: mock sizes everywhere, ratio 1 with a note
    est = ec.estimate(mock_rows(), {"available": False, "reason": "not run"}, None, MODELS, set(),
                      quorum_models=("Q",))
    assert {v["source"] for v in est["sizes"].values()} == {"mock run (fallback)"}
    assert est["dispute"]["ratio"] == 1.0 and "not available" in est["dispute"]["note"]
    assert "not run" in est["token_counts_status"]
    # the mock made no judge call on the sample's cases: ratio undefined, taken as 1
    rows = [r for r in mock_rows() if r["variant"] == "B2"] + [row("S1", "c1", "quorum_verified", 2, ASSESS)]
    est = ec.estimate(rows, TOKEN_COUNTS, sample_rows(), MODELS, set(), quorum_models=("Q",))
    assert est["dispute"]["ratio"] == 1.0 and "no judge call" in est["dispute"]["note"]


def test_fixed_quorum_model_is_kept():
    rows = mock_rows() + [row("O1-S1", "c1", "quorum_verified", 2, [call("quorum", "judge")],
                              config="O1", quorum_model="Q2")]
    est = ec.estimate(rows, TOKEN_COUNTS, None, MODELS, {"O1-S1"}, quorum_models=("Q",))
    assert est["models"]["O1-S1"]["quorum"] == "Q2" and est["models"]["S1"]["quorum"] == "Q"
    assert est["per"]["low"]["O1-S1"]["usd"] == pytest.approx(2400 / 1e6)


def test_main_writes_a_deterministic_file(tmp_path, monkeypatch):
    smoke = tmp_path / "smoke"
    (smoke / "mock").mkdir(parents=True)
    (smoke / "mock" / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in mock_rows()))
    (smoke / "token-counts.json").write_text(json.dumps(TOKEN_COUNTS))
    models = tmp_path / "models.yaml"
    text = yaml.safe_dump({"agents": MODELS["agents"]}) + "prices:\n" + "".join(
        "  %s: %s%s\n" % (m, json.dumps(p), "  # prompts up to 100k tokens" if m == "A" else "")
        for m, p in MODELS["prices"].items())
    assert yaml.safe_load(text) == MODELS
    models.write_text(text)
    monkeypatch.setenv("RQ_MODELS_FILE", str(models))
    args = ["--smoke-dir", str(smoke), "--quorum-models", "Q,Q2", "--repeat-configs", "S1"]
    assert ec.main(args) == 0
    first = (smoke / "cost-estimate.md").read_bytes()
    assert ec.main(args) == 0
    assert (smoke / "cost-estimate.md").read_bytes() == first
    text = first.decode()
    assert "`<smoke-dir>/agent/runs.jsonl` (not found)" in text
    assert text.rstrip().split("\n## ")[-1].startswith("Summary")
    assert "real tokenizers may differ by 20% or more" in text
    assert "The price of `A` applies to prompts up to 100000 tokens" in text
    assert "1000 tokens in the agent-answered sample; 100 tokens in the mock run" in text
    assert "20" + "26-" not in text and "UTC" not in text  # no timestamp
    # no mock run: refused, nothing written
    assert ec.main(["--smoke-dir", str(tmp_path / "empty")]) == 2
    assert not (tmp_path / "empty" / "cost-estimate.md").exists()


# ---------------------------------------------------------------- another test set (mock-prompts)

def other_rows():
    """Another test set's mock run: large prompts, every one of the 4 real differences disputed."""
    big = [call(r, "assessment", tin=5000, tout=7) for r in ("rebuilder_a", "rebuilder_b", "rebuilder_c")]
    fol = [call(r, "followup_answer", tin=800, tout=9) for r in ("rebuilder_a", "rebuilder_b", "rebuilder_c")]
    return [row("RS1", "r1", "quorum_verified", 4, big + fol * 4 + [call("quorum", "judge", tin=900, tout=9)] * 4),
            row("RB2", "r1", "single", 4, [call("rebuilder_a", "assessment", tin=6000, tout=7)])]


def test_mock_prompts_sizing_by_hand():
    est = ec.estimate(other_rows(), TOKEN_COUNTS, sample_rows(), MODELS, set(), quorum_models=("Q",),
                      repeat_configs=("RS1",), sizing="mock-prompts", ratio_rows=mock_rows())
    s = est["sizes"]
    # inputs: the mock run's logged prompts (rebuilder_a: (5000 + 6000) / 2)
    assert s[("rebuilder_a", "assessment")]["in"] == 5500 and s[("rebuilder_b", "assessment")]["in"] == 5000
    assert s[("quorum", "judge")]["in"] == 900 and s[("rebuilder_a", "followup_answer")]["in"] == 800
    # assessment output: the sample's 10 tokens over 2 differences = 5 per difference, times 4
    assert est["per_difference"]["rebuilder_a"] == {"output_tokens": 10.0, "differences": 2, "calls": 1,
                                                    "rate": 5.0}
    a = s[("rebuilder_a", "assessment")]
    assert a["out"] == 20 and "5.00 per difference x 4.00" in a["source"]
    # follow-up and judge outputs: the sample's means; rebuilder_c's follow-up is not in it
    assert s[("rebuilder_a", "followup_answer")]["out"] == 30 and s[("quorum", "judge")]["out"] == 40
    assert s[("rebuilder_c", "followup_answer")]["out"] == 9
    assert "no sample figure" in s[("rebuilder_c", "followup_answer")]["source"]
    # the ratio is the sample's against the toy mock's (2.0), but this run already disputes every
    # difference, so expected is capped at the high plan's calls
    assert est["dispute"]["ratio"] == pytest.approx(2.0)
    o = est["this_mock"]
    assert (o["judge_calls"], o["real_differences"], o["rate"], o["direct_judges"]) == (4, 4, 1.0, 4.0)
    assert {c[0] for c in o["capped"]} == {"RS1"} and ("RS1", "quorum", "judge") in o["capped"]
    t = est["totals"]
    assert t["expected"]["one"]["calls"] == t["high"]["one"]["calls"] == t["low"]["one"]["calls"] == 20
    # by hand, low: A assessments (5000*1 + 20*2) + (6000*1 + 20*2), A follow-ups 4 * (800 + 60),
    # judge 4 * (900*10 + 40*20); B unpriced, C free
    assert t["low"]["one"]["usd"] == pytest.approx((5040 + 6040 + 4 * 860 + 4 * 9800) / 1e6)
    assert t["expected"]["one"]["usd"] == pytest.approx(t["low"]["one"]["usd"])
    text = ec.render(est, inputs=[("x", None)], estimators=["chars/4"], limits=[], largest=[], title="T")
    assert text.startswith("# T\n") and "toy sample's mean output per difference" in text
    assert "capped at one dispute per real difference" in text
    assert "this configuration's mock run: 4 judge" in text
    with pytest.raises(ValueError, match="sizing"):
        ec.estimate(other_rows(), TOKEN_COUNTS, sample_rows(), MODELS, set(), sizing="guess")


def test_sample_sizing_is_unchanged_by_the_new_options():
    a = ec.estimate(mock_rows(), TOKEN_COUNTS, sample_rows(), MODELS, set(), quorum_models=("Q",))
    b = ec.estimate(mock_rows(), TOKEN_COUNTS, sample_rows(), MODELS, set(), quorum_models=("Q",),
                    sizing="sample", ratio_rows=None)
    assert a["totals"] == b["totals"] and a["this_mock"] is None and a["per_difference"] is None
    kw = dict(inputs=[("x", None)], estimators=["chars/4"], limits=[], largest=[])
    assert ec.render(a, **kw) == ec.render(b, **kw, title="Cost estimate for the real run")
    assert ec.render(a, **kw).startswith("# Cost estimate for the real run\n")
