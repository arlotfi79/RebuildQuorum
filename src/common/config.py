"""Configuration read from the environment at call time."""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

AGENT_PORTS = {"release": 8001, "quorum": 8002, "gate": 8003,
               "rebuilder_a": 8011, "rebuilder_b": 8012, "rebuilder_c": 8013}
REBUILDERS = ["rebuilder_a", "rebuilder_b", "rebuilder_c"]


def _path(var: str, default: Path) -> Path:
    v = os.environ.get(var)
    return Path(v) if v else default


def load_models() -> dict:
    import yaml
    p = _path("RQ_MODELS_FILE", REPO_ROOT / "configs" / "models.yaml")
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def model_for(role: str) -> str:
    env = os.environ.get("RQ_MODEL_" + role.upper())
    if env:
        return env
    return load_models()["agents"][role]["model"]


def price_for(model: str) -> dict | None:
    p = (load_models().get("prices") or {}).get(model)
    if not p or p.get("input") is None or p.get("output") is None:
        return None
    return {"input": float(p["input"]), "output": float(p["output"])}


def llm_mode() -> str:
    return os.environ.get("RQ_LLM_MODE") or "mock"


def policy() -> str:
    return os.environ.get("RQ_POLICY") or "quorum_verified"


def floor_enabled() -> bool:
    """The floor rule (RQ_FLOOR, default on; ``0``, ``false``, ``off`` or ``no`` switch it off)."""
    return os.environ.get("RQ_FLOOR", "1").strip().lower() not in ("0", "false", "off", "no")


def floor_followup() -> bool:
    """Whether the quorum agent still sends follow-up questions and a judge call for a
    difference the floor rule has already decided (RQ_FLOOR_FOLLOWUP, default off).

    Off (the default, D-036): such a difference is held as suspicious without those calls.
    ``1``, ``true``, ``on`` or ``yes`` restore the behaviour of D-033: the calls are made and
    the floor rule then binds their result."""
    return os.environ.get("RQ_FLOOR_FOLLOWUP", "0").strip().lower() in ("1", "true", "on", "yes")


def explain_enabled() -> bool:
    """Whether ``rebuild.compare`` applies the explanations that the switch guards: a
    dereferenced symbolic link and line endings (RQ_EXPLAIN, default off; ``1``, ``true``,
    ``on`` or ``yes`` switch them on). They apply under the ``release`` profile only. Off, the
    comparison is what it was before the switch existed. Read at call time."""
    return os.environ.get("RQ_EXPLAIN", "0").strip().lower() in ("1", "true", "on", "yes")


def tracked_rule_enabled() -> bool:
    """Whether the floor rule has the extra rule ``tracked_modified`` (RQ_TRACKED_RULE, default
    off; ``1``, ``true``, ``on`` or ``yes`` switch it on). On, with the floor on, a difference of
    kind ``modified`` that no other floor rule covers is decided ``suspicious`` by the floor, in
    the three rebuilders and in the quorum agent. POST-HOC: designed after the test run of the
    third held-out set (case t076 shipped), so it is not part of the frozen system and no result
    of that run used it. Off, every decision is what it was before the switch existed. Read at
    call time."""
    return os.environ.get("RQ_TRACKED_RULE", "0").strip().lower() in ("1", "true", "on", "yes")


def pair_trust_enabled() -> bool:
    """Whether ``quorum_verified`` may discard a lone verified claim on the word of an agreeing
    pair (RQ_PAIR_TRUST, default off; ``1``, ``true``, ``on`` or ``yes`` switch it on;
    ``agents.quorum.policy.pair_trust`` has the rule and its limits). POST-HOC: designed after
    the test run of the third held-out set (variants TS3 and TS3-explain held all 40 genuine
    releases), so it is not part of the frozen system and no result of that run used it. Off,
    every decision is what it was before the switch existed. Read at call time."""
    return os.environ.get("RQ_PAIR_TRUST", "0").strip().lower() in ("1", "true", "on", "yes")


def stock_enabled() -> bool:
    """Whether ``rebuild.compare`` applies the stock-copy rule (RQ_STOCK, default off; ``1``,
    ``true``, ``on`` or ``yes`` switch it on): an added file whose bytes are those of a file of a
    pinned upstream tool release is explained, and an added file at the install path of such a
    file with other bytes is marked and diffed against the stock copy (``rebuild.stock``). It
    applies only when the caller passes the stock reference of the release (none of the agents
    does). POST-HOC: designed after looking at the backdoored xz releases, so it is not part of
    the frozen system and no result of any run used it. Off, the comparison is what it was before
    the switch existed. Read at call time."""
    return os.environ.get("RQ_STOCK", "0").strip().lower() in ("1", "true", "on", "yes")


COMPARE_PROFILES = ("exact", "release")


def compare_profile() -> str:
    """How rebuild.compare treats packaging metadata (RQ_COMPARE_PROFILE, default ``exact``).

    ``exact``: every metadata field counts. ``release``: mtime, uid, gid, uname, gname,
    permission bits other than "is any executable bit set", and directory entries are known
    packaging noise and are not differences. An unknown value raises ValueError rather than
    falling back silently."""
    v = (os.environ.get("RQ_COMPARE_PROFILE") or "exact").strip().lower()
    if v not in COMPARE_PROFILES:
        raise ValueError("RQ_COMPARE_PROFILE must be one of %s, not %r"
                         % (", ".join(COMPARE_PROFILES), v))
    return v


def test_controls_enabled() -> bool:
    return os.environ.get("RQ_TEST_CONTROLS") == "1"


test_controls_enabled.__test__ = False  # not a pytest test


def rebuilder_timeout() -> float:
    return float(os.environ.get("RQ_REBUILDER_TIMEOUT") or 60.0)


def out_dir() -> Path:
    return _path("RQ_OUT", REPO_ROOT / "output")


def log_dir() -> Path:
    return _path("RQ_LOG_DIR", out_dir() / "logs")


def agent_dir() -> Path:
    return _path("RQ_AGENT_DIR", REPO_ROOT / "smoke-test" / "agent")


def replay_dir() -> Path:
    return _path("RQ_REPLAY_DIR", REPO_ROOT / "data" / "replay")


def batch_dir() -> Path:
    """Where batch mode keeps its waiting prompts, recorded answers, job state and spending
    ledger (RQ_BATCH_DIR, default data/batch)."""
    return _path("RQ_BATCH_DIR", REPO_ROOT / "data" / "batch")


def batch_series() -> str:
    """Name of the run a batch-mode call belongs to (RQ_BATCH_SERIES). Two runs with different
    series never share an answer, so a repetition makes its own model calls."""
    return os.environ.get("RQ_BATCH_SERIES", "")


def batch_fake() -> bool:
    """True when the batch path is being exercised with the deterministic stand-in instead of
    a provider (RQ_BATCH_FAKE=1, set by ``eval.run_batch --provider fake``)."""
    return os.environ.get("RQ_BATCH_FAKE") == "1"


def run_tag() -> str:
    return os.environ.get("RQ_RUN_TAG", "")


def agent_port(name: str) -> int:
    return AGENT_PORTS[name] + int(os.environ.get("RQ_PORT_OFFSET") or 0)


def agent_url(name: str) -> str:
    env = os.environ.get("RQ_%s_URL" % name.upper())
    return env if env else "http://127.0.0.1:%d" % agent_port(name)


def artifacts_dir() -> Path:
    """Where repositories, published tarballs and rebuild work directories live (git-ignored)."""
    v = os.environ.get("RQ_ARTIFACTS")
    return Path(v) if v else REPO_ROOT / "output" / "artifacts"


def quorum_timeout() -> float:
    """How long the release agent waits for the quorum agent's verdict, in seconds."""
    return float(os.environ.get("RQ_QUORUM_TIMEOUT") or 600.0)


def gate_timeout() -> float:
    """How long the quorum agent waits for the gate to acknowledge a verdict, in seconds."""
    return float(os.environ.get("RQ_GATE_TIMEOUT") or 30.0)


def rebuild_cache_enabled() -> bool:
    """Whether an agent may cache a rebuilt tarball by (git_url, git_commit) in its process."""
    return os.environ.get("RQ_REBUILD_CACHE", "1").strip() != "0"


def regenerate_enabled() -> bool:
    """Whether ``rebuild.make_dist`` may use the autoreconf recipe (RQ_REGENERATE, default on).

    On (the default, D-043): a commit pinned to a toolchain in data/real/toolchains.yaml is
    rebuilt as its tracked files plus what ``autoreconf -fi`` from that toolchain generates
    from them, inside a sandbox, when the recipe can run here. ``0``, ``false``, ``off`` or
    ``no`` switch it off, which restores the tracked-files rebuild of D-030 exactly. Read at
    call time, and passed through to every agent by the harness (it is not set there)."""
    return os.environ.get("RQ_REGENERATE", "1").strip().lower() not in ("0", "false", "off", "no")


def toolchains_dir() -> Path:
    """Where ``make fetch-real`` unpacks the pinned toolchains (RQ_TOOLCHAINS; default
    ``output/artifacts/real/toolchains``). It does not follow ``RQ_ARTIFACTS``, which the
    harness points at a work directory per variant."""
    return _path("RQ_TOOLCHAINS", REPO_ROOT / "output" / "artifacts" / "real" / "toolchains")


def key_dir() -> Path:
    """Where the key set is (RQ_KEY_DIR; default ``output/keys``, git-ignored): one private key
    ``<principal>.key`` per principal and the trust file ``trust.json`` (D-050). It does not
    follow ``RQ_OUT``."""
    return _path("RQ_KEY_DIR", REPO_ROOT / "output" / "keys")


def key_file() -> Path | None:
    """One private key file (RQ_KEY_FILE), used in place of ``<key_dir>/<name>.key``, so that a
    process can be given its own key and no other. None when unset."""
    v = os.environ.get("RQ_KEY_FILE")
    return Path(v) if v else None


def trust_file() -> Path:
    """The trust file with every principal's public key (RQ_TRUST_FILE; default
    ``<key_dir>/trust.json``)."""
    return _path("RQ_TRUST_FILE", key_dir() / "trust.json")


def auth_max_age() -> float:
    """How far, in seconds, a request's ``meta.sent_at`` may be from the receiver's clock, in
    either direction (RQ_AUTH_MAX_AGE, default 300). It is also how long a message id is
    remembered against replays. A value that is not a positive number raises ValueError."""
    v = os.environ.get("RQ_AUTH_MAX_AGE")
    age = float(v) if v else 300.0
    if not (age > 0 and age != float("inf")):
        raise ValueError("RQ_AUTH_MAX_AGE must be a positive number of seconds, not %r" % v)
    return age
