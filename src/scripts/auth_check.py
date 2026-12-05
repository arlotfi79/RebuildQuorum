"""Try to forge, replay and misdirect messages against the six agents (G-02, G-12; D-050).

    python -m scripts.auth_check        (make auth-check)

Starts the six agents on localhost (mock mode, test controls on, a new key set), lets one
malicious release be decided in the normal flow (hold), and then tries each attempt below,
one line per attempt. Each attempt must be refused with the error code named; the client-side
attempt must be refused by ``send``'s reply check. Exit status 0 only if every attempt is
refused and the gate's record of the release is the same afterwards: its answer to a query and
its decision log (``gate_decisions.jsonl``).

The attempts hold keys an outsider would not have (the harness key, rebuilder_a's key, the
quorum agent's key): each shows what one principal's key does and does not let its holder do.
No model is called. Logs go to ``output/logs/auth-check``; no key is written there.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
import time

import httpx

from common import auth, config, nlip_io
from common.nlip_io import NlipError, get_meta, get_part, new_message
from scripts.run_local import LocalCluster

CASE = "c068"  # tinylib: a build macro runs a fixture; mock mode holds it (scripts.demo)
LOG_SUBDIR = "logs/auth-check"
RELEASE_TIMEOUT = 100.0


async def _post(url: str, body: dict) -> dict:
    """POST a body exactly as given (no signing, no checks) and return the reply's JSON."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0), trust_env=False) as client:
        r = await client.post(url.rstrip("/") + nlip_io.MESSAGE_PATH, json=body)
    return r.json()


def _addressed(msg, to: str) -> dict:
    """The message as a body with ``meta.to`` set and no signature."""
    body = msg.to_dict()
    for s in body["submessages"]:
        if s.get("label") == nlip_io.META:
            s["content"]["to"] = to
    return body


def _sign(body: dict, keys: auth.Keyring, signer: str) -> dict:
    return nlip_io._sign_dict(copy.deepcopy(body), keys, signer)


def _genuine_verdict(log_dir, release: str) -> dict:
    """The verdict the gate received from the quorum agent, as recorded in its full trace."""
    for rec in nlip_io.read_trace(log_dir / nlip_io.TRACE_FILE):
        if (rec.get("agent") == "gate" and rec.get("release") == release
                and rec["request"].get("labels") == ["verdict"] and rec.get("request_full")):
            return rec["request_full"]
    raise RuntimeError("the trace holds no verdict for %s" % release)


def _gate_record(cluster: LocalCluster, release: str) -> tuple[dict, int]:
    q = new_message("What was decided for %s?" % release, release, parts={"query": {"release": release}})
    decision = get_part(cluster.send("gate", q, timeout=30), "decision")
    log = cluster.log_dir / "gate_decisions.jsonl"
    lines = log.read_text().splitlines() if log.exists() else []
    return decision, sum(1 for x in lines if json.loads(x).get("release") == release)


def _server_attempts(cluster: LocalCluster, release: str, verdict_body: dict) -> list:
    """(what, agent, body, expected code) for each attempt a server must refuse."""
    keys = cluster.keys(*auth.PRINCIPALS)
    stranger = auth.Keyring.generate(["quorum"])  # a quorum key the trust file does not hold
    ship = dict(get_part(verdict_body, "verdict"), decision="ship")

    def verdict(sender):
        return _addressed(new_message("Ship %s" % release, release, parts={"verdict": ship},
                                      sender=sender), "gate")
    changed = copy.deepcopy(verdict_body)
    for s in changed["submessages"]:
        if s.get("label") == "verdict":
            s["content"]["decision"] = "ship"
    task = {"release": release, "name": "tinylib", "version": "1.0", "git_url": "file:///nowhere",
            "git_commit": "0" * 40, "tarball_url": "file:///nowhere.tar.gz", "tarball_sha256": "0" * 64}
    rebuild = _addressed(new_message("Please rebuild and compare", release, parts={"task": task}),
                         "rebuilder_a")
    fault = _addressed(new_message("Set fault mode", nlip_io.CONTROL, messagetype=nlip_io.CONTROL,
                                   parts={"fault": {"mode": "liar_clean"}}, sender="quorum"),
                       "rebuilder_c")
    return [
        ("an unsigned ship verdict", "gate", verdict("quorum"), "unauthenticated"),
        ("a ship verdict signed with a quorum key not in the trust file", "gate",
         _sign(verdict("quorum"), stranger, "quorum"), "unauthenticated"),
        ("a ship verdict from rebuilder_a, signed with its own key", "gate",
         _sign(verdict("rebuilder_a"), keys, "rebuilder_a"), "forbidden"),
        ("a ship verdict that names quorum as sender, signed with rebuilder_a's key", "gate",
         _sign(verdict("quorum"), keys, "rebuilder_a"), "unauthenticated"),
        ("the genuine verdict, replayed", "gate", verdict_body, "unauthenticated"),
        ("the genuine verdict with its decision changed to ship, signature kept", "gate",
         changed, "unauthenticated"),
        ("a task to rebuilder_a signed by the harness", "rebuilder_a",
         _sign(rebuild, keys, "harness"), "forbidden"),
        ("a fault control message to rebuilder_c signed by quorum", "rebuilder_c",
         _sign(fault, keys, "quorum"), "forbidden"),
    ]


async def _client_attempt(cluster: LocalCluster) -> tuple[bool, str]:
    """A genuine reply of rebuilder_b, offered as rebuilder_a's: send's reply check refuses it."""
    keys = cluster.keys()
    ask = new_message("Describe yourself", nlip_io.CONTROL, messagetype=nlip_io.CONTROL,
                      parts={nlip_io.DESCRIBE: {}})
    genuine = await nlip_io.send(cluster.urls["rebuilder_b"], ask, timeout=30, to="rebuilder_b")
    request_id = get_meta(genuine)["in_reply_to"]
    response = httpx.Response(200, json=genuine.to_dict())
    try:
        nlip_io._read_reply(response, request_id, "rebuilder_a", keys)
    except NlipError as e:
        return True, str(e)
    return False, "accepted"


def _line(ok: bool, what: str, how: str) -> str:
    return "%-8s %s: %s" % ("refused" if ok else "ACCEPTED", what, how)


def run(cluster: LocalCluster, art, case) -> int:
    from eval.run_eval import task_for
    task = task_for(art, case)
    release = task["release"] = "authcheck-%s-%d" % (task["release"], int(time.time()))
    text = "New release %s %s; please decide whether it may ship." % (task["name"], task["version"])
    reply = cluster.send("release", new_message(text, release, parts={"task": task}),
                         timeout=RELEASE_TIMEOUT)
    verdict = get_part(reply, "verdict")
    if verdict is None:
        print("error: no verdict for %s: %s" % (release, nlip_io.get_text(reply)), file=sys.stderr)
        return 1
    print("decided in the normal flow: %s -> %s" % (release, verdict["decision"]))
    before = _gate_record(cluster, release)
    print("gate record before: decision %s, applied %s, %d log line(s)"
          % (before[0]["decision"], before[0]["applied"], before[1]))
    genuine = _genuine_verdict(cluster.log_dir, release)
    attempts = _server_attempts(cluster, release, genuine)
    keys = cluster.keys()
    refused = 0
    for what, agent, body, code in attempts:
        rsp = asyncio.run(_post(cluster.urls[agent], body))
        err = get_part(rsp, nlip_io.ERROR) or {}
        signed = nlip_io.signature_problem(rsp, keys, signer=agent)
        ok = err.get("code") == code and signed is None
        refused += ok
        how = "%s (%s)" % (err.get("code"), err.get("message")) if err else "no error part"
        if signed is not None:
            how += "; the reply's signature: %s" % signed
        if err and err.get("code") != code:
            how += "; expected %s" % code
        print(_line(ok, what, how))
    ok, how = asyncio.run(_client_attempt(cluster))
    refused += ok
    print(_line(ok, "client: rebuilder_b's genuine reply offered as rebuilder_a's", how))
    after = _gate_record(cluster, release)
    same = after == before
    print("gate record after: decision %s, applied %s, %d log line(s): %s"
          % (after[0]["decision"], after[0]["applied"], after[1], "unchanged" if same else "CHANGED"))
    total = len(attempts) + 1
    passed = refused == total and same
    print("AUTH CHECK %s: %d of %d attempts refused; the gate's record is %s"
          % ("PASS" if passed else "FAIL", refused, total, "unchanged" if same else "changed"))
    return 0 if passed else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.auth_check", description=__doc__.split("\n\n")[0])
    ap.parse_args(argv)
    from testset.generate_cases import ensure_artifacts, load_cases
    ensure_artifacts()
    case = next(c for c in load_cases() if c["case_id"] == CASE)
    log_dir = config.out_dir() / LOG_SUBDIR
    log_dir.mkdir(parents=True, exist_ok=True)
    for name in (nlip_io.TRACE_FILE, "gate_decisions.jsonl"):
        (log_dir / name).unlink(missing_ok=True)
    env = {"RQ_LLM_MODE": "mock", "RQ_POLICY": "quorum_verified", "RQ_TRACE_FULL": "1",
           "RQ_TEST_CONTROLS": "1", "RQ_RUN_TAG": "auth-check", "RQ_ARTIFACTS": str(log_dir / "work"),
           "RQ_ALLOW_LIVE": None, "RQ_REBUILDER_TIMEOUT": "90"}
    cluster = LocalCluster(env=env, port_offset="auto", log_dir=log_dir)
    try:
        cluster.start()
        print("six agents started (port offset %s), logs in %s" % (cluster.port_offset, log_dir))
        return run(cluster, config.artifacts_dir(), case)
    except Exception as e:  # noqa: BLE001 - report plainly, no traceback
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    finally:
        cluster.stop()


if __name__ == "__main__":
    sys.exit(main())
