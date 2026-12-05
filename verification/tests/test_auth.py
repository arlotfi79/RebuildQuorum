"""Signatures, the access table and control messages of profile rq/2 (G-02, G-12; D-050).

In process, except where a test starts an agent to see it refuse to start, or the forgery check.
No model is called. The key set of the six agents and the harness is the one conftest.py writes;
tests that need keys of their own make them in memory (``auth.Keyring.generate``).
"""
import json
import math
import os
import stat
import subprocess
import sys
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from nlip_sdk.nlip import NLIP_Message
from nlip_server.server import NLIP_Session, SafeApplication

from common import access, auth, config, nlip_io, schemas
from common.nlip_io import Exchange, get_meta, get_part, new_message, serve, trace_record

KEYS = auth.Keyring.from_dir(config.key_dir())  # every principal's key (conftest.py)
ROOT = config.REPO_ROOT
AGENTS = ("release", "quorum", "gate", "rebuilder_a", "rebuilder_b", "rebuilder_c")
REBUILDERS = ("rebuilder_a", "rebuilder_b", "rebuilder_c")
# A valid task: the wrapper checks every part against the model of its schema id (G-08).
TASK = {"release": "r1", "name": "toy", "version": "1.0", "git_url": "file:///repo",
        "git_commit": "c" * 40, "tarball_url": "file:///toy.tar.gz", "tarball_sha256": "a" * 64}


def body(msg, to, signer=None, keys=KEYS):
    """The signed body ``signer`` (default: the message's sender) would post to ``to``."""
    if signer is not None:
        get_meta(msg)["sender"] = signer
    return nlip_io.signed_body(msg, to, keys=keys)


def addressed(msg, to):
    """The body with ``meta.to`` set and no signature."""
    out = msg.to_dict()
    next(s for s in out["submessages"] if s.get("label") == "meta")["content"]["to"] = to
    return out


def control(op, content=None, sender=None):
    return new_message("control " + op, nlip_io.CONTROL, messagetype=nlip_io.CONTROL,
                       parts={op: content or {}}, sender=sender)


def error_code(reply):
    err = get_part(reply, "error")
    return err["code"] if err else None


class _App(SafeApplication):
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def create_session(self):
        return _Session(self)


class _Session(NLIP_Session):
    def __init__(self, app):
        self.app = app

    async def execute(self, msg):
        self.app.calls.append(msg)
        return await self.app.handler(msg)


async def _ok(msg):
    return new_message("ok", nlip_io.get_release(msg), parts={"done": {}})


@pytest.fixture
def toy(tmp_path, monkeypatch):
    """An agent named "toy" that takes a "task" part from harness and quorum."""
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path / "logs"))
    ring = auth.Keyring.generate(("harness", "quorum", "rebuilder_a", "toy"))
    app = _App(_ok)
    rules = {"parts": {"task": ["harness", "quorum"]}, "control": {"describe": ["*"]}}
    with TestClient(serve(app, "toy", keys=ring.only("toy"), rules=rules)) as c:
        yield c, app, ring


def post(client, data):
    r = client.post("/nlip/", json=data)
    assert r.status_code == 200, r.text
    return NLIP_Message(**r.json())


# ---------------------------------------------------------------- the canonical form

def test_canonical_form_is_one_compact_sorted_utf8_json_object():
    msg = new_message("Grüße", "r1", parts={"task": {"b": 1, "a": [1.5, None, "ü"]}})
    c = auth.canonical(msg)
    obj = json.loads(c)
    assert c == json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assert "Grüße".encode() in c and b"\\u" not in c
    assert sorted(obj) == ["content", "format", "subformat", "submessages"]  # no null messagetype
    assert [s.get("label") for s in obj["submessages"]] == ["meta", "task", None]
    assert obj["submessages"][1]["content"] == {"a": [1.5, None, "ü"], "b": 1}  # nulls in content kept
    # The same bytes from the message, its JSON dict, and the dict read back as a message.
    d = msg.to_dict()
    assert auth.canonical(d) == c == auth.canonical(NLIP_Message.model_validate(json.loads(json.dumps(d))))
    # Key order and the case of format do not matter; signature tokens are not covered.
    d2 = json.loads(json.dumps(d))
    d2["format"] = "TEXT"
    d2["submessages"].append({"format": "token", "subformat": "authentication", "content": "x"})
    d2 = {k: d2[k] for k in reversed(list(d2))}
    assert auth.canonical(d2) == c


def test_canonical_form_covers_order_labels_and_content_and_refuses_nan():
    d = new_message("t", "r1", parts={"a": {"x": 1}, "b": {"y": 2}}).to_dict()
    swapped = dict(d, submessages=[d["submessages"][0], d["submessages"][2], d["submessages"][1],
                                   d["submessages"][3]])
    relabelled = json.loads(json.dumps(d))
    relabelled["submessages"][1]["label"] = "c"
    assert len({auth.canonical(x) for x in (d, swapped, relabelled)}) == 3
    nan = json.loads(json.dumps(d))
    nan["submessages"][1]["content"]["x"] = math.nan
    with pytest.raises(ValueError, match="no canonical form"):
        auth.canonical(nan)
    # Floats keep their bytes through JSON and the SDK's model.
    f = new_message("t", "r1", parts={"a": {"x": 0.1 + 0.2, "y": 1e-300, "z": 12345678901234567890}})
    back = NLIP_Message.model_validate(json.loads(f.to_json()))
    assert auth.canonical(back) == auth.canonical(f)


def test_authentication_tokens_are_found_by_the_standards_prefix_not_the_sdks():
    tok = {"format": "token", "subformat": "authentication", "content": "x"}
    assert auth.is_auth_token(tok) and auth.is_auth_token(dict(tok, subformat="Authentication_rq"))
    assert not auth.is_auth_token(dict(tok, subformat="authorization"))  # the SDK's enum value
    assert not auth.is_auth_token(dict(tok, subformat="conversation"))
    assert not auth.is_auth_token(dict(tok, format="text"))


# ---------------------------------------------------------------- signing and verifying

def test_a_signature_verifies_and_any_change_breaks_it():
    ring = auth.Keyring.generate(("harness", "gate"))
    msg = new_message("hi", "r1", parts={"query": {"release": "r1"}})
    signed = nlip_io.signed_body(msg, "gate", keys=ring)
    assert get_meta(msg).get("to") is None  # the caller's message is not changed
    assert get_meta(signed)["to"] == "gate"
    (token,) = auth.auth_tokens(signed)
    scheme, fp, sig = token.split(".")
    assert scheme == "rq-ed25519" and fp == auth.fingerprint(ring.trust["harness"]) and "=" not in sig
    assert ring.verify(signed) == auth.Verification("harness", True)
    assert nlip_io.signature_problem(signed, ring) is None
    assert nlip_io.signature_problem(signed, ring, signer="gate") == "signed by harness, not by gate"
    for change in (lambda b: b["submessages"][1]["content"].update(release="r2"),
                   lambda b: b.update(content="ho"),
                   lambda b: b["submessages"][0]["content"].update(to="quorum"),
                   lambda b: b["submessages"][0]["content"].update(sent_at=1.0),
                   lambda b: b["submessages"].insert(1, {"format": "text", "subformat": "english",
                                                         "content": "extra"})):
        b = json.loads(json.dumps(signed))
        change(b)
        v = ring.verify(b)
        assert (v.signer, v.valid, v.problem) == ("harness", False,
                                                  "the signature does not verify with harness's key")


def test_malformed_and_unknown_tokens_are_named():
    ring = auth.Keyring.generate(("harness",))
    other = auth.Keyring.generate(("harness",))
    msg = new_message("hi", "r1")
    good = nlip_io.signed_body(msg, "gate", keys=ring)
    (token,) = auth.auth_tokens(good)
    fp = token.split(".")[1]

    def with_token(content, extra=0):
        b = json.loads(json.dumps(good))
        b["submessages"] = [s for s in b["submessages"] if not auth.is_auth_token(s)]
        for _ in range(1 + extra):
            b["submessages"].append({"format": "token", "subformat": "authentication", "content": content})
        return b
    cases = [(msg.to_dict(), "no authentication token"),
             (with_token(token, extra=1), "2 authentication tokens"),
             (with_token({"k": 1}), "the authentication token is not a string"),
             (with_token("rq-ed25519." + fp), "the authentication token is not <scheme>.<key>.<signature>"),
             (with_token("hmac." + fp + ".abc"), "scheme 'hmac' is not rq-ed25519"),
             (with_token("rq-ed25519.XYZ.abc"), "key fingerprint 'XYZ' is malformed"),
             (with_token("rq-ed25519." + fp + ".a+b/"), "the signature is not base64url"),
             (with_token("rq-ed25519." + fp + ".AAAA"), "the signature is 3 bytes, not 64"),
             (nlip_io.signed_body(msg, "gate", keys=other),
              "key %s is not in the trust file" % auth.fingerprint(other.trust["harness"]))]
    for b, problem in cases:
        v = ring.verify(b)
        assert not v.valid and v.problem == problem, (problem, v)


def test_meta_sender_must_be_the_signer():
    ring = auth.Keyring.generate(("harness", "quorum"))
    msg = new_message("hi", "r1", sender="quorum")
    b = nlip_io._sign_dict(addressed(msg, "gate"), ring, "harness")
    assert ring.verify(b).valid
    assert nlip_io.signature_problem(b, ring) == "signed with harness's key, but meta sender is 'quorum'"
    with pytest.raises(auth.AuthError, match="cannot sign as 'release'"):
        nlip_io.signed_body(new_message("hi", "r1", sender="release"), "gate", keys=ring)
    with pytest.raises(ValueError, match="meta to is 'quorum'"):
        nlip_io.signed_body(new_message("hi", "r1", meta={"to": "quorum"}), "gate", keys=ring)
    # A body without a meta sender is passed on unsigned (the server refuses it).
    plain = {"format": "text", "subformat": "english", "content": "x"}
    assert nlip_io.signed_body(plain, "gate", keys=ring) == plain


# ---------------------------------------------------------------- key files

def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_key_set_files_modes_and_refusals(tmp_path):
    d = tmp_path / "keys"
    res = auth.write_key_set(d)
    assert res["created"] and sorted(p.name for p in d.iterdir()) == sorted(
        [p + ".key" for p in auth.PRINCIPALS] + ["trust.json"])
    assert all(_mode(d / (p + ".key")) == 0o600 for p in auth.PRINCIPALS)
    assert _mode(d / "trust.json") == 0o644
    trust = json.loads((d / "trust.json").read_text())
    assert trust["scheme"] == "rq-ed25519" and sorted(trust["keys"]) == sorted(auth.PRINCIPALS)
    assert "PRIVATE" not in (d / "trust.json").read_text()
    ring = auth.Keyring.from_dir(d)
    assert set(ring.signers) == set(auth.PRINCIPALS)
    assert all(ring.owner(res["fingerprints"][p]) == p for p in auth.PRINCIPALS)
    pem = (d / "gate.key").read_text()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----") and pem.strip() not in repr(ring)
    assert "BEGIN" not in repr(ring) and repr(ring).startswith("Keyring(signs as gate, harness")
    # It refuses to replace an existing set; --force replaces it; exist_ok keeps a complete one.
    with pytest.raises(auth.AuthError, match="pass --force"):
        auth.write_key_set(d)
    kept = auth.write_key_set(d, exist_ok=True)
    assert not kept["created"] and kept["fingerprints"] == res["fingerprints"]
    new = auth.write_key_set(d, force=True)
    assert new["created"] and all(new["fingerprints"][p] != res["fingerprints"][p] for p in auth.PRINCIPALS)
    (d / "gate.key").unlink()
    with pytest.raises(auth.AuthError, match="already holds"):
        auth.write_key_set(d, exist_ok=True)  # a partial set is not kept
    # The split layout: one directory per private key and one for the trust file.
    s = auth.write_key_set(tmp_path / "split", split=True)
    assert s["trust"] == tmp_path / "split" / "trust" / "trust.json"
    assert s["keys"]["rebuilder_b"] == tmp_path / "split" / "rebuilder_b" / "rebuilder_b.key"
    assert not auth.write_key_set(tmp_path / "split", split=True, exist_ok=True)["created"]


def test_key_files_that_are_wrong_are_refused(tmp_path):
    d = tmp_path / "keys"
    auth.write_key_set(d)
    os.chmod(d / "gate.key", 0o644)
    with pytest.raises(auth.AuthError, match="can be read by other users"):
        auth.load_private_key(d / "gate.key")
    os.chmod(d / "gate.key", 0o600)
    with pytest.raises(auth.AuthError, match="no private key at"):
        auth.load_private_key(d / "nobody.key")
    (d / "bad.key").write_text("not a key")
    os.chmod(d / "bad.key", 0o600)
    with pytest.raises(auth.AuthError, match="not an unencrypted PEM private key"):
        auth.load_private_key(d / "bad.key")
    doc = json.loads((d / "trust.json").read_text())
    for name, change in (("fp", lambda t: t["keys"]["gate"].update(fingerprint="0" * 32)),
                         ("dup", lambda t: t["keys"]["gate"].update(t["keys"]["quorum"])),
                         ("short", lambda t: t["keys"]["gate"].update(public_key="AAAA")),
                         ("scheme", lambda t: t.update(scheme="hmac"))):
        bad = json.loads(json.dumps(doc))
        change(bad)
        (d / ("trust-%s.json" % name)).write_text(json.dumps(bad))
        with pytest.raises(auth.AuthError):
            auth.load_trust(d / ("trust-%s.json" % name))
    other = auth.write_key_set(tmp_path / "other")
    with pytest.raises(auth.AuthError, match="is not in the trust file"):
        auth.Keyring.from_files(d / "trust.json", [other["keys"]["gate"]])


def test_keys_command_writes_a_set_prints_fingerprints_and_refuses_to_overwrite(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    cmd = [sys.executable, "-m", "scripts.keys", "init", "--dir", str(tmp_path / "k")]
    first = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    fps = json.loads((tmp_path / "k" / "trust.json").read_text())["keys"]
    assert all(fps[p]["fingerprint"] in first.stdout for p in auth.PRINCIPALS)
    assert "PRIVATE" not in first.stdout + first.stderr
    for p in auth.PRINCIPALS:  # no line of a key file is printed
        key_lines = (tmp_path / "k" / (p + ".key")).read_text().splitlines()[1:-1]
        assert not any(line in first.stdout for line in key_lines)
    again = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert again.returncode == 1 and "pass --force" in again.stderr
    kept = subprocess.run(cmd + ["--exist-ok"], cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert kept.returncode == 0 and kept.stdout.startswith("kept the key set")
    forced = subprocess.run(cmd + ["--force"], cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert forced.returncode == 0 and forced.stdout.startswith("new key set")
    assert json.loads((tmp_path / "k" / "trust.json").read_text())["keys"] != fps


# ---------------------------------------------------------------- an agent without its keys

def test_an_agent_without_its_key_or_trust_file_does_not_start(tmp_path, monkeypatch):
    for var in ("RQ_KEY_FILE", "RQ_TRUST_FILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("RQ_KEY_DIR", str(tmp_path / "empty"))
    with pytest.raises(SystemExit, match="gate cannot start: no trust file at .*make keys"):
        serve(_App(_ok), "gate")
    d = tmp_path / "keys"
    auth.write_key_set(d)
    monkeypatch.setenv("RQ_KEY_DIR", str(d))
    monkeypatch.setenv("RQ_KEY_FILE", str(d / "quorum.key"))
    with pytest.raises(SystemExit, match="gate cannot start: the private key in .* is quorum's, not gate's"):
        serve(_App(_ok), "gate")
    with pytest.raises(SystemExit, match="holds no private key for gate"):
        serve(_App(_ok), "gate", keys=KEYS.only("quorum"))
    monkeypatch.delenv("RQ_KEY_FILE")
    (d / "gate.key").unlink()
    with pytest.raises(SystemExit, match="gate cannot start: no private key at"):
        serve(_App(_ok), "gate")
    # As a process: the agent module exits at import with the reason.
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), RQ_KEY_DIR=str(tmp_path / "empty"))
    done = subprocess.run([sys.executable, "-c", "import agents.gate.main"], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "gate cannot start: no trust file at" in done.stderr


def test_sending_without_a_key_fails_before_anything_is_posted(tmp_path, monkeypatch):
    for var in ("RQ_KEY_FILE", "RQ_TRUST_FILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("RQ_KEY_DIR", str(tmp_path / "empty"))
    with pytest.raises(auth.AuthError, match="no trust file"):
        nlip_io.signed_body(new_message("hi", "r1"), "gate")


# ---------------------------------------------------------------- the server's checks, in order

def test_server_refuses_unsigned_forged_misaddressed_stale_and_replayed_requests(toy, monkeypatch):
    c, app, ring = toy
    stranger = auth.Keyring.generate(("harness",))
    msg = lambda **kw: new_message("hi", "r1", parts={"task": TASK}, **kw)  # noqa: E731
    refused = [
        (addressed(msg(), "toy"), "unauthenticated", "no authentication token"),
        (nlip_io.signed_body(msg(), "toy", keys=stranger), "unauthenticated", "is not in the trust file"),
        (nlip_io._sign_dict(addressed(msg(sender="quorum"), "toy"), ring, "harness"), "unauthenticated",
         "signed with harness's key, but meta sender is 'quorum'"),
        (nlip_io.signed_body(msg(), "other", keys=ring), "forbidden", "meta to is 'other', not 'toy'"),
        (nlip_io._sign_dict(msg().to_dict(), ring, "harness"), "forbidden", "meta to is None"),
        (addressed(msg(), "other"), "unauthenticated", "no authentication token"),  # signature first
    ]
    for data, code, words in refused:
        reply = post(c, data)
        assert error_code(reply) == code and words in get_part(reply, "error")["message"], (words, reply)
        assert nlip_io.signature_problem(reply, ring, signer="toy") is None  # every reply is signed
    old = msg()
    get_meta(old)["sent_at"] = time.time() - 301
    future = msg()
    get_meta(future)["sent_at"] = time.time() + 400
    for m, words in ((old, "behind"), (future, "ahead of")):
        reply = post(c, nlip_io.signed_body(m, "toy", keys=ring))
        assert error_code(reply) == "unauthenticated" and words in get_part(reply, "error")["message"]
    monkeypatch.setenv("RQ_AUTH_MAX_AGE", "1")
    recent = msg()
    get_meta(recent)["sent_at"] = time.time() - 5
    assert error_code(post(c, nlip_io.signed_body(recent, "toy", keys=ring))) == "unauthenticated"
    monkeypatch.delenv("RQ_AUTH_MAX_AGE")
    assert app.calls == []  # none of them reached the handler
    good = nlip_io.signed_body(msg(), "toy", keys=ring)
    assert get_part(post(c, good), "done") == {}
    replay = post(c, good)
    assert error_code(replay) == "unauthenticated" and "a replay" in get_part(replay, "error")["message"]
    assert len(app.calls) == 1


def test_the_replay_cache_forgets_an_id_once_its_message_is_too_old_anyway(monkeypatch):
    seen = auth.SeenIds()
    assert seen.first_time("a", until=100.0, now=0.0) and not seen.first_time("a", 100.0, 50.0)
    assert seen.first_time("b", until=200.0, now=100.0) and len(seen) == 2
    assert seen.first_time("c", until=300.0, now=150.0) and len(seen) == 2  # "a" expired
    assert not seen.first_time("b", 400.0, 200.0)  # kept up to and including its limit
    for bad in ("0", "-5", "nan", "inf"):
        monkeypatch.setenv("RQ_AUTH_MAX_AGE", bad)
        with pytest.raises(ValueError, match="positive number"):
            config.auth_max_age()


# ---------------------------------------------------------------- the access table

def test_the_access_table_names_each_agent_and_only_principals():
    assert set(access.RULES) == set(AGENTS)
    for agent in AGENTS:
        rules = access.rules_for(agent)
        assert rules["control"]["describe"] == ["*"], agent
        for senders in [*rules["parts"].values(), *rules["control"].values()]:
            for s in senders:
                who, _, cond = s.partition(" if ")
                assert who in auth.PRINCIPALS or who == "*", s
                assert not cond or cond in access.CONDITIONS, s
    with pytest.raises(ValueError, match="names no agent 'toy'"):
        access.rules_for("toy")
    with pytest.raises(ValueError):
        access.checked({"parts": {"Task": ["quorum"]}})
    with pytest.raises(ValueError):
        access.checked({"parts": {"task": ["quorum if nonsense"]}})
    from eval.metrics import WARMUP_PREFIX
    assert access.WARMUP_PREFIX == WARMUP_PREFIX


ALLOWED = [  # (agent, label, sender) that the table allows in a data message; nothing else is
    ("release", "task", "harness"), ("quorum", "task", "release"), ("gate", "verdict", "quorum"),
    *[("gate", "query", p) for p in auth.PRINCIPALS],
    *[(r, label, "quorum") for r in REBUILDERS for label in ("task", "question")],
]


def test_data_parts_are_allowed_exactly_as_the_table_says(monkeypatch):
    monkeypatch.setenv("RQ_TEST_CONTROLS", "1")
    labels = {"task", "question", "verdict", "query"}
    for agent in AGENTS:
        rules = access.rules_for(agent)
        for label in labels:
            for sender in auth.PRINCIPALS:
                got = access.refusal(rules, agent, sender, control=False, labels=[label],
                                     token="r1", parts={label: {"release": "r1"}})
                if (agent, label, sender) in ALLOWED:
                    assert got is None, (agent, label, sender)
                elif label in rules["parts"]:
                    assert got[0] == "forbidden", (agent, label, sender, got)
                else:
                    assert got[0] == "unsupported", (agent, label, sender, got)
    # A message whose payload parts are all allowed, or that has none, goes to the handler.
    assert access.refusal(access.rules_for("gate"), "gate", "quorum", control=False,
                          labels=["verdict", "query"]) is None
    assert access.refusal(access.rules_for("gate"), "gate", "quorum", control=False, labels=[]) is None
    assert access.refusal(access.rules_for("gate"), "gate", "harness", control=False,
                          labels=["query", "verdict"])[0] == "forbidden"


def test_the_harness_may_send_a_task_to_a_rebuilder_only_for_a_warm_up():
    rules = access.rules_for("rebuilder_a")

    def ask(token, release, label="task", sender="harness"):
        return access.refusal(rules, "rebuilder_a", sender, control=False, labels=[label],
                              token=token, parts={label: {"release": release}})
    assert ask("warmup-tinylib-1.2.0", "warmup-tinylib-1.2.0") is None
    code, why = ask("tinylib-1.2.0-c068", "tinylib-1.2.0-c068")
    assert code == "forbidden" and "only when the conversation token and the task's release" in why
    assert ask("warmup-x", "x")[0] == ask("x", "warmup-x")[0] == "forbidden"
    assert ask("warmup-x", "warmup-x", label="question")[0] == "forbidden"
    assert ask("warmup-x", "warmup-x", sender="release")[0] == "forbidden"


def test_control_operations_who_may_send_them_and_their_errors(monkeypatch):
    def ask(agent, op, sender, labels=None):
        return access.refusal(access.rules_for(agent), agent, sender, control=True,
                              labels=[op] if labels is None else labels, token="control",
                              parts={op: {}})
    for agent in AGENTS:
        for sender in auth.PRINCIPALS:
            assert ask(agent, "describe", sender) is None, (agent, sender)
        assert ask(agent, "launch", "harness")[0] == "unsupported"
        assert ask(agent, "", "harness", labels=["describe", "fault"])[0] == "bad_request"
        assert ask(agent, "", "harness", labels=[])[0] == "bad_request"
    monkeypatch.delenv("RQ_TEST_CONTROLS", raising=False)
    for r in REBUILDERS:
        code, why = ask(r, "fault", "harness")
        assert code == "forbidden" and "test controls are on" in why
        assert ask(r, "fault", "quorum")[0] == "forbidden"
    monkeypatch.setenv("RQ_TEST_CONTROLS", "1")
    for r in REBUILDERS:
        assert ask(r, "fault", "harness") is None
        assert ask(r, "fault", "quorum")[0] == "forbidden"
    for agent in ("release", "quorum", "gate"):
        assert ask(agent, "fault", "harness")[0] == "unsupported"
    # A control operation in a data message is a bad request, not an unknown part.
    assert access.refusal(access.rules_for("rebuilder_b"), "rebuilder_b", "harness", control=False,
                          labels=["fault"])[0] == "bad_request"


def test_the_real_gate_applies_the_table_before_its_handler(tmp_path, monkeypatch):
    from agents.gate import main as gate_main
    monkeypatch.setenv("RQ_LOG_DIR", str(tmp_path / "logs"))
    rel = "auth-gate-%d" % time.time_ns()
    verdict = {"release": rel, "decision": "ship", "reasons": ["r"], "per_difference": [],
               "rebuilders": {"rebuilder_a": "ok"}, "policy": "single"}
    with TestClient(gate_main.app) as c:
        for sender in ("harness", "release", "rebuilder_a"):
            reply = post(c, body(new_message("Ship", rel, parts={"verdict": verdict}), "gate", sender))
            assert error_code(reply) == "forbidden", sender
            assert nlip_io.signature_problem(reply, KEYS, signer="gate") is None
        for sender in auth.PRINCIPALS:
            q = body(new_message("?", rel, parts={"query": {"release": rel}}), "gate", sender)
            assert get_part(post(c, q), "decision")["known"] is False, sender
        ack = post(c, body(new_message("Ship", rel, parts={"verdict": verdict}), "gate", "quorum"))
        assert get_part(ack, "verdict_ack")["recorded"] is True
    lines = (tmp_path / "logs" / "gate_decisions.jsonl").read_text().splitlines()
    assert [json.loads(x)["release"] for x in lines] == [rel]  # only the quorum's verdict


# ---------------------------------------------------------------- control messages (G-12)

def test_describe_is_answered_by_the_profile_layer_with_a_control_message(toy):
    c, app, ring = toy
    reply = post(c, nlip_io.signed_body(control("describe", sender="rebuilder_a"), "toy", keys=ring))
    assert reply.messagetype == "control" and app.calls == []
    assert nlip_io.signature_problem(reply, ring, signer="toy") is None
    d = get_part(reply, "description")
    assert d["agent"] == "toy" and d["profile"] == "rq/2" and d["scheme"] == "rq-ed25519"
    assert d["max_age_s"] == 300.0 and d["parts"] == {"task": {"from": ["harness", "quorum"], "schemas": ["rq.task/1"]}}
    assert d["control"] == {"describe": {"from": ["*"], "schemas": ["rq.describe/1"]}}
    assert d["conditions"] == {}
    assert set(d["errors"]) == set(nlip_io.ERROR_CODES)
    assert d["errors"]["unauthenticated"] == {"retryable": False}
    assert nlip_io.get_text(reply).startswith("toy takes task from harness; quorum.")
    # An operation the agent does not have: a control error reply, code unsupported.
    reply = post(c, nlip_io.signed_body(control("launch"), "toy", keys=ring))
    assert reply.messagetype == "control" and error_code(reply) == "unsupported"
    assert app.calls == []


def test_every_agent_describes_itself(monkeypatch):
    import importlib
    monkeypatch.setenv("RQ_TEST_CONTROLS", "1")
    for agent in AGENTS:
        app = importlib.import_module("agents.%s.main" % agent).app
        with TestClient(app) as c:
            reply = post(c, body(control("describe"), agent, "gate"))
        assert reply.messagetype == "control", agent
        d = get_part(reply, "description")
        assert d["agent"] == agent and d.keys() >= {"parts", "control", "errors", "conditions"}
        listed = access.description(access.rules_for(agent))
        for kind in ("parts", "control"):  # the access table's entries plus the schema ids (G-08)
            assert d[kind] == {k: dict(e, schemas=schemas.supported_ids(k))
                               for k, e in listed[kind].items()}, (agent, kind)
    assert d["parts"]["task"] == {"from": ["quorum", "harness"], "when": {"harness": "warmup"},
                                  "schemas": ["rq.task/1"]}
    assert d["control"]["fault"] == {"from": ["harness"], "when": {"harness": "test_controls"},
                                     "schemas": ["rq.fault/1"]}
    assert set(d["conditions"]) == {"warmup", "test_controls"}


def test_a_fault_reply_is_a_control_message(monkeypatch):
    from agents.rebuilder_c import main as rc
    monkeypatch.setenv("RQ_TEST_CONTROLS", "1")
    with TestClient(rc.app) as c:
        ack = post(c, body(control("fault", {"mode": "honest"}), "rebuilder_c", "harness"))
        refused = post(c, body(control("fault", {"mode": "honest"}), "rebuilder_c", "quorum"))
        data = post(c, body(new_message("x", "r1", parts={"fault": {"mode": "honest"}}),
                            "rebuilder_c", "harness"))
    assert ack.messagetype == "control" and get_part(ack, "fault_ack") == {"accepted": True, "mode": "honest"}
    assert refused.messagetype == "control" and error_code(refused) == "forbidden"
    assert data.messagetype != "control" and error_code(data) == "bad_request"


# ---------------------------------------------------------------- the trace

def test_the_trace_records_who_signed_each_side_and_flags_a_failed_check(toy, tmp_path):
    c, app, ring = toy
    post(c, nlip_io.signed_body(new_message("hi", "r1", parts={"task": TASK}), "toy", keys=ring))
    post(c, addressed(new_message("hi", "r2", parts={"task": TASK}), "toy"))
    a, b = nlip_io.read_trace(tmp_path / "logs" / nlip_io.TRACE_FILE)
    assert (a["request"]["signer"], a["request"]["verified"]) == ("harness", True)
    assert (a["response"]["signer"], a["response"]["verified"]) == ("toy", True)
    assert a["request_problems"] == [] == a["response_problems"]
    assert (b["request"]["signer"], b["request"]["verified"]) == (None, False)
    assert b["request_problems"] == ["signature: no authentication token"]
    assert b["response"]["verified"] is True and b["response"]["error"] == "unauthenticated"
    # A response whose signature does not hold shows in response_problems.
    req = nlip_io._sign_message(new_message("q", "r3", parts={"task": TASK}), ring, "harness")
    rsp = nlip_io._sign_message(new_message("a", "r3", sender="quorum",
                                            in_reply_to=get_meta(req)["message_id"]), ring, "rebuilder_a")
    ex = Exchange(agent="toy", path="/nlip/", method="POST", status=200, started=0.0, finished=0.0,
                  ms=1.0, request=req, response=rsp, request_bytes=1, response_bytes=1,
                  request_body=b"", response_body=b"", request_auth=ring.verify(req),
                  response_auth=ring.verify(rsp))
    rec = trace_record(ex)
    assert rec["request_problems"] == []
    assert rec["response_problems"] == [
        "signature: signed with rebuilder_a's key, but meta sender is 'quorum'"]
    assert (rec["response"]["signer"], rec["response"]["verified"]) == ("rebuilder_a", False)
    s = nlip_io.summarise_trace([rec])
    assert s["responses_invalid"] == 1


# ---------------------------------------------------------------- the local cluster's keys

def test_local_cluster_gives_each_child_its_own_key_and_removes_the_set(tmp_path):
    from scripts.run_local import LocalCluster
    cluster = LocalCluster(port_offset="auto", log_dir=tmp_path / "logs", agents=["gate"],
                           env={"RQ_KEY_DIR": "/nowhere", "RQ_KEY_FILE": "/nowhere/x.key"})
    with cluster:
        d = cluster.key_dir
        assert d is not None and d.is_dir() and _mode(d) == 0o700
        env = cluster.child_env("gate")
        assert env["RQ_KEY_FILE"] == str(d / "gate.key") and env["RQ_TRUST_FILE"] == str(d / "trust.json")
        assert "RQ_KEY_DIR" not in env and "RQ_KEY_FILE" not in cluster.child_env()
        assert nlip_io.current_keys().signers == ("harness",)  # this process signs as the harness
        reply = cluster.send("gate", control("describe"))
        assert get_part(reply, "description")["agent"] == "gate"
        # A key the cluster's trust file does not hold: the gate refuses the request, and the
        # sender, who trusts other keys, cannot verify the gate's reply either.
        stranger = auth.Keyring.generate(("harness",))
        q = new_message("?", "r1", parts={"query": {"release": "r1"}})
        raw = httpx.post(cluster.urls["gate"] + "/nlip/", trust_env=False,
                         json=nlip_io.signed_body(q, "gate", keys=stranger)).json()
        assert error_code(raw) == "unauthenticated"
        assert nlip_io.signature_problem(raw, cluster.keys(), signer="gate") is None
        with pytest.raises(nlip_io.NlipError, match="reply is not signed by gate: key .* is not in the trust"):
            cluster.send("gate", new_message("?", "r1", parts={"query": {"release": "r1"}}), keys=stranger)
    assert cluster.key_dir is None and not d.exists()
    with pytest.raises(RuntimeError, match="not running"):
        cluster.keys()
    logs = "".join(p.read_text(errors="replace") for p in (tmp_path / "logs").iterdir() if p.is_file())
    assert "PRIVATE KEY" not in logs and "signer" in logs


def test_local_cluster_uses_a_given_key_set_and_leaves_it(tmp_path):
    from scripts.run_local import LocalCluster
    d = tmp_path / "keys"
    auth.write_key_set(d)
    with LocalCluster(port_offset="auto", log_dir=tmp_path / "logs", agents=["gate"], key_dir=d) as c:
        assert c.key_dir == d and c.keys("quorum").signers == ("quorum",)
        q = new_message("?", "r1", parts={"query": {"release": "r1"}}, sender="quorum")
        assert get_part(c.send("gate", q, keys=c.keys("quorum")), "decision")["known"] is False
    assert sorted(p.name for p in d.iterdir()) == sorted([p + ".key" for p in auth.PRINCIPALS] + ["trust.json"])


# ---------------------------------------------------------------- the forgery check

def test_the_forgery_check_refuses_every_attempt(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), RQ_OUT=str(tmp_path / "out"))
    env.pop("RQ_ALLOW_LIVE", None)
    done = subprocess.run([sys.executable, "-m", "scripts.auth_check"], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=300)
    out = done.stdout
    assert done.returncode == 0, out[-3000:] + done.stderr[-2000:]
    lines = [line for line in out.splitlines() if line.startswith(("refused", "ACCEPTED"))]
    assert len(lines) == 9 and all(line.startswith("refused ") for line in lines), out
    assert out.splitlines()[-1] == ("AUTH CHECK PASS: 9 of 9 attempts refused; the gate's record "
                                    "is unchanged")
    assert "PRIVATE KEY" not in out + done.stderr
    trace = (tmp_path / "out" / "logs" / "auth-check" / nlip_io.TRACE_FILE).read_text()
    assert "PRIVATE KEY" not in trace
