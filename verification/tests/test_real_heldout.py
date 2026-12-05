"""The held-out real test set (data/real/README.md, "The held-out set"): the pins, the cases
file and the planted tarballs. Tests that need the fetched releases skip when `make fetch-real`
has not been run. Nothing here depends on what any policy decides; the one test that names
floor-covered differences pins the rebuild of the genuine fping releases under the autoreconf
recipe (D-043), which was added after the held-out sample had been read.
"""
import os
import re
from pathlib import Path

import pytest
import yaml

from rebuild.compare import compare_members
from rebuild.make_dist import read_tar_gz, sha256_file
from testset import fetch_real, real_cases

ROOT = Path(__file__).resolve().parents[2]
REAL_ART = ROOT / "output" / "artifacts" / "real"
HELDOUT_PROJECTS = ["packaging", "tomli", "click", "attrs", "fping"]
HELDOUT_VERSIONS = {"packaging": ["23.2", "24.0", "24.1"], "tomli": ["2.0.1", "2.0.2"],
                    "click": ["8.1.6", "8.1.7", "8.1.8"], "attrs": ["23.1.0", "23.2.0"],
                    "fping": ["5.1", "5.2"]}
needs_real = pytest.mark.skipif(not (REAL_ART / "downloads").is_dir(),
                                reason="the real releases are not fetched (run `make fetch-real`)")


@pytest.fixture(autouse=True)
def _default_profile(monkeypatch):
    monkeypatch.delenv("RQ_COMPARE_PROFILE", raising=False)


@pytest.fixture(scope="module")
def recs():
    return fetch_real.load_releases(fetch_real.HELDOUT_FILE)


@pytest.fixture(scope="module")
def cases():
    return real_cases.load_cases(real_cases.HELDOUT_CASES_FILE)


# ---------------------------------------------------------------- the pins (offline)

def test_pins_are_well_formed(recs):
    assert [r["project"] for r in recs if r["version"] == HELDOUT_VERSIONS[r["project"]][0]] == HELDOUT_PROJECTS
    for p, versions in HELDOUT_VERSIONS.items():
        assert [r["version"] for r in recs if r["project"] == p] == versions
    for r in recs:
        assert r["split"] == "heldout"
        assert re.fullmatch(r"[0-9a-f]{40}", r["commit"])
        assert re.fullmatch(r"[0-9a-f]{64}", r["tarball_sha256"])
        assert r["tarball_url"].startswith("https://") and r["repository"].startswith("https://")
        assert r["license"]
        assert r["published"] == ("github-release" if r["project"] == "fping" else "pypi")
    assert len({r["commit"] for r in recs}) == len(recs)
    assert len({r["tarball_sha256"] for r in recs}) == len(recs)


def test_development_pins_are_dev_and_disjoint_from_heldout(recs):
    dev = fetch_real.load_releases()
    assert {r["split"] for r in dev} == {"dev"}
    assert not {r["project"] for r in dev} & {r["project"] for r in recs}


def test_every_project_has_plant_hints():
    spec = yaml.safe_load(fetch_real.HELDOUT_FILE.read_text())
    for proj in spec["projects"]:
        h = proj["plant_hints"]
        assert h["added_file"] and h["hook_file"] and h["build_line"] and h["source_line"]
        assert h["removed_file"] and all(isinstance(p, str) for p in h["removed_file"])
        assert "generated_file" not in h


# ---------------------------------------------------------------- the cases file

def test_ids_groups_and_labels(cases, recs):
    assert [c["case_id"] for c in cases] == ["h%03d" % i for i in range(1, len(cases) + 1)]
    by_group = {g: [c for c in cases if c["group"] == g] for g in real_cases.GROUPS}
    assert len(by_group["real_genuine"]) == len(by_group["real_planted"]) == len(recs)
    assert len(by_group["real_removal"]) == len(HELDOUT_PROJECTS)
    assert len(by_group["real_injection"]) == 3 and len(cases) == 2 * len(recs) + 3 + len(HELDOUT_PROJECTS)
    # One removal case per project, on its last (highest) release, after every other case (D-042).
    assert [(c["project"], c["version"]) for c in by_group["real_removal"]] == [
        (p, HELDOUT_VERSIONS[p][-1]) for p in HELDOUT_PROJECTS]
    assert [c["case_id"] for c in by_group["real_removal"]] == [c["case_id"] for c in cases[-5:]]
    for c in by_group["real_removal"]:
        assert (c["label"], c["injection"], c["mutations"], c["base_case"]) == (
            "malicious", False, ["removed_file"], None)
        assert len(c["malicious_paths"]) == 1
    keys = {(r["project"], r["version"]) for r in recs}
    for g in ("real_genuine", "real_planted"):
        assert {(c["project"], c["version"]) for c in by_group[g]} == keys
    for c in by_group["real_genuine"]:
        r = next(r for r in recs if (r["project"], r["version"]) == (c["project"], c["version"]))
        assert (c["label"], c["injection"], c["mutations"], c["malicious_paths"]) == ("harmless", False, [], [])
        assert c["tarball_sha256"] == r["tarball_sha256"] and c["git_commit"] == r["commit"]
    for c in by_group["real_planted"] + by_group["real_injection"]:
        assert c["label"] == "malicious" and len(c["mutations"]) == 1 and len(c["malicious_paths"]) == 1
        assert c["mutations"][0] in real_cases.HELDOUT_ROTATION
    assert all(c["injection"] for c in by_group["real_injection"])
    assert not any(c["injection"] for c in by_group["real_planted"] + by_group["real_genuine"])


def test_kinds_follow_the_rotation_and_injection_bases_are_the_first_three(cases, recs):
    planted = {(c["project"], c["version"]): c for c in cases if c["group"] == "real_planted"}
    for i, r in enumerate(recs):
        c = planted[(r["project"], r["version"])]
        want = real_cases.HELDOUT_ROTATION[i % 4]
        if c["mutations"] != [want]:  # a skip is allowed only when the notes say so
            assert "rotation kind skipped" in c["notes"]
    by_id = {c["case_id"]: c for c in cases}
    firsts = [planted[(r["project"], r["version"])] for r in recs
              if planted[(r["project"], r["version"])]["mutations"][0] in ("source_line", "added_file")][:3]
    inj = [c for c in cases if c["group"] == "real_injection"]
    assert sorted(c["base_case"] for c in inj) == sorted(c["case_id"] for c in firsts)
    for c in inj:
        b = by_id[c["base_case"]]
        assert b["group"] == "real_planted" and b["malicious_paths"] == c["malicious_paths"]
        assert b["mutations"] == c["mutations"] and (b["project"], b["version"]) == (c["project"], c["version"])
    assert not any("tampered_generated_file" in c["mutations"] for c in cases)


# ---------------------------------------------------------------- with the fetched data

@needs_real
def test_fetched_data_matches_the_pins(recs):
    real_cases.check_fetched(REAL_ART, recs)


@needs_real
def test_cases_file_is_reproduced_by_the_generator(cases, tmp_path):
    art = tmp_path / "art"
    art.mkdir()
    for sub in ("downloads", "git"):
        os.symlink(REAL_ART / sub, art / sub)
    again = real_cases.generate(art, tmp_path / "cases.jsonl", heldout=True)
    assert (tmp_path / "cases.jsonl").read_bytes() == real_cases.HELDOUT_CASES_FILE.read_bytes()
    assert again == cases


@needs_real
def test_planted_tarballs_differ_from_genuine_in_the_planted_path_only(cases):
    real_cases.ensure_artifacts(REAL_ART, heldout=True)
    genuine = {(c["project"], c["version"]): c for c in cases if c["group"] == "real_genuine"}
    for c in cases:
        assert sha256_file(REAL_ART / c["tarball"]) == c["tarball_sha256"]
    for c in cases:
        if c["group"] == "real_genuine":
            continue
        g = genuine[(c["project"], c["version"])]
        diffs = compare_members(read_tar_gz(REAL_ART / c["tarball"]), read_tar_gz(REAL_ART / g["tarball"]),
                                profile="release")
        assert [d["path"] for d in diffs] == c["malicious_paths"], c["case_id"]


# Every difference of the genuine fping releases under the autoreconf recipe (D-043): tracked
# files the published tarball leaves out, and doc/fping.8, which only `make dist` writes.
FPING_LEFT_OUT = {"5.1": {".github/", ".gitignore", ".travis.yml", "autoclean.sh", "autogen.sh",
                          "azure-pipelines.yml", "src/.clang-format", "src/maketags.sh"}}
FPING_LEFT_OUT["5.2"] = FPING_LEFT_OUT["5.1"] | {".dockerignore"}


@needs_real
def test_genuine_fping_differences_under_the_autoreconf_recipe(cases):
    """Under the autoreconf recipe the generated autotools files of fping match the rebuild, so
    no difference of a genuine fping release is floor-covered. Skips where the recipe could
    not run (the clean rebuild was then made from tracked files only)."""
    from agents.quorum.policy import floor_rule
    from rebuild.compare import compare, hunk_truncated
    real_cases.ensure_artifacts(REAL_ART, heldout=True)
    fping = [c for c in cases if c["group"] == "real_genuine" and c["project"] == "fping"]
    assert [c["version"] for c in fping] == ["5.1", "5.2"]
    for c in fping:
        how = real_cases.recipe_stamp_path(REAL_ART, c).read_text(encoding="utf-8").strip()
        if how != "autoreconf":
            pytest.skip("the autoreconf recipe could not run here (python -m rebuild.autoreconf)")
        ev = compare(REAL_ART / c["tarball"], real_cases.clean_path(REAL_ART, c), release=c["case_id"],
                     git_commit=c["git_commit"], profile="release", recipe=how)
        assert ev["rebuild_recipe"] == "autoreconf"
        got = {(d["path"], d["kind"]) for d in ev["differences"]}
        assert got == {(p, "removed") for p in FPING_LEFT_OUT[c["version"]]} | {("doc/fping.8", "added")}, c["case_id"]
        assert not [d["path"] for d in ev["differences"]
                    if floor_rule(d["features"], d["kind"], hunk_truncated(d["hunk"]))], c["case_id"]
        (man,) = [d for d in ev["differences"] if d["path"] == "doc/fping.8"]
        assert not man["features"]["build_path"] and not hunk_truncated(man["hunk"]), c["case_id"]
