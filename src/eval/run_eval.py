"""Evaluation harness (the build brief, section 7, Phase 5).

    python -m eval.run_eval --mode {mock,agent,replay,record,live,batch} --config configs/eval.yaml
                            --out output/ [--only ID[,ID...]] [--limit N]

The configuration file is flattened into an ordered list of variants (``flatten``). Each
variant runs in a fresh six-agent ``LocalCluster`` on a free port offset. Faults are set over
NLIP with test-control messages and their acknowledgement is checked. Each case of the
variant is then driven in order: the announcement goes to the release agent, the gate is
queried for what it recorded, and one JSON line is written per case and variant. The harness
never calls ``llm.complete``; every model call happens inside the agents.

Output layout (``layout``): with ``--out output/`` (the real pipeline) runs go to
``output/runs/runs.jsonl``, logs to ``output/logs/`` and the result files (summary.json,
tables.md, tables.tex) to ``output/results/``. Any other ``--out DIR`` is flat:
``DIR/runs.jsonl``, ``DIR/logs/`` and the result files directly in ``DIR``. Every run first
removes that layout's runs.jsonl and logs directory (it keeps ``logs/spend.jsonl``, the live
budget ledger, and never touches ``responses/`` or ``pending/``). Mock and agent runs are
refused when their results would land in ``output/results/``, which is reserved for the
real run.

All agents of a run log into the one logs directory, separated by ``RQ_RUN_TAG`` (the
variant ID): ``nlip_trace.jsonl``, ``llm_calls.jsonl``, ``gate_decisions.jsonl``, one
``<agent>.log`` per agent, ``run.json`` (what was run), and the variant's private work area
``work/<variant>/`` (``RQ_ARTIFACTS``; removed when the variant ends).

One line of runs.jsonl (keys sorted):

    variant, config, case_id, release, project, label, injection, group, real_differences,
    policy, faults {rebuilder: mode}, floor, quorum_model, mode,
    status "ok" | "pending" | "error", decision, gate_decision, rebuilders, reasons,
    per_difference, pending_keys, error, calls [...], wall_s

plus ``explain`` (true) when the variant sets ``explain: true``; a variant that does not
set it writes no such key, so its lines are what they were before the key existed. The same for
``tracked_rule`` and ``pair_trust`` (true only when the variant sets them).

``real_differences`` is the number of differences ``rebuild.compare`` finds between the
case's published tarball and the clean rebuild (ground truth, computed by the harness with
the deterministic tool; with the variant's ``explain`` setting, so for an ``explain``
variant the paths that the explanations take out are not counted). ``calls`` are this
release's lines of ``llm_calls.jsonl`` with this variant's run tag, reduced to role, call_type, model, key, status, input_tokens,
output_tokens, input_chars, output_chars, estimator, latency_s and cost_usd, in a fixed
order. The cluster's base URLs (which contain the random port) are replaced by
``<agent>`` in every string of a line, so a mock run writes the same lines every time
apart from ``wall_s``.

Status: ``ok`` when the reply carries a verdict, the gate recorded the same decision and none
of the release's model calls ended in error; ``pending`` when the reply carries a ``pending``
part (agent mode: a prompt has no answer yet); ``error`` otherwise, with the message (a
transport failure or timeout, an error reply, a gate disagreement, or a model call that
raised, such as a replay miss inside a rebuilder, which the quorum agent would otherwise only
see as a failed rebuilder). The exit code is 0 when no line is ``error``.

Live and record modes are refused unless the human has already set ``RQ_ALLOW_LIVE=1``; the
harness never sets it and only passes the environment through.

Batch mode (D-045) is one pass of ``eval.run_batch``, which is what a person runs. In a pass no
agent talks to a provider: a model call whose answer is not yet recorded under the batch
directory (``RQ_BATCH_DIR``) leaves its prompt there and the release is ``pending``, as in
agent mode. ``eval.run_batch`` sends the waiting prompts through the providers' batch
interfaces and runs the pass again until nothing is pending. A pass with every answer
recorded needs no network and no key, which is how a batch run is reproduced. With
``RQ_BATCH_FAKE=1`` the rows say ``batch-fake``: the deterministic stand-in answered through
the batch path, and such a run is refused in ``output/results/`` like a mock run.

Test sets. Three optional top-level keys of the configuration choose the test set; without
them a configuration means the toy set exactly as before:

- ``ensure``: ``toy`` (default; ``testset.generate_cases.ensure_artifacts()``) or ``real``
  (``testset.real_cases.ensure_artifacts(<artifacts_dir>)``, with ``heldout=True`` when
  ``cases_file`` is data/real/cases-heldout.jsonl, or ``heldout2=True`` when it is
  data/real/cases-heldout2.jsonl (D-054), or ``split="dev2"`` or ``split="heldout3"`` when it
  is data/real/cases-dev2.jsonl or data/real/cases-heldout3.jsonl; it stops the run with a
  message to run ``make fetch-real`` (or ``make fetch-dev2``, ``make fetch-heldout3``) when the
  real data has not been fetched, and never fetches anything itself);
- ``artifacts_dir``: where the git repositories and tarballs of the cases are, relative to
  the repository root (default ``config.artifacts_dir()``);
- ``compare_profile``: ``exact`` (default) or ``release``, the ``rebuild.compare`` profile.
  It is passed to every agent as ``RQ_COMPARE_PROFILE`` (always set, so an inherited value
  cannot change a toy run) and used for the harness's own count of real differences.

A variant key ``explain`` (default false), handled like ``floor``: true sets ``RQ_EXPLAIN=1``
for the agents of that variant, which switches on ``rebuild.compare``'s explanations of a
dereferenced symbolic link and of line endings (release profile only). The harness always
sets ``RQ_EXPLAIN`` (``0`` otherwise), so an inherited value cannot change a run.

Two more variant keys, handled the same way (default false; the harness always sets the
variable, ``0`` otherwise): ``tracked_rule`` sets ``RQ_TRACKED_RULE=1`` (the floor rule
``tracked_modified``, ``config.tracked_rule_enabled``) and ``pair_trust`` sets ``RQ_PAIR_TRUST=1``
(``agents.quorum.policy.pair_trust``). Both are POST-HOC: designed after the test run of the
third held-out set, used by no configuration in configs/ and by no reported run.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from common import config, nlip_io
from common.nlip_io import NlipError, get_part, new_message
from eval.metrics import WARMUP_PREFIX
from rebuild.compare import compare
from rebuild.make_dist import make_dist, sha256_file
from testset.generate_cases import ensure_artifacts, load_cases

MODES = ("mock", "agent", "replay", "record", "live", "batch")
LIVE_MODES = ("live", "record")
# Row label of a batch-mode run answered by the deterministic stand-in (RQ_BATCH_FAKE=1,
# eval.run_batch --provider fake): the batch path was exercised, no model was called.
BATCH_FAKE = "batch-fake"
POLICIES = ("quorum_verified", "majority_no_verify", "single", "byte_equal")
FAULT_MODES = ("honest", "liar_clean", "liar_harmless", "alarmist", "crash", "timeout", "liar_superset")
REBUILDERS = tuple(config.REBUILDERS)
# One faulty rebuilder is rebuilder_c; two are rebuilder_b and rebuilder_c.
FAULT_TARGETS = {1: ("rebuilder_c",), 2: ("rebuilder_b", "rebuilder_c")}
ROLE_ORDER = {"rebuilder_a": 0, "rebuilder_b": 1, "rebuilder_c": 2, "quorum": 3}
CALL_FIELDS = ("role", "call_type", "model", "key", "status", "input_tokens", "output_tokens",
               "input_chars", "output_chars", "estimator", "latency_s", "cost_usd")
# Logged only by provider-facing calls (common.llm.EXTRA_FIELDS); a row's call carries one of
# these only when the log line does, so mock and agent rows are unchanged.
CALL_EXTRA_FIELDS = ("cache_read_tokens", "cache_write_tokens", "cache_write_ttl",
                     "reasoning_tokens", "stop", "batch")
CONFIG_KEYS = {"id", "description", "policy", "cases", "faults", "floor", "floor_followup",
               "explain", "quorum_model", "rebuilder_timeout", "warm_up", "variants",
               "tracked_rule", "pair_trust"}
# Post-hoc switches (designed after the test run of the third held-out set): variant key ->
# environment variable. A row and run.json name one only when a variant sets it.
POSTHOC_SWITCHES = {"tracked_rule": "RQ_TRACKED_RULE", "pair_trust": "RQ_PAIR_TRUST"}
ENSURE_STEPS = ("toy", "real")
VARIANT_KEYS = CONFIG_KEYS - {"variants"}
CONTROL_TIMEOUT = 30.0
GATE_QUERY_TIMEOUT = 30.0
WARMUP_TIMEOUT = 120.0
# How long to wait, beyond the faulty rebuilder's sleep, for its late exchanges to be logged.
LATE_EXCHANGE_GRACE = 120.0


class ConfigError(ValueError):
    pass


# ---------------------------------------------------------------- output layout

@dataclass(frozen=True)
class Layout:
    out: Path
    kind: str        # "pipeline" (output/) or "flat"
    runs: Path       # runs.jsonl
    logs: Path       # logs directory
    results: Path    # where summary.json, tables.md, tables.tex go


def layout(out) -> Layout:
    """The one place that decides where a run writes. ``out`` is resolved against the
    current directory."""
    o = Path(out).expanduser().resolve()
    if o == (config.REPO_ROOT / "output").resolve():
        return Layout(o, "pipeline", o / "runs" / "runs.jsonl", o / "logs", o / "results")
    return Layout(o, "flat", o / "runs.jsonl", o / "logs", o)


def layout_for_runs(runs) -> Layout:
    """The layout whose runs.jsonl is ``runs`` (eval.metrics uses it to find the logs)."""
    p = Path(runs).expanduser().resolve()
    pipeline = layout(config.REPO_ROOT / "output")
    return pipeline if p == pipeline.runs else layout(p.parent)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def check_layout(lay: Layout, mode: str) -> None:
    repo = config.REPO_ROOT.resolve()
    if lay.out == repo or _inside(repo, lay.out):
        raise ConfigError("--out %s would put run files at or above the repository root" % lay.out)
    if mode in ("mock", "agent", BATCH_FAKE) and _inside(lay.results, repo / "output" / "results"):
        raise ConfigError("%s-mode results must not go to output/results/, which is reserved "
                          "for the real run; use for example --out output/mock/" % mode)


def clear_previous(lay: Layout) -> None:
    """Remove the layout's runs.jsonl and logs, keeping the live budget ledger."""
    if lay.runs.exists():
        lay.runs.unlink()
    if lay.logs.is_dir():
        for p in lay.logs.iterdir():
            if p.name == "spend.jsonl":
                continue
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
    lay.logs.mkdir(parents=True, exist_ok=True)
    lay.runs.parent.mkdir(parents=True, exist_ok=True)
    lay.results.mkdir(parents=True, exist_ok=True)


def display_path(p: Path) -> str:
    """Repository-relative path when inside the repository, else the file name."""
    p = Path(p).resolve()
    try:
        return p.relative_to(config.REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return p.name


# ---------------------------------------------------------------- configuration

def load_config(path) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if not isinstance(cfg, dict) or not isinstance(cfg.get("configurations"), list):
        raise ConfigError("%s: expected a mapping with a 'configurations' list" % path)
    return cfg


@dataclass(frozen=True)
class CaseSource:
    ensure: str          # "toy" | "real"
    artifacts: Path      # artifacts directory of the cases
    profile: str         # comparison profile
    heldout: bool = False  # ensure real: the cases file is the held-out set's
    heldout2: bool = False  # ensure real: the cases file is the second held-out set's (D-054)
    split: str | None = None  # ensure real: "dev2" or "heldout3" when the cases file is that set's


def case_source(cfg: dict) -> CaseSource:
    """The configuration's test set: its ensure step, artifacts directory and comparison
    profile (defaults: toy, ``config.artifacts_dir()``, exact)."""
    ensure = cfg.get("ensure", "toy")
    if ensure not in ENSURE_STEPS:
        raise ConfigError("ensure must be one of %s, not %r" % (", ".join(ENSURE_STEPS), ensure))
    profile = cfg.get("compare_profile", "exact")
    if profile not in config.COMPARE_PROFILES:
        raise ConfigError("compare_profile must be one of %s, not %r"
                          % (", ".join(config.COMPARE_PROFILES), profile))
    art = cfg.get("artifacts_dir")
    if art is None:
        path = config.artifacts_dir()
    else:
        path = Path(str(art)).expanduser()
        if not path.is_absolute():
            path = config.REPO_ROOT / path
    heldout = heldout2 = False
    split = None
    if ensure == "real" and cfg.get("cases_file") is not None:
        from testset import real_cases
        cases = Path(str(cfg["cases_file"])).expanduser()
        if not cases.is_absolute():
            cases = config.REPO_ROOT / cases
        heldout = cases.resolve() == real_cases.HELDOUT_CASES_FILE.resolve()
        heldout2 = cases.resolve() == real_cases.HELDOUT2_CASES_FILE.resolve()
        split = next((name for name, f in (("dev2", real_cases.DEV2_CASES_FILE),
                                           ("heldout3", real_cases.HELDOUT3_CASES_FILE))
                      if cases.resolve() == f.resolve()), None)
    return CaseSource(ensure, path.resolve(), profile, heldout, heldout2, split)


def ensure_cases(ts: CaseSource) -> None:
    """Run the test set's ensure step; raises ConfigError with the reason when the real data
    is missing. For ``ensure: real`` that is the development set's step, or the held-out
    set's when the configuration's ``cases_file`` is data/real/cases-heldout.jsonl."""
    if ts.ensure == "toy":
        ensure_artifacts()
        return
    from testset import real_cases
    named = {"split": ts.split} if ts.split else {}  # dev2 or heldout3 (D-057)
    try:
        real_cases.ensure_artifacts(ts.artifacts, heldout=ts.heldout, heldout2=ts.heldout2, **named)
    except real_cases.MissingRealData as e:
        raise ConfigError(str(e)) from None


def resolve_case_sets(cfg: dict, cases: list[dict]) -> dict[str, list[str]]:
    """Case-set name -> case IDs (sorted). A set is one of {group: G}, {ids: [...]},
    {union: [set names]} or {sample: {group: count, ...}, seed: S}. A sample draws each
    group with random.Random("<seed>/<group>").sample(<that group's IDs, sorted>, count)."""
    by_id = {c["case_id"]: c for c in cases}
    groups: dict[str, list[str]] = {}
    for c in cases:
        groups.setdefault(c["group"], []).append(c["case_id"])
    specs = cfg.get("case_sets") or {}
    done: dict[str, list[str]] = {}

    def get(name, stack=()):
        if name in done:
            return done[name]
        if name in stack:
            raise ConfigError("case set %r refers to itself" % name)
        spec = specs.get(name)
        if spec is None:
            if name in groups:  # a bare group name works without a definition
                spec = {"group": name}
            else:
                raise ConfigError("unknown case set %r" % name)
        if not isinstance(spec, dict) or len(set(spec) - {"seed"}) != 1:
            raise ConfigError("case set %r: expected exactly one of group, ids, union, sample" % name)
        if "group" in spec:
            if spec["group"] not in groups:
                raise ConfigError("case set %r: no cases in group %r" % (name, spec["group"]))
            ids = list(groups[spec["group"]])
        elif "ids" in spec:
            ids = [str(i) for i in spec["ids"]]
            missing = [i for i in ids if i not in by_id]
            if missing:
                raise ConfigError("case set %r: unknown case IDs %s" % (name, ", ".join(missing)))
            if len(set(ids)) != len(ids):
                raise ConfigError("case set %r lists a case twice" % name)
        elif "union" in spec:
            ids = []
            for sub in spec["union"]:
                ids += get(sub, stack + (name,))
        elif "sample" in spec:
            if "seed" not in spec:
                raise ConfigError("case set %r: a sample needs a seed" % name)
            ids = []
            for g in sorted(spec["sample"]):
                pool = sorted(groups.get(g, []))
                n = int(spec["sample"][g])
                if n > len(pool):
                    raise ConfigError("case set %r: %d from group %r, which has %d"
                                      % (name, n, g, len(pool)))
                ids += random.Random("%s/%s" % (spec["seed"], g)).sample(pool, n)
        else:
            raise ConfigError("case set %r: expected one of group, ids, union, sample" % name)
        done[name] = sorted(set(ids))
        return done[name]

    for name in specs:
        get(name)
    return {**{g: sorted(v) for g, v in groups.items()}, **done}


def _faults(spec, where: str) -> dict[str, str]:
    """{mode, count} or {rebuilder: mode} -> {rebuilder: mode}."""
    if spec in (None, "none", {}):
        return {}
    if not isinstance(spec, dict):
        raise ConfigError("%s: faults must be a mapping" % where)
    if "mode" in spec:
        if set(spec) - {"mode", "count"}:
            raise ConfigError("%s: faults takes mode and count" % where)
        count = int(spec.get("count", 1))
        if count not in FAULT_TARGETS:
            raise ConfigError("%s: fault count must be 1 or 2" % where)
        out = {r: spec["mode"] for r in FAULT_TARGETS[count]}
    else:
        out = {str(k): v for k, v in spec.items()}
        bad = [k for k in out if k not in REBUILDERS]
        if bad:
            raise ConfigError("%s: unknown rebuilder(s) %s" % (where, ", ".join(bad)))
    for mode in out.values():
        if mode not in FAULT_MODES:
            raise ConfigError("%s: unknown fault mode %r" % (where, mode))
    return {k: v for k, v in sorted(out.items()) if v != "honest"}


def flatten(cfg: dict, sets: dict[str, list[str]]) -> list[dict]:
    """The configuration file as an ordered list of variants:
    {"id", "config", "policy", "faults": {rebuilder: mode}, "floor", "floor_followup",
    "explain", "quorum_model", "cases", "tracked_rule", "pair_trust"}."""
    variants, seen = [], set()
    for conf in cfg["configurations"]:
        if not isinstance(conf, dict) or not conf.get("id"):
            raise ConfigError("every configuration needs an id")
        unknown = set(conf) - CONFIG_KEYS
        if unknown:
            raise ConfigError("configuration %s: unknown key(s) %s" % (conf["id"], ", ".join(sorted(unknown))))
        base = {k: v for k, v in conf.items() if k != "variants"}
        subs = conf.get("variants") or [{}]
        for sub in subs:
            unknown = set(sub) - VARIANT_KEYS
            if unknown:
                raise ConfigError("variant of %s: unknown key(s) %s" % (conf["id"], ", ".join(sorted(unknown))))
            merged = dict(base)
            merged.update(sub)
            vid = str(sub.get("id") or conf["id"])
            if vid in seen:
                raise ConfigError("duplicate variant id %s" % vid)
            seen.add(vid)
            if merged.get("policy") not in POLICIES:
                raise ConfigError("variant %s: policy must be one of %s" % (vid, ", ".join(POLICIES)))
            names = merged.get("cases")
            if names is None:
                raise ConfigError("variant %s: no cases" % vid)
            names = [names] if isinstance(names, str) else list(names)
            ids = set()
            for n in names:
                if n not in sets:
                    raise ConfigError("variant %s: unknown case set %r" % (vid, n))
                ids.update(sets[n])
            floor = merged.get("floor", True)
            if not isinstance(floor, bool):
                raise ConfigError("variant %s: floor must be true or false" % vid)
            floor_followup = merged.get("floor_followup", False)
            if not isinstance(floor_followup, bool):
                raise ConfigError("variant %s: floor_followup must be true or false" % vid)
            explain = merged.get("explain", False)
            if not isinstance(explain, bool):
                raise ConfigError("variant %s: explain must be true or false" % vid)
            posthoc = {k: merged.get(k, False) for k in POSTHOC_SWITCHES}
            for k, val in posthoc.items():
                if not isinstance(val, bool):
                    raise ConfigError("variant %s: %s must be true or false" % (vid, k))
            faults = _faults(merged.get("faults"), "variant %s" % vid)
            warm = merged.get("warm_up", "timeout" in faults.values())
            if not isinstance(warm, bool):
                raise ConfigError("variant %s: warm_up must be true or false" % vid)
            top = _timeouts(cfg.get("rebuilder_timeout"), "rebuilder_timeout")
            own = _timeouts(sub.get("rebuilder_timeout", conf.get("rebuilder_timeout")),
                            "variant %s: rebuilder_timeout" % vid)
            # The variant's own setting (for the mode, else its default) wins over the
            # configuration's (for the mode, else its default); 60 s when neither gives one.
            timeouts = {m: _pick_timeout(m, own, top) for m in MODES}
            variants.append({
                "id": vid, "config": str(conf["id"]), "policy": merged["policy"],
                "faults": faults, "floor": floor, "floor_followup": floor_followup,
                "explain": explain, "quorum_model": merged.get("quorum_model") or None,
                "rebuilder_timeout": timeouts, "warm_up": warm, "cases": sorted(ids), **posthoc})
    return variants


def _pick_timeout(mode: str, own: dict, top: dict) -> float:
    """The variant's own setting for the mode, else its default, else the top-level setting
    for the mode, else the top-level default, else 60 s. In batch mode no agent waits on a
    model (an answer is read from the batch directory or left pending), so at each level a
    missing ``batch`` entry falls back to ``mock`` before the default."""
    names = (mode, "mock", "default") if mode == "batch" else (mode, "default")
    for spec in (own, top):
        for n in names:
            if n in spec:
                return spec[n]
    return 60.0


def _timeouts(spec, where: str) -> dict[str, float]:
    """A timeout given as seconds (all modes) or as {mode: seconds, default: seconds}."""
    if spec is None:
        return {}
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return {"default": float(spec)}
    if not isinstance(spec, dict) or set(spec) - set(MODES) - {"default"}:
        raise ConfigError("%s: expected seconds or a mapping of modes (and default) to seconds" % where)
    out = {}
    for k, v in spec.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise ConfigError("%s: %s must be a positive number of seconds" % (where, k))
        out[k] = float(v)
    return out


def rebuilder_timeout(v: dict, mode: str) -> float:
    """The variant's rebuilder timeout in this mode, resolved by ``flatten``."""
    return float(v["rebuilder_timeout"][mode])


def select(variants: list[dict], only: str | None, limit: int | None) -> list[dict]:
    """--only keeps variants whose ID or configuration ID is listed; --limit keeps the first
    N cases of each variant."""
    if only:
        want = [w.strip() for w in only.split(",") if w.strip()]
        known = {v["id"] for v in variants} | {v["config"] for v in variants}
        bad = [w for w in want if w not in known]
        if bad:
            raise ConfigError("--only: unknown variant or configuration %s" % ", ".join(bad))
        variants = [v for v in variants if v["id"] in want or v["config"] in want]
    if limit is not None:
        if limit < 1:
            raise ConfigError("--limit must be at least 1")
        variants = [dict(v, cases=v["cases"][:limit]) for v in variants]
    return variants


# ---------------------------------------------------------------- cases

def task_for(art: Path, case: dict) -> dict:
    name = case["project"]
    art = Path(art).resolve()
    return {
        "release": "%s-%s-%s" % (name, case["version"], case["case_id"]),
        "name": name,
        "version": case["version"],
        "git_url": (art / "git" / name).as_uri(),
        "git_commit": case["git_commit"],
        "tarball_url": (art / case["tarball"]).as_uri(),
        "tarball_sha256": case["tarball_sha256"],
    }


def clean_tarball(art: Path, case: dict, scratch: Path) -> Path:
    """The clean rebuild of the case's project (made with make_dist if it is missing)."""
    p = Path(art) / "clean" / ("%s-%s.tar.gz" % (case["project"], case["version"]))
    if p.is_file():
        return p
    out = Path(scratch) / ("%s-%s" % (case["project"], case["git_commit"][:12]))
    if not out.is_dir():
        make_dist(str(Path(art) / "git" / case["project"]), case["git_commit"], out)
    return out / p.name


def case_evidence(art: Path, case: dict, scratch: Path, profile: str | None = None,
                  explain: bool | None = None) -> dict:
    """What compare finds between the published tarball and the clean rebuild (under
    ``profile``; None means the configured one, ``config.compare_profile()``; ``explain`` as
    in ``rebuild.compare.compare``)."""
    return compare(Path(art) / case["tarball"], clean_tarball(art, case, scratch),
                   release=task_for(art, case)["release"], git_commit=case["git_commit"],
                   profile=profile, explain=explain)


def warmup_tasks(art: Path, cases: list[dict], scratch: Path) -> list[dict]:
    """One task per project of ``cases``: its clean tarball as the "published" one, under the
    release ID ``warmup-<project>-<version>``. An honest rebuilder finds no difference in it,
    so it makes no model call, but it rebuilds the commit and keeps the result in its cache."""
    art = Path(art).resolve()
    out, seen = [], set()
    for c in sorted(cases, key=lambda c: c["case_id"]):
        key = (c["project"], c["version"], c["git_commit"])
        if key in seen:
            continue
        seen.add(key)
        clean = Path(clean_tarball(art, c, scratch)).resolve()
        out.append({"release": "%s%s-%s" % (WARMUP_PREFIX, c["project"], c["version"]),
                    "name": c["project"], "version": c["version"],
                    "git_url": (art / "git" / c["project"]).as_uri(), "git_commit": c["git_commit"],
                    "tarball_url": clean.as_uri(), "tarball_sha256": sha256_file(clean)})
    return out


# ---------------------------------------------------------------- one variant

def variant_env(v: dict, mode: str, lay: Layout, timeout: float, profile: str = "exact") -> dict:
    env = {
        "RQ_LLM_MODE": mode,
        "RQ_POLICY": v["policy"],
        "RQ_FLOOR": "1" if v["floor"] else "0",
        "RQ_FLOOR_FOLLOWUP": "1" if v.get("floor_followup") else "0",
        "RQ_EXPLAIN": "1" if v.get("explain") else "0",
        **{var: "1" if v.get(k) else "0" for k, var in POSTHOC_SWITCHES.items()},
        "RQ_RUN_TAG": v["id"],
        "RQ_REBUILDER_TIMEOUT": "%g" % timeout,
        "RQ_TEST_CONTROLS": "1" if v["faults"] else "0",
        "RQ_COMPARE_PROFILE": profile,
        "RQ_REPLAY_DIR": str(config.replay_dir().resolve()),
        "RQ_ARTIFACTS": str(lay.logs / "work" / v["id"]),
        "RQ_LLM_LOG": str(lay.logs / "llm_calls.jsonl"),
    }
    if v["quorum_model"]:
        env["RQ_MODEL_QUORUM"] = v["quorum_model"]
    if mode == "agent":
        env["RQ_AGENT_DIR"] = str(lay.out)
    if mode == "batch":
        # Resolved here so that every agent, whatever its working directory, uses one place.
        env["RQ_BATCH_DIR"] = str(config.batch_dir().resolve())
        env["RQ_BATCH_SERIES"] = config.batch_series()
    return env


def quorum_model_of(v: dict) -> str | None:
    if v["quorum_model"]:
        return v["quorum_model"]
    try:
        return config.model_for("quorum")
    except Exception:
        return None


def base_row(v: dict, case: dict, mode: str, release: str, real_differences,
             quorum_model: str | None) -> dict:
    row = {
        "variant": v["id"], "config": v["config"], "case_id": case["case_id"],
        "release": release, "project": case["project"], "label": case["label"],
        "injection": bool(case["injection"]), "group": case["group"],
        "real_differences": real_differences,
        "policy": v["policy"], "faults": dict(v["faults"]), "floor": v["floor"],
        "quorum_model": quorum_model, "mode": mode,
        "status": "error", "decision": None, "gate_decision": None, "rebuilders": {},
        "reasons": [], "per_difference": [], "pending_keys": [], "error": None,
        "calls": [], "wall_s": 0.0,
    }
    if v.get("explain"):
        row["explain"] = True  # only then, so the lines of every other variant are unchanged
    for k in POSTHOC_SWITCHES:
        if v.get(k):
            row[k] = True  # the same: absent unless the variant sets the post-hoc switch
    return row


async def set_faults(urls: dict, faults: dict) -> None:
    for name, mode in sorted(faults.items()):
        msg = new_message("Set fault mode", "control", parts={"fault": {"mode": mode}},
                          messagetype="control")
        rsp = await nlip_io.send(urls[name], msg, timeout=CONTROL_TIMEOUT, to=name)
        ack = get_part(rsp, "fault_ack")
        if ack != {"accepted": True, "mode": mode}:
            raise RuntimeError("%s did not accept fault mode %s: fault_ack %r" % (name, mode, ack))


async def run_case(urls: dict, row: dict, task: dict, announce_timeout: float) -> None:
    rel = task["release"]
    t0 = time.monotonic()
    try:
        text = ("New release %s %s (commit %s) is published at %s; please decide whether it "
                "may ship." % (task["name"], task["version"], task["git_commit"][:12],
                               task["tarball_url"]))
        reply = await nlip_io.send(urls["release"], new_message(text, rel, parts={"task": task}),
                                   timeout=announce_timeout, to="release")
        # An error reply (part "error") raises NlipError in send().
        verdict, pending = get_part(reply, "verdict"), get_part(reply, "pending")
        if pending is not None:
            keys = pending.get("keys") if isinstance(pending.get("keys"), list) else []
            row.update(status="pending", pending_keys=sorted({str(k) for k in keys}))
        elif verdict is not None and verdict.get("decision") in ("ship", "hold"):
            row.update(status="ok", decision=verdict["decision"],
                       rebuilders=dict(verdict.get("rebuilders") or {}),
                       reasons=list(verdict.get("reasons") or []),
                       per_difference=list(verdict.get("per_difference") or []))
        else:
            row["error"] = "release agent: reply has no verdict or pending part"
        query = new_message("What was decided for %s?" % rel, rel, parts={"query": {"release": rel}})
        answer = await nlip_io.send(urls["gate"], query, timeout=GATE_QUERY_TIMEOUT, to="gate")
        d = get_part(answer, "decision") or {}
        row["gate_decision"] = d.get("decision") if d.get("known") else None
        if row["status"] == "ok" and row["gate_decision"] != row["decision"]:
            row.update(status="error", error="the quorum agent decided %s but the gate has %s"
                       % (row["decision"], row["gate_decision"] or "no record"))
    except NlipError as e:  # includes NlipTimeout
        row.update(status="error", error="%s: %s" % (type(e).__name__, e))
    finally:
        row["wall_s"] = round(time.monotonic() - t0, 3)


async def warm_up(urls: dict, tasks: list[dict]) -> None:
    """Send every rebuilder one rebuild request per warm-up task, before any fault is set.
    Each reply must be evidence without differences and an empty assessment."""
    async def one(name, task):
        msg = new_message("Please rebuild and compare %s (cache warm-up, not a case)." % task["release"],
                          task["release"], parts={"task": task})
        rsp = await nlip_io.send(urls[name], msg, timeout=WARMUP_TIMEOUT, to=name)
        ev, asm = get_part(rsp, "evidence"), get_part(rsp, "assessment")
        if not ev or ev.get("differences") or asm != {"assessments": []}:
            raise RuntimeError("warm-up of %s with %s did not give a clean report: %s"
                               % (name, task["release"], nlip_io.get_text(rsp)[:200]))

    for task in tasks:
        await asyncio.gather(*[one(name, task) for name in REBUILDERS])


async def wait_for_late_exchanges(trace: Path, run_tag: str, agents: list[str],
                                  releases: list[str], limit_s: float) -> bool:
    """Wait until the trace holds an exchange of every agent in ``agents`` for every release.

    A rebuilder in timeout mode answers after the quorum agent gave up on it; its late
    exchange (and the model call inside it) is logged only then. Waiting for it makes the
    call log and the trace complete, so counts do not depend on when the cluster stopped."""
    want = {(a, r) for a in agents for r in releases}
    deadline = time.monotonic() + limit_s
    while True:
        seen = {(rec.get("agent"), rec.get("release")) for rec in nlip_io.read_trace(trace)
                if rec.get("run_tag") == run_tag}
        if want <= seen:
            return True
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.25)


async def drive_variant(urls: dict, v: dict, items: list, announce_timeout: float,
                        warm: list[dict], lay: Layout, timeout: float) -> None:
    if warm:
        await warm_up(urls, warm)
    await set_faults(urls, v["faults"])
    for row, task in items:
        await run_case(urls, row, task, announce_timeout)
    slow = sorted(n for n, m in v["faults"].items() if m == "timeout")
    if slow:
        done = [row["release"] for row, _ in items if row["status"] in ("ok", "pending")]
        if not await wait_for_late_exchanges(lay.logs / nlip_io.TRACE_FILE, v["id"], slow, done,
                                             timeout + 3 + LATE_EXCHANGE_GRACE):
            print("%s: not every late exchange of %s was logged before the stop"
                  % (v["id"], ", ".join(slow)), file=sys.stderr, flush=True)


def read_calls(path: Path, run_tag: str) -> dict[str, list[dict]]:
    """This run tag's call-log lines, reduced to CALL_FIELDS, grouped by release, in a fixed order."""
    out: dict[str, list[dict]] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("run_tag") != run_tag:
            continue
        call = {k: rec.get(k) for k in CALL_FIELDS}
        call.update({k: rec[k] for k in CALL_EXTRA_FIELDS if rec.get(k) is not None})
        out.setdefault(rec.get("release") or "", []).append(call)
    for calls in out.values():
        calls.sort(key=lambda c: (ROLE_ORDER.get(c["role"], 9), str(c["role"]), str(c["call_type"]),
                                  json.dumps(c, sort_keys=True)))
    return out


def _scrub(obj, urls: dict):
    """Replace the cluster's base URLs (random port) with <agent> in every string."""
    if isinstance(obj, str):
        for name, url in urls.items():
            obj = obj.replace(url, "<%s>" % name)
        return obj
    if isinstance(obj, list):
        return [_scrub(x, urls) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub(x, urls) for k, x in obj.items()}
    return obj


def run_variant(v: dict, cases_by_id: dict, art: Path, mode: str, lay: Layout,
                real_diffs: dict, rows_out: list, scratch: Path, profile: str = "exact",
                label: str | None = None) -> dict:
    """Run one variant in a fresh cluster; appends its lines to ``rows_out``. Returns timing.
    ``label`` is what the rows record as their mode when it differs from ``mode``."""
    from scripts.run_local import LocalCluster

    items = []
    qmodel = quorum_model_of(v)
    for cid in v["cases"]:
        case = cases_by_id[cid]
        task = task_for(art, case)
        items.append((base_row(v, case, label or mode, task["release"], real_diffs.get(cid), qmodel),
                      task))
    timeout = rebuilder_timeout(v, mode)
    warm = warmup_tasks(art, [cases_by_id[c] for c in v["cases"]], scratch) if v["warm_up"] else []
    announce_timeout = config.quorum_timeout() + 30.0
    t0 = time.monotonic()
    urls: dict = {}
    timing = {"cases": len(items), "rebuilder_timeout_s": timeout, "warm_up_projects": len(warm)}
    try:
        cluster = LocalCluster(env=variant_env(v, mode, lay, timeout, profile), port_offset="auto",
                               log_dir=lay.logs)
        with cluster:
            urls = dict(cluster.urls)
            timing["start_s"] = round(time.monotonic() - t0, 3)
            print("%s: cluster up at port offset %d, %d case(s), rebuilder timeout %gs%s"
                  % (v["id"], cluster.port_offset, len(items), timeout,
                     ", warming %d project(s)" % len(warm) if warm else ""), file=sys.stderr, flush=True)
            try:
                asyncio.run(drive_variant(urls, v, items, announce_timeout, warm, lay, timeout))
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as e:  # fault control refused, or a defect in the harness
                msg = "variant %s failed: %s: %s" % (v["id"], type(e).__name__, e)
                for row, _ in items:
                    if row["status"] == "error" and row["error"] is None:
                        row["error"] = msg
    except (KeyboardInterrupt, SystemExit):
        _finish(items, lay, v, urls, rows_out, done_only=True)
        raise
    except Exception as e:  # the cluster did not start
        msg = "cluster for %s did not start: %s: %s" % (v["id"], type(e).__name__, str(e)[:500])
        for row, _ in items:
            if row["error"] is None:
                row["error"] = msg
    timing["wall_s"] = round(time.monotonic() - t0, 3)
    _finish(items, lay, v, urls, rows_out)
    shutil.rmtree(lay.logs / "work" / v["id"], ignore_errors=True)
    return timing


def _finish(items, lay: Layout, v: dict, urls: dict, rows_out: list, done_only=False) -> None:
    calls = read_calls(lay.logs / "llm_calls.jsonl", v["id"])
    for row, task in items:
        if done_only and row["wall_s"] == 0.0:
            continue
        row["calls"] = calls.get(row["release"], [])
        failed = sorted({"%s/%s" % (c["role"], c["call_type"]) for c in row["calls"]
                         if c.get("status") == "error"})
        if row["status"] == "ok" and failed:
            # A model call that raised (a replay miss, the budget cap, a provider failure)
            # turns into a failed rebuilder upstream; the verdict is then not a measurement.
            row.update(status="error", error="model call(s) ended in error: %s" % ", ".join(failed))
        if row["status"] == "error" and row["error"] is None:
            row["error"] = "interrupted" if done_only else "not run"
        rows_out.append(_scrub(row, urls))


def write_rows(path: Path, rows: list[dict]) -> None:
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")


def read_rows(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip()]


# ---------------------------------------------------------------- main

def _print_summary(rows: list[dict], order: list[str], timing: dict, lay: Layout) -> None:
    print("%-14s %6s %5s %8s %6s %9s" % ("variant", "cases", "ok", "pending", "error", "wall_s"))
    tot = [0, 0, 0, 0]
    for vid in order:
        vr = [r for r in rows if r["variant"] == vid]
        c = [len(vr)] + [sum(r["status"] == s for r in vr) for s in ("ok", "pending", "error")]
        tot = [a + b for a, b in zip(tot, c)]
        print("%-14s %6d %5d %8d %6d %9.1f" % (vid, *c, timing.get(vid, {}).get("wall_s", 0.0)))
    print("%-14s %6d %5d %8d %6d %9.1f" % ("total", *tot, timing.get("_run_wall_s", 0.0)))
    print("runs:    %s" % lay.runs)
    print("results: %s" % (lay.results / "tables.md"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="eval.run_eval", description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", required=True, choices=MODES)
    ap.add_argument("--config", default=str(config.REPO_ROOT / "configs" / "eval.yaml"))
    ap.add_argument("--out", default="output/")
    ap.add_argument("--only", default=None, help="variant or configuration IDs, comma-separated")
    ap.add_argument("--limit", type=int, default=None, help="first N cases of each variant")
    a = ap.parse_args(argv)

    if a.mode in LIVE_MODES and os.environ.get("RQ_ALLOW_LIVE") != "1":
        print("run_eval: %s mode makes model-provider calls and is refused unless RQ_ALLOW_LIVE=1 "
              "is already set by a human; the harness never sets it." % a.mode, file=sys.stderr)
        return 2
    label = BATCH_FAKE if a.mode == "batch" and config.batch_fake() else a.mode
    try:
        lay = layout(a.out)
        check_layout(lay, label)
        cfg_path = Path(a.config).resolve()
        cfg = load_config(cfg_path)
        source = case_source(cfg)
        ensure_cases(source)
        art = source.artifacts
        cases = load_cases(cfg.get("cases_file"))
        cases_by_id = {c["case_id"]: c for c in cases}
        variants = select(flatten(cfg, resolve_case_sets(cfg, cases)), a.only, a.limit)
    except (ConfigError, ValueError, OSError, RuntimeError, yaml.YAMLError) as e:
        print("run_eval: %s" % e, file=sys.stderr)
        return 2

    from eval import metrics

    clear_previous(lay)
    run_info = {"mode": label, "config_file": display_path(cfg_path),
                "variants": [v["id"] for v in variants], "only": a.only, "limit": a.limit,
                "rebuilder_timeout_s": {v["id"]: rebuilder_timeout(v, a.mode) for v in variants},
                "warm_up": [v["id"] for v in variants if v["warm_up"]], "layout": lay.kind,
                "ensure": source.ensure, "artifacts": display_path(art),
                "compare_profile": source.profile}
    explaining = [v["id"] for v in variants if v["explain"]]
    if explaining:
        run_info["explain"] = explaining
    for k in POSTHOC_SWITCHES:
        on = [v["id"] for v in variants if v.get(k)]
        if on:
            run_info[k] = on
    (lay.logs / "run.json").write_text(json.dumps(run_info, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")
    needed = sorted({cid for v in variants for cid in v["cases"]})
    scratch = lay.logs / "work" / "_clean"
    real_diffs = {cid: len(case_evidence(art, cases_by_id[cid], scratch, source.profile,
                                         explain=False)["differences"])
                  for cid in needed}
    # An explain variant's count is made with the explanations on, as its agents compare.
    needed_explain = sorted({cid for v in variants if v["explain"] for cid in v["cases"]})
    real_diffs_explain = {cid: len(case_evidence(art, cases_by_id[cid], scratch, source.profile,
                                                 explain=True)["differences"])
                          for cid in needed_explain}

    timing: dict = {}
    t_run = time.monotonic()
    try:
        for v in variants:
            rows: list = []
            try:
                timing[v["id"]] = run_variant(v, cases_by_id, art, a.mode, lay,
                                              real_diffs_explain if v["explain"] else real_diffs,
                                              rows, scratch, source.profile, label=label)
            finally:
                write_rows(lay.runs, rows)
            c = {s: sum(r["status"] == s for r in rows) for s in ("ok", "pending", "error")}
            print("%s: %d cases, ok %d, pending %d, error %d, %.1f s"
                  % (v["id"], len(rows), c["ok"], c["pending"], c["error"],
                     timing[v["id"]]["wall_s"]), file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("run_eval: interrupted; the clusters are stopped and %s holds the finished cases"
              % lay.runs, file=sys.stderr)
        return 130
    timing["_run_wall_s"] = round(time.monotonic() - t_run, 3)
    shutil.rmtree(scratch, ignore_errors=True)
    try:
        (lay.logs / "work").rmdir()  # only if empty: every variant removes its own area
    except OSError:
        pass

    rows = read_rows(lay.runs)
    order = [v["id"] for v in variants]
    traces = metrics.trace_summaries(lay.logs, order)
    metrics.write_results(rows, lay.results, traces=traces, mode=label,
                          config_file=run_info["config_file"],
                          run_timing={"run_wall_s": timing["_run_wall_s"],
                                      "variants": {k: v for k, v in timing.items()
                                                   if not k.startswith("_")}})
    _print_summary(rows, order, timing, lay)
    return 1 if any(r["status"] == "error" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
