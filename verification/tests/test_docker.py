"""The Docker packaging: what must hold of its files, checked without running Docker.

Whether the image builds and the sandbox works in a container is checked by running it
(`make docker-build`, `make docker-test`); here are the properties that a later edit could
break silently: which service gets the API keys and the live switch, what extra privilege a
container gets, and that the seccomp profile is Docker's own plus one rule.
"""
import importlib.util
import json
import re

import yaml

from common import auth, config

ROOT = config.REPO_ROOT
COMPOSE = ROOT / "docker-compose.yml"
PROFILE = ROOT / "docker" / "seccomp-sandbox.json"
AGENTS = {"release", "quorum", "gate", "rebuilder-a", "rebuilder-b", "rebuilder-c"}
# The services that rebuild a release, and so may run the sandboxed autoreconf.
SANDBOXED = {"quorum", "rebuilder-a", "rebuilder-b", "rebuilder-c", "runner", "runner-live"}
SHELL_ONLY = ("RQ_ALLOW_LIVE", "RQ_MAX_USD", "RQ_LLM_MODE")
# The principal each service signs as (D-050); its private key is in volume rq-key-<principal>.
SIGNS_AS = {"release": "release", "quorum": "quorum", "gate": "gate", "rebuilder-a": "rebuilder_a",
            "rebuilder-b": "rebuilder_b", "rebuilder-c": "rebuilder_c", "tools": "harness"}


def _key_volume(principal):
    return "rq-key-" + principal.replace("_", "-")


def _services():
    return yaml.safe_load(COMPOSE.read_text())["services"]


def _make_seccomp():
    spec = importlib.util.spec_from_file_location("make_seccomp", ROOT / "docker" / "make_seccomp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_seccomp_profile_is_dockers_default_plus_one_rule():
    gen = _make_seccomp()
    profile = json.loads(PROFILE.read_text())
    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    ours = [r for r in profile["syscalls"] if r.get("comment", "").startswith(gen.RULE_COMMENT_PREFIX)]
    assert ours == [profile["syscalls"][-1]]
    rule = ours[0]
    # Five calls, allowed as they are: no argument condition and no capability condition.
    assert sorted(rule) == ["action", "comment", "names"] and rule["action"] == "SCMP_ACT_ALLOW"
    assert rule["names"] == gen.SANDBOX_CALLS == ["clone", "mount", "pivot_root", "umount2", "unshare"]
    assert gen.SOURCE in rule["comment"]
    # Without that rule it is the source profile, whatever the formatting.
    rest = dict(profile, syscalls=profile["syscalls"][:-1])
    assert gen.canonical_sha256(rest) == gen.SOURCE_CANONICAL_SHA256


def test_only_the_services_that_rebuild_get_the_profile_and_nothing_else():
    services = _services()
    assert set(services) == AGENTS | {"keys", "tools", "runner", "runner-live"}
    for name, svc in services.items():
        want = ["seccomp=docker/seccomp-sandbox.json"] if name in SANDBOXED else None
        assert svc.get("security_opt") == want, name
        for key in ("privileged", "cap_add", "pid", "ipc", "network_mode", "userns_mode", "devices"):
            assert key not in svc, (name, key)


def test_the_keys_and_the_live_switch_reach_one_service_from_outside_only():
    """Only runner-live loads `.env`, it starts only when named (its profile), and the live
    switch, the budget cap and the mode are listed there without a value, so they come from
    the caller's shell or not at all. No other service names them or has an env_file."""
    services = _services()
    assert [n for n, s in services.items() if "env_file" in s] == ["runner-live"]
    live = services["runner-live"]
    assert live["profiles"] == ["live"] and live["env_file"] == [{"path": ".env", "required": False}]
    for var in SHELL_ONLY:
        assert var in live["environment"] and live["environment"][var] is None, var
    assert services["runner"]["profiles"] == ["run"] and services["tools"]["profiles"] == ["tools"]
    for name in AGENTS:
        assert "profiles" not in services[name], name
    for name, svc in services.items():
        env = svc.get("environment") or {}
        assert isinstance(env, dict), name
        assert "RQ_ALLOW_LIVE" not in env or name == "runner-live", name
        assert not [k for k in env if k.endswith("_API_KEY")], name
        if name != "runner-live":
            assert "RQ_MAX_USD" not in env, name


def test_no_packaging_file_gives_the_live_switch_a_value_or_ships_the_keys():
    files = [ROOT / "Dockerfile", COMPOSE, ROOT / "Makefile", ROOT / ".dockerignore"]
    files += sorted(p for p in (ROOT / "docker").iterdir() if p.is_file())
    for path in files:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]  # comments may say that a human sets it
            assert not re.search(r"RQ_ALLOW_LIVE\s*[:=]\s*\S", code), "%s:%d" % (path.name, n)
            assert not re.search(r"[A-Z]_API_KEY\s*[:=]\s*\S", code), "%s:%d" % (path.name, n)
    ignored = (ROOT / ".dockerignore").read_text().split()
    assert ".env" in ignored and ".env.*" in ignored and ".git" in ignored


def test_the_makefile_targets_never_let_compose_open_the_env_file():
    block = (ROOT / "Makefile").read_text().split("# ---------------------------------------------------------------- Docker", 1)[1]
    assert "DOCKER_COMPOSE := docker compose --env-file /dev/null" in block
    code = [line for line in block.splitlines() if not line.lstrip().startswith("#")]
    assert [line for line in code if "docker compose" in line] == [
        "DOCKER_COMPOSE := docker compose --env-file /dev/null"]


def test_the_image_is_pinned():
    text = (ROOT / "Dockerfile").read_text()
    froms = [line for line in text.splitlines() if line.startswith("FROM ")]
    assert len(froms) == 1 and re.fullmatch(r"FROM python:[\d.]+-slim-\w+@sha256:[0-9a-f]{64}", froms[0])
    assert re.search(r"snapshot\.debian\.org/archive/debian/\$\{DEBIAN_SNAPSHOT\}", text)
    assert re.search(r"^ARG DEBIAN_SNAPSHOT=\d{8}T\d{6}Z$", text, re.M)
    reqs = [line.strip() for line in (ROOT / "requirements.txt").read_text().splitlines()]
    reqs = [line for line in reqs if line and not line.startswith("#")]
    assert reqs and all(re.fullmatch(r"[A-Za-z0-9_.\[\]-]+==[^\s=<>~!]+", line) for line in reqs)


def test_root_services_and_the_runner_never_share_an_artifacts_volume():
    """The agent services and `tools` run as the image's root, the runner services as the
    calling user. git refuses a repository another user owns, so one shared volume makes the
    test-set check rebuild what it cannot remove (seen once: `make docker-test` after
    `make docker-up`)."""
    services = _services()

    def artifacts(name):
        vols = [v for v in services[name].get("volumes") or [] if str(v).endswith(":/app/output/artifacts")]
        assert len(vols) == 1, name
        return str(vols[0]).split(":", 1)[0]
    root, user = AGENTS | {"tools"}, {"runner", "runner-live"}
    assert {artifacts(n) for n in root} == {"rq-agent-artifacts"}
    assert {artifacts(n) for n in user} == {"rq-artifacts"}
    for n in root:
        assert "user" not in services[n], n
    for n in user:
        assert services[n]["user"] == "${RQ_UID:-0}:${RQ_GID:-0}", n



def test_each_service_mounts_only_its_own_private_key_and_the_runners_none(tmp_path):
    """D-050: the one-shot `keys` service writes the key set into one volume per private key and
    one for the trust file. Each agent service, and `tools` as the harness, mounts its own key
    volume and the trust volume, both read-only, where RQ_KEY_DIR and RQ_TRUST_FILE point, and
    starts after `keys` has finished. No other service mounts a key volume or names a key path."""
    doc = yaml.safe_load(COMPOSE.read_text())
    services = doc["services"]
    keys = services["keys"]
    assert keys["command"] == ["python", "-m", "scripts.keys", "init", "--dir", "/keys", "--split",
                               "--exist-ok"]
    assert "profiles" not in keys and "ports" not in keys and "environment" not in keys
    assert sorted(keys["volumes"]) == sorted(["%s:/keys/%s" % (_key_volume(p), p) for p in auth.PRINCIPALS]
                                             + ["rq-trust:/keys/trust"])
    assert {v for v in doc["volumes"] if v.startswith(("rq-key-", "rq-trust"))} == (
        {_key_volume(p) for p in auth.PRINCIPALS} | {"rq-trust"})
    for name, svc in services.items():
        if name == "keys":
            continue
        mounted = [v for v in svc.get("volumes") or [] if str(v).startswith(("rq-key-", "rq-trust"))]
        env = svc.get("environment") or {}
        named = sorted(k for k in env if k in ("RQ_KEY_DIR", "RQ_KEY_FILE", "RQ_TRUST_FILE"))
        if name not in SIGNS_AS:
            assert mounted == [] and named == [], name
            continue
        assert sorted(mounted) == sorted(["%s:/run/rq-key:ro" % _key_volume(SIGNS_AS[name]),
                                          "rq-trust:/run/rq-trust:ro"]), name
        assert named == ["RQ_KEY_DIR", "RQ_TRUST_FILE"], name
        assert env["RQ_KEY_DIR"] == "/run/rq-key" and env["RQ_TRUST_FILE"] == "/run/rq-trust/trust.json"
        assert svc["depends_on"]["keys"] == {"condition": "service_completed_successfully"}, name
    for name in AGENTS:  # the module a service runs is the principal whose key it mounts
        assert services[name]["command"][1] == "agents.%s.main:app" % SIGNS_AS[name], name
    # The split layout puts <principal>.key at the top of its volume, where the agent looks
    # (RQ_KEY_DIR/<principal>.key), and trust.json at the top of the trust volume.
    res = auth.write_key_set(tmp_path, split=True)
    for p, path in res["keys"].items():
        assert path.relative_to(tmp_path).as_posix() == "%s/%s.key" % (p, p)
    assert res["trust"].relative_to(tmp_path).as_posix() == "trust/" + auth.TRUST_FILE
    # The key set made outside Docker (make keys) is under output/, which the image never holds.
    assert "output" in (ROOT / ".dockerignore").read_text().split()
