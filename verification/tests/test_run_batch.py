"""The batch driver (eval.run_batch, D-045 and D-046): planning waves, the spending cap,
sending and collecting against stand-in adapters, retries, resuming, and an end-to-end run
with the fake provider that must decide exactly what mock mode decides. No test reaches a
provider: the adapters are stand-ins and creating a real one is made to fail."""
import importlib.util
import json

import pytest
import yaml

from common import config, pricing, providers
from eval import run_batch as rb
from eval import run_eval
from test_providers import ANTHROPIC_MESSAGE
from test_run_eval import TINY
from testset.generate_cases import ensure_artifacts

SONNET = "claude-sonnet-5-5"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in ("RQ_ALLOW_LIVE", "RQ_MAX_USD", "RQ_BATCH_DIR", "RQ_BATCH_SERIES", "RQ_BATCH_FAKE",
              "RQ_MODELS_FILE", "RQ_LLM_MODE", *rb.KEY_VARS):
        monkeypatch.delenv(k, raising=False)

    def no_real_adapter(provider, client=None):
        raise AssertionError("a test tried to create a real %s adapter" % provider)
    monkeypatch.setattr(providers, "adapter", no_real_adapter)


def req(key, prompt="p1", provider="anthropic", model=SONNET, chars=4000, **kw):
    rec = {"key": key, "prompt_key": prompt, "provider": provider, "model": model, "series": "", "run_tag": "S1",
           "release": "r1", "role": "rebuilder_a", "call_type": "assessment", "expects": "assessment",
           "settings": {"effort": "low", "max_tokens": 8192}, "system": "s" * 100, "user": "u" * (chars - 100)}
    rec.update(kw)
    return rec


def put(store, *recs):
    for r in recs:
        (store.pending_dir / (r["key"] + ".json")).write_text(json.dumps(r))


class Stub:
    """A provider adapter: every request succeeds with ANTHROPIC_MESSAGE unless ``fail`` names
    its key ({key: failure dict}) or ``drop`` lists it (the job ends without a line for it).
    A job is reported as running for ``wait`` status checks."""

    def __init__(self, fail=None, drop=(), wait=0):
        self.jobs, self.polls, self.fail, self.drop, self.wait = {}, {}, dict(fail or {}), set(drop), wait

    def submit(self, items):
        job = "job-%d" % (len(self.jobs) + 1)
        self.jobs[job] = list(items)
        return job

    def status(self, job):
        self.polls[job] = self.polls.get(job, 0) + 1
        return {"state": "ended" if self.polls[job] > self.wait else "running", "detail": "check %d" % self.polls[job]}

    def results(self, job, keys=None):
        for key, _body in self.jobs[job]:
            if key in self.drop:
                continue
            if key in self.fail:
                yield key, None, self.fail[key]
            else:
                yield key, providers.parse("anthropic", ANTHROPIC_MESSAGE), None


def round_of(store, stub, cap=None, sleeps=None):
    return rb.Round(store, {"anthropic": stub, "openai": stub, "gemini": stub}, None, cap, 0.0,
                    log=lambda *a: None, sleep=(sleeps.append if sleeps is not None else lambda s: None))


# ---- planning

def test_plan_waves():
    pend = [req("a1"), req("a2"), req("a3"),                       # one long prompt, three times
            req("b1", prompt="p2"),                                 # sent once
            req("c1", prompt="p3", chars=400), req("c2", prompt="p3", chars=400),  # repeated but short
            req("d1", prompt="p1", model="claude-fable-5-2"), req("d2", prompt="p1", model="claude-fable-5-2"),
            req("o1", prompt="p4", provider="openai", model="openai/gpt-6.2-sol", chars=4000),   # 1000 < 1024
            req("o2", prompt="p4", provider="openai", model="openai/gpt-6.2-sol", chars=4000),
            req("o3", prompt="p5", provider="openai", model="openai/gpt-6.2-sol", chars=4400),
            req("o4", prompt="p5", provider="openai", model="openai/gpt-6.2-sol", chars=4400),
            req("g1", prompt="p6", provider="gemini", model="gemini/gemini-4-hydrogen", chars=20000),
            req("g2", prompt="p6", provider="gemini", model="gemini/gemini-4-hydrogen", chars=20000)]
    first, second = rb.plan_waves(pend)
    f, s = {r["key"]: r for r in first}, {r["key"]: r for r in second}
    assert set(s) == {"a2", "a3", "d2", "o4", "g2"} and set(f) == {r["key"] for r in pend} - set(s)
    assert f["a1"]["cache_ttl"] == "1h" and f["a1"]["cache_group"] and s["a3"]["cache_ttl"] == "1h"
    assert f["d1"]["cache_ttl"] == "1h" and f["o3"]["cache_ttl"] == "30m" and s["o4"]["cache_ttl"] == "30m"
    assert f["g1"]["cache_group"] and f["g1"]["cache_ttl"] is None   # Gemini caches on its own
    for k in ("b1", "c1", "c2", "o1", "o2"):
        assert f[k]["cache_ttl"] is None and not f[k]["cache_group"]
    (only,) = rb.plan_waves(pend, caching=False)
    assert len(only) == len(pend) and not any(r["cache_ttl"] or r["cache_group"] for r in only)
    assert rb.plan_waves([]) == []


def test_reserve_is_an_estimate_from_above():
    r = req("a1")                                                   # 1000 tokens by characters / 4
    assert rb.reserve_usd(r, {}) == pytest.approx((1250 * 2 + 2048 * 10) / 1e6 / 2)
    assert rb.reserve_usd(dict(r, cache_ttl="1h"), {}) == pytest.approx((1250 * 4 + 2048 * 10) / 1e6 / 2)
    assert rb.reserve_usd(r, {SONNET: 100}) == pytest.approx((1250 * 2 + 1024 * 10) / 1e6 / 2)
    assert rb.reserve_usd(r, {SONNET: 5000}) == pytest.approx((1250 * 2 + 8192 * 10) / 1e6 / 2)  # the limit
    actual = pricing.cost(SONNET, providers.parse("anthropic", ANTHROPIC_MESSAGE)["usage"], batch=True)
    assert rb.reserve_usd(dict(r, cache_ttl="1h"), {}) > actual
    with pytest.raises(rb.Refused, match="no price"):
        rb.reserve_usd(req("x", model="unpriced-model"), {})
    assert rb.mean_output([{"model": "m", "output_tokens": 10}, {"model": "m", "output_tokens": 30},
                           {"model": "n"}]) == {"m": 20}


def test_chunks(monkeypatch):
    monkeypatch.setitem(providers.BATCH_LIMITS, "anthropic", {"requests": 2, "bytes": 10 ** 9})
    assert [len(c) for c in rb.chunks([req("k%d" % i) for i in range(5)], "anthropic")] == [2, 2, 1]
    monkeypatch.setitem(providers.BATCH_LIMITS, "anthropic", {"requests": 99, "bytes": 13000})
    assert [len(c) for c in rb.chunks([req("k%d" % i) for i in range(5)], "anthropic")] == [2, 2, 1]


# ---- the store

def test_store(tmp_path):
    store = rb.Store(tmp_path / "b", "provider")
    put(store, req("a1"), req("a2"))
    assert [r["key"] for r in store.pending()] == ["a1", "a2"]
    store.record({"key": "a1", "text": "x"}, {"cost_usd": 0.25, "model": "m", "output_tokens": 7})
    assert [r["key"] for r in store.pending()] == ["a2"] and store.spent() == 0.25
    store.response_path("a2").write_text("{}")            # answered elsewhere: no longer waiting
    assert store.pending() == [] and not list(store.pending_dir.glob("*.json"))
    with pytest.raises(rb.Refused, match="real providers"):
        rb.Store(tmp_path / "b", "fake")                  # fake and real answers never share a directory
    again = rb.Store(tmp_path / "b", "provider")
    assert again.spent() == 0.25


# ---- sending and collecting

def test_round_sends_collects_and_costs(tmp_path):
    store, stub, sleeps = rb.Store(tmp_path / "b", "provider"), Stub(wait=2), []
    pend = [req("a1"), req("a2"), req("b1", prompt="p2")]
    put(store, *pend)
    rnd = round_of(store, stub, cap=1.0, sleeps=sleeps)
    first, second = rb.plan_waves(store.pending())
    rnd.submit_wave(first, 1, 1)
    sent = dict(stub.jobs["job-1"])
    assert sent["a1"]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}   # the copy that writes the cache
    assert "cache_control" not in sent["b1"] and "a2" not in sent
    assert sent["a1"]["output_config"] == {"effort": "low"} and "temperature" not in sent["a1"]
    job = store.state["jobs"][0]
    assert job["id"] == "job-1" and not job["done"] and job["reserve_usd"] > 0
    assert json.loads(store.state_file.read_text())["jobs"][0]["id"] == "job-1"   # saved before polling
    rnd.collect()
    assert len(sleeps) == 2 and store.state["jobs"][0]["done"]
    rnd.submit_wave(second, 1, 2)
    assert dict(stub.jobs["job-2"])["a2"]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    rnd.collect()
    assert store.pending() == []
    rec = json.loads(store.response_path("a1").read_text())
    usage = providers.parse("anthropic", ANTHROPIC_MESSAGE)["usage"]
    assert rec["text"] == "{\"a\": 1}" and rec["stop"] == "end" and rec["usage"] == usage and rec["batch"] is True
    assert rec["cost_usd"] == pytest.approx(pricing.cost(SONNET, usage, batch=True))
    assert rec["run_tag"] == "S1" and rec["role"] == "rebuilder_a" and rec["cache_requested"] == "1h"
    assert json.loads(store.response_path("b1").read_text())["cache_requested"] is None
    lines = store.spend_lines()
    assert len(lines) == 3 and store.spent() == pytest.approx(3 * rec["cost_usd"])
    assert lines[0]["cache_write_tokens"] == 900 and lines[0]["input_tokens"] == 912
    s = rb.summary(store)
    assert s["models"][SONNET]["calls"] == 3 and s["failed_requests"] == 0
    assert s["cost_usd"] == pytest.approx(s["ledger_usd"])


def test_failed_requests_are_retried_then_recorded(tmp_path):
    store = rb.Store(tmp_path / "b", "provider")
    put(store, req("slow"), req("bad", prompt="p2"), req("lost", prompt="p3"), req("fine", prompt="p4"))
    stub = Stub(fail={"slow": {"type": "expired", "message": "not processed", "retry": True},
                      "bad": {"type": "invalid_request_error", "message": "no such field", "retry": False}},
                drop={"lost"})
    rnd = round_of(store, stub)
    for number in (1, 2):
        (wave,) = rb.plan_waves(store.pending())
        rnd.submit_wave(wave, number, 1)
        rnd.collect()
        # the invalid request is recorded at once; the others stay pending and are sent again
        assert sorted(r["key"] for r in store.pending()) == ["lost", "slow"]
    assert json.loads(store.response_path("bad").read_text())["error"]["type"] == "invalid_request_error"
    assert "text" in json.loads(store.response_path("fine").read_text())
    (wave,) = rb.plan_waves(store.pending())
    rnd.submit_wave(wave, 3, 1)
    rnd.collect()
    assert store.pending() == []                           # third failure: recorded as the answer
    slow = json.loads(store.response_path("slow").read_text())
    assert slow["error"] == {"type": "expired", "message": "not processed"} and slow["attempts"] == rb.MAX_ATTEMPTS
    assert json.loads(store.response_path("lost").read_text())["error"]["type"] == "no_result"
    assert len(stub.jobs) == 3 and [len(v) for v in stub.jobs.values()] == [4, 2, 2]
    assert len(store.spend_lines()) == 1 and rb.summary(store)["failed_requests"] == 3


def test_spending_cap_stops_before_submitting(tmp_path):
    store, stub = rb.Store(tmp_path / "b", "provider"), Stub()
    put(store, *[req("k%d" % i, prompt="p%d" % i) for i in range(5)])
    one = rb.reserve_usd(req("k0"), {})
    rnd = round_of(store, stub, cap=2.5 * one)
    (wave,) = rb.plan_waves(store.pending())
    with pytest.raises(rb.BudgetStop, match="leaves no room for 3 of the 5"):
        rnd.submit_wave(wave, 1, 1)
    assert [len(v) for v in stub.jobs.values()] == [2]     # what fits was sent and collected
    assert len(store.pending()) == 3 and store.spent() > 0
    # what has been spent counts against the cap in the next attempt
    rnd = round_of(store, stub, cap=store.spent() + 0.5 * one)
    with pytest.raises(rb.BudgetStop):
        rnd.submit_wave(rb.plan_waves(store.pending())[0], 2, 1)
    assert len(stub.jobs) == 1


def test_jobs_that_are_out_count_against_the_cap(tmp_path):
    store, stub = rb.Store(tmp_path / "b", "provider"), Stub()
    put(store, req("k0", prompt="p0"), req("k1", prompt="p1"))
    one = rb.reserve_usd(req("k0"), {})
    store.state["jobs"].append({"id": "old", "provider": "anthropic", "model": SONNET, "round": 1, "wave": 1,
                                "requests": {}, "reserve_usd": one, "done": False})
    stub.jobs["old"] = []
    rnd = round_of(store, stub, cap=2.5 * one)
    with pytest.raises(rb.BudgetStop):
        rnd.submit_wave(rb.plan_waves(store.pending())[0], 1, 1)
    assert [len(v) for k, v in stub.jobs.items() if k != "old"] == [1]


def test_a_restart_collects_the_jobs_that_are_out(tmp_path):
    store, stub = rb.Store(tmp_path / "b", "provider"), Stub()
    put(store, req("a1"), req("b1", prompt="p2"))
    rnd = round_of(store, stub)
    rnd.submit_wave(rb.plan_waves(store.pending())[0], 1, 1)
    # the process stops here; a new one finds the job in the state file and does not resubmit
    again = rb.Store(tmp_path / "b", "provider")
    assert [j["id"] for j in again.out_jobs()] == ["job-1"]
    round_of(again, stub).collect()
    assert again.pending() == [] and len(stub.jobs) == 1 and again.out_jobs() == []


def test_a_failing_status_check_is_tried_again(tmp_path):
    store, stub, logs = rb.Store(tmp_path / "b", "provider"), Stub(), []
    put(store, req("a1"))
    real_status, real_results, n = stub.status, stub.results, {"status": 0, "results": 0}

    def status(job):
        n["status"] += 1
        if n["status"] <= 2:
            raise ConnectionError("network is down")
        return real_status(job)

    def results(job, keys=None):
        n["results"] += 1
        if n["results"] == 1:
            raise ConnectionError("reset while downloading")
        return real_results(job, keys)
    stub.status, stub.results = status, results
    rnd = rb.Round(store, {"anthropic": stub}, None, None, 0.0, log=logs.append, sleep=lambda s: None)
    rnd.submit_wave(rb.plan_waves(store.pending())[0], 1, 1)
    rnd.collect()
    assert store.pending() == [] and store.response_path("a1").exists() and len(store.spend_lines()) == 1
    assert sum("check failed (ConnectionError" in x for x in logs) == 3
    # a provider that stays unreachable stops the driver; the job stays out for the next run
    put(store, req("b1", prompt="p2"))
    stub.status = lambda job: (_ for _ in ()).throw(ConnectionError("still down"))
    rnd.submit_wave(rb.plan_waves(store.pending())[0], 2, 1)
    with pytest.raises(ConnectionError):
        rnd.collect()
    assert [j["id"] for j in rb.Store(tmp_path / "b", "provider").out_jobs()] == ["job-2"]


# ---- the driver

def scripted_pass(monkeypatch, steps):
    """Replace the evaluation pass: step i (a list of pending records to leave) runs in pass i."""
    calls = []

    def run_pass(job, store, series, fake):
        calls.append((job["out"], series, fake))
        put(store, *(steps[len(calls) - 1] if len(calls) <= len(steps) else []))
        return 0
    monkeypatch.setattr(rb, "run_pass", run_pass)
    return calls


def test_main_usage_errors(tmp_path, monkeypatch, capsys):
    assert rb.main(["--config", "a", "--config", "b", "--out", str(tmp_path / "o")]) == 2
    assert rb.main(["--config", "a", "--config", "b", "--out", "x", "--out", "y", "--limit", "1"]) == 2
    monkeypatch.setenv("RQ_ALLOW_LIVE", "1")               # stand-in adapters only; see the env fixture
    assert rb.main(["--config", "a", "--out", str(tmp_path / "o"), "--batch-dir", str(tmp_path / "b")]) == 2
    assert "RQ_MAX_USD" in capsys.readouterr().err and not (tmp_path / "b").exists()


def test_main_without_permission_only_replays(tmp_path, monkeypatch, capsys):
    calls = scripted_pass(monkeypatch, [[req("a1")]])
    args = ["--config", "c.yaml", "--out", str(tmp_path / "o"), "--batch-dir", str(tmp_path / "b")]
    assert rb.main(args, log=lambda *a: None) == 3
    assert "provider calls are not allowed" in capsys.readouterr().err and len(calls) == 1
    assert (tmp_path / "b" / "pending" / "a1.json").exists()
    assert not (tmp_path / "b" / "spend.jsonl").exists()
    # with every answer recorded, the same command needs no permission and finishes
    store = rb.Store(tmp_path / "b", "provider")
    store.record({"key": "a1", "text": "x", "usage": {}, "model": SONNET})
    calls = scripted_pass(monkeypatch, [[]])
    assert rb.main(args, log=lambda *a: None) == 0


def test_only_what_a_pass_asks_for_is_sent(tmp_path, monkeypatch):
    store = rb.Store(tmp_path / "b", "provider")
    put(store, req("stale", prompt="old"))                 # left by another run, or by an older prompt
    stub = Stub()
    scripted_pass(monkeypatch, [[req("a1")]])
    monkeypatch.setenv("RQ_ALLOW_LIVE", "1")               # stand-in adapters only; see the env fixture
    monkeypatch.setenv("RQ_MAX_USD", "1")
    assert rb.main(["--config", "c.yaml", "--out", str(tmp_path / "o"), "--batch-dir", str(tmp_path / "b"),
                    "--poll", "0"], adapters={"anthropic": stub}, log=lambda *a: None) == 0
    assert [k for items in stub.jobs.values() for k, _ in items] == ["a1"]
    assert not store.response_path("stale").exists()


def test_main_rounds_until_nothing_is_pending(tmp_path, monkeypatch):
    stub, logs = Stub(wait=1), []
    calls = scripted_pass(monkeypatch, [[req("a1"), req("a2")], [req("j1", prompt="p9", model="claude-fable-5-2")]])
    monkeypatch.setenv("RQ_ALLOW_LIVE", "1")               # stand-in adapters only; see the env fixture
    monkeypatch.setenv("RQ_MAX_USD", "1")
    code = rb.main(["--config", "c.yaml", "--out", str(tmp_path / "o"), "--batch-dir", str(tmp_path / "b"),
                    "--series", "rep1", "--poll", "0"], adapters={"anthropic": stub}, log=logs.append,
                   sleep=lambda s: None)
    assert code == 0 and len(calls) == 3 and calls[0] == (str(tmp_path / "o"), "rep1", False)
    assert [len(v) for v in stub.jobs.values()] == [1, 1, 1]   # a1, then a2 after it (cache), then j1
    s = json.loads((tmp_path / "b" / "state" / "summary.json").read_text())
    assert s["kind"] == "provider" and s["models"][SONNET]["calls"] == 2 and s["models"]["claude-fable-5-2"]["calls"] == 1
    assert any("finished after 3 pass(es)" in x for x in logs)


def test_main_stops_at_the_cap_and_at_max_rounds(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RQ_ALLOW_LIVE", "1")               # stand-in adapters only; see the env fixture
    monkeypatch.setenv("RQ_MAX_USD", "0.000001")
    scripted_pass(monkeypatch, [[req("a1")]])
    stub = Stub()
    args = ["--config", "c.yaml", "--out", str(tmp_path / "o"), "--poll", "0"]
    assert rb.main(args + ["--batch-dir", str(tmp_path / "b")], adapters={"anthropic": stub},
                   log=lambda *a: None) == 5
    assert stub.jobs == {} and "Raise RQ_MAX_USD" in capsys.readouterr().err
    monkeypatch.setenv("RQ_MAX_USD", "5")
    stub = Stub(fail={"a1": {"type": "overloaded_error", "message": "busy", "retry": True}})
    scripted_pass(monkeypatch, [[req("a1")], [req("a1")]])  # every pass asks for it again
    assert rb.main(args + ["--batch-dir", str(tmp_path / "b2"), "--max-rounds", "2"],
                   adapters={"anthropic": stub}, log=lambda *a: None, sleep=lambda s: None) == 4


def test_a_pass_never_sees_the_keys(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, env, cwd):
        seen.update(cmd=cmd, env=env)
        return type("R", (), {"returncode": 0})()
    monkeypatch.setattr(rb.subprocess, "run", fake_run)
    for k in rb.KEY_VARS:
        monkeypatch.setenv(k, "offline-test-not-a-key")
    monkeypatch.setenv("RQ_ALLOW_LIVE", "1")               # only to show that it is not passed on
    store = rb.Store(tmp_path / "b", "provider")
    assert rb.run_pass({"config": "c.yaml", "out": "o", "only": "S1", "limit": 2}, store, "rep1", False) == 0
    assert not any(k in seen["env"] for k in rb.KEY_VARS) and "RQ_ALLOW_LIVE" not in seen["env"]
    assert seen["env"]["RQ_BATCH_SERIES"] == "rep1" and "RQ_BATCH_FAKE" not in seen["env"]
    assert seen["env"]["RQ_BATCH_DIR"] == str((tmp_path / "b").resolve())
    assert seen["cmd"][1:] == ["-m", "eval.run_eval", "--mode", "batch", "--config", "c.yaml", "--out", "o",
                               "--only", "S1", "--limit", "2"]
    rb.run_pass({"config": "c.yaml", "out": "o"}, store, "", True)
    assert seen["env"]["RQ_BATCH_FAKE"] == "1"


# ---- end to end with the fake provider

def _compare():
    spec = importlib.util.spec_from_file_location("compare_runs", config.REPO_ROOT / "verification" / "compare_runs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rows_of(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_fake_batch_run_decides_what_mock_decides(tmp_path, capsys):
    ensure_artifacts()
    cfg = tmp_path / "tiny.yaml"
    cfg.write_text(yaml.safe_dump(TINY, sort_keys=False))
    quiet = lambda *a: None
    assert run_eval.main(["--mode", "mock", "--config", str(cfg), "--out", str(tmp_path / "mock")]) == 0
    out = tmp_path / "batch"
    args = ["--provider", "fake", "--config", str(cfg), "--out", str(out)]
    assert rb.main(args, log=quiet) == 0
    cmp = _compare()
    assert cmp.compare(cmp.load(tmp_path / "mock" / "runs.jsonl"), cmp.load(out / "runs.jsonl")) == []
    rows = rows_of(out / "runs.jsonl")
    assert {r["mode"] for r in rows} == {"batch-fake"} and {r["status"] for r in rows} == {"ok"}
    calls = [c for r in rows for c in r["calls"]]
    assert calls and all(c["batch"] is True and c["estimator"] == "fake" for c in calls)
    assert "These are not evaluation results" in (out / "tables.md").read_text()
    store = rb.Store(out / "batch", "fake")
    answered = len(list(store.responses_dir.glob("*.json")))
    assert answered == len(calls) and store.pending() == [] and store.out_jobs() == []
    assert store.spent() == 0 and all(x["simulated_cost_usd"] > 0 for x in store.spend_lines())
    jobs = len(store.state["jobs"])
    # the same command again: every answer is recorded, so one pass and no new job
    logs = []
    assert rb.main(args, log=logs.append) == 0
    assert any("finished after 1 pass(es)" in x for x in logs)
    assert len(rb.Store(out / "batch", "fake").state["jobs"]) == jobs
    assert cmp.compare(cmp.load(tmp_path / "mock" / "runs.jsonl"), cmp.load(out / "runs.jsonl")) == []
    # another series is another run: its calls are made again, none is shared
    assert rb.main(args + ["--series", "rep2", "--only", "T1", "--limit", "1"], log=quiet) == 0
    assert len(list(store.responses_dir.glob("*.json"))) > answered
    # fake answers can neither be used as provider answers nor land in output/results/
    assert rb.main(["--config", str(cfg), "--out", str(out), "--batch-dir", str(out / "batch")], log=quiet) == 2
    results = config.REPO_ROOT / "output" / "results"
    before = sorted(p.name for p in results.iterdir()) if results.exists() else None
    assert rb.main(["--provider", "fake", "--config", str(cfg), "--out", str(results / "x"),
                    "--batch-dir", str(tmp_path / "b2")], log=quiet) == 2
    assert (sorted(p.name for p in results.iterdir()) if results.exists() else None) == before
    capsys.readouterr()
