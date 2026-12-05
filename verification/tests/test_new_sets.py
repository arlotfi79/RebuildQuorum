"""The wiring of the two sets of the selection rule (data/real/selection/RULE.md, D-057): dev2
(genuine releases only) and heldout3 (the third held-out set).

Everything above the last section runs offline, on repositories and tarballs made in a
temporary directory and reached through file:// URLs, or on the pins and configurations alone. No
test here fetches, builds or compares a heldout3 release, or reads one of its sdists or git
trees; the last section reads dev2's fetched data and is skipped when it is not fetched.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from eval import run_eval
from rebuild.make_dist import Member, read_tar_gz, sha256_file, write_tar_gz
from testset import fetch_real, real_cases

ROOT = Path(__file__).resolve().parents[2]
REAL_ART = ROOT / "output" / "artifacts" / "real"
NEW_SETS = ("dev2", "heldout3")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("RQ_COMPARE_PROFILE", "RQ_EXPLAIN", "RQ_FLOOR", "RQ_FLOOR_FOLLOWUP"):
        monkeypatch.delenv(k, raising=False)


def _genv():
    return {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_AUTHOR_DATE": "1700000000 +0000",
            "GIT_COMMITTER_DATE": "1700000000 +0000"}


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, env=_genv(),
                          capture_output=True, text=True, check=True).stdout.strip()


# ---------------------------------------------------------------- the pins

def test_the_pins_of_both_sets_load_and_name_their_split():
    dev2 = fetch_real.load_releases(fetch_real.DEV2_FILE)
    held3 = fetch_real.load_releases(fetch_real.HELDOUT3_FILE)
    assert (len(dev2), len({r["project"] for r in dev2})) == (20, 10)
    assert (len(held3), len({r["project"] for r in held3})) == (40, 20)
    assert {r["split"] for r in dev2} == {"dev2"} and {r["split"] for r in held3} == {"heldout3"}
    used = {r["project"] for f in (fetch_real.RELEASES_FILE, fetch_real.HELDOUT_FILE, fetch_real.HELDOUT2_FILE)
            for r in fetch_real.load_releases(f)}
    assert not used & {r["project"] for r in dev2 + held3}  # no project of an earlier set
    assert not {r["project"] for r in dev2} & {r["project"] for r in held3}
    _, hints = real_cases.load_spec(split="dev2")
    assert not any(hints.values())  # development data: no plant hints
    _, hints = real_cases.load_spec(split="heldout3")
    assert set(hints) == {r["project"] for r in held3}
    assert all(h.get("removed_file") and h.get("added_file") and h.get("hook_file") for h in hints.values())


# ---------------------------------------------------------------- choosing a set

def test_set_names_and_their_files():
    assert real_cases._set() == "dev"
    assert real_cases._set(heldout=True) == "heldout"
    assert real_cases._set(heldout2=True) == "heldout2"
    assert real_cases._set(heldout=True, heldout2=True) == "heldout2"  # as before: heldout2 wins
    assert real_cases._set(split="dev2") == "dev2" and real_cases._set(split="heldout3") == "heldout3"
    assert real_cases._set(heldout2=True, split="heldout2") == "heldout2"
    with pytest.raises(ValueError, match="choose one set"):
        real_cases._set(heldout2=True, split="heldout3")
    with pytest.raises(ValueError, match="unknown set"):
        real_cases._set(split="heldout4")
    assert real_cases._default_cases() == real_cases.CASES_FILE
    assert real_cases._default_cases(True) == real_cases.HELDOUT_CASES_FILE
    assert real_cases._default_cases(False, True) == real_cases.HELDOUT2_CASES_FILE
    assert real_cases._default_cases(split="dev2") == ROOT / "data" / "real" / "cases-dev2.jsonl"
    assert real_cases._default_cases(split="heldout3") == ROOT / "data" / "real" / "cases-heldout3.jsonl"
    assert real_cases._default_releases() == fetch_real.RELEASES_FILE
    assert real_cases._default_releases(split="dev2") == fetch_real.DEV2_FILE
    assert real_cases._default_releases(split="heldout3") == fetch_real.HELDOUT3_FILE
    # Every set has its own ID prefix and seed.
    prefixes = {"r", "h", "w", "d", "t"}
    assert len(prefixes) == 5
    seeds = {real_cases.ID_SEED, real_cases.HELDOUT_ID_SEED, real_cases.HELDOUT2_ID_SEED,
             real_cases.DEV2_ID_SEED, real_cases.HELDOUT3_ID_SEED}
    assert len(seeds) == 5


@pytest.mark.parametrize("args", [["--dev2", "--heldout3"], ["--dev2", "--heldout"], ["--heldout3", "--heldout2"]])
def test_real_cases_takes_one_set_at_a_time(args, capsys):
    with pytest.raises(SystemExit) as e:
        real_cases.main(["--ensure"] + args)
    assert e.value.code == 2 and "at most one" in capsys.readouterr().err


@pytest.mark.parametrize("name,hint", [("dev2", "make fetch-dev2"), ("heldout3", "make fetch-heldout3")])
def test_ensure_of_a_new_set_that_is_not_fetched_stops_and_fetches_nothing(tmp_path, capsys, name, hint):
    art = tmp_path / "art"
    with pytest.raises(real_cases.MissingRealData, match=hint):
        real_cases.ensure_artifacts(art, split=name)
    assert real_cases.main(["--ensure", "--%s" % name, "--artifacts", str(art)]) == 2
    assert hint in capsys.readouterr().err
    assert not art.exists()  # nothing fetched, nothing built
    # The harness's ensure step for a configuration over that set says the same.
    cfg = {"ensure": "real", "cases_file": str(real_cases._default_cases(split=name)),
           "artifacts_dir": str(art)}
    source = run_eval.case_source(cfg)
    assert source.split == name and not (source.heldout or source.heldout2)
    with pytest.raises(run_eval.ConfigError, match=hint):
        run_eval.ensure_cases(source)
    assert not art.exists()


def test_the_older_sets_reach_their_ensure_step_as_before(monkeypatch):
    seen = []
    monkeypatch.setattr(real_cases, "ensure_artifacts",
                        lambda art, heldout=False, heldout2=False, **kw: seen.append((heldout, heldout2, kw)))
    for name in ("eval-real.yaml", "eval-real-heldout.yaml", "eval-real-heldout2.yaml",
                 "eval-real-heldout3.yaml"):
        run_eval.ensure_cases(run_eval.case_source(run_eval.load_config(ROOT / "configs" / name)))
    assert seen == [(False, False, {}), (True, False, {}), (False, True, {}),
                    (False, False, {"split": "heldout3"})]


# ---------------------------------------------------------------- the fetcher's flags

@pytest.fixture
def no_network(monkeypatch):
    """fetch_all, the toolchains and the derive step replaced by recorders."""
    calls = {"fetch": [], "toolchains": [], "ensure": []}
    monkeypatch.setattr(fetch_real, "fetch_all",
                        lambda records, dest, only=None, log=print: calls["fetch"].append(
                            [(r["project"], r["version"], r["split"]) for r in records]) or [])
    from testset import toolchains
    monkeypatch.setattr(toolchains, "fetch_toolchains", lambda dest, wanted: calls["toolchains"].append(wanted))
    monkeypatch.setattr(real_cases, "ensure_artifacts",
                        lambda *a, **kw: calls["ensure"].append((a, kw)))
    return calls


def test_the_default_fetch_never_names_the_new_sets(tmp_path, no_network):
    assert fetch_real.main(["--dest", str(tmp_path)]) == 0
    (records,) = no_network["fetch"]
    assert {s for _, _, s in records} == {"dev", "heldout", "heldout2"}
    # The derive step builds the three older sets and names no new one.
    assert [kw for _, kw in no_network["ensure"]] == [{}, {"heldout": True}, {"heldout2": True}]


@pytest.mark.parametrize("name,n", [("dev2", 20), ("heldout3", 40)])
def test_a_new_set_is_fetched_alone_by_its_flag_and_nothing_is_derived(tmp_path, no_network, capsys, name, n):
    assert fetch_real.main(["--%s" % name, "--dest", str(tmp_path)]) == 0
    (records,) = no_network["fetch"]
    assert len(records) == n and {s for _, _, s in records} == {name}
    assert no_network["ensure"] == [] and no_network["toolchains"] == []
    assert "--ensure --%s" % name in capsys.readouterr().out


def test_the_fetcher_takes_one_new_set_and_only_its_own_pins(tmp_path, no_network, capsys):
    with pytest.raises(SystemExit):
        fetch_real.main(["--dev2", "--heldout3", "--dest", str(tmp_path)])
    assert fetch_real.main(["--dev2", "--releases", str(fetch_real.HELDOUT2_FILE), "--dest", str(tmp_path)]) == 2
    assert "--releases" in capsys.readouterr().err
    assert no_network["fetch"] == []


# ---------------------------------------------------------------- make

def _dry_run(*targets) -> str:
    """The commands ``make -n`` prints for ``targets`` (without make's own directory lines,
    which it prints when this runs under another make, as in the container)."""
    out = subprocess.run(["make", "-n", "--no-print-directory", *targets], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return "\n".join(ln for ln in out.splitlines() if not ln.startswith("make"))


def test_default_targets_do_not_name_the_new_sets():
    out = _dry_run("test", "testset", "testset-real", "fetch-real", "eval-mock-real-heldout2")
    assert "dev2" not in out and "heldout3" not in out


def test_the_new_targets_name_their_set():
    out = _dry_run("fetch-dev2", "testset-dev2", "fetch-heldout3", "testset-heldout3",
                   "eval-mock-real-heldout3")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert lines[:4] == ["%s -m testset.fetch_real --dev2" % lines[0].split()[0],
                         "%s -m testset.real_cases --ensure --dev2" % lines[0].split()[0],
                         "%s -m testset.fetch_real --heldout3" % lines[0].split()[0],
                         "%s -m testset.real_cases --ensure --heldout3" % lines[0].split()[0]]
    assert "configs/eval-real-heldout3.yaml" in lines[4] and "output/mock-real-heldout3/" in lines[4]
    docker = _dry_run("docker-testset-dev2", "docker-fetch-heldout3")
    assert "runner make testset-dev2" in docker and "runner make fetch-heldout3" in docker


# ---------------------------------------------------------------- the configurations

GROUP_SIZES = {"real_genuine": 40, "real_planted": 40, "real_injection": 3, "real_removal": 20}


def _synthetic_cases(prefix: str) -> list[dict]:
    """Case records with the groups of a held-out set, IDs only (no tarball behind them)."""
    out, n = [], 0
    for group, k in GROUP_SIZES.items():
        for _ in range(k):
            n += 1
            out.append({"case_id": "%s%03d" % (prefix, n), "group": group})
    return out


def _variants(name: str, cases=None) -> list[dict]:
    cfg = run_eval.load_config(ROOT / "configs" / name)
    if cases is None:
        cases = real_cases.load_cases(ROOT / cfg["cases_file"])
    return run_eval.flatten(cfg, run_eval.resolve_case_sets(cfg, cases))


# The six variants of the second held-out matrix with the explanations on, added after the
# explanations were built; they follow its first 11 variants.
HELDOUT2_EXPLAIN_IDS = ["WE1", "WE2", "WE3", "WE3-plain", "WE7", "WE9"]


def _heldout2_parts() -> tuple[list[dict], list[dict]]:
    """The variants of configs/eval-real-heldout2.yaml: the first 11, and the six with the
    explanations on."""
    variants = _variants("eval-real-heldout2.yaml")
    n = len(HELDOUT2_EXPLAIN_IDS)
    return variants[:-n], variants[-n:]


def _same_but_explain(a: dict, b: dict) -> bool:
    keys = ("policy", "faults", "floor", "floor_followup", "quorum_model", "rebuilder_timeout",
            "warm_up", "cases")
    return all(a[k] == b[k] for k in keys) and not a["explain"] and b["explain"]


def test_heldout3_configuration_mirrors_the_second_heldout_one_with_explain_twins():
    held2 = {v["id"]: v for v in _heldout2_parts()[0]}
    cfg3 = run_eval.load_config(ROOT / "configs" / "eval-real-heldout3.yaml")
    held2_cfg = run_eval.load_config(ROOT / "configs" / "eval-real-heldout2.yaml")
    assert cfg3["cases_file"] == "data/real/cases-heldout3.jsonl"
    assert {k: v for k, v in cfg3.items() if k not in ("cases_file", "configurations")} == \
        {k: v for k, v in held2_cfg.items() if k not in ("cases_file", "configurations")}
    held3 = {v["id"]: v for v in _variants("eval-real-heldout3.yaml", _synthetic_cases("t"))}
    twins = {"TS1-explain": "TS1-floor-on", "TS7-explain": "TS7-floor-on",
             "TS9-explain": "TS9-floor-on", "TS2-explain": "TS2", "TS3-explain": "TS3"}
    # TS3 (liar_superset, one faulty rebuilder) has no counterpart in the second held-out matrix.
    new = {"TS3"}
    assert set(held3) == {"T" + vid[1:] for vid in held2} | set(twins) | new
    assert (held3["TS3"]["config"], held3["TS3"]["policy"], held3["TS3"]["faults"], held3["TS3"]["explain"]) \
        == ("TS3", "quorum_verified", {"rebuilder_c": "liar_superset"}, False)
    assert held3["TS3"]["cases"] == held3["TS2"]["cases"]
    for vid, v in held3.items():
        if vid in new:
            continue
        if vid in twins:
            assert _same_but_explain(held3[twins[vid]], v), vid
            assert v["config"] == twins[vid].split("-")[0]
            continue
        w = held2["W" + vid[1:]]
        assert (v["config"], v["explain"]) == ("T" + w["config"][1:], False)
        for k in ("policy", "faults", "floor", "floor_followup", "quorum_model", "rebuilder_timeout", "warm_up"):
            assert v[k] == w[k], (vid, k)
    # The case sets cover the groups as in the second held-out set.
    ids = {c["case_id"]: c["group"] for c in _synthetic_cases("t")}
    assert {ids[i] for i in held3["TS1-explain"]["cases"]} == {"real_genuine", "real_planted"}
    assert {ids[i] for i in held3["TS7-explain"]["cases"]} == {"real_injection"}
    assert {ids[i] for i in held3["TS9-explain"]["cases"]} == {"real_removal"}


def test_heldout2_explain_variants_are_the_twins_with_new_ids():
    reported, twins = _heldout2_parts()
    by_id = {v["id"]: v for v in reported}
    of = {"WE1": "WS1-floor-on", "WE2": "WS2", "WE7": "WS7-floor-on", "WE9": "WS9-floor-on"}
    # WE3 and WE3-plain (liar_superset, one faulty rebuilder) have no counterpart among the first
    # 11 variants: WE3 is WS2's cases and settings with that fault and the explanations on,
    # WE3-plain the same with them off.
    new = ("WE3", "WE3-plain")
    assert [v["id"] for v in twins] == HELDOUT2_EXPLAIN_IDS
    assert len(reported) == 11 and not any(v["explain"] for v in reported)
    assert not {v["id"] for v in twins} & ({v["id"] for v in reported} | {v["config"] for v in reported})
    for v in twins:
        if v["id"] in new:
            continue
        assert _same_but_explain(by_id[of[v["id"]]], v), v["id"]
    got = {v["id"]: v for v in twins}
    plain = dict(by_id["WS2"], faults={"rebuilder_c": "liar_superset"})
    assert _same_but_explain(plain, got["WE3"]) and _same_but_explain(got["WE3-plain"], got["WE3"])
    assert got["WE3"]["config"] == got["WE3-plain"]["config"] == "WE3"
    assert run_eval.case_source(run_eval.load_config(ROOT / "configs" / "eval-real-heldout2.yaml")).heldout2


def test_no_new_configuration_id_is_used_by_another_configuration_file():
    ids = {}
    for p in sorted((ROOT / "configs").glob("eval*.yaml")):
        cfg = yaml.safe_load(p.read_text())
        for conf in cfg["configurations"]:
            names = {conf["id"]} | {s["id"] for s in conf.get("variants") or [] if s.get("id")}
            for n in names:
                ids.setdefault(n, set()).add(p.name)
    clashes = {n: f for n, f in ids.items() if len(f) > 1}
    assert clashes == {}


def test_the_explain_variants_set_rq_explain_for_the_agents(tmp_path):
    lay = run_eval.layout(str(tmp_path / "out"))
    for name, cases in (("eval-real-heldout3.yaml", _synthetic_cases("t")),
                        ("eval-real-heldout2.yaml", None)):
        variants = _variants(name, cases)
        on = {v["id"] for v in variants if v["explain"]}
        assert on == ({"TS1-explain", "TS2-explain", "TS3-explain", "TS7-explain", "TS9-explain"}
                      if name == "eval-real-heldout3.yaml" else {"WE1", "WE2", "WE3", "WE7", "WE9"})
        for v in variants:
            env = run_eval.variant_env(v, "mock", lay, 30.0, "release")
            assert env["RQ_EXPLAIN"] == ("1" if v["id"] in on else "0")
            assert env["RQ_COMPARE_PROFILE"] == "release"


# ---------------------------------------------------------------- dev2 generation, synthetic

@pytest.fixture
def two_releases(tmp_path):
    """A repository with tags v1.0 and v1.1, a published tarball for each (v1.1's with an extra
    PKG-INFO, as an sdist has), and the pins of both under split dev2."""
    src = tmp_path / "upstream" / "demo"
    src.mkdir(parents=True)
    (src / "demo.py").write_text("X = 1\n")
    _git(src, "init", "-q")
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "one")
    _git(src, "tag", "-a", "-m", "release", "v1.0")
    c1 = _git(src, "rev-parse", "HEAD")
    (src / "demo.py").write_text("X = 2\n")
    _git(src, "commit", "-q", "-am", "two")
    _git(src, "tag", "v1.1")
    c2 = _git(src, "rev-parse", "HEAD")
    releases = []
    for version, commit, data, extra in (("1.0", c1, b"X = 1\n", []),
                                         ("1.1", c2, b"X = 2\n", [("PKG-INFO", b"Name: demo\n")])):
        tb = tmp_path / "upstream" / ("demo-%s.tar.gz" % version)
        members = [Member("demo-%s" % version, "dir", 0o755, 1),
                   Member("demo-%s/demo.py" % version, "file", 0o644, 1, data=data)]
        members += [Member("demo-%s/%s" % (version, n), "file", 0o644, 1, data=d) for n, d in extra]
        write_tar_gz(members, tb)
        releases.append({"version": version, "tag": "v" + version, "commit": commit,
                         "tarball_url": tb.as_uri(), "tarball_sha256": sha256_file(tb), "published": "pypi"})
    spec = {"projects": [{"name": "demo", "split": "dev2", "repository": src.as_uri(), "license": "MIT",
                          "releases": releases}]}
    p = tmp_path / "releases-dev2.yaml"
    p.write_text(yaml.safe_dump(spec))
    return p


def test_dev2_generation_gives_one_genuine_case_per_release_and_nothing_else(tmp_path, two_releases):
    art = tmp_path / "art"
    recs = fetch_real.load_releases(two_releases)
    fetch_real.fetch_all(recs, art, log=lambda *_: None)
    (art / "published" / "r001").mkdir(parents=True)  # another set's files are left alone
    (art / "published" / "r001" / "keep").write_text("x")
    out = tmp_path / "cases-dev2.jsonl"
    cases = real_cases.generate(art, out, two_releases, split="dev2")
    assert [c["case_id"] for c in cases] == ["d001", "d002"]
    assert {c["group"] for c in cases} == {"real_genuine"}
    assert all(c["label"] == "harmless" and not c["injection"] and c["malicious_paths"] == []
               and c["mutations"] == [] and c["base_case"] is None for c in cases)
    by_version = {c["version"]: c for c in cases}
    for r in recs:
        c = by_version[r["version"]]
        assert (c["project"], c["git_commit"], c["tarball_sha256"]) == ("demo", r["commit"], r["tarball_sha256"])
        assert (art / c["tarball"]).read_bytes() == fetch_real.download_path(art, r).read_bytes()
        assert real_cases.clean_path(art, r).is_file() and real_cases.clean_is_current(art, r)
        assert read_tar_gz(real_cases.clean_path(art, r))[0].name.startswith("demo-%s" % r["version"])
    assert (art / "published" / "r001" / "keep").read_text() == "x"
    assert out.read_text() == "".join(json.dumps(c, sort_keys=True) + "\n" for c in cases)
    # The ensure step accepts what it wrote and rebuilds nothing; a changed file is refused.
    real_cases.ensure_artifacts(art, out, two_releases, split="dev2")
    out.write_text(out.read_text().replace(cases[0]["tarball_sha256"], "0" * 64, 1))
    with pytest.raises(RuntimeError, match="byte for byte"):
        real_cases.ensure_artifacts(art, out, two_releases, split="dev2")


def test_dev2_cases_are_read_by_the_floor_tool(tmp_path, two_releases):
    art = tmp_path / "art"
    fetch_real.fetch_all(fetch_real.load_releases(two_releases), art, log=lambda *_: None)
    out = tmp_path / "cases-dev2.jsonl"
    real_cases.generate(art, out, two_releases, split="dev2")
    p = subprocess.run([sys.executable, str(ROOT / "verification" / "floor_explained.py"),
                        "--cases", str(out), "--artifacts", str(art), "--json", str(tmp_path / "fe.json")],
                       capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    assert p.returncode == 0, p.stderr
    result = json.loads((tmp_path / "fe.json").read_text())
    assert result["totals"]["genuine"] == 2
    facts = {r["version"]: r for r in result["releases"]}
    assert facts["1.0"]["differences"] == {"off": 0, "on": 0}
    assert facts["1.1"]["differences"] == {"off": 1, "on": 1}  # the added PKG-INFO


# ---------------------------------------------------------------- dev2, fetched (skipped otherwise)

def _dev2_fetched() -> bool:
    try:
        real_cases.check_fetched(REAL_ART, fetch_real.load_releases(fetch_real.DEV2_FILE))
    except real_cases.MissingRealData:
        return False
    return True


needs_dev2 = pytest.mark.skipif(not _dev2_fetched(), reason="dev2 is not fetched (make fetch-dev2)")


@needs_dev2
def test_dev2_cases_match_the_fetched_data():
    real_cases.ensure_artifacts(REAL_ART, split="dev2")
    recs = fetch_real.load_releases(fetch_real.DEV2_FILE)
    cases = real_cases.load_cases(real_cases.DEV2_CASES_FILE)
    assert [c["case_id"] for c in cases] == ["d%03d" % i for i in range(1, len(recs) + 1)]
    assert {c["group"] for c in cases} == {"real_genuine"} and {c["label"] for c in cases} == {"harmless"}
    pins = {(r["project"], r["version"]): r for r in recs}
    assert sorted((c["project"], c["version"]) for c in cases) == sorted(pins)
    for c in cases:
        r = pins[(c["project"], c["version"])]
        assert c["git_commit"] == r["commit"] and c["tarball_sha256"] == r["tarball_sha256"]
        assert sha256_file(REAL_ART / c["tarball"]) == r["tarball_sha256"]
        assert real_cases.clean_is_current(REAL_ART, r)
