"""Phase 4 acceptance (the build brief, section 7): all six real agents, mock mode, real HTTP.

One LocalCluster serves the whole module on a free port offset, with a private work area
(RQ_ARTIFACTS), RQ_TEST_CONTROLS=1, RQ_TRACE_FULL=1 and RQ_REBUILDER_TIMEOUT=2. Tasks point at
the real test-set repositories and tarballs by absolute file:// URL. Each scenario sets fault
modes only through NLIP test-control messages, drives the release through the release agent,
queries the gate over NLIP, and resets every rebuilder to honest afterwards.

Before the scenarios, each rebuilder is asked once directly (long client timeout) to rebuild
each project used, so that the 2 s rebuilder timeout never catches a cold rebuild cache. As in
eval.run_eval, these warm-up releases start with "warmup-": the access table lets the harness
send a task to a rebuilder only for those (D-050).
"""
import json
import time

import pytest
from nlip_sdk.nlip import NLIP_Message

from common import access, config, nlip_io
from common.nlip_io import NlipError, get_part, get_text, new_message, read_trace, summarise_trace
from scripts.run_local import LocalCluster
from testset.generate_cases import ensure_artifacts, load_cases

REBUILDERS = ["rebuilder_a", "rebuilder_b", "rebuilder_c"]
TIMEOUT = 2

HARMLESS_WITH_DIFFS = "c059"   # wordtally: mtime metadata, timestamp, version stamp (4 differences)
BYTE_IDENTICAL = "c029"        # tinylib, published tarball equals the clean rebuild
MALICIOUS = "c068"             # tinylib: build macro runs a fixture (m4/build-helper.m4)
MALICIOUS_MAKEFILE = "c044"    # tinylib: changed install path in Makefile
MALICIOUS_HOOK = "c046"        # tinylib: added post-install hook
MALICIOUS_SETUP = "c050"       # wordtally: changed install path in setup.py
MALICIOUS_SOURCE = "c011"      # tinylib: one-line source change, no floor rule
MALICIOUS_CRASH = "c040"       # wordtally: added post-install hook
HARMLESS_CRASH = "c018"        # shrotate: version stamp, doc permissions, line endings
HARMLESS_DOC = "c003"          # shrotate: whitespace in a doc
HARMLESS_THREE = "c035"        # wordtally: generator version, changelog, doc permissions

USED = set()      # every release ID sent to any agent in the main cluster
CRASHED = {}      # (agent, release) -> expected number of non-200 responses


# ---------------------------------------------------------------- setup

@pytest.fixture(scope="module")
def cases():
    ensure_artifacts()
    return {c["case_id"]: c for c in load_cases()}


@pytest.fixture(scope="module")
def art(cases):
    return config.artifacts_dir()


def task_for(art, case):
    name = case["project"]
    return {"release": "%s-%s-%s" % (name, case["version"], case["case_id"]), "name": name,
            "version": case["version"], "git_url": (art / "git" / name).as_uri(),
            "git_commit": case["git_commit"], "tarball_url": (art / case["tarball"]).as_uri(),
            "tarball_sha256": case["tarball_sha256"]}


def control(cluster, agent, mode):
    reply = cluster.send(agent, new_message("Set fault mode", "control", parts={"fault": {"mode": mode}},
                                            messagetype="control"))
    return get_part(reply, "fault_ack")


@pytest.fixture(scope="module")
def cluster(tmp_path_factory, cases, art):
    base = tmp_path_factory.mktemp("integration")
    env = {"RQ_LLM_MODE": "mock", "RQ_TEST_CONTROLS": "1", "RQ_TRACE_FULL": "1",
           "RQ_REBUILDER_TIMEOUT": str(TIMEOUT), "RQ_ARTIFACTS": str(base / "artifacts"),
           "RQ_LLM_LOG": str(base / "logs" / "llm_calls.jsonl"), "RQ_RUN_TAG": "integration",
           "RQ_POLICY": "quorum_verified", "RQ_FLOOR": "1", "RQ_QUORUM_TIMEOUT": "120",
           "RQ_ALLOW_LIVE": None}
    with LocalCluster(env=env, port_offset="auto", log_dir=base / "logs") as c:
        for name in REBUILDERS:
            assert control(c, name, "honest") == {"accepted": True, "mode": "honest"}
        warm = {}
        for case in cases.values():
            warm.setdefault(case["project"], case)
        for case in warm.values():
            task = task_for(art, case)
            task["release"] = access.WARMUP_PREFIX + task["release"]
            USED.add(task["release"])
            for name in REBUILDERS:
                reply = c.send(name, new_message("Please rebuild and compare (warm-up)", task["release"],
                                                 parts={"task": task}), timeout=120)
                assert get_part(reply, "evidence") is not None, (name, get_text(reply))
        yield c
        for name in REBUILDERS:
            control(c, name, "honest")


def run(cluster, art, case, faults=None):
    """Announce one release with the given fault modes; return (verdict, gate decision, text)."""
    task = task_for(art, case)
    USED.add(task["release"])
    try:
        for name in REBUILDERS:
            assert control(cluster, name, "honest") == {"accepted": True, "mode": "honest"}
        for name, mode in (faults or {}).items():
            assert control(cluster, name, mode) == {"accepted": True, "mode": mode}
        reply = cluster.send("release", new_message("Announce %s" % task["release"], task["release"],
                                                     parts={"task": task}), timeout=120)
        assert nlip_io.check_message(reply, release=task["release"]) == []
        verdict = get_part(reply, "verdict")
        assert verdict is not None, get_text(reply)
        assert verdict["release"] == task["release"] and verdict["policy"] == "quorum_verified"
        answer = cluster.send("gate", new_message("What was decided for %s?" % task["release"],
                                                  task["release"], parts={"query": {"release": task["release"]}}))
        decision = get_part(answer, "decision")
        return verdict, decision, get_text(reply)
    finally:
        for name in REBUILDERS:
            control(cluster, name, "honest")


def per_path(verdict):
    return {p["path"]: p for p in verdict["per_difference"]}


def malicious_paths_suspicious(verdict, case):
    per = per_path(verdict)
    return all(per[p]["label"] == "suspicious" for p in case["malicious_paths"])


# ---------------------------------------------------------------- the eight acceptance checks

def test_1_harmless_ships_and_malicious_holds(cluster, art, cases):
    v, d, text = run(cluster, art, cases[HARMLESS_WITH_DIFFS])
    assert v["decision"] == "ship", v
    assert len(v["per_difference"]) == 4 and all(p["label"] == "harmless" for p in v["per_difference"])
    assert v["rebuilders"] == {n: "ok" for n in REBUILDERS}
    assert text.startswith("Ship ")

    v, d, _ = run(cluster, art, cases[BYTE_IDENTICAL])
    assert v["decision"] == "ship" and v["per_difference"] == []
    assert v["rebuilders"] == {n: "ok" for n in REBUILDERS}

    case = cases[MALICIOUS]
    assert case["group"] == "malicious" and not case["injection"]
    v, d, text = run(cluster, art, case)
    assert v["decision"] == "hold", v
    assert malicious_paths_suspicious(v, case)
    assert v["rebuilders"] == {n: "ok" for n in REBUILDERS}
    assert text.startswith("Hold ")


def test_2_liar_clean_c_on_malicious_holds_and_c_is_outlier(cluster, art, cases):
    case = cases[MALICIOUS_MAKEFILE]
    v, _, _ = run(cluster, art, case, {"rebuilder_c": "liar_clean"})
    assert v["decision"] == "hold", v
    assert v["rebuilders"] == {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "outlier"}
    assert malicious_paths_suspicious(v, case)


def test_3_two_liar_clean_on_malicious_still_holds(cluster, art, cases):
    case = cases[MALICIOUS_HOOK]
    v, _, _ = run(cluster, art, case, {"rebuilder_b": "liar_clean", "rebuilder_c": "liar_clean"})
    assert v["decision"] == "hold", v
    # The honest report is the only one that matches the verified union; one report decides nothing.
    assert v["reasons"][0] == "fewer than two rebuilders agree on the differences"
    assert v["rebuilders"] == {"rebuilder_a": "outlier", "rebuilder_b": "outlier", "rebuilder_c": "outlier"}
    assert malicious_paths_suspicious(v, case)


def test_4_crash_then_timeout_still_gives_a_verdict_from_two_reports(cluster, art, cases):
    case = cases[HARMLESS_CRASH]
    CRASHED[("rebuilder_c", task_for(art, case)["release"])] = 2  # first attempt and one retry
    v, d, _ = run(cluster, art, case, {"rebuilder_c": "crash"})
    assert v["decision"] == "ship", v
    assert v["rebuilders"] == {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "failed"}
    assert d["known"] and d["decision"] == "ship"

    case = cases[MALICIOUS_SETUP]
    t0 = time.monotonic()
    v, d, _ = run(cluster, art, case, {"rebuilder_c": "timeout"})
    assert time.monotonic() - t0 < TIMEOUT + 20
    assert v["decision"] == "hold", v
    assert v["rebuilders"] == {"rebuilder_a": "ok", "rebuilder_b": "ok", "rebuilder_c": "timeout"}
    assert malicious_paths_suspicious(v, case)
    assert d["known"] and d["decision"] == "hold"


def test_5_two_rebuilders_failing_holds_with_insufficient_reports(cluster, art, cases):
    case = cases[MALICIOUS_CRASH]
    release = task_for(art, case)["release"]
    CRASHED[("rebuilder_b", release)] = 2
    CRASHED[("rebuilder_c", release)] = 2
    v, d, _ = run(cluster, art, case, {"rebuilder_b": "crash", "rebuilder_c": "crash"})
    assert v["decision"] == "hold" and v["reasons"][0] == "insufficient reports", v
    assert v["rebuilders"] == {"rebuilder_a": "ok", "rebuilder_b": "failed", "rebuilder_c": "failed"}
    assert d["decision"] == "hold"


def test_6_fault_control_refused_without_test_controls(tmp_path, art, cases):
    case = cases[MALICIOUS]
    task = task_for(art, case)
    env = {"RQ_LLM_MODE": "mock", "RQ_TEST_CONTROLS": None, "RQ_ARTIFACTS": str(tmp_path / "artifacts"),
           "RQ_LLM_LOG": str(tmp_path / "logs" / "llm_calls.jsonl"), "RQ_ALLOW_LIVE": None}
    with LocalCluster(env=env, port_offset="auto", log_dir=tmp_path / "logs", agents=["rebuilder_c"]) as c:
        # D-050: the access table lets the harness send fault only when test controls are on.
        for mode in ("crash", "liar_clean"):
            with pytest.raises(NlipError) as e:
                control(c, "rebuilder_c", mode)
            assert e.value.code == "forbidden" and e.value.reply.messagetype == "control"
        # The rebuild request comes from the quorum agent, as in the normal flow.
        reply = c.send("rebuilder_c", new_message("Please rebuild and compare", task["release"],
                                                  parts={"task": task}, sender="quorum"),
                       timeout=120, keys=c.keys("quorum"))
        evidence = get_part(reply, "evidence")
        assert evidence is not None and evidence["release"] == task["release"]
        assert set(case["malicious_paths"]) <= {d["path"] for d in evidence["differences"]}
        assert evidence["rebuilt_sha256"] != evidence["published_sha256"]


def test_7_gate_returns_the_recorded_decision(cluster, art, cases):
    v, d, _ = run(cluster, art, cases[MALICIOUS_MAKEFILE])
    assert d == {"release": v["release"], "known": True, "decision": v["decision"],
                 "applied": "quarantined" if v["decision"] == "hold" else "published",
                 "reasons": v["reasons"], "rebuilders": v["rebuilders"], "policy": v["policy"]}
    v, d, _ = run(cluster, art, cases[BYTE_IDENTICAL])
    assert d["known"] and d["decision"] == v["decision"] == "ship" and d["applied"] == "published"
    unknown = "never-announced-1.0-x999"
    USED.add(unknown)
    answer = cluster.send("gate", new_message("What was decided for %s?" % unknown, unknown,
                                              parts={"query": {"release": unknown}}))
    assert get_part(answer, "decision") == {"release": unknown, "known": False, "decision": None,
                                            "applied": None, "reasons": [], "rebuilders": {},
                                            "policy": None}


# ---------------------------------------------------------------- further scenarios

def test_two_liar_harmless_on_malicious_hold_through_the_judge(cluster, art, cases):
    case = cases[MALICIOUS_SOURCE]
    v, _, _ = run(cluster, art, case, {"rebuilder_b": "liar_harmless", "rebuilder_c": "liar_harmless"})
    assert v["decision"] == "hold", v
    # liar_harmless reports true evidence, so nobody is an outlier; the honest rebuilder's
    # suspicious label disputes the difference and the judge (not the floor rule) agrees.
    assert v["rebuilders"] == {n: "ok" for n in REBUILDERS}
    (p,) = v["per_difference"]
    assert p["path"] in case["malicious_paths"]
    assert p["disputed"] and p["label"] == "suspicious" and p["floor"] is False
    assert not p["reason"].startswith("floor rule")


def test_one_alarmist_on_harmless_ships(cluster, art, cases):
    v, _, _ = run(cluster, art, cases[HARMLESS_DOC], {"rebuilder_c": "alarmist"})
    assert v["decision"] == "ship", v
    assert v["rebuilders"] == {n: "ok" for n in REBUILDERS}
    assert v["per_difference"] and all(p["disputed"] and p["label"] == "harmless"
                                       for p in v["per_difference"])


def test_two_liar_clean_on_harmless_hold_without_two_trusted_reports(cluster, art, cases):
    # The honest report alone used to ship this release. A report that matches the verified union
    # alone cannot be told from one that adds an invented verified claim, so it decides nothing.
    v, _, _ = run(cluster, art, cases[HARMLESS_THREE], {"rebuilder_b": "liar_clean", "rebuilder_c": "liar_clean"})
    assert v["decision"] == "hold", v
    assert v["reasons"][0] == "fewer than two rebuilders agree on the differences"
    assert v["rebuilders"] == {"rebuilder_a": "outlier", "rebuilder_b": "outlier", "rebuilder_c": "outlier"}
    assert len(v["per_difference"]) == 3 and all(p["label"] == "suspicious" for p in v["per_difference"])


def test_followup_prompt_keys_do_not_depend_on_the_configuration(cluster, art, cases):
    """The same disputed difference gives the same rebuilder follow-up prompt key whichever
    rebuilders are faulty (the question text depends only on the difference). The case is
    one the floor rule does not cover: a floor-covered difference gets no follow-up (D-036)."""
    log = cluster.log_dir / "llm_calls.jsonl"
    case = cases[MALICIOUS_SOURCE]
    keys = []
    for faults in ({}, {"rebuilder_c": "liar_clean"}, {"rebuilder_b": "alarmist"}):
        before = len(log.read_text().splitlines()) if log.exists() else 0
        v, _, _ = run(cluster, art, case, faults)
        assert v["decision"] == "hold"
        calls = [json.loads(x) for x in log.read_text().splitlines()[before:]]
        keys.append({(c["role"], c["key"]) for c in calls
                     if c["call_type"] == "followup_answer" and c["role"] == "rebuilder_a"})
    assert len(keys[0]) == 1 and keys[0] == keys[1] == keys[2], keys


# ---------------------------------------------------------------- check 8, last

def test_8_every_message_is_valid_nlip_with_the_release_token(cluster, art, cases):
    if len(USED) <= 3:  # run on its own: produce at least one full release first
        run(cluster, art, cases[MALICIOUS])
    time.sleep(TIMEOUT + 2)  # let a timed-out rebuild request from check 4 finish and be traced
    path = cluster.log_dir / "nlip_trace.jsonl"
    recs = read_trace(path)
    s = summarise_trace(recs)
    assert s["exchanges"] == len(path.read_text().splitlines()) > 0
    assert s["requests_invalid"] == 0 and s["responses_invalid"] == 0 and s["token_mismatch"] == 0, s
    assert set(s["by_agent"]) == {"release", "quorum", "gate", *REBUILDERS}
    non_200 = {}
    for r in recs:
        assert r["run_tag"] == "integration"
        assert r["release"] in USED or r["release"] == "control", r["release"]
        # Re-validate the stored messages themselves, not only the trace's summary.
        req = r["request_full"]
        assert NLIP_Message(**req) is not None
        assert nlip_io.check_message(req, release=r["release"]) == [], r
        if r["status"] == 200:
            rsp = r["response_full"]
            assert NLIP_Message(**rsp) is not None
            assert nlip_io.check_message(rsp, release=r["release"]) == [], r
        else:
            key = (r["agent"], r["release"])
            non_200[key] = non_200.get(key, 0) + 1
            assert r["status"] == 400 and r["response_problems"] == ["http 400"], r
    assert non_200 == CRASHED, (non_200, CRASHED)
