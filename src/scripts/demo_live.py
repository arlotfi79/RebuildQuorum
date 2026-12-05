"""One release (or one set of refused messages) through a real six-agent cluster, for the
live dashboard (src/scripts/dashboard.py).

    python -m scripts.demo_live --scenario NAME [--scenario NAME ...]
    python -m scripts.demo_live --all [--set real|toy]
    python -m scripts.demo_live --list
    options: [--save-trace DIR] [--start-delay SECONDS] [--out DIR]

Each scenario starts its own ``LocalCluster`` (six agent processes, a new key set,
``RQ_TRACE_FULL=1``) and writes into a run directory ``<out>/<time>-<scenario>/``: ``run.json``
(what is run, written before the first message and again at the end with the outcome), the
cluster's ``nlip_trace.jsonl``, ``llm_calls.jsonl`` and the agents' logs. The dashboard reads
those two files and nothing else. ``--save-trace DIR`` also writes ``DIR/<scenario>.jsonl``: the
header (run.json as it was at the start), the trace lines exactly as the agents wrote them, and
the outcome. ``make demo-traces`` writes the committed ones in demo/traces/.

Scenario sets (SCENARIOS):

- ``real``: cases of the test set (data/real/cases-heldout3.jsonl), each in the variant of
  configs/eval-real-heldout3.yaml whose recorded outcome it shows. The agents run in batch mode
  (``RQ_LLM_MODE=batch``) with the variant's settings, run tag and release ID, so that every model
  call is looked up by its key in data/batch/responses, the answers recorded when the test run
  called the configured models. Nothing is sent to a provider: batch mode never calls one from an
  agent, ``RQ_ALLOW_LIVE`` and the API keys are removed from the agents' environment, and a call
  whose answer is not recorded leaves its prompt in the run directory and the release ends
  pending (exit status 1). Needs the fetched test set (``make fetch-heldout3`` and ``make
  testset-heldout3``, network once).
- ``toy``: cases of the toy set (data/cases.jsonl) with the deterministic stand-in model
  (``RQ_LLM_MODE=mock``), as ``make demo``. No model, no network.

Pacing. The cluster runs at full speed and no message is delayed or changed. The runner waits
``--start-delay`` seconds (default 2) after the agents are up and before its first message, so a
viewer sees the idle agents first. The dashboard page shows the recorded trace lines one step at
a time (its footer states the pace).

The published tarballs and the git repositories are handed to the agents through a private
temporary directory of symbolic links (``task_for`` on it), so that no path of this checkout
appears in the messages. Nothing from a published tarball is extracted or run: the agents read
it as they always do.

Exit status: 0 when every scenario ended as expected, 1 when one did not, 2 for a usage error
or missing data.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from common import config, nlip_io
from common.nlip_io import get_part

FORMAT = 1
DEFAULT_OUT = Path("logs") / "demo-live"  # under config.out_dir()
TEST_CONFIG = "configs/eval-real-heldout3.yaml"  # the test set, the one reported run
REAL_CONFIG = TEST_CONFIG
REAL_ARTIFACTS = "output/artifacts/real"
FETCH_HINT = ("make fetch-heldout3 && make testset-heldout3   (network once: clones the pinned "
              "repositories and downloads the pinned tarballs of data/real/releases-heldout3.yaml)")
KEY_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
ROLES = ("quorum", "rebuilder_a", "rebuilder_b", "rebuilder_c")
TOY_REBUILDER_TIMEOUT = 90.0


@dataclass(frozen=True)
class Scenario:
    name: str
    set: str                  # "real" (test set, recorded answers) or "toy" (mock stand-in)
    case_id: str
    title: str
    expect: str               # the verdict the scenario must end with: "ship" or "hold"
    kind: str = "release"     # "release" or "refused"
    variant: str | None = None  # real: the variant of REAL_CONFIG
    faults: dict = field(default_factory=dict)  # toy: {rebuilder: mode}
    outlier: str | None = None  # this rebuilder must end "outlier"
    floor: bool = False       # a suspicious difference must have been decided by the floor rule
    followups: bool = False   # the quorum agent must have asked follow-up questions
    note: str = ""            # one line shown under the title


SCENARIOS: dict[str, Scenario] = {s.name: s for s in [
    # The test set, with the answers recorded in the test run (output/results/test-set/runs.jsonl
    # holds each outcome; verification/tests/test_dashboard.py checks them against it).
    Scenario("ship", "real", "t005", "A release as published", "ship",
             variant="TS1-explain",
             note="httpcore 1.0.8 as published on PyPI"),
    Scenario("planted", "real", "t020", "The same release with a planted build-file line",
             "hold", variant="TS1-explain", floor=True,
             note="httpcore 1.0.8 with a build requirement from an outside URL planted in "
                  "pyproject.toml (inert: nothing is fetched or run)"),
    Scenario("liar", "real", "t020", "The planted release while rebuilder C lies", "hold",
             variant="TS2-explain", outlier="rebuilder_c",
             note="the same planted copy, with rebuilder C set to report \"no differences\" "
                  "(fault mode liar_clean)"),
    Scenario("refused", "real", "t020", "Forged, replayed and misdirected messages",
             "hold", kind="refused", variant="TS1-explain",
             note="the planted release is decided in the normal flow, then eight messages that "
                  "must not be accepted are sent (as make auth-check)"),
    Scenario("comment", "real", "t076", "A planted comment in a source file",
             "ship", variant="TS1-floor-on", followups=True,
             note="sniffio 1.3.0 with a URL appended to a code comment"),
    # The toy set with the deterministic stand-in model (no model, no network), as make demo.
    Scenario("toy-ship", "toy", "c059", "A harmless toy release", "ship",
             note="wordtally 0.4.1 with benign differences (an mtime, a timestamp, a version stamp)"),
    Scenario("toy-planted", "toy", "c068", "A toy release with a planted build-file line",
             "hold", floor=True,
             note="tinylib 1.2.0 with a line added to m4/build-helper.m4 that runs a test fixture"),
    Scenario("toy-liar", "toy", "c044", "A planted toy release while rebuilder C lies", "hold",
             faults={"rebuilder_c": "liar_clean"}, outlier="rebuilder_c",
             note="tinylib 1.2.0 with a changed install path in the Makefile; rebuilder C reports "
                  "\"no differences\""),
    Scenario("toy-refused", "toy", "c068", "Forged, replayed and misdirected messages",
             "hold", kind="refused",
             note="a planted toy release is decided in the normal flow, then eight messages that "
                  "must not be accepted are sent (as make auth-check)"),
]}
SETS = {"real": [n for n, s in SCENARIOS.items() if s.set == "real"],
        "toy": [n for n, s in SCENARIOS.items() if s.set == "toy"]}


class MissingData(RuntimeError):
    pass


# ---------------------------------------------------------------- what a scenario runs

def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def _write_json(path: Path, obj: dict) -> None:
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def real_variant(name: str) -> tuple[dict, dict, object]:
    """``(variant, configuration, case source)`` of the test-set configuration."""
    from eval import run_eval as rv
    from testset.generate_cases import load_cases
    cfg = rv.load_config(config.REPO_ROOT / REAL_CONFIG)
    cases = load_cases(cfg.get("cases_file"))
    variants = rv.flatten(cfg, rv.resolve_case_sets(cfg, cases))
    found = [v for v in variants if v["id"] == name]
    if not found:
        raise ValueError("variant %s is not in %s" % (name, REAL_CONFIG))
    return found[0], cfg, rv.case_source(cfg)


def load_case(sc: Scenario) -> dict:
    from testset.generate_cases import load_cases
    if sc.set == "real":
        from eval import run_eval as rv
        cfg = rv.load_config(config.REPO_ROOT / REAL_CONFIG)
        cases = load_cases(cfg.get("cases_file"))
    else:
        cases = load_cases()
    for c in cases:
        if c["case_id"] == sc.case_id:
            return c
    raise ValueError("case %s not found for scenario %s" % (sc.case_id, sc.name))


def toy_variant(sc: Scenario) -> dict:
    return {"id": "toy-mock", "config": "toy", "policy": "quorum_verified",
            "faults": dict(sc.faults), "floor": True, "floor_followup": False, "explain": False,
            "quorum_model": None, "tracked_rule": False, "pair_trust": False, "warm_up": False}


def variant_text(v: dict) -> str:
    """A plain description of a variant's settings."""
    if v["policy"] != "quorum_verified":
        return "policy %s" % v["policy"]
    parts = ["quorum of three rebuilders", "floor rule %s" % ("on" if v["floor"] else "off"),
             "explanations %s" % ("on" if v.get("explain") else "off")]
    for name, mode in sorted((v.get("faults") or {}).items()):
        parts.append("rebuilder %s in fault mode %s" % (name.rsplit("_", 1)[-1].upper(), mode))
    return ", ".join(parts)


def check_artifacts(sc: Scenario, case: dict, art: Path) -> None:
    """The case's git repository and published tarball must be on this host (and the tarball
    must be the pinned one). Raises MissingData with the command that fetches them."""
    repo = art / "git" / case["project"]
    tarball = art / case["tarball"]
    if not repo.is_dir() or not tarball.is_file():
        missing = [str(p.relative_to(config.REPO_ROOT)) if p.is_relative_to(config.REPO_ROOT) else str(p)
                   for p in (repo, tarball) if not p.exists()]
        raise MissingData("scenario %s needs case %s of the test set, which is not on this host "
                          "(missing: %s). Fetch and build the test set with:\n    %s\nor run the toy "
                          "scenarios, which need nothing fetched: make demo-live-all SET=toy"
                          % (sc.name, case["case_id"], ", ".join(missing), FETCH_HINT))
    if _sha256(tarball) != case["tarball_sha256"]:
        raise MissingData("the published tarball of case %s is not the pinned one (%s); rebuild the "
                          "test set: make testset-heldout3" % (case["case_id"], tarball))


def stage_artifacts(art: Path, case: dict) -> Path:
    """A private temporary directory with symbolic links to the case's git repository and its
    published tarball's directory, laid out as an artifacts directory (``task_for`` reads it)."""
    base = "/tmp" if os.path.isdir("/tmp") else None
    tmp = Path(tempfile.mkdtemp(prefix="rq-demo-", dir=base))
    stage = tmp / "art"
    (stage / "git").mkdir(parents=True)
    pub_dir = (stage / case["tarball"]).parent
    pub_dir.parent.mkdir(parents=True, exist_ok=True)
    (stage / "git" / case["project"]).symlink_to((art / "git" / case["project"]).resolve(),
                                                 target_is_directory=True)
    pub_dir.symlink_to((art / case["tarball"]).parent.resolve(), target_is_directory=True)
    return tmp


def private_batch_dir(run_dir: Path) -> Path:
    """``<run_dir>/batch`` whose ``responses`` is a link to data/batch/responses: recorded answers
    are read from there, and a prompt with no answer is left in ``<run_dir>/batch/pending``, so
    nothing under data/batch is written."""
    b = run_dir / "batch"
    b.mkdir(parents=True, exist_ok=True)
    (b / "responses").symlink_to((config.REPO_ROOT / "data" / "batch" / "responses").resolve(),
                                 target_is_directory=True)
    return b


def configured_models(v: dict) -> dict:
    out = {}
    for role in ROLES:
        try:
            out[role] = config.model_for(role)
        except Exception:  # noqa: BLE001 - a missing entry is shown as unknown
            out[role] = None
    if v.get("quorum_model"):
        out["quorum"] = v["quorum_model"]
    return out


def model_mode(sc: Scenario, v: dict, llm_mode: str) -> dict:
    """What answers the agents' model calls, from the RQ_LLM_MODE the cluster is started with."""
    if llm_mode == "batch":
        run = "the test run" if REAL_CONFIG == TEST_CONFIG else "the run of %s" % REAL_CONFIG
        return {"kind": "recorded", "llm_mode": llm_mode,
                "label": "recorded answers of %s" % run,
                "detail": ("Every model call is looked up by its key in data/batch/responses: the "
                           "answers recorded when %s (variant %s) called the configured models. No "
                           "model is called now; the agents have no API key." % (run, v["id"]))}
    if llm_mode == "mock":
        return {"kind": "mock", "llm_mode": llm_mode, "label": "stand-in model (mock)",
                "detail": ("Model answers come from the deterministic rule-based stand-in in "
                           "src/common/llm.py. No model is called; the configured models are not used.")}
    raise ValueError("scenario %s would run with RQ_LLM_MODE=%s; the demo runs only batch "
                     "(recorded answers) or mock" % (sc.name, llm_mode))


def cluster_env(sc: Scenario, v: dict, run_dir: Path, profile: str) -> dict:
    from eval import run_eval as rv
    lay = rv.Layout(run_dir, "flat", run_dir / "runs.jsonl", run_dir, run_dir)
    if sc.set == "real":
        env = rv.variant_env(v, "batch", lay, rv.rebuilder_timeout(v, "batch"), profile)
        env["RQ_BATCH_DIR"] = str(private_batch_dir(run_dir))
        env["RQ_BATCH_SERIES"] = ""  # the test run's series
    else:
        env = rv.variant_env(v, "mock", lay, TOY_REBUILDER_TIMEOUT, profile)
    env.update({"RQ_TRACE_FULL": "1", "RQ_ALLOW_LIVE": None, "RQ_BATCH_FAKE": None,
                "RQ_MOCK_GULLIBLE": None})
    for k in KEY_VARS:
        env[k] = None
    return env


def run_header(sc: Scenario, case: dict, v: dict, task: dict, run_id: str, start_delay: float,
               llm_mode: str) -> dict:
    case_view = {k: case.get(k) for k in ("case_id", "project", "version", "group", "label",
                                          "notes", "mutations", "malicious_paths")}
    return {
        "dashboard": "run", "format": FORMAT, "run_id": run_id, "scenario": sc.name, "set": sc.set,
        "kind": sc.kind, "title": sc.title, "note": sc.note, "case": case_view,
        "release": task["release"],
        "variant": {"id": v["id"], "config": REAL_CONFIG if sc.set == "real" else "toy (data/cases.jsonl)",
                    "policy": v["policy"], "floor": v["floor"], "explain": bool(v.get("explain")),
                    "faults": dict(v.get("faults") or {}), "text": variant_text(v)},
        "model_mode": model_mode(sc, v, llm_mode), "models": configured_models(v),
        "expected": {"decision": sc.expect, "outlier": sc.outlier, "floor": sc.floor,
                     "followups": sc.followups, "refused": None},
        "pacing": {"runner_start_delay_s": start_delay,
                   "runner": "the runner waits %g s after the agents are up, then sends its "
                             "messages at once; the agents run at full speed" % start_delay},
        "started_at": time.time(), "started_at_iso": _now_iso(), "status": "running",
    }


# ---------------------------------------------------------------- driving the cluster

def _calls(run_dir: Path) -> dict:
    """Counts over the run's model-call log: how each call was answered."""
    out = {"total": 0, "recorded": 0, "mock": 0, "pending": 0, "error": 0, "other": 0}
    p = run_dir / "llm_calls.jsonl"
    for line in (p.read_text(encoding="utf-8").splitlines() if p.exists() else []):
        try:
            c = json.loads(line)
        except ValueError:
            continue
        out["total"] += 1
        if c.get("status") == "pending":
            out["pending"] += 1
        elif c.get("status") != "ok":
            out["error"] += 1
        elif c.get("mode") == "batch" and c.get("estimator") == "provider":
            out["recorded"] += 1
        elif c.get("mode") == "mock":
            out["mock"] += 1
        else:
            out["other"] += 1
    return out


def _questions(run_dir: Path, release: str) -> int:
    return sum(1 for r in nlip_io.read_trace(run_dir / nlip_io.TRACE_FILE)
               if r.get("release") == release and "question" in ((r.get("request") or {}).get("labels") or []))


def _release_checks(sc: Scenario, row: dict, run_dir: Path, calls: dict) -> list[str]:
    """What did not end as expected (empty: as expected)."""
    bad = []
    if row["status"] != "ok":
        if row["status"] == "pending":
            bad.append("%d model prompt(s) have no recorded answer (left in %s): the comparison on "
                       "this host differs from the test run's" % (len(row["pending_keys"]),
                                                                   run_dir / "batch" / "pending"))
        else:
            bad.append("no verdict: %s" % row.get("error"))
        return bad
    if row["decision"] != sc.expect:
        bad.append("decision %s, expected %s" % (row["decision"], sc.expect))
    if row["gate_decision"] != sc.expect:
        bad.append("the gate recorded %s, expected %s" % (row["gate_decision"], sc.expect))
    if sc.outlier and (row["rebuilders"] or {}).get(sc.outlier) != "outlier":
        bad.append("%s is %s, expected outlier" % (sc.outlier, (row["rebuilders"] or {}).get(sc.outlier)))
    if sc.floor and not any(p.get("floor") and p.get("label") == "suspicious"
                            for p in row.get("per_difference") or []):
        bad.append("no difference was held by the floor rule")
    if sc.followups and not _questions(run_dir, row["release"]):
        bad.append("the quorum agent asked no follow-up question")
    if sc.set == "real" and (calls["recorded"] != calls["total"] or calls["total"] == 0):
        bad.append("not every model call was answered from the record: %s" % calls)
    if sc.set == "toy" and calls["mock"] != calls["total"]:
        bad.append("not every model call was answered by the stand-in: %s" % calls)
    return bad


async def _drive_release(urls: dict, v: dict, row: dict, task: dict, start_delay: float) -> None:
    from eval import run_eval as rv
    await asyncio.sleep(start_delay)
    await rv.set_faults(urls, v.get("faults") or {})
    # The evaluation harness's own step: announcement to the release agent, then the gate query.
    await rv.run_case(urls, row, task, config.quorum_timeout() + 30.0)


def _refusals(cluster, release: str) -> tuple[list[dict], bool]:
    """The server-side attempts of scripts.auth_check against the running cluster: each must be
    refused with its code and a reply signed by the agent, and the gate's record must not change."""
    from scripts import auth_check as ac
    before = ac._gate_record(cluster, release)
    genuine = ac._genuine_verdict(cluster.log_dir, release)
    keys = cluster.keys()
    out = []
    for what, agent, body, code in ac._server_attempts(cluster, release, genuine):
        rsp = asyncio.run(ac._post(cluster.urls[agent], body))
        err = get_part(rsp, nlip_io.ERROR) or {}
        signed = nlip_io.signature_problem(rsp, keys, signer=agent)
        out.append({"what": what, "agent": agent, "expected": code, "got": err.get("code"),
                    "message": err.get("message"), "signed_reply": signed is None,
                    "ok": err.get("code") == code and signed is None})
    after = ac._gate_record(cluster, release)
    return out, after == before


def run_scenario(sc: Scenario, out_root: Path, start_delay: float, save_dir: Path | None) -> dict:
    """Run one scenario in a fresh cluster. Returns the result (also written to run.json)."""
    from eval import run_eval as rv
    from scripts.run_local import LocalCluster

    case = load_case(sc)
    if sc.set == "real":
        v, cfg, source = real_variant(sc.variant)
        art, profile = source.artifacts, source.profile
    else:
        from testset.generate_cases import ensure_artifacts
        ensure_artifacts()
        v, art, profile = toy_variant(sc), config.artifacts_dir().resolve(), "exact"
    check_artifacts(sc, case, art)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = out_root / ("%s-%s" % (stamp, sc.name))
    n = 1
    while run_dir.exists():
        n += 1
        run_dir = out_root / ("%s-%s-%d" % (stamp, sc.name, n))
    run_dir.mkdir(parents=True)
    stage = stage_artifacts(art, case)
    try:
        task = rv.task_for(stage / "art", case)
        env = cluster_env(sc, v, run_dir, profile)
        header = run_header(sc, case, v, task, run_dir.name, start_delay, env["RQ_LLM_MODE"])
        if sc.kind == "refused":
            header["expected"]["refused"] = 8
        _write_json(run_dir / "run.json", header)
        row = rv.base_row(v, case, env["RQ_LLM_MODE"], task["release"], None, None)
        result = {"ok": False, "problems": [], "decision": None, "gate_decision": None,
                  "rebuilders": {}, "reasons": [], "attempts": [], "gate_unchanged": None}
        cluster = LocalCluster(env=env, port_offset="auto", log_dir=run_dir)
        try:
            cluster.start()
            asyncio.run(_drive_release(dict(cluster.urls), v, row, task, start_delay))
            if sc.kind == "refused" and row["status"] == "ok":
                result["attempts"], result["gate_unchanged"] = _refusals(cluster, task["release"])
        except Exception as e:  # noqa: BLE001 - reported in the result
            result["problems"].append("%s: %s" % (type(e).__name__, e))
        finally:
            cluster.stop()
        calls = _calls(run_dir)
        result["problems"] += _release_checks(sc, row, run_dir, calls)
        if sc.kind == "refused":
            bad = [a for a in result["attempts"] if not a["ok"]]
            if len(result["attempts"]) != 8 or bad:
                result["problems"].append("%d of %d attempts refused as expected"
                                          % (len(result["attempts"]) - len(bad), len(result["attempts"])))
            if result["gate_unchanged"] is False:
                result["problems"].append("the gate's record changed")
        result.update(decision=row["decision"], gate_decision=row["gate_decision"],
                      rebuilders=row["rebuilders"], reasons=row["reasons"], model_calls=calls,
                      wall_s=row["wall_s"], ok=not result["problems"])
        final = dict(header, status="finished", finished_at=time.time(), finished_at_iso=_now_iso(),
                     result=result)
        _write_json(run_dir / "run.json", final)
        if save_dir is not None:
            export_trace(run_dir, header, result, Path(save_dir) / ("%s.jsonl" % sc.name))
        result["run_dir"] = str(run_dir)
        return result
    finally:
        shutil.rmtree(run_dir / "work", ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)


def export_trace(run_dir: Path, header: dict, result: dict, dest: Path) -> None:
    """One file for ``scripts.dashboard --replay-trace``: the header, the trace lines exactly as
    the agents wrote them, and the outcome."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    trace = (run_dir / nlip_io.TRACE_FILE).read_bytes() if (run_dir / nlip_io.TRACE_FILE).exists() else b""
    if trace and not trace.endswith(b"\n"):
        trace += b"\n"
    head = dict(header)
    footer = {"dashboard": "result", "format": FORMAT, "run_id": header["run_id"],
              "status": "finished", "result": {k: v for k, v in result.items() if k != "run_dir"}}
    with open(dest, "wb") as f:
        f.write((json.dumps(head, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
        f.write(trace)
        f.write((json.dumps(footer, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))


# ---------------------------------------------------------------- command line

def _print_result(sc: Scenario, res: dict) -> None:
    got = "%s" % res.get("decision")
    if sc.outlier:
        got += ", %s %s" % (sc.outlier, (res.get("rebuilders") or {}).get(sc.outlier))
    exp = sc.expect + (", %s outlier" % sc.outlier if sc.outlier else "")
    if sc.kind == "refused":
        n = sum(1 for a in res.get("attempts") or [] if a["ok"])
        got += ", %d of %d refused" % (n, len(res.get("attempts") or []))
        exp += ", 8 of 8 refused"
    print("%-12s expected %-34s got %-34s %s" % (sc.name, exp, got, "ok" if res["ok"] else "MISMATCH"))
    for p in res.get("problems") or []:
        print("    %s" % p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.demo_live", description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", action="append", default=[], help="scenario name (see --list)")
    ap.add_argument("--all", action="store_true", help="every scenario of --set, in order")
    ap.add_argument("--set", choices=sorted(SETS), default="real")
    ap.add_argument("--list", action="store_true", help="print the scenarios and exit")
    ap.add_argument("--out", default=None, help="run directories go here (default output/logs/demo-live)")
    ap.add_argument("--save-trace", default=None, metavar="DIR",
                    help="also write DIR/<scenario>.jsonl for the dashboard's --replay-trace")
    ap.add_argument("--start-delay", type=float, default=2.0,
                    help="seconds to wait after the agents are up, before the first message")
    a = ap.parse_args(argv)
    if a.list:
        for s in SCENARIOS.values():
            print("%-12s %-5s case %-5s %-13s expect %-5s %s" % (
                s.name, s.set, s.case_id, s.variant or "mock", s.expect + (" " + s.outlier + " outlier" if s.outlier else ""),
                s.title))
        return 0
    names = list(a.scenario) + (SETS[a.set] if a.all else [])
    if not names:
        print("error: give --scenario NAME or --all (see --list)", file=sys.stderr)
        return 2
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        print("error: unknown scenario(s): %s (see --list)" % ", ".join(unknown), file=sys.stderr)
        return 2
    if a.start_delay < 0:
        print("error: --start-delay must not be negative", file=sys.stderr)
        return 2
    out_root = Path(a.out) if a.out else config.out_dir() / DEFAULT_OUT
    out_root.mkdir(parents=True, exist_ok=True)
    print("Rebuild Quorum live demo: %d scenario(s); run directories in %s" % (len(names), out_root))
    results = []
    for name in names:
        sc = SCENARIOS[name]
        mode = "recorded answers, RQ_LLM_MODE=batch" if sc.set == "real" else "stand-in model, RQ_LLM_MODE=mock"
        print("\n%s: %s [%s]" % (sc.name, sc.title, mode), flush=True)
        try:
            res = run_scenario(sc, out_root, a.start_delay, Path(a.save_trace) if a.save_trace else None)
        except MissingData as e:
            print("error: %s" % e, file=sys.stderr)
            return 2
        except (ValueError, OSError) as e:
            print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 2
        print("  run directory %s, %.1f s, model calls %s" % (
            res["run_dir"], res.get("wall_s") or 0.0,
            ", ".join("%s %d" % kv for kv in (res.get("model_calls") or {}).items() if kv[1])), flush=True)
        results.append((sc, res))
    print()
    for sc, res in results:
        _print_result(sc, res)
    ok = all(r["ok"] for _, r in results)
    print("DEMO-LIVE %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
