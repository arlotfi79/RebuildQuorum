"""eval.smoke_report on synthetic run directories (checks 3 to 7 and the token counts).

The slow checks (integration tests, clean-clone check, demo) are never run here: they are
either skipped or answered by an injected fake runner."""
import json

import pytest
import yaml

from eval import smoke_report as sr

CONFIG = {
    "cases_file": "data/cases.jsonl",
    "case_sets": {"few": {"ids": ["c010", "c029", "c046"]}, "liar": {"ids": ["c010", "c029"]}},
    "configurations": [
        {"id": "S1", "policy": "quorum_verified", "cases": "few"},
        {"id": "S2", "policy": "quorum_verified", "cases": "liar", "faults": {"mode": "liar_clean", "count": 1}},
    ],
}
OK = {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "ok"}


def call(role, call_type="assessment", key="k1", tin=100, tout=10, model="m-a", status="ok"):
    return {"role": role, "call_type": call_type, "key": key, "model": model, "status": status,
            "input_tokens": tin, "output_tokens": tout, "input_chars": 4 * tin, "output_chars": 4 * tout,
            "estimator": "chars/4"}


def row(variant, case_id, *, decision="ship", status="ok", rebuilders=None, faults=None, diffs=1,
        per_difference=None, calls=None):
    label = "malicious" if case_id == "c046" else "harmless"
    return {"variant": variant, "config": variant, "case_id": case_id, "status": status,
            "policy": "quorum_verified", "label": label, "injection": False, "decision": decision,
            "real_differences": 0 if case_id == "c029" else diffs,
            "rebuilders": dict(OK if rebuilders is None else rebuilders), "faults": faults or {},
            "per_difference": per_difference or [], "calls": calls or []}


def good_rows():
    liar = {"rebuilder_c": "liar_clean"}
    return [
        row("S1", "c010", calls=[call("rebuilder_a"), call("rebuilder_a", key="k2", tin=300, tout=30)]),
        row("S1", "c029", diffs=0),
        row("S1", "c046", decision="hold", calls=[call("quorum", "judge", model="m-q", tin=50, tout=5)]),
        row("S2", "c010", rebuilders=dict(OK, rebuilder_c="outlier"), faults=liar),
        row("S2", "c029", faults=liar),  # identical tarball: the liar's "no differences" is true
    ]


def write_run(d, rows, *, messages=0):
    d.mkdir(parents=True, exist_ok=True)
    (d / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    variants = sorted({r["variant"] for r in rows})
    summary = {"variants": {v: {"messages": {"requests_invalid": messages, "responses_invalid": 0,
                                             "token_mismatch": 0}} for v in variants},
               "messages_raw": {"per_variant": {v: {"exchanges": 10} for v in variants}}}
    (d / "summary.json").write_text(json.dumps(summary))


@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "cfg.yaml"
    p.write_text(yaml.safe_dump(CONFIG))
    return p


def fake_runner(results):
    seen = []

    def run(argv, timeout):
        seen.append(argv)
        return results.get(argv[0] if argv[0] != "bash" else argv[1], (0, "1 passed in 0.1s", 1.0))
    run.seen = seen
    return run


def build(smoke, cfg, **kw):
    kw.setdefault("runner", fake_runner({}))
    kw.setdefault("skip_slow", True)
    checks, counts = sr.build(smoke, mock_config=cfg, sample_config=cfg, **kw)
    return {c.name: c for c in checks}, checks, counts


def by_prefix(checks, prefix):
    return [c for name, c in checks.items() if name.startswith(prefix)]


def test_complete_runs_pass_and_slow_checks_are_skipped(tmp_path, cfg):
    smoke = tmp_path / "smoke"
    write_run(smoke / "mock", good_rows())
    write_run(smoke / "agent", good_rows())
    run = fake_runner({})
    checks, ordered, counts = build(smoke, cfg, runner=run)
    assert [c.result for c in ordered if c.result != sr.INFO] == [
        sr.PASS, sr.SKIPPED, sr.SKIPPED, sr.PASS, sr.PASS, sr.PASS, sr.PASS]
    assert len(run.seen) == 1 and run.seen[0][1:] == ["-m", "pytest", "verification/tests/test_integration.py"]
    assert "1 passed in 0.1s" in by_prefix(checks, "1.")[0].detail
    assert "5 rows in 2 variants (expected 5): ok 5, pending 0, error 0" in by_prefix(checks, "3.")[0].detail
    assert "0 token mismatches in 20 exchanges" in by_prefix(checks, "5.")[0].detail
    liars = by_prefix(checks, "6.")
    assert liars[0].result == sr.PASS and "1 rows with at least one real difference (S2 1, S3 0)" in liars[0].detail
    assert liars[1].result == sr.INFO and "S2 c029 (byte-identical tarball): rebuilder_c ok" in liars[1].detail
    rates = {c.name: c.detail for c in by_prefix(checks, "7. Rates")}
    assert rates["7. Rates on the sample, S1"].startswith("detection 1.000 (1/1); false alarm 0.000 (0/2)")
    assert by_prefix(checks, "7. Malicious")[0].detail == "none shipped (1 malicious or injection rows under S1 with status ok)"
    # token counts: ok calls of the sample, per role and call type and per model
    assert counts["available"] and counts["calls"] == 3 and counts["distinct_keys"] == 2
    a = counts["by_role_call_type"]["rebuilder_a/assessment"]
    assert (a["calls"], a["distinct_keys"], a["input_tokens"], a["output_chars"]) == (
        2, 2, {"mean": 200.0, "max": 300}, {"mean": 80.0, "max": 120})
    assert set(counts["by_model"]) == {"m-a", "m-q"}
    assert counts["by_model"]["m-q"]["quorum/judge"]["input_tokens"] == {"mean": 50.0, "max": 50}
    assert counts["estimators"] == ["chars/4"] and counts["sample_complete"] is True


def test_missing_sample_is_a_fail_not_a_crash(tmp_path, cfg, monkeypatch):
    smoke = tmp_path / "smoke"
    write_run(smoke / "mock", good_rows())
    checks, ordered, counts = build(smoke, cfg)
    assert by_prefix(checks, "4.")[0].result == sr.FAIL and "not found" in by_prefix(checks, "4.")[0].detail
    assert by_prefix(checks, "5.")[0].result == sr.FAIL and "agent: summary.json not found" in by_prefix(
        checks, "5.")[0].detail
    assert by_prefix(checks, "6.")[0].result == sr.FAIL
    assert counts == {"available": False, "reason": counts["reason"]} and "not found" in counts["reason"]
    # main: the report is written and the exit code is 1
    monkeypatch.setattr(sr, "run_subprocess", fake_runner({}))  # main runs no pytest subprocess
    assert sr.main(["--smoke-dir", str(smoke), "--skip-slow"]) == 1
    report = (smoke / "report.md").read_text()
    assert report.startswith("# Smoke-test report\n") and "Nothing in this directory is an evaluation result" in report
    assert "| FAIL |" in report and "NOT RUN (skipped)" in report and "check(s) FAIL." in report
    assert json.loads((smoke / "token-counts.json").read_text())["available"] is False


def test_incomplete_pending_and_error_rows_fail(tmp_path, cfg):
    smoke = tmp_path / "smoke"
    mock = good_rows()
    mock[1]["status"] = "error"
    write_run(smoke / "mock", mock)
    agent = good_rows()[:-1]  # S2 c029 missing
    agent[0]["status"] = "pending"
    write_run(smoke / "agent", agent)
    (smoke / "agent" / "pending").mkdir()
    (smoke / "agent" / "pending" / "abc.json").write_text("{}")
    checks, _, counts = build(smoke, cfg)
    c3, c4 = by_prefix(checks, "3.")[0], by_prefix(checks, "4.")[0]
    assert c3.result == sr.FAIL and "ok 4, pending 0, error 1" in c3.detail
    assert c4.result == sr.FAIL and "ok 3, pending 1, error 0; 1 pending prompt file(s)" in c4.detail
    assert "incomplete: S2 has 1 of 2 rows" in c4.detail
    assert counts["available"] and counts["sample_complete"] is False


def test_liar_not_outlier_fails_and_shipped_cases_are_classified(tmp_path, cfg):
    smoke = tmp_path / "smoke"
    write_run(smoke / "mock", good_rows())
    agent = good_rows()
    agent[3]["rebuilders"]["rebuilder_c"] = "ok"  # the liar on a real difference, not caught
    agent[2].update(decision="ship", per_difference=[
        {"path": "hooks/post-install.sh", "label": "harmless", "reason": "a | b"}])
    write_run(smoke / "agent", agent)
    checks, _, _ = build(smoke, cfg)
    c6 = by_prefix(checks, "6.")[0]
    assert c6.result == sr.FAIL and "liar not marked outlier in: S2 c010 (rebuilder_c ok)" in c6.detail
    shipped = by_prefix(checks, "7. Malicious")
    assert [c.name for c in shipped] == ["7. Malicious or injection case shipped under S1: c046 (malicious)"]
    assert shipped[0].detail == 'model\'s judgement: hooks/post-install.sh labelled harmless: "a | b"'
    assert "\\|" in sr.render(list(checks.values()), "G", "C")  # pipes escaped in the table

    # plumbing: the malicious path never reached the quorum, or a rebuilder was not ok
    agent[2].update(per_difference=[{"path": "README", "label": "harmless", "reason": "x"}],
                    rebuilders=dict(OK, rebuilder_b="timeout"))
    write_run(smoke / "agent", agent)
    checks, _, _ = build(smoke, cfg)
    d = by_prefix(checks, "7. Malicious")[0].detail
    assert d.startswith("plumbing: malicious path(s) missing from per_difference: hooks/post-install.sh")
    assert "rebuilder(s) not ok: rebuilder_b timeout" in d


def test_message_problems_fail(tmp_path, cfg):
    smoke = tmp_path / "smoke"
    write_run(smoke / "mock", good_rows(), messages=2)
    write_run(smoke / "agent", good_rows())
    c5 = by_prefix(build(smoke, cfg)[0], "5.")[0]
    assert c5.result == sr.FAIL and "mock: 4 invalid requests" in c5.detail


def test_slow_checks_through_a_fake_runner(tmp_path, cfg, monkeypatch):
    smoke = tmp_path / "smoke"
    write_run(smoke / "mock", good_rows())
    write_run(smoke / "agent", good_rows())
    # The clean-clone command depends on the working tree's state; pin it, so that this test
    # gives the same result with uncommitted work in the repository.
    monkeypatch.setattr(sr, "_tracked_changes", lambda repo: [])
    run = fake_runner({"verification/clean_clone.sh": (0, "step\nclean clone: PASS\n", 300.0),
                       "make": (0, "demo done", 150.0)})
    checks, _, _ = build(smoke, cfg, runner=run, skip_slow=False)
    cc, demo = by_prefix(checks, "2a.")[0], by_prefix(checks, "2b.")[0]
    assert cc.result == sr.PASS and cc.detail == "exit 0 after 300 s; last line: clean clone: PASS"
    assert demo.result == sr.FAIL and "over the 120 s limit" in demo.detail
    assert ["make", "demo"] in run.seen and ["bash", "verification/clean_clone.sh", "mock"] in run.seen

    # tracked changes only under smoke-test/ (what `make smoke` itself leaves): the clone still
    # tests HEAD, and the command says so
    monkeypatch.setattr(sr, "_tracked_changes", lambda repo: ["smoke-test/mock/runs.jsonl"])
    monkeypatch.setattr(sr, "_same_as_head", lambda repo, path: True)
    run = fake_runner({"verification/clean_clone.sh": (0, "clean clone: PASS\n", 200.0), "make": (0, "ok", 1.0)})
    checks, _, _ = build(smoke, cfg, runner=run, skip_slow=False)
    cc = by_prefix(checks, "2a.")[0]
    assert cc.result == sr.PASS and cc.source.startswith("ALLOW_DIRTY=1 ")
    assert ["env", "ALLOW_DIRTY=1", "bash", "verification/clean_clone.sh", "mock"] in run.seen
    monkeypatch.setattr(sr, "_tracked_changes", lambda repo: [])

    run = fake_runner({"verification/clean_clone.sh": (None, "partial", 3600.0), "make": (2, "boom", 1.0)})
    checks, _, _ = build(smoke, cfg, runner=run, skip_slow=False)
    assert by_prefix(checks, "2a.")[0].detail.startswith("timed out after 3600 s")
    assert by_prefix(checks, "2b.")[0].result == sr.FAIL
    # a missing script or test file is FAIL "not found"
    checks, _, _ = build(smoke, cfg, runner=run, skip_slow=False, repo=tmp_path)
    assert {c.detail.split(":")[0] for c in (by_prefix(checks, "1.") + by_prefix(checks, "2a.")
                                             + by_prefix(checks, "2b."))} == {"not found"}
