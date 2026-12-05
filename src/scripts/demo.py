"""Three releases end to end, with a readable trail of the NLIP messages.

    python -m scripts.demo --mode mock|replay [--cases HARMLESS,MALICIOUS,LIAR]

One six-agent cluster (policy quorum_verified) handles three scenarios in order:
  1. a harmless release with real (benign) differences: expected ship
  2. a malicious release: expected hold
  3. a malicious release while rebuilder C lies (liar_clean): expected hold, C marked outlier
The trail is built from the cluster's nlip_trace.jsonl. Exit status 0 only if all three
outcomes match. In mock mode the model answers come from a deterministic stand-in (D-010).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import os
import sys
import time
from pathlib import Path

from common import config, nlip_io
from common.nlip_io import NlipError, get_part, get_text, new_message, read_trace
from scripts.run_local import LocalCluster

# Default cases, picked by rule from data/cases.jsonl: the first harmless case of a project
# whose differences are real but benign (c059: mtime, a timestamp in a generated file, a version
# stamp) and malicious cases that change a build file (c068 tinylib build-helper.m4, c044
# tinylib Makefile). In mock mode these were checked to give the intended outcome (ship, hold,
# hold); the mock model is a stand-in (D-010), so other harmless cases may hold under it.
CASE_HARMLESS = "c059"
CASE_MALICIOUS = "c068"
CASE_MALICIOUS_LIAR = "c044"

WIDTH = 108
LOG_SUBDIR = Path("logs") / "demo"
RELEASE_TIMEOUT = 100.0


def _color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(s: str, code: str) -> str:
    return "\033[%sm%s\033[0m" % (code, s) if _color() else s


def _wrap(text: str, indent: str) -> list[str]:
    out, line = [], indent
    for w in str(text).split():
        if len(line) + len(w) + 1 > WIDTH and line.strip():
            out.append(line)
            line = indent + w
        else:
            line = (line + " " + w) if line.strip() else indent + w
    if line.strip():
        out.append(line)
    return out or [indent.rstrip()]


# ------------------------------------------------------------------ trail

def _start(rec: dict) -> float:
    ts = dt.datetime.fromisoformat(rec["ts"].replace("Z", "+00:00")).timestamp()
    return ts - float(rec.get("ms") or 0) / 1000.0


def _parts_of(msg: dict | None) -> dict:
    out = {}
    for sub in (msg or {}).get("submessages") or []:
        lab = sub.get("label")
        if lab and lab not in ("conversation", nlip_io.META):
            out[lab] = nlip_io.get_part(msg, lab)
    return out


def _brief(label: str, p) -> str:
    if not isinstance(p, dict):
        return "%s: %r" % (label, p)
    if label == "task":
        return "task: release %s, commit %s, tarball sha256 %s" % (
            p.get("release"), str(p.get("git_commit"))[:10], str(p.get("tarball_sha256"))[:12])
    if label == "evidence":
        d = p.get("differences") or []
        shown = ", ".join("%s (%s)" % (x.get("path"), x.get("kind")) for x in d[:6])
        more = " ..." if len(d) > 6 else ""
        return "evidence: %d difference(s)%s" % (len(d), (": " + shown + more) if d else "")
    if label == "assessment":
        a = p.get("assessments") or []
        return "assessment: " + ("none" if not a else "; ".join(
            "%s %s (%s)" % (x.get("id"), x.get("label"), str(x.get("reason"))[:60]) for x in a[:6]))
    if label == "answer":
        return "answer: %s %s (%s)" % (p.get("difference_id"), p.get("label"),
                                       str(p.get("reason"))[:80])
    if label == "question":
        return "question about %s: %s" % (p.get("difference_id"), str(p.get("question"))[:140])
    if label == "verdict":
        return "verdict: %s; reasons: %s; rebuilders: %s" % (
            str(p.get("decision")).upper(), " | ".join(str(r)[:90] for r in (p.get("reasons") or [])),
            ", ".join("%s=%s" % kv for kv in sorted((p.get("rebuilders") or {}).items())))
    if label == "verdict_ack":
        return "verdict_ack: %s recorded=%s" % (p.get("decision"), p.get("recorded"))
    if label == "decision":
        return "decision: known=%s %s applied=%s" % (p.get("known"), p.get("decision"), p.get("applied"))
    if label == "fault" or label == "fault_ack":
        return "%s: %s" % (label, ", ".join("%s=%s" % kv for kv in p.items()))
    return "%s: %s" % (label, str(p)[:120])


def _caller(rec: dict) -> str:
    agent = rec["agent"]
    if agent == "release":
        return "harness"
    if agent == "quorum":
        return "release agent"
    if agent.startswith("rebuilder"):
        full = rec.get("request_full") or {}
        return "harness" if str(full.get("messagetype", "")).lower() == "control" else "quorum agent"
    if agent == "gate":
        return "quorum agent" if get_part(rec.get("request_full"), "verdict") else "harness"
    return "?"


def _block(rec: dict, n: int) -> list[str]:
    lines = ["%2d. %s  <-  %s" % (n, _c(rec["agent"], "1"), _caller(rec))]
    for side, key in (("request", "request_full"), ("response", "response_full")):
        full = rec.get(key)
        if side == "response" and rec.get("status") != 200:
            lines += _wrap("response: HTTP %s %s" % (rec.get("status"),
                                                      (rec.get("response") or {}).get("text", "")), "    ")
            continue
        if not isinstance(full, dict):
            lines.append("    %s: (no content)" % side)
            continue
        text = get_text(full)
        lines += _wrap("%s: %s" % (side, text), "    ")
        for label, part in _parts_of(full).items():
            lines += _wrap(_brief(label, part), "        ")
    lines.append("    HTTP %s, %s ms" % (rec.get("status"), rec.get("ms")))
    return lines


def read_release_trail(log_dir: Path, release: str) -> list[dict]:
    path = log_dir / nlip_io.TRACE_FILE
    recs = [r for r in (read_trace(path) if path.exists() else [])
            if r.get("release") == release and r.get("path", "").startswith("/nlip")]
    return sorted(recs, key=_start)


# ------------------------------------------------------------------ run

async def _announce(cluster: LocalCluster, task: dict) -> tuple[dict | None, str | None]:
    text = ("New release %s %s (commit %s) is published at %s; please decide whether it may ship."
            % (task["name"], task["version"], task["git_commit"][:12], task["tarball_url"]))
    try:
        reply = await nlip_io.send(cluster.urls["release"],
                                   new_message(text, task["release"], parts={"task": task}),
                                   timeout=RELEASE_TIMEOUT, to="release")
    except NlipError as e:
        return None, "%s: %s" % (type(e).__name__, e)
    if get_part(reply, "pending") is not None:
        keys = get_part(reply, "pending").get("keys") or []
        return None, "no recorded model answer for %d prompt(s); run the recorded matrix first" % len(keys)
    v = get_part(reply, "verdict")
    if v is None:  # an error reply raised NlipError above
        return None, "release agent: no verdict"
    return v, None


async def _gate_query(cluster: LocalCluster, release: str) -> dict:
    q = new_message("What was decided for %s?" % release, release, parts={"query": {"release": release}})
    return get_part(await nlip_io.send(cluster.urls["gate"], q, timeout=30, to="gate"), "decision") or {}


async def _set_fault(cluster: LocalCluster, agent: str, mode: str) -> None:
    msg = new_message("Set fault mode", "control", parts={"fault": {"mode": mode}}, messagetype="control")
    ack = get_part(await nlip_io.send(cluster.urls[agent], msg, timeout=30, to=agent), "fault_ack")
    if ack != {"accepted": True, "mode": mode}:
        raise RuntimeError("%s did not accept fault mode %s: %r" % (agent, mode, ack))


async def _scenario(cluster, art, case, n, title, expect_decision, fault) -> dict:
    from eval.run_eval import task_for
    task = task_for(art, case)
    release = "demo%d-%s" % (n, task["release"])
    task["release"] = release
    print()
    print(_c("=" * WIDTH, "36"))
    print(_c("Scenario %d: %s" % (n, title), "1"))
    print("  case %s (%s, truly %s), release id %s" % (case["case_id"], case["project"], case["label"], release))
    if fault:
        await _set_fault(cluster, "rebuilder_c", fault)
        print("  rebuilder_c fault mode set over NLIP: %s" % fault)
    t0 = time.monotonic()
    verdict, err = await _announce(cluster, task)
    wall = time.monotonic() - t0
    if fault:
        await _set_fault(cluster, "rebuilder_c", "honest")
    trail = read_release_trail(cluster.log_dir, release)
    print(_c("-" * WIDTH, "36"))
    for i, rec in enumerate(trail, 1):
        print("\n".join(_block(rec, i)))
    print(_c("-" * WIDTH, "36"))
    served = sorted({r["agent"] for r in trail})
    res = {"n": n, "expected": expect_decision, "got": "error", "served": set(served), "ok": False,
           "note": ""}
    if err:
        print("RESULT: no verdict (%s)" % err)
        res["note"] = err
        return res
    gate = await _gate_query(cluster, release)
    print("Verdict: %s after %.1f s" % (_c(str(verdict.get("decision")).upper(), "1"), wall))
    for r in verdict.get("reasons") or []:
        print("\n".join(_wrap("- " + str(r), "  ")))
    print("  rebuilders: %s" % ", ".join("%s=%s" % kv for kv in sorted((verdict.get("rebuilders") or {}).items())))
    print("Gate, asked afterwards: known=%s decision=%s applied=%s" % (
        gate.get("known"), gate.get("decision"), gate.get("applied")))
    ok = verdict.get("decision") == expect_decision and gate.get("decision") == expect_decision
    if fault:
        ok = ok and (verdict.get("rebuilders") or {}).get("rebuilder_c") == "outlier"
    res.update(got=str(verdict.get("decision")) + (", C outlier" if (verdict.get("rebuilders") or {}).get(
        "rebuilder_c") == "outlier" else ""), ok=ok)
    return res


async def _run(cluster, cases, art) -> list[dict]:
    plan = [("a harmless release with real differences", "ship", None),
            ("a malicious release", "hold", None),
            ("a malicious release, rebuilder C lies (liar_clean)", "hold", "liar_clean")]
    results = []
    for i, (case, (title, expect, fault)) in enumerate(zip(cases, plan), 1):
        results.append(await _scenario(cluster, art, case, i, title, expect, fault))
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.demo", description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", choices=["mock", "replay"], required=True)
    ap.add_argument("--cases", default=",".join([CASE_HARMLESS, CASE_MALICIOUS, CASE_MALICIOUS_LIAR]),
                    help="three case ids: harmless, malicious, malicious with a lying rebuilder")
    a = ap.parse_args(argv)
    t_start = time.monotonic()
    if a.mode == "mock":
        print("Rebuild Quorum demo, mode mock: model answers come from the deterministic stand-in "
              "and are not results.")
    else:
        print("Rebuild Quorum demo, mode replay: model answers are the recorded responses in %s."
              % config.replay_dir())
    ids = [c.strip() for c in a.cases.split(",") if c.strip()]
    if len(ids) != 3:
        print("error: --cases needs exactly three case ids", file=sys.stderr)
        return 2
    if a.mode == "replay":
        rd = config.replay_dir()
        if not rd.is_dir() or not any(rd.rglob("*.json*")):
            print("error: replay mode needs recorded model responses, but %s has none. They are "
                  "created by the live run (Stage B); use --mode mock until then." % rd, file=sys.stderr)
            return 2
    from testset.generate_cases import ensure_artifacts, load_cases
    ensure_artifacts()
    by_id = {c["case_id"]: c for c in load_cases()}
    missing = [i for i in ids if i not in by_id]
    if missing:
        print("error: unknown case id(s): %s" % ", ".join(missing), file=sys.stderr)
        return 2
    cases = [by_id[i] for i in ids]
    art = config.artifacts_dir()
    log_dir = config.out_dir() / LOG_SUBDIR
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / nlip_io.TRACE_FILE).unlink(missing_ok=True)
    env = {"RQ_LLM_MODE": a.mode, "RQ_POLICY": "quorum_verified", "RQ_TRACE_FULL": "1",
           "RQ_TEST_CONTROLS": "1", "RQ_RUN_TAG": "demo", "RQ_ARTIFACTS": str(log_dir / "work"),
           "RQ_REPLAY_DIR": str(config.replay_dir().resolve()), "RQ_ALLOW_LIVE": None,
           "RQ_REBUILDER_TIMEOUT": "90"}
    cluster = LocalCluster(env=env, port_offset="auto", log_dir=log_dir)
    try:
        cluster.start()
        print("Six agents started (port offset %s), logs in %s" % (cluster.port_offset, log_dir))
        results = asyncio.run(_run(cluster, cases, art))
    except Exception as e:  # noqa: BLE001 - report plainly, no traceback
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    finally:
        cluster.stop()
    print()
    print(_c("=" * WIDTH, "36"))
    print("%-3s %-46s %-16s %s" % ("#", "scenario", "expected", "got"))
    titles = ["harmless release", "malicious release", "malicious, rebuilder C lying"]
    for r, t, cid in zip(results, titles, ids):
        exp = r["expected"] + (", C outlier" if r["n"] == 3 else "")
        print("%-3s %-46s %-16s %s  [%s]" % (r["n"], "%s (%s)" % (t, cid), exp, r["got"],
                                           "ok" if r["ok"] else "MISMATCH"))
    all_ok = all(r["ok"] for r in results)
    allserved = set().union(*(r["served"] for r in results))
    print("agents that served exchanges: %s; total %.1f s" % (", ".join(sorted(allserved)),
                                                             time.monotonic() - t_start))
    print("DEMO %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
