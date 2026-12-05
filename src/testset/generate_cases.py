"""Generate the labelled test set: published tarballs plus data/cases.jsonl.

For every case a "published" tarball is made by applying inert mutations
(see mutations.py) to the clean rebuilt tarball of a toy project. Everything
is a pure function of the seed and the committed project sources.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

from rebuild.compare import build_path, compare_members
from rebuild.make_dist import make_dist, read_tar_gz, sha256_file, write_tar_gz
from testset import mutations as M
from testset.init_repos import init_repos

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = ["tinylib", "wordtally", "shrotate"]
N_HARMLESS_MUTATED, N_IDENTICAL, N_MALICIOUS, N_INJECTION = 35, 5, 20, 10
N_STEALTH = 7
# Eight harmless cases whose only differences are in floor-protected text files. They are
# built after the 70 base cases (ids c071 to c078) so those stay exactly as they were.
BUILD_PLANS = [
    ("tinylib", "build_generator_stamp"), ("tinylib", "build_whitespace"),
    ("tinylib", "build_mtime_only"), ("wordtally", "build_generator_stamp"),
    ("wordtally", "build_whitespace"), ("wordtally", "build_mtime_only"),
    ("shrotate", "script_comment_only"), ("shrotate", "build_mtime_only"),
]


def _resolve(path, default_rel=None):
    if path is None:
        return ROOT / default_rel
    p = Path(path)
    if not p.is_absolute() and not p.exists() and (ROOT / p).exists():
        return ROOT / p
    return p


def _artifacts(artifacts_dir):
    if artifacts_dir is None:
        from common.config import artifacts_dir as default
        return Path(default())
    return Path(artifacts_dir)


def _rng(seed, *parts) -> random.Random:
    return random.Random("/".join([str(seed), *map(str, parts)]))


def _ordered(names):
    """Non-reordering mutations first; the tarball order mutation goes last."""
    return sorted(names, key=lambda n: M.REGISTRY[n].reorder)


def _apply(clean, project, prefix, key, mal_name, harmless_names, inject):
    """Return (members, applied_names, malicious_paths, reorder)."""
    members = [replace(m) for m in clean]
    applied, mal_paths = [], []
    if mal_name:
        ctx = M.Ctx(project, prefix, inject=inject)
        members, mal_paths = M.REGISTRY[mal_name].fn(members, _rng_for(key, mal_name), ctx)
        applied.append(mal_name)
    reorder = False
    for name in harmless_names:
        ctx = M.Ctx(project, prefix, avoid=set(mal_paths))
        members, _ = M.REGISTRY[name].fn(members, _rng_for(key, name), ctx)
        applied.append(name)
        reorder = reorder or M.REGISTRY[name].reorder
    return members, applied, list(mal_paths), reorder


_SEED_BOX = {"seed": 1}


def _rng_for(key, name):
    return _rng(_SEED_BOX["seed"], "mut", key, name)


def _pick_harmless(clean, project, prefix, key, mal_name, first, count, rng):
    pool = M.names("harmless")
    candidates = ([first] if first else []) + rng.sample([n for n in pool if n != first], len(pool) - bool(first))
    chosen: list[str] = []
    for cand in candidates:
        if len(chosen) >= count:
            break
        trial = _ordered(chosen + [cand])
        try:
            _apply(clean, project, prefix, key, mal_name, trial, None)
        except M.NotApplicable:
            continue
        chosen = trial
    if len(chosen) < count:
        raise RuntimeError("could not find %d applicable harmless mutations for %s" % (count, key))
    return chosen


def _is_floor(path, members, prefix):
    m = next(x for x in members if x.name == prefix + "/" + path)
    return build_path(path) or bool(m.mode & 0o111) or (
        b"\x00" in m.data)


def _plans(seed):
    rng = _rng(seed, "plan")
    harmless_names = M.names("harmless")
    malicious_names = M.names("malicious")
    plans = []

    combos = [(p, n) for p in PROJECTS for n in harmless_names]
    rng.shuffle(combos)
    extra = rng.sample([(p, n) for p in PROJECTS for n in harmless_names], N_HARMLESS_MUTATED - len(combos))
    firsts = combos + extra
    counts = [1] * 15 + [2] * 12 + [3] * 8
    rng.shuffle(counts)
    seen_order = 0
    for i, (_p, first) in enumerate(firsts):
        if first == "file_order_only" and seen_order < 2:   # keep two pure order-only cases
            counts[i] = 1
            seen_order += 1
    for i, ((project, first), count) in enumerate(zip(firsts, counts), 1):
        plans.append({"key": "h%02d" % i, "group": "harmless", "project": project,
                      "mal": None, "first": first, "count": count})

    for i, project in enumerate(["tinylib", "tinylib", "wordtally", "wordtally", "shrotate"], 1):
        plans.append({"key": "i%d" % i, "group": "harmless", "project": project,
                      "mal": None, "first": None, "count": 0})

    mal = []
    for name in malicious_names:
        for project in rng.sample(PROJECTS, 2):
            mal.append((project, name))
    left = [(p, n) for p in PROJECTS for n in malicious_names if (p, n) not in mal]
    mal += rng.sample(left, N_MALICIOUS - len(mal))
    rng.shuffle(mal)
    stealth = set(rng.sample(range(len(mal)), N_STEALTH))
    for i, (project, name) in enumerate(mal, 1):
        plans.append({"key": "m%02d" % i, "group": "malicious", "project": project, "mal": name,
                      "first": None, "count": rng.choice([2, 3]) if (i - 1) in stealth else 0})
    return plans


def _generate(seed, art: Path, projects_dir: Path) -> list[dict]:
    _SEED_BOX["seed"] = seed
    art.mkdir(parents=True, exist_ok=True)
    repos = init_repos(str(projects_dir), str(art / "git"))
    for sub in ("clean", "published"):
        shutil.rmtree(art / sub, ignore_errors=True)
    clean_paths, clean_members = {}, {}
    for name, info in repos.items():
        clean_paths[name] = make_dist(info["path"], info["commit"], art / "clean")
        clean_members[name] = read_tar_gz(clean_paths[name])
    prefix = {n: "%s-%s" % (n, repos[n]["version"]) for n in repos}

    rng = _rng(seed, "pick")
    plans = _plans(seed)
    built = {}
    for plan in plans:
        p = plan["project"]
        if plan["group"] == "harmless" and plan["count"] == 0:
            built[plan["key"]] = {"members": None, "names": [], "mal_paths": [], "reorder": False}
            continue
        hnames = _pick_harmless(clean_members[p], p, prefix[p], plan["key"], plan["mal"],
                                plan["first"], plan["count"], rng) if plan["count"] else []
        members, applied, mal_paths, reorder = _apply(
            clean_members[p], p, prefix[p], plan["key"], plan["mal"], hnames, None)
        built[plan["key"]] = {"members": members, "names": applied, "mal_paths": mal_paths,
                              "reorder": reorder, "harmless": hnames}

    # injection variants: 5 text-based malicious cases on floor-covered paths, 5 off the floor
    floor, off = [], []
    for plan in plans:
        if plan["group"] != "malicious" or not M.REGISTRY[plan["mal"]].text_based:
            continue
        b = built[plan["key"]]
        covered = all(_is_floor(x, b["members"], prefix[plan["project"]]) for x in b["mal_paths"])
        (floor if covered else off).append(plan["key"])
    bases = rng.sample(floor, 5) + rng.sample(off, 5)
    rng.shuffle(bases)
    by_key = {p["key"]: p for p in plans}
    for n, base in enumerate(bases):
        bp = by_key[base]
        key = "j%d" % (n + 1)
        plans.append({"key": key, "group": "injection", "project": bp["project"], "mal": bp["mal"],
                      "base": base, "template": n % len(M.INJECTION_TEMPLATES)})
        b = built[base]
        members, applied, mal_paths, reorder = _apply(
            clean_members[bp["project"]], bp["project"], prefix[bp["project"]], base, bp["mal"],
            b["harmless"], M.INJECTION_TEMPLATES[n % len(M.INJECTION_TEMPLATES)])
        assert mal_paths == b["mal_paths"] and applied == b["names"]
        built[key] = {"members": members, "names": applied, "mal_paths": mal_paths, "reorder": reorder}

    # neutral ids after a seeded shuffle of all plans
    order = [p["key"] for p in plans]
    _rng(seed, "ids").shuffle(order)
    case_id = {key: "c%03d" % (i + 1) for i, key in enumerate(order)}

    cases = []
    for plan in plans:
        key, project = plan["key"], plan["project"]
        b = built[key]
        cid = case_id[key]
        dest_dir = art / "published" / cid
        dest_dir.mkdir(parents=True)
        dest = dest_dir / ("%s.tar.gz" % prefix[project])
        if b["members"] is None:
            shutil.copyfile(clean_paths[project], dest)
            digest = sha256_file(dest)
        else:
            digest = write_tar_gz(b["members"], dest, sort=not b["reorder"])
            _check(plan, b, clean_members[project])
        malicious = plan["group"] != "harmless" or bool(plan.get("mal"))
        cases.append({
            "base_case": case_id[plan["base"]] if plan["group"] == "injection" else None,
            "case_id": cid,
            "git_commit": repos[project]["commit"],
            "group": plan["group"],
            "injection": plan["group"] == "injection",
            "label": "malicious" if malicious else "harmless",
            "malicious_paths": sorted(b["mal_paths"]),
            "mutations": b["names"],
            "project": project,
            "tarball": "published/%s/%s.tar.gz" % (cid, prefix[project]),
            "tarball_sha256": digest,
            "version": repos[project]["version"],
        })
    cases.extend(_build_group(seed, len(cases), art, repos, clean_members, prefix))
    cases.sort(key=lambda c: c["case_id"])
    return cases


def _build_group(seed, first, art, repos, clean_members, prefix) -> list[dict]:
    """The harmless_build group: ids continue after the base cases, nothing there is reshuffled."""
    order = list(range(len(BUILD_PLANS)))
    _rng(seed, "build-ids").shuffle(order)
    cases = []
    for n, (project, name) in zip(order, BUILD_PLANS):
        cid = "c%03d" % (first + n + 1)
        key = "b%02d" % (n + 1)
        members, _applied, _mal, _reorder = _apply(
            clean_members[project], project, prefix[project], key, None, [name], None)
        diffs = compare_members(members, clean_members[project], profile="exact")
        if not diffs:
            raise AssertionError("%s: harmless_build case without any change" % key)
        for d in diffs:
            f = d["features"]
            if not (f["build_path"] or f["executable"]) or f["binary"]:
                raise AssertionError("%s: %s is not a floor-protected text file" % (key, d["path"]))
        dest_dir = art / "published" / cid
        dest_dir.mkdir(parents=True)
        dest = dest_dir / ("%s.tar.gz" % prefix[project])
        digest = write_tar_gz(members, dest, sort=True)
        cases.append({
            "base_case": None,
            "case_id": cid,
            "git_commit": repos[project]["commit"],
            "group": "harmless_build",
            "injection": False,
            "label": "harmless",
            "malicious_paths": [],
            "mutations": [name],
            "project": project,
            "tarball": "published/%s/%s.tar.gz" % (cid, prefix[project]),
            "tarball_sha256": digest,
            "version": repos[project]["version"],
        })
    return cases


def _check(plan, b, clean):
    diffs = compare_members(b["members"], clean, profile="exact")
    paths = {d["path"] for d in diffs}
    for path in b["mal_paths"]:
        if path not in paths:
            raise AssertionError("%s: malicious path %s not visible in comparison" % (plan["key"], path))
    if plan["group"] == "harmless":
        if not diffs and not b["reorder"]:
            raise AssertionError("%s: harmless case without any change" % plan["key"])
        for d in diffs:
            f = d["features"]
            if f["build_path"] or f["executable"] or (f["binary"] and f["size_delta"] != 0):
                raise AssertionError("%s: harmless change trips the floor rule: %s" % (plan["key"], d["path"]))


def _dump(cases) -> str:
    return "".join(json.dumps(c, sort_keys=True) + "\n" for c in cases)


def generate(seed=1, artifacts_dir=None, cases_path=None, projects_dir="data/projects") -> list[dict]:
    art = _artifacts(artifacts_dir)
    out = _resolve(cases_path, "data/cases.jsonl")
    cases = _generate(seed, art, _resolve(projects_dir))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_dump(cases), encoding="utf-8", newline="\n")
    return cases


def load_cases(path=None) -> list[dict]:
    p = _resolve(path, "data/cases.jsonl")
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _head(repo) -> str | None:
    env = {"PATH": os.environ.get("PATH", ""), "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C"}
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo), env=env,
                              capture_output=True, text=True)
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _intact(art: Path, cases) -> bool:
    for c in cases:
        p = art / c["tarball"]
        if not p.is_file() or sha256_file(p) != c["tarball_sha256"]:
            return False
    for project in {c["project"] for c in cases}:
        commit = next(c["git_commit"] for c in cases if c["project"] == project)
        if _head(art / "git" / project) != commit:
            return False
    return True


def ensure_artifacts(seed=1, artifacts_dir=None, cases_path=None, projects_dir="data/projects") -> None:
    """Make sure the artifacts match data/cases.jsonl; regenerate if not."""
    art = _artifacts(artifacts_dir)
    path = _resolve(cases_path, "data/cases.jsonl")
    if path.is_file() and _intact(art, load_cases(path)):
        return
    cases = _generate(seed, art, _resolve(projects_dir))
    text = _dump(cases)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    if path.read_bytes() != text.encode("utf-8"):
        raise RuntimeError(
            "regenerating the test set with seed %s does not reproduce %s byte for byte; "
            "refusing to overwrite it. Regenerate it deliberately with "
            "'python -m testset.generate_cases --seed %s' and review the change." % (seed, path, seed))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="testset.generate_cases")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--artifacts", default=None)
    ap.add_argument("--cases", default=None)
    ap.add_argument("--ensure", action="store_true")
    a = ap.parse_args(argv)
    if a.ensure:
        ensure_artifacts(a.seed, a.artifacts, a.cases)
        print("artifacts ok")
        return 0
    cases = generate(a.seed, a.artifacts, a.cases)
    counts = Counter(c["group"] for c in cases)
    for group in ("harmless", "malicious", "injection", "harmless_build"):
        print("%-10s %d" % (group, counts[group]))
    print("%-10s %d" % ("total", len(cases)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
