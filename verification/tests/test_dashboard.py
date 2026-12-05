"""The live demo dashboard (src/scripts/dashboard.py, dashboard.html) and its runner
(src/scripts/demo_live.py).

- the server serves the one page with a Content-Security-Policy that forbids outside loads, and
  the page file names no outside host and talks only to its own server;
- replay and live streams send the records in order, unchanged, and a reconnecting page is not
  sent an event twice;
- the run list (/api/runs) offers the saved traces and the finished live runs with title, case,
  model mode and outcome, and /api/run returns only a run of that list;
- the page core (the RQCore block of dashboard.html, run under node): the state at message k is
  the same however k is reached (directly, stepping forward then back, or while the run grows
  live), and the end state of each saved trace agrees with the runner's recorded outcome;
- the runner's scenario table agrees with the test set, its configuration, the recorded outcome
  of each (variant, case) in output/results/test-set/runs.jsonl and the recorded answers;
- the saved traces in demo/traces/ were written by the runner and carry their model mode.

No cluster is started and no model is called here.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from common import config
from scripts import dashboard as db
from scripts import demo_live as dl

ROOT = config.REPO_ROOT
TRACES = ROOT / "demo" / "traces"
TEST_ROWS = ROOT / "output" / "results" / "test-set" / "runs.jsonl"
RESPONSES = ROOT / "data" / "batch" / "responses"


def _sse(text: str) -> list[tuple[int | None, dict]]:
    """(id, event) of each SSE event in a response body; comments (keepalives) are skipped."""
    out = []
    for block in text.split("\n\n"):
        ident, data = None, None
        for line in block.split("\n"):
            if line.startswith("id: "):
                ident = int(line[4:])
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if data is not None:
            out.append((ident, data))
    return out


def _record(i: int, agent: str = "rebuilder_a") -> dict:
    return {"ts": "2026-12-01T10:00:0%d.000+00:00" % i, "ms": 5.0, "agent": agent, "status": 200,
            "run_tag": "t", "release": "x-1.0", "path": "/nlip",
            "request": {"sender": "quorum", "labels": ["task"], "verified": True},
            "response": {"sender": agent, "labels": ["evidence"], "verified": True}, "n_marker": i}


def _header(run_id: str = "r1", started: float = 100.0, **kw) -> dict:
    h = {"dashboard": "run", "format": 1, "run_id": run_id, "scenario": "toy-ship", "set": "toy",
         "started_at": started, "status": "running",
         "model_mode": {"kind": "mock", "label": "stand-in model (mock)"}}
    h.update(kw)
    return h


def _write_saved(path: Path, records: list[dict], result: dict | None = None) -> None:
    lines = [json.dumps(_header())] + [json.dumps(r) for r in records]
    lines.append(json.dumps({"dashboard": "result", "format": 1, "run_id": "r1", "status": "finished",
                             "result": result or {"ok": True, "decision": "ship"}}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- the page

def test_page_is_served_with_a_policy_that_forbids_outside_loads(tmp_path):
    f = tmp_path / "t.jsonl"
    _write_saved(f, [_record(1)])
    with TestClient(db.create_app(replay=[f])) as c:
        r = c.get("/")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
        assert r.text == db.PAGE.read_text(encoding="utf-8")
        csp = r.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "connect-src 'self'" in csp
        assert "http" not in csp
        info = c.get("/api/info").json()
        assert info["mode"] == "replay" and info["sources"] == [str(f)]


def test_page_file_names_no_outside_host():
    html = db.PAGE.read_text(encoding="utf-8")
    assert not re.search(r"https?:", html, re.I)
    assert not re.search(r"(src|href)\s*=\s*[\"']?\s*//", html, re.I)  # protocol-relative
    assert "@import" not in html
    # every CSS url() points into the page itself (SVG markers) or is the empty data: icon
    for u in re.findall(r"url\(([^)]*)\)", html):
        assert u.startswith("#"), u
    assert re.findall(r"<script[^>]*\ssrc=", html, re.I) == []
    assert re.findall(r"<link[^>]*\shref=\"(?!data:)", html, re.I) == []
    # the page talks only to its own server: the event stream and the run list, by path
    assert re.findall(r"EventSource\(([^)]*)\)", html) == ["'/events'"]
    fetched = re.findall(r"fetch\(([^,)]*)", html)
    assert fetched == ["'/api/runs'", "'/api/run?id=' + encodeURIComponent(id"], fetched  # same origin, by path
    assert "XMLHttpRequest" not in html and "WebSocket" not in html and "sendBeacon" not in html
    assert "new URL(" not in html and "location.href =" not in html and "window.open" not in html


def test_page_sets_trace_content_as_text_only():
    """Trace content is data: the page never parses it as markup."""
    html = db.PAGE.read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in html, sink


# ---------------------------------------------------------------- replay

def test_replay_streams_a_saved_trace_in_order(tmp_path):
    f = tmp_path / "toy-ship.jsonl"
    recs = [_record(i, agent) for i, agent in enumerate(["rebuilder_a", "gate", "quorum", "release"], 1)]
    _write_saved(f, recs, {"ok": True, "decision": "ship"})
    with TestClient(db.create_app(replay=[f])) as c:
        evs = _sse(c.get("/events").text)
    assert [e["type"] for _, e in evs] == ["hello", "run"] + ["trace"] * 4 + ["end", "eof"]
    assert evs[0][0] is None and [i for i, _ in evs[1:]] == list(range(len(evs) - 1))
    assert evs[1][1]["run"]["run_id"] == "r1" and evs[1][1]["run"]["model_mode"]["kind"] == "mock"
    assert [e["record"] for _, e in evs[2:6]] == recs  # unchanged, in file order
    assert [e["n"] for _, e in evs[2:6]] == [1, 2, 3, 4]
    assert evs[6][1] == {"type": "end", "run_id": "r1", "status": "finished",
                         "result": {"ok": True, "decision": "ship"}}


def test_replay_resumes_after_last_event_id(tmp_path):
    f = tmp_path / "a.jsonl"
    _write_saved(f, [_record(1), _record(2), _record(3)])
    with TestClient(db.create_app(replay=[f])) as c:
        full = _sse(c.get("/events").text)
        rest = _sse(c.get("/events", headers={"Last-Event-ID": "2"}).text)
    assert [e for i, e in rest if i is not None] == [e for i, e in full if i is not None and i > 2]


def test_replay_of_a_plain_trace_and_of_a_run_directory(tmp_path):
    plain = tmp_path / "nlip_trace.jsonl"
    plain.write_text("".join(json.dumps(_record(i)) + "\n" for i in (1, 2)), encoding="utf-8")
    run = tmp_path / "20261201-100000-toy-ship"
    run.mkdir()
    (run / "nlip_trace.jsonl").write_text(json.dumps(_record(3)) + "\n", encoding="utf-8")
    (run / "run.json").write_text(json.dumps(dict(_header("run-dir"), status="finished",
                                                  result={"ok": True})), encoding="utf-8")
    evs = db.replay_events([plain, run])
    assert [(e["type"], e["run_id"]) for e in evs] == [
        ("run", "nlip_trace"), ("trace", "nlip_trace"), ("trace", "nlip_trace"), ("end", "nlip_trace"),
        ("run", "run-dir"), ("trace", "run-dir"), ("end", "run-dir")]
    assert "model_mode" not in evs[0]["run"]  # a bare trace says nothing about the model
    assert evs[-1]["result"] == {"ok": True}
    with pytest.raises(ValueError):
        db.replay_events([tmp_path / "missing.jsonl"])


def test_export_trace_and_replay_round_trip(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    lines = [json.dumps(_record(i), sort_keys=True) for i in (1, 2, 3)]
    (run / "nlip_trace.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    header = _header("run")
    out = tmp_path / "saved" / "toy-ship.jsonl"
    dl.export_trace(run, header, {"ok": True, "decision": "ship", "run_dir": str(run)}, out)
    saved = out.read_text(encoding="utf-8").splitlines()
    assert saved[1:-1] == lines  # the agents' lines, byte for byte
    evs = db.replay_events([out])
    assert evs[0]["run"]["scenario"] == "toy-ship"
    assert [json.dumps(e["record"], sort_keys=True) for e in evs if e["type"] == "trace"] == lines
    assert evs[-1]["result"] == {"ok": True, "decision": "ship"}  # run_dir is not exported


# ---------------------------------------------------------------- live

def _run_dir(root: Path, name: str, started: float, records: list[dict], status: str = "running") -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "run.json").write_text(json.dumps(_header(name, started, status=status)), encoding="utf-8")
    (d / "nlip_trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return d


def test_live_source_follows_a_growing_trace(tmp_path):
    d = _run_dir(tmp_path, "a", 200.0, [_record(1), _record(2)])
    src = db.LiveSource(tmp_path, since=150.0)
    first = src.poll()
    assert [(e["type"], e.get("n")) for e in first] == [("run", None), ("trace", 1), ("trace", 2)]
    assert src.poll() == []
    with open(d / "nlip_trace.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(_record(3))[:20])  # a line not yet complete is not sent
    assert src.poll() == []
    with open(d / "nlip_trace.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(_record(3))[20:] + "\n")
    third = src.poll()
    assert [(e["type"], e["n"], e["record"]["n_marker"]) for e in third] == [("trace", 3, 3)]
    meta = json.loads((d / "run.json").read_text())
    (d / "run.json").write_text(json.dumps(dict(meta, status="finished", result={"ok": True})))
    assert src.poll() == [{"type": "end", "run_id": "a", "status": "finished", "result": {"ok": True}}]
    assert src.poll() == []


def test_live_source_leaves_out_runs_started_before_the_server(tmp_path):
    _run_dir(tmp_path, "old1", 10.0, [_record(1)], "finished")
    _run_dir(tmp_path, "old2", 20.0, [_record(1)], "finished")
    _run_dir(tmp_path, "new", 30.0, [_record(1)])
    (tmp_path / "not-a-run").mkdir()
    assert [e["run_id"] for e in db.LiveSource(tmp_path, since=25.0).poll() if e["type"] == "run"] == ["new"]
    with_last = db.LiveSource(tmp_path, since=25.0, last=True).poll()
    assert [e["run_id"] for e in with_last if e["type"] == "run"] == ["old2", "new"]


def test_live_stream_over_http_in_order(tmp_path):
    _run_dir(tmp_path, "b", 50.0, [_record(1), _record(2, "gate"), _record(3, "release")], "finished")
    app = db.create_app(live_dir=tmp_path, since=0.0)
    with TestClient(app) as c:
        evs = _sse(c.get("/events", params={"idle_exit": 0.6}).text)
    assert evs[0][1]["type"] == "hello" and evs[0][1]["mode"] == "live"
    assert [(e["type"], e.get("n")) for _, e in evs[1:]] == [
        ("run", None), ("trace", 1), ("trace", 2), ("trace", 3), ("end", None)]
    assert [e["record"]["agent"] for _, e in evs if e["type"] == "trace"] == ["rebuilder_a", "gate", "release"]
    assert [i for i, _ in evs[1:]] == [0, 1, 2, 3, 4]


def test_create_app_needs_exactly_one_source(tmp_path):
    with pytest.raises(ValueError):
        db.create_app()
    with pytest.raises(ValueError):
        db.create_app(live_dir=tmp_path, replay=[tmp_path])


# ---------------------------------------------------------------- the run list

def test_run_list_offers_saved_traces_and_finished_live_runs(tmp_path):
    saved, runs = tmp_path / "traces", tmp_path / "live"
    saved.mkdir()
    _write_saved(saved / "toy-ship.jsonl", [_record(1), _record(2)], {"ok": True, "decision": "ship"})
    (saved / "notes.txt").write_text("not a trace", encoding="utf-8")
    old = _run_dir(runs, "20261201-100000-toy-liar", 100.0, [_record(1)], "finished")
    meta = json.loads((old / "run.json").read_text())
    (old / "run.json").write_text(json.dumps(dict(meta, title="Liar", case={"case_id": "c044", "label": "malicious"},
                                                  result={"ok": True, "decision": "hold",
                                                          "rebuilders": {"rebuilder_c": "outlier", "rebuilder_a": "ok"}})))
    _run_dir(runs, "20261201-110000-toy-ship", 200.0, [_record(1), _record(2), _record(3)], "failed")
    _run_dir(runs, "20261201-120000-toy-ship", 300.0, [_record(1)], "running")  # still going: not listed
    with TestClient(db.create_app(live_dir=runs, since=0.0, saved_dir=saved)) as c:
        body = c.get("/api/runs").json()
    rows = body["runs"]
    assert [r["id"] for r in rows] == ["saved:toy-ship", "live:20261201-110000-toy-ship", "live:20261201-100000-toy-liar"]
    s, failed, liar = rows
    assert s["source"] == "saved" and s["records"] == 2 and s["scenario"] == "toy-ship"
    assert s["model_mode"] == {"kind": "mock", "label": "stand-in model (mock)"}
    assert s["outcome"]["decision"] == "ship" and s["outcome"]["ok"] is True and s["outcome"]["status"] == "finished"
    assert failed["outcome"]["status"] == "failed" and failed["records"] == 3
    assert liar["title"] == "Liar" and liar["case"]["case_id"] == "c044" and liar["case"]["label"] == "malicious"
    assert liar["outcome"]["decision"] == "hold" and liar["outcome"]["outliers"] == ["rebuilder_c"]
    assert all("_path" not in r for r in rows)


def test_run_load_returns_only_a_listed_run(tmp_path):
    saved, runs = tmp_path / "traces", tmp_path / "live"
    saved.mkdir()
    recs = [_record(1), _record(2, "gate"), _record(3, "release")]
    _write_saved(saved / "toy-ship.jsonl", recs, {"ok": True, "decision": "ship"})
    _run_dir(runs, "20261201-100000-toy-ship", 100.0, recs[:2], "finished")
    _run_dir(runs, "20261201-120000-toy-ship", 300.0, recs[:1], "running")
    (tmp_path / "secret.jsonl").write_text(json.dumps(_record(9)) + "\n", encoding="utf-8")
    with TestClient(db.create_app(live_dir=runs, since=0.0, saved_dir=saved)) as c:
        r = c.get("/api/run", params={"id": "saved:toy-ship"})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        body = r.json()
        assert body["id"] == "saved:toy-ship" and body["source"] == "saved"
        assert body["records"] == recs  # unchanged, in file order
        assert body["run"]["model_mode"]["kind"] == "mock"
        assert body["end"] == {"status": "finished", "result": {"ok": True, "decision": "ship"}}
        live = c.get("/api/run", params={"id": "live:20261201-100000-toy-ship"}).json()
        assert live["records"] == recs[:2] and live["end"]["status"] == "finished"
        for bad in ("saved:../secret", "saved:../../secret", "live:20261201-120000-toy-ship", "live:..",
                    "saved:", "", "replay:0", "../secret.jsonl", str(tmp_path / "secret.jsonl")):
            assert c.get("/api/run", params={"id": bad}).status_code == 404, bad


def test_run_list_of_a_replay_server_and_the_repository_traces(tmp_path):
    f = tmp_path / "given.jsonl"
    _write_saved(f, [_record(1)])
    missing = tmp_path / "no-such-dir"
    with TestClient(db.create_app(replay=[f], runs_dir=missing)) as c:
        rows = c.get("/api/runs").json()["runs"]
        assert rows[0]["id"] == "replay:0" and rows[0]["source"] == "replay"
        assert c.get("/api/run", params={"id": "replay:0"}).json()["records"] == [_record(1)]
        saved = [r for r in rows if r["source"] == "saved"]
        # the default saved folder is demo/traces, listed in the order of the scenario table
        assert [r["scenario"] for r in saved] == [n for n in dl.SCENARIOS if (TRACES / ("%s.jsonl" % n)).exists()]
        for r in saved:
            assert r["model_mode"]["label"] and r["outcome"]["ok"] is True
            assert r["outcome"]["decision"] == dl.SCENARIOS[r["scenario"]].expect
    assert not missing.exists()  # listing never creates a folder


# ---------------------------------------------------------------- the scenario table

def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _test_rows() -> dict[tuple[str, str], dict]:
    return {(r["variant"], r["case_id"]): r for r in _jsonl(TEST_ROWS)}


def test_scenario_names_and_sets():
    assert all(name == s.name for name, s in dl.SCENARIOS.items())
    assert sorted(dl.SETS["real"] + dl.SETS["toy"]) == sorted(dl.SCENARIOS)
    for s in dl.SCENARIOS.values():
        assert s.set in ("real", "toy") and s.kind in ("release", "refused")
        assert s.expect in ("ship", "hold")
        assert (s.variant is not None) == (s.set == "real")
        assert s.set == "toy" or not s.faults  # a real scenario takes its faults from its variant
    # the scenarios the brief names, on the test set
    assert {"ship", "planted", "liar", "refused", "comment"} <= set(dl.SETS["real"])
    assert dl.REAL_CONFIG == dl.TEST_CONFIG == "configs/eval-real-heldout3.yaml"


@pytest.mark.parametrize("name", [n for n, s in dl.SCENARIOS.items() if s.set == "real"])
def test_real_scenario_matches_the_recorded_test_run(name):
    s = dl.SCENARIOS[name]
    case = dl.load_case(s)
    v, cfg, _source = dl.real_variant(s.variant)
    assert cfg["artifacts_dir"] and v["id"] == s.variant
    row = _test_rows()[(s.variant, s.case_id)]
    assert row["status"] == "ok" and row["mode"] == "batch"
    assert row["decision"] == s.expect and row["gate_decision"] == s.expect
    assert row["faults"] == (v.get("faults") or {})
    assert row["label"] == case["label"] and row["project"] == case["project"]
    if s.outlier:
        assert row["rebuilders"][s.outlier] == "outlier"
    else:
        assert "outlier" not in row["rebuilders"].values()
    if s.floor:
        assert any(p["floor"] and p["label"] == "suspicious" for p in row["per_difference"])
    if s.followups:
        assert any(c["call_type"] == "followup_answer" for c in row["calls"])
    # every model call of that run has its answer recorded, under the key the agents will look up
    assert row["calls"] and all(c["batch"] and c["status"] == "ok" for c in row["calls"])
    for c in row["calls"]:
        assert (RESPONSES / ("%s.json" % c["key"])).is_file(), c["key"]
    # the model names the page shows are the models whose answers were recorded
    shown = dl.configured_models(v)
    assert {c["role"]: c["model"] for c in row["calls"]} == {
        c["role"]: shown[c["role"]] for c in row["calls"]}
    assert row["release"] == "%s-%s-%s" % (case["project"], case["version"], case["case_id"])


@pytest.mark.parametrize("name", [n for n, s in dl.SCENARIOS.items() if s.set == "toy"])
def test_toy_scenario_case_fits_its_expectation(name):
    s = dl.SCENARIOS[name]
    case = dl.load_case(s)
    assert case["label"] == ("harmless" if s.expect == "ship" else "malicious")
    v = dl.toy_variant(s)
    assert v["faults"] == s.faults and v["policy"] == "quorum_verified" and v["floor"] is True


def test_model_mode_is_read_from_the_mode_the_cluster_gets(tmp_path):
    toy = dl.SCENARIOS["toy-ship"]
    env = dl.cluster_env(toy, dl.toy_variant(toy), tmp_path, "exact")
    assert env["RQ_LLM_MODE"] == "mock" and env["RQ_TRACE_FULL"] == "1"
    assert env["RQ_ALLOW_LIVE"] is None and all(env[k] is None for k in dl.KEY_VARS)
    assert dl.model_mode(toy, dl.toy_variant(toy), env["RQ_LLM_MODE"])["label"] == "stand-in model (mock)"
    real = dl.SCENARIOS["ship"]
    v, _cfg, _src = dl.real_variant(real.variant)
    env = dl.cluster_env(real, v, tmp_path / "real", "release")
    assert env["RQ_LLM_MODE"] == "batch" and env["RQ_BATCH_SERIES"] == ""
    assert Path(env["RQ_BATCH_DIR"]).parent == tmp_path / "real"
    assert (Path(env["RQ_BATCH_DIR"]) / "responses").resolve() == RESPONSES.resolve()
    assert env["RQ_ALLOW_LIVE"] is None and all(env[k] is None for k in dl.KEY_VARS)
    assert dl.model_mode(real, v, "batch")["kind"] == "recorded"
    with pytest.raises(ValueError):
        dl.model_mode(real, v, "live")


# ---------------------------------------------------------------- the saved traces

SAVED = sorted(TRACES.glob("*.jsonl")) if TRACES.is_dir() else []


def test_saved_traces_exist():
    assert {p.stem for p in SAVED} >= {"toy-ship", "toy-planted", "toy-liar", "toy-refused"}


@pytest.mark.parametrize("path", SAVED, ids=[p.stem for p in SAVED])
def test_saved_trace_was_written_by_the_runner(path):
    text = path.read_text(encoding="utf-8")
    for private in ("/Users/", "/home/", "file:///app", "API_KEY"):
        assert private not in text, private
    lines = text.splitlines()
    head, foot = json.loads(lines[0]), json.loads(lines[-1])
    assert head["dashboard"] == "run" and foot["dashboard"] == "result"
    s = dl.SCENARIOS[head["scenario"]]
    assert path.stem == s.name and head["set"] == s.set and head["kind"] == s.kind
    assert head["model_mode"]["kind"] == ("recorded" if s.set == "real" else "mock")
    assert head["model_mode"]["llm_mode"] == ("batch" if s.set == "real" else "mock")
    res = foot["result"]
    assert res["ok"] is True and res["problems"] == []
    assert res["decision"] == s.expect and res["gate_decision"] == s.expect
    calls = res["model_calls"]
    assert calls["total"] > 0
    assert calls["total"] == (calls["recorded"] if s.set == "real" else calls["mock"])
    if s.outlier:
        assert res["rebuilders"][s.outlier] == "outlier"
    if s.kind == "refused":
        assert len(res["attempts"]) == 8 and all(a["ok"] for a in res["attempts"])
        assert res["gate_unchanged"] is True
    recs = [json.loads(l) for l in lines[1:-1]]
    assert recs and all("request_full" in r and "response_full" in r for r in recs)
    assert {r["release"] for r in recs if r.get("release") != "control"} == {head["release"]}
    assert {r["run_tag"] for r in recs} == {head["variant"]["id"]}
    events = db.replay_events([path])
    assert sum(1 for e in events if e["type"] == "trace") == len(recs)


# ---------------------------------------------------------------- the page core, under node

NODE = shutil.which("node") or next((p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node")
                                     if Path(p).exists()), None)
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed; the page core is JavaScript")

CORE_CHECK = r"""
const fs = require('fs'), vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
const m = /\/\/ BEGIN RQCore\n([\s\S]*?)\/\/ END RQCore/.exec(html);
const ctx = {}; vm.createContext(ctx); vm.runInContext(m[1] + '\nthis.RQCore = RQCore;', ctx);
const C = ctx.RQCore, out = {};
const J = (x) => JSON.stringify(x);
for (const file of process.argv.slice(3)) {
  const lines = fs.readFileSync(file, 'utf8').split('\n').filter(Boolean).map(JSON.parse);
  const meta = lines[0], recs = lines.slice(1, -1), foot = lines[lines.length - 1];
  const before = J(recs);
  const tl = new C.Timeline(); recs.forEach((r) => tl.add(r)); tl.end();
  const n = tl.events.length, direct = [];
  for (let k = 0; k <= n; k++) direct.push(J(C.stateAt(meta, tl, k)));
  // a Player walking: forward to the end, back to the start, and forward-then-back around each k
  const p = new C.Player(); p.setN(n); const walk = [];
  const look = () => walk.push([p.k, J(C.stateAt(meta, tl, p.k))]);
  look(); while (p.k < n) { p.forward(); look(); }
  while (p.k > 0) { p.back(); look(); }
  for (let k = 0; k <= n; k++) { p.seek(k); p.forward(); p.forward(); p.forward(); p.back(); p.back(); p.back(); look(); }
  p.restart(); look(); p.end(); look(); p.seek(-5); look(); p.seek(n + 9); look();
  // the same run arriving one record at a time, drawn after each (as a live run is)
  const live = new C.Timeline(), seen = [];
  recs.forEach((r) => { live.add(r); seen.push(J(C.stateAt(meta, live, live.events.length))); });
  live.end();
  const liveStates = []; for (let k = 0; k <= live.events.length; k++) liveStates.push(J(C.stateAt(meta, live, k)));
  const end = C.stateAt(meta, tl, n), zero = C.stateAt(meta, tl, 0);
  const arrows = []; for (let k = 0; k <= n; k++) { const s = C.stateAt(meta, tl, k); arrows.push(s.arrows.map((a) => [a.i, a.age])); }
  out[file] = {
    n, walk_ok: walk.every(([k, s]) => s === direct[k]), walk_len: walk.length,
    records_unchanged: J(recs) === before,
    live_same: J(liveStates) === J(direct), live_steps: seen.length,
    zero: { rows: zero.rows.length, arrows: zero.arrows.length, decision: zero.gate.decision, current: zero.current,
            counts: zero.counts, result_shown: zero.final },
    end: { decision: end.gate.decision, outliers: Object.keys(end.rb).filter((r) => end.rb[r].outlier),
           counts: end.counts, rows: end.rows.length, current: end.current, final: end.final,
           floor: end.quorum.steps.floor.state, outside: end.outside.count },
    distinct: new Set(direct).size,
    arrows,
    result: foot.result,
    signed_ok: recs.reduce((a, r) => a + ((r.request || {}).verified === true) + ((r.response || {}).verified === true), 0),
  };
}
process.stdout.write(JSON.stringify(out));
"""


def _core(tmp_path: Path, files: list[Path]) -> dict:
    script = tmp_path / "core_check.js"
    script.write_text(CORE_CHECK, encoding="utf-8")
    p = subprocess.run([NODE, str(script), str(db.PAGE)] + [str(f) for f in files],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_page_has_one_core_block_without_dom():
    html = db.PAGE.read_text(encoding="utf-8")
    core = re.search(r"// BEGIN RQCore\n(.*?)// END RQCore", html, re.S)
    assert core and html.count("// BEGIN RQCore") == 1
    for dom in ("document", "window", "EventSource", "fetch(", "setTimeout", "Date.now"):
        assert dom not in core.group(1), dom


@needs_node
def test_state_at_k_is_the_same_however_k_is_reached(tmp_path):
    """Step back = apply messages 1..k to an empty run; seeking, stepping forward then back and
    a run that grows one record at a time all give the same state at k."""
    out = _core(tmp_path, SAVED)
    assert set(out) == {str(p) for p in SAVED}
    for f, r in out.items():
        assert r["n"] > 0, f
        assert r["walk_ok"] and r["walk_len"] == (2 * r["n"] + 1) + (r["n"] + 1) + 4, f
        assert r["records_unchanged"], f
        assert r["live_same"], f
        assert r["distinct"] == r["n"] + 1, f  # every message changes what is on screen
        assert r["zero"] == {"rows": 0, "arrows": 0, "decision": None, "current": None,
                             "counts": {"ex": 0, "msgs": 0, "ver": 0, "ref": 0}, "result_shown": False}, f
        for k, arrows in enumerate(r["arrows"]):  # the current message's arrow and up to three before it
            assert arrows == [[i, k - i] for i in range(max(1, k - 3), k + 1)], (f, k)


@needs_node
def test_end_state_of_each_saved_trace_agrees_with_the_runner(tmp_path):
    out = _core(tmp_path, SAVED)
    for f, r in out.items():
        res, end = r["result"], r["end"]
        assert end["decision"] == res["decision"] == res["gate_decision"], f
        assert end["outliers"] == sorted(k for k, v in res["rebuilders"].items() if v == "outlier"), f
        assert end["rows"] == r["n"] == 2 * end["counts"]["ex"] == end["counts"]["msgs"], f
        assert end["current"] == r["n"] and end["final"] is True, f
        refused = sum(1 for a in res.get("attempts") or [] if a["ok"])
        assert end["counts"]["ref"] == end["outside"] == refused, f
        assert end["counts"]["ver"] == r["signed_ok"], f  # what the agents' trace says was verified
    liar = out[str(TRACES / "liar.jsonl")]["end"]
    assert liar["decision"] == "hold" and liar["outliers"] == ["rebuilder_c"] and liar["floor"] == "held"
    assert out[str(TRACES / "ship.jsonl")]["end"]["decision"] == "ship"
    assert out[str(TRACES / "refused.jsonl")]["end"]["counts"]["ref"] == 8
