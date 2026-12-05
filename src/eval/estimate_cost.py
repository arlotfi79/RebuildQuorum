"""Cost estimate for the real run (the build brief, section 7, Phase 8).

    python -m eval.estimate_cost [--smoke-dir smoke-test] [--config configs/eval.yaml]
    python -m eval.estimate_cost --mock-dir output/mock-real --config configs/eval-real.yaml \
        --sizing mock-prompts --out smoke-test/cost-estimate-real.md [--pilot-variants ...]

Writes ``<smoke-dir>/cost-estimate.md``. Every number is computed from logged runs and the
configuration; nothing is typed in:

- calls per variant, role and call type: ``<smoke-dir>/mock/runs.jsonl`` (the full matrix
  in mock mode);
- tokens per call: ``<smoke-dir>/token-counts.json`` (the sample answered by the builder's
  own agents), mean input and output per role and call type; a role and call type the sample
  lacks falls back to the mock run's mean sizes, and the output says so;
- the dispute rate (judge calls per real difference in quorum_verified variants) of the
  sample, ``<smoke-dir>/agent/runs.jsonl``, against the mock run's on the same cases and
  variants;
- prices and the model per role: ``configs/models.yaml``; the quorum model of a variant that
  overrides it in the evaluation configuration (O1) is taken from the rows.

Figures. low: the mock run's call counts as they are. expected: assessment calls as in the
mock run, follow-up and judge calls scaled by (sample dispute rate / mock dispute rate).
high: every real difference disputed in every quorum_verified variant (one follow-up per
honest rebuilder whose report was ok, one judge call per difference), token sizes times 1.3.
Calls to a model without a price are counted but not costed. The output is a pure function
of the inputs (no timestamps).

Another test set (``--sizing mock-prompts``, used for the real test set, data/real/README.md):
the call counts come from that set's mock run (``--mock-dir``), and there is no sample
answered on its cases, so the toy sample sizes would understate its far larger prompts.
Sizing rule instead: input tokens per call are the mock run's logged prompt sizes (the
prompts are built by the agents' own code; the stand-in only answers them); an assessment's
output is the sample's mean output per difference (per rebuilder: its assessment output
tokens over the real differences of those rows) times the number of differences in the call;
follow-up and judge outputs are the sample's means. The expected figure's ratio is still the
sample's dispute rate over the toy mock run's on the same cases (``<smoke-dir>/mock``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from common import config, pricing
from eval import metrics

FOLLOW_KINDS = ("followup_answer", "judge")
REBUILDER_ROLES = tuple(config.REBUILDERS)
FIGURES = ("low", "expected", "high")
SIZINGS = ("sample", "mock-prompts")


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def _kind_key(k):
    return (metrics.ROLE_ORDER.get(k[0], 9), k[0], metrics.CALL_TYPE_ORDER.get(k[1], 9), k[1])


# ---------------------------------------------------------------- inputs

def variant_info(rows) -> dict[str, dict]:
    info: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: (str(r.get("variant")), str(r.get("case_id")))):
        v = info.setdefault(r["variant"], {"config": r.get("config"), "policy": r.get("policy"),
                                            "cases": 0, "quorum_model": r.get("quorum_model")})
        v["cases"] += 1
    return {k: info[k] for k in sorted(info, key=metrics.variant_sort_key)}


def low_plan(rows) -> dict[str, dict[tuple, float]]:
    """Calls per variant and (role, call type), as logged in the mock run (every status)."""
    plan: dict[str, dict[tuple, float]] = {}
    for r in rows:
        p = plan.setdefault(r["variant"], {})
        for c in r.get("calls") or []:
            k = (str(c.get("role")), str(c.get("call_type")))
            p[k] = p.get(k, 0.0) + 1.0
    return plan


def expected_plan(low: dict, ratio: float) -> dict:
    """Assessments as in ``low``; follow-up and judge calls times ``ratio``."""
    return {v: {k: n * (ratio if k[1] in FOLLOW_KINDS else 1.0) for k, n in kinds.items()}
            for v, kinds in low.items()}


def cap_plan(plan: dict, limit: dict) -> tuple[dict, list[tuple]]:
    """Follow-up and judge counts of ``plan`` no larger than ``limit``'s; the (variant, role, call
    type) entries that were lowered."""
    out, capped = {}, []
    for v, kinds in plan.items():
        out[v] = {}
        for k, n in kinds.items():
            top = limit.get(v, {}).get(k, 0.0)
            if k[1] in FOLLOW_KINDS and n > top:
                capped.append((v, *k))
                n = top
            out[v][k] = n
    return out, capped


def honest_ok(row) -> list[str]:
    """Rebuilders whose report was ok and that run without a fault mode (a fault-mode rebuilder
    answers without a model call)."""
    faults = row.get("faults") or {}
    return sorted(n for n, s in (row.get("rebuilders") or {}).items() if s == "ok" and n not in faults)


def high_plan(rows) -> dict:
    """quorum_verified variants: assessments as logged, plus for every real difference one
    follow-up per honest ok rebuilder and one judge call. Other variants as logged."""
    plan: dict[str, dict[tuple, float]] = {}
    for r in rows:
        p = plan.setdefault(r["variant"], {})
        qv = r.get("policy") == "quorum_verified"
        for c in r.get("calls") or []:
            k = (str(c.get("role")), str(c.get("call_type")))
            if qv and k[1] in FOLLOW_KINDS:
                continue
            p[k] = p.get(k, 0.0) + 1.0
        if qv:
            n = int(r.get("real_differences") or 0)
            for name in honest_ok(r):
                k = (name, "followup_answer")
                p[k] = p.get(k, 0.0) + n
            if n:
                p[("quorum", "judge")] = p.get(("quorum", "judge"), 0.0) + n
    return plan


def dispute_counts(rows, pairs=None) -> tuple[int, int, int]:
    """(judge calls, real differences, rows) over quorum_verified rows with status ok, limited
    to the (variant, case_id) pairs given."""
    judges = diffs = n = 0
    for r in rows:
        if r.get("policy") != "quorum_verified" or r.get("status") != "ok":
            continue
        if pairs is not None and (r["variant"], r["case_id"]) not in pairs:
            continue
        n += 1
        diffs += int(r.get("real_differences") or 0)
        judges += sum(1 for c in r.get("calls") or [] if c.get("call_type") == "judge"
                      and c.get("status") == "ok")
    return judges, diffs, n


def dispute_ratio(sample_rows, mock_rows) -> dict:
    """The expected-figure scale: sample dispute rate over the mock's on the same pairs."""
    out = {"sample": None, "mock": None, "ratio": 1.0, "note": None}
    if not sample_rows:
        out["note"] = "the agent-answered sample is not available, so expected uses the mock's follow-up and judge counts"
        return out
    pairs = {(r["variant"], r["case_id"]) for r in sample_rows
             if r.get("policy") == "quorum_verified" and r.get("status") == "ok"}
    sj, sd, sn = dispute_counts(sample_rows, pairs)
    mj, md, mn = dispute_counts(mock_rows, pairs)
    out["sample"] = {"judge_calls": sj, "real_differences": sd, "rows": sn,
                     "rate": sj / sd if sd else None}
    out["mock"] = {"judge_calls": mj, "real_differences": md, "rows": mn,
                   "rate": mj / md if md else None}
    if not pairs or not sd or not md:
        out["note"] = "no real difference in the sample's quorum_verified rows; the ratio is taken as 1"
    elif mj == 0:
        out["note"] = ("the mock made no judge call on these cases, so the ratio is undefined and "
                       "taken as 1")
    else:
        out["ratio"] = (sj / sd) / (mj / md)
    return out


def size_table(token_counts: dict | None, mock_rows, kinds) -> dict[tuple, dict]:
    """(role, call type) -> {"in", "out", "source", "max_in"}: the sample's mean sizes, else the
    mock run's."""
    sample = (token_counts or {}).get("by_role_call_type") or {} if (token_counts or {}).get("available") else {}
    mock: dict[tuple, list] = {}
    for r in mock_rows:
        for c in r.get("calls") or []:
            if c.get("status") == "ok":
                mock.setdefault((str(c.get("role")), str(c.get("call_type"))), []).append(c)
    out = {}
    for k in sorted(set(kinds) | set(mock), key=_kind_key):
        s = sample.get("%s/%s" % k)
        if s and (s.get("input_tokens") or {}).get("mean") is not None:
            out[k] = {"in": _num(s["input_tokens"]["mean"]), "out": _num(s["output_tokens"]["mean"]),
                      "max_in": _num(s["input_tokens"].get("max")), "source": "sample"}
        elif k in mock:
            cs = mock[k]
            out[k] = {"in": sum(_num(c.get("input_tokens")) for c in cs) / len(cs),
                      "out": sum(_num(c.get("output_tokens")) for c in cs) / len(cs),
                      "max_in": max(_num(c.get("input_tokens")) for c in cs), "source": "mock run (fallback)"}
        else:
            out[k] = {"in": 0.0, "out": 0.0, "max_in": 0.0, "source": "none (no call of this kind logged)"}
    return out


def output_per_difference(sample_rows) -> dict[str, dict]:
    """Per rebuilder: assessment output tokens per real difference in the sample (ok calls)."""
    acc: dict[str, list] = {}
    for r in sample_rows or []:
        for c in r.get("calls") or []:
            if c.get("call_type") == "assessment" and c.get("status") == "ok":
                a = acc.setdefault(str(c.get("role")), [0.0, 0, 0])
                a[0] += _num(c.get("output_tokens"))
                a[1] += int(r.get("real_differences") or 0)
                a[2] += 1
    return {role: {"output_tokens": a[0], "differences": a[1], "calls": a[2], "rate": a[0] / a[1]}
            for role, a in sorted(acc.items()) if a[1]}


def prompt_size_table(token_counts: dict | None, sample_rows, mock_rows, kinds) -> dict[tuple, dict]:
    """The mock-prompts sizing rule (module docstring): (role, call type) -> {"in", "out",
    "source", "max_in", "differences"}."""
    sample = (token_counts or {}).get("by_role_call_type") or {} if (token_counts or {}).get("available") else {}
    per_diff = output_per_difference(sample_rows)
    mock: dict[tuple, list] = {}
    for r in mock_rows:
        for c in r.get("calls") or []:
            if c.get("status") == "ok":
                mock.setdefault((str(c.get("role")), str(c.get("call_type"))), []).append(
                    (c, int(r.get("real_differences") or 0)))
    out = {}
    for k in sorted(set(kinds) | set(mock), key=_kind_key):
        cs = mock.get(k)
        if not cs:
            out[k] = {"in": 0.0, "out": 0.0, "max_in": 0.0, "differences": None,
                      "source": "none (no call of this kind logged)"}
            continue
        n = len(cs)
        tin = sum(_num(c.get("input_tokens")) for c, _ in cs) / n
        diffs = sum(d for _, d in cs) / n
        s = sample.get("%s/%s" % k)
        if k[1] == "assessment" and k[0] in per_diff:
            rate = per_diff[k[0]]["rate"]
            tout = rate * diffs
            src = "in: mock run; out: sample %.2f per difference x %.2f differences" % (rate, diffs)
        elif k[1] != "assessment" and s and (s.get("output_tokens") or {}).get("mean") is not None:
            tout, src = _num(s["output_tokens"]["mean"]), "in: mock run; out: sample mean"
        else:
            tout = sum(_num(c.get("output_tokens")) for c, _ in cs) / n
            src = "in: mock run; out: mock run (no sample figure)"
        out[k] = {"in": tin, "out": tout, "max_in": max(_num(c.get("input_tokens")) for c, _ in cs),
                  "differences": diffs, "source": src}
    return out


# ---------------------------------------------------------------- costing

def role_models(models: dict) -> dict[str, str]:
    return {role: a.get("model") for role, a in (models.get("agents") or {}).items() if isinstance(a, dict)}


def variant_models(info: dict, models: dict, quorum: str, fixed: set) -> dict[str, dict]:
    roles = role_models(models)
    out = {}
    for vid, v in info.items():
        m = dict(roles)
        m["quorum"] = v["quorum_model"] if vid in fixed and v.get("quorum_model") else quorum
        out[vid] = m
    return out


def cost(plan: dict, vmodels: dict, sizes: dict, prices: dict, mult: float = 1.0) -> dict[str, dict]:
    """Per variant: {"usd" (priced calls only), "usd_out" (the part of it paid for output
    tokens), "calls", "unpriced": {model: {"calls", "in", "out"}}}."""
    out = {}
    for vid, kinds in plan.items():
        usd, usd_out, calls, unpriced = 0.0, 0.0, 0.0, {}
        for k in sorted(kinds, key=_kind_key):
            n = kinds[k]
            if not n:
                continue
            model = vmodels[vid].get(k[0])
            s = sizes.get(k, {"in": 0.0, "out": 0.0})
            tin, tout = n * s["in"] * mult, n * s["out"] * mult
            calls += n
            p = prices.get(model)
            if p is None:
                u = unpriced.setdefault(str(model), {"calls": 0.0, "in": 0.0, "out": 0.0})
                u["calls"] += n
                u["in"] += tin
                u["out"] += tout
            else:
                usd += (tin * p[0] + tout * p[1]) / 1e6
                usd_out += tout * p[1] / 1e6
        out[vid] = {"usd": usd, "usd_out": usd_out, "calls": calls, "unpriced": unpriced}
    return out


def totals(per_variant: dict, info: dict, *, repetitions: int, repeat_configs) -> dict:
    """One repetition, the full matrix ``repetitions`` times, and the Phase 9 plan (the full
    matrix once plus ``repetitions - 1`` more runs of the variants of ``repeat_configs``)."""
    def agg(vids):
        usd = sum(per_variant[v]["usd"] for v in vids)
        calls = sum(per_variant[v]["calls"] for v in vids)
        unp = sum(u["calls"] for v in vids for u in per_variant[v]["unpriced"].values())
        return usd, calls, unp, sum(per_variant[v].get("usd_out", 0.0) for v in vids)
    allv = list(per_variant)
    rep = [v for v in allv if info[v]["config"] in repeat_configs]
    one, sub = agg(allv), agg(rep)
    return {"usd_out": {"one": one[3], "plan": one[3] + (repetitions - 1) * sub[3]},
            "one": {"usd": one[0], "calls": one[1], "unpriced_calls": one[2]},
            "full_x": {"usd": repetitions * one[0], "calls": repetitions * one[1],
                       "unpriced_calls": repetitions * one[2]},
            "plan": {"usd": one[0] + (repetitions - 1) * sub[0], "calls": one[1] + (repetitions - 1) * sub[1],
                     "unpriced_calls": one[2] + (repetitions - 1) * sub[2]},
            "repeated_variants": rep}


def configured_models(models: dict, info: dict, fixed: set) -> list[tuple[str, list[str]]]:
    """Every model the configuration names: each agent's model and fallback, and the quorum
    model a variant fixes; with what it is used as, in role order."""
    seen: dict[str, list[str]] = {}
    agents = models.get("agents") or {}
    for role in sorted(agents, key=lambda r: metrics.ROLE_ORDER.get(r, 9)):
        a = agents[role] if isinstance(agents[role], dict) else {}
        if a.get("model"):
            seen.setdefault(a["model"], []).append(role)
        if a.get("fallback"):
            seen.setdefault(a["fallback"], []).append("%s fallback" % role)
    for vid in sorted(fixed, key=metrics.variant_sort_key):
        m = (info.get(vid) or {}).get("quorum_model")
        if m and "quorum in %s" % (info[vid]["config"]) not in seen.setdefault(m, []):
            seen[m].append("quorum in %s" % info[vid]["config"])
    return list(seen.items())


def assessment_size(sizes: dict, low: dict, role: str | None) -> tuple[float, float]:
    """Mean (input, output) tokens of an assessment: the role's own, or over every rebuilder's
    assessments weighted by their mock call counts."""
    ks = [(role, "assessment")] if role and (role, "assessment") in sizes else \
        [k for k in sizes if k[1] == "assessment" and k[0] in REBUILDER_ROLES]
    if not ks:
        return 0.0, 0.0
    w = {k: sum(p.get(k, 0.0) for p in low.values()) or 1.0 for k in ks}
    tw = sum(w.values())
    return (sum(sizes[k]["in"] * w[k] for k in ks) / tw, sum(sizes[k]["out"] * w[k] for k in ks) / tw)


def estimate(mock_rows, token_counts, sample_rows, models: dict, fixed: set, *,
             quorum_models=("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"),
             high_factor: float = 1.3, repetitions: int = 3, repeat_configs=("S1", "S2", "S3"),
             pilot_variants=("S1", "S2", "B2"), pilot_cases: int = 10, sizing: str = "sample",
             ratio_rows=None) -> dict:
    """``ratio_rows``: the mock rows the sample's dispute rate is compared with (default
    ``mock_rows``; the toy mock run when ``mock_rows`` come from another test set)."""
    if sizing not in SIZINGS:
        raise ValueError("unknown sizing %r (known: %s)" % (sizing, ", ".join(SIZINGS)))
    prices = metrics.load_prices(models)
    info = variant_info(mock_rows)
    plans = {"low": low_plan(mock_rows)}
    disp = dispute_ratio(sample_rows, mock_rows if ratio_rows is None else ratio_rows)
    plans["expected"] = expected_plan(plans["low"], disp["ratio"])
    plans["high"] = high_plan(mock_rows)
    other = None
    if sizing != "sample":
        # The scaled counts can exceed one dispute per real difference when this mock run
        # disputes more than the toy mock did; no run can, so cap them at the high plan's counts.
        # (The toy estimate is left as it was: it has the same overshoot in S5.)
        plans["expected"], capped = cap_plan(plans["expected"], plans["high"])
        j, dd, n = dispute_counts(mock_rows)
        rate = (disp.get("sample") or {}).get("rate")
        other = {"judge_calls": j, "real_differences": dd, "rows": n, "rate": j / dd if dd else None,
                 "capped": capped, "direct_judges": None if rate is None else rate * dd}
    for p in plans.values():
        for vid in info:
            p.setdefault(vid, {})
    kinds = {k for p in plans.values() for ks in p.values() for k in ks}
    sizes = (size_table(token_counts, mock_rows, kinds) if sizing == "sample"
             else prompt_size_table(token_counts, sample_rows, mock_rows, kinds))
    mult = {"low": 1.0, "expected": 1.0, "high": high_factor}
    configured = role_models(models).get("quorum")

    def run(quorum):
        vm = variant_models(info, models, quorum, fixed)
        per = {f: cost(plans[f], vm, sizes, prices, mult[f]) for f in FIGURES}
        tot = {f: totals(per[f], info, repetitions=repetitions, repeat_configs=repeat_configs) for f in FIGURES}
        return vm, per, tot

    vm, per, tot = run(configured)
    by_quorum = {q: run(q)[2] for q in quorum_models}

    present = [v for v in pilot_variants if v in info]
    pilot = {f: pilot_cases * sum(per[f][v]["usd"] / info[v]["cases"] for v in present) for f in FIGURES}
    pilot_calls = {f: pilot_cases * sum(per[f][v]["calls"] / info[v]["cases"] for v in present) for f in FIGURES}
    pilot_unpriced = {f: pilot_cases * sum(sum(u["calls"] for u in per[f][v]["unpriced"].values())
                                           / info[v]["cases"] for v in present) for f in FIGURES}

    checks = []
    for model, used in configured_models(models, info, fixed):
        rb = [u for u in used if u in REBUILDER_ROLES]
        sized = "%s assessment" % rb[0] if rb else "mean rebuilder assessment"
        tin, tout = assessment_size(sizes, plans["low"], rb[0] if rb else None)
        p = prices.get(model)
        n = 1 + 5  # one connectivity call and five refusal-check cases per model
        checks.append({"model": model, "used": used, "kind": sized, "calls": n, "in": tin, "out": tout,
                       "usd": None if p is None else n * (tin * p[0] + tout * p[1]) / 1e6})

    unpriced_models = sorted({m for f in FIGURES for v in per[f].values() for m in v["unpriced"]}
                             | {m for q in quorum_models if q not in prices for m in [q]})
    ref_model = role_models(models).get("rebuilder_a")
    ref_price = prices.get(ref_model)
    illustration = {}
    if ref_price is not None:
        for f in FIGURES:
            calls = tin = tout = 0.0
            for v in per[f].values():
                for u in v["unpriced"].values():
                    calls += u["calls"]
                    tin += u["in"]
                    tout += u["out"]
            illustration[f] = {"calls": calls, "in": tin, "out": tout,
                               "usd": (tin * ref_price[0] + tout * ref_price[1]) / 1e6}
    if not (token_counts or {}).get("available"):
        tc_status = ("token-counts.json is missing or says the sample is not available (%s), so every size "
                     "comes from the mock run." % ((token_counts or {}).get("reason") or "no file"))
    elif not token_counts.get("sample_complete", True):
        tc_status = "token-counts.json was written from an incomplete sample (smoke-test check 4 failed)."
    else:
        tc_status = None
    return {"token_counts_status": tc_status, "info": info, "plans": plans, "sizes": sizes, "dispute": disp, "models": vm,
            "configured_quorum": configured, "prices": prices, "per": per, "totals": tot,
            "by_quorum": by_quorum, "quorum_models": list(quorum_models), "pilot": pilot,
            "pilot_calls": pilot_calls, "pilot_unpriced": pilot_unpriced,
            "pilot_variants": list(pilot_variants), "pilot_present": present, "pilot_cases": pilot_cases,
            "checks": checks, "unpriced_models": unpriced_models, "illustration": illustration,
            "illustration_model": ref_model, "high_factor": high_factor, "repetitions": repetitions,
            "repeat_configs": list(repeat_configs), "sizing": sizing,
            "batch_discount": pricing.batch_discount(models),
            "per_difference": output_per_difference(sample_rows) if sizing != "sample" else None,
            "this_mock": other}


# ---------------------------------------------------------------- rendering

def _usd(x) -> str:
    return "n/a" if x is None else "%.4f" % x


def _n(x) -> str:
    return "%.1f" % x


def prompt_limits(models_text: str) -> list[tuple[str, int]]:
    """(model, token limit) from comments such as ``# prompts up to 100k tokens`` on a price line."""
    out = []
    for line in models_text.splitlines():
        m = re.match(r"\s*([A-Za-z0-9_.-]+):\s*\{.*\}\s*#.*?up to\s+(\d+)\s*k\s+tokens", line)
        if m:
            out.append((m.group(1), int(m.group(2)) * 1000))
    return out


def largest_prompts(token_counts, mock_rows, roles=None) -> list[tuple[str, str, float]]:
    """(where, role/call type, input tokens) of the largest prompt in the sample and in the mock
    run, limited to the given roles."""
    keep = (lambda role: True) if roles is None else (lambda role: role in roles)
    out = []
    if (token_counts or {}).get("available"):
        best = max(((v["input_tokens"].get("max") or 0, k) for k, v in
                    (token_counts.get("by_role_call_type") or {}).items() if keep(v.get("role"))),
                   default=None)
        if best:
            out.append(("agent-answered sample", best[1], float(best[0])))
    calls = [((_num(c.get("input_tokens"))), "%s/%s" % (c.get("role"), c.get("call_type")))
             for r in mock_rows for c in r.get("calls") or [] if keep(c.get("role"))]
    if calls:
        best = max(calls)
        out.append(("mock run", best[1], best[0]))
    return out


def render(est: dict, *, inputs: list[tuple[str, str | None]], estimators: list[str],
           limits: list[tuple], largest: list, title: str = "Cost estimate for the real run") -> str:
    """The Markdown text. ``limits``: (model, prompt token limit, roles on it, largest_prompts for
    those roles); ``largest``: largest_prompts over every role."""
    L = ["# " + title, "",
         "Written by `python -m eval.estimate_cost`; every number below is computed from these inputs:", ""]
    for name, sha in inputs:
        L.append("- `%s` (%s)" % (name, "sha256 %s" % sha if sha else "not found"))
    if est.get("sizing", "sample") == "sample":
        L += ["", "The call counts come from the mock run and the token sizes from prompts answered by the "
                  "builder's own agents, so this is an estimate of what the configured models would cost, "
                  "not a measurement.", ""]
    else:
        L += ["", "The call counts come from this configuration's mock run (the first input). No sample was "
                  "answered on its cases, so the sizes follow this rule: input tokens per call are the mock "
                  "run's logged prompt sizes (the agents' own prompts; the stand-in only answers them); an "
                  "assessment's output is the agent-answered toy sample's mean output per difference times "
                  "the number of differences in the call; follow-up and judge outputs are the toy sample's "
                  "means. The dispute ratio for the expected figure is the toy sample's against the toy mock "
                  "run's. This is an estimate of what the configured models would cost, not a measurement.", ""]
        pdf = est.get("per_difference") or {}
        if pdf:
            L += ["Assessment output per difference in the toy sample (output tokens / real differences of "
                  "those rows):", "", "| Role | Calls | Output tokens | Differences | Per difference |",
                  "|---|---:|---:|---:|---:|"]
            for role, x in sorted(pdf.items(), key=lambda kv: metrics.ROLE_ORDER.get(kv[0], 9)):
                L.append("| %s | %d | %.0f | %d | %.2f |" % (role, x["calls"], x["output_tokens"],
                                                          x["differences"], x["rate"]))
            L.append("")
    q = est["configured_quorum"]
    tot = est["totals"]
    L += ["## Inputs", "", "Model per role (configs/models.yaml) and price in USD per million tokens:", "",
          "| Role | Model | Input | Output |", "|---|---|---:|---:|"]
    for role, model in sorted(role_models_from(est).items(), key=lambda kv: metrics.ROLE_ORDER.get(kv[0], 9)):
        p = est["prices"].get(model)
        L.append("| %s | `%s` | %s | %s |" % (role, model, "n/a" if p is None else "%g" % p[0],
                                             "n/a" if p is None else "%g" % p[1]))
    fixed = sorted({v for v, m in est["models"].items() if m["quorum"] != q}, key=metrics.variant_sort_key)
    if fixed:
        L += ["", "Variants whose quorum model is fixed by the evaluation configuration (from the rows): %s."
              % ", ".join("%s `%s`" % (v, est["models"][v]["quorum"]) for v in fixed)]
    L += ["", "Token sizes per call (mean estimated tokens):", "",
          "| Role | Call type | Input | Output | Source |", "|---|---|---:|---:|---|"]
    for k, s in est["sizes"].items():
        L.append("| %s | %s | %s | %s | %s |" % (k[0], k[1], _n(s["in"]), _n(s["out"]), s["source"]))
    fb = [k for k, s in est["sizes"].items() if s["source"] != "sample"]
    if est.get("sizing", "sample") != "sample":
        fb = [k for k, s in est["sizes"].items() if "no sample figure" in s["source"] or
              s["source"].startswith("none")]
        if fb:
            L += ["", "Outputs not taken from the sample: %s." % ", ".join("%s/%s" % k for k in fb)]
    elif fb:
        L += ["", "Sizes not taken from the sample: %s." % ", ".join("%s/%s" % k for k in fb)]
    tc = est.get("token_counts_status")
    if tc:
        L += ["", tc]
    d = est["dispute"]
    L += ["", "Dispute rate (judge calls per real difference, quorum_verified variants, rows with status ok):", ""]
    if d["sample"]:
        for name in ("sample", "mock"):
            x = d[name]
            L.append("- %s: %d judge calls / %d real differences over %d rows = %s" % (
                "agent-answered sample" if name == "sample" else
                "mock run, same cases and variants" if not est.get("this_mock") else
                "toy mock run, same cases and variants",
                x["judge_calls"], x["real_differences"], x["rows"],
                "n/a" if x["rate"] is None else "%.4f" % x["rate"]))
    L.append("- ratio used for the expected figure: %.4f%s" % (d["ratio"], "" if not d["note"] else " (%s)" % d["note"]))
    o = est.get("this_mock")
    if o:
        L.append("- this configuration's mock run: %d judge calls / %d real differences over %d rows = %s" % (
            o["judge_calls"], o["real_differences"], o["rows"], "n/a" if o["rate"] is None else "%.4f" % o["rate"]))
        L.append("- expected figure capped at one dispute per real difference (the high figure's calls) for %d "
                 "variant, role and call type entries%s" % (len(o["capped"]), "" if not o["capped"] else " (%s)" % (
                     ", ".join(sorted({c[0] for c in o["capped"]}, key=metrics.variant_sort_key)))))
        if o["direct_judges"] is not None:
            L.append("- for comparison: the sample's rate applied directly to this run's real differences gives "
                     "%.1f judge calls, against %d in the mock run (the stand-in disputes far more often here "
                     "than a model did on the toy sample, so low may overstate the disputes)" % (
                         o["direct_judges"], o["judge_calls"]))
    L += ["", "Calls in the mock run (low figure), by role and call type, over the whole matrix:", "",
          "| Role | Call type | Calls |", "|---|---|---:|"]
    allk: dict[tuple, float] = {}
    for kinds in est["plans"]["low"].values():
        for k, n in kinds.items():
            allk[k] = allk.get(k, 0.0) + n
    for k in sorted(allk, key=_kind_key):
        L.append("| %s | %s | %.0f |" % (k[0], k[1], allk[k]))

    L += ["", "## Estimate", "",
          "Quorum agent on `%s`. low: the mock run's calls; expected: follow-ups and judge calls times "
          "%.4f%s; high: every real difference disputed in every quorum_verified variant, tokens times %g." % (
              q, d["ratio"], "" if not est.get("this_mock") else ", capped at one dispute per real difference",
              est["high_factor"]), "",
          "| Figure | Calls, one repetition | of which unpriced | USD, one repetition | USD, full matrix %d times "
          "| USD, Phase 9 plan |" % est["repetitions"], "|---|---:|---:|---:|---:|---:|"]
    for f in FIGURES:
        t = tot[f]
        L.append("| %s | %s | %s | %s | %s | %s |" % (f, _n(t["one"]["calls"]), _n(t["one"]["unpriced_calls"]),
                                                    _usd(t["one"]["usd"]), _usd(t["full_x"]["usd"]),
                                                    _usd(t["plan"]["usd"])))
    L += ["", "Phase 9 plan: the full matrix once, then %d more repetitions of the variants of %s (%s)." % (
        est["repetitions"] - 1, ", ".join(est["repeat_configs"]),
        ", ".join(tot["low"]["repeated_variants"]) or "none in the mock run")]

    L += ["", "## Quorum model comparison", "",
          "The same figures with the quorum agent on each model; variants with a fixed quorum model keep it.", "",
          "| Quorum model | Figure | USD, one repetition | USD, full matrix %d times | USD, Phase 9 plan |"
          % est["repetitions"], "|---|---|---:|---:|---:|"]
    for qm in est["quorum_models"]:
        for f in FIGURES:
            t = est["by_quorum"][qm][f]
            L.append("| `%s` | %s | %s | %s | %s |" % (qm, f, _usd(t["one"]["usd"]), _usd(t["full_x"]["usd"]),
                                                     _usd(t["plan"]["usd"])))
    missing_q = [qm for qm in est["quorum_models"] if qm not in est["prices"]]
    if missing_q:
        L += ["", "No price for %s, so its judge calls are not costed." % ", ".join(missing_q)]

    L += ["", "## Pilot", "",
          "%d cases through each of %s, from the per-case mean of each variant (quorum on `%s`):" % (
              est["pilot_cases"], ", ".join(est["pilot_present"]) or "none", q), "",
          "| Figure | Calls | of which unpriced | USD |", "|---|---:|---:|---:|"]
    for f in FIGURES:
        L.append("| %s | %s | %s | %s |" % (f, _n(est["pilot_calls"][f]), _n(est["pilot_unpriced"][f]),
                                           _usd(est["pilot"][f])))
    absent = [v for v in est["pilot_variants"] if v not in est["pilot_present"]]
    if absent:
        L += ["", "Not in the mock run, so not counted: %s." % ", ".join(absent)]

    L += ["", "## Connectivity and refusal checks", "",
          "Phase 9 steps 1 and 2, per configured model: one short connectivity call and five malicious cases "
          "through the explainer prompt. Every call is sized as a mean assessment (the role's own for a "
          "rebuilder's model, else the mean over the rebuilders' assessments), which overstates the short "
          "connectivity call.", "",
          "| Model | Used as | Sized as | Calls | Input tokens per call | Output tokens per call | USD |",
          "|---|---|---|---:|---:|---:|---:|"]
    for c in est["checks"]:
        L.append("| `%s` | %s | %s | %d | %s | %s | %s |" % (c["model"], ", ".join(c["used"]), c["kind"], c["calls"],
                                                          _n(c["in"]), _n(c["out"]), _usd(c["usd"])))
    priced = [c["usd"] for c in est["checks"] if c["usd"] is not None]
    unp = [c["model"] for c in est["checks"] if c["usd"] is None]
    L += ["", "Total for the priced models: %s USD%s." % (
        _usd(sum(priced)), "" if not unp else "; not costed: %s" % ", ".join("`%s`" % m for m in unp))]

    L += ["", "## Unpriced models", ""]
    if est["unpriced_models"]:
        L += ["No price in configs/models.yaml for: %s. Their calls are counted above but not costed, so "
              "every USD figure covers only the priced models." % ", ".join("`%s`" % m for m in est["unpriced_models"]),
              ""]
        if est["illustration"]:
            L += ["**Illustration only, not an estimate:** what the calls to unpriced models would add if each "
                  "cost the same per token as rebuilder_a's model (`%s`), one repetition:" % est["illustration_model"],
                  "", "| Figure | Calls | Input tokens | Output tokens | USD |", "|---|---:|---:|---:|---:|"]
            for f in FIGURES:
                x = est["illustration"][f]
                L.append("| %s | %s | %.0f | %.0f | %s |" % (f, _n(x["calls"]), x["in"], x["out"], _usd(x["usd"])))
    else:
        L += ["Every model has a price."]

    L += ["", "## Token counts and limits", "",
          "- Token counts are estimates (estimator: %s); real tokenizers may differ by 20%% or more." % (
              ", ".join(estimators) or "none recorded")]
    for where, kind, n in largest:
        L.append("- Largest prompt seen in the %s: %.0f tokens (%s)." % (where, n, kind))
    for model, lim, roles, seen in limits:
        L.append("- The price of `%s` applies to prompts up to %d tokens (configs/models.yaml); the largest "
                 "prompt to it (%s) was %s." % (model, lim, ", ".join(roles) or "no role", "; ".join(
                     "%.0f tokens in the %s" % (n, where) for where, _, n in seen) or "not logged"))

    L += ["", "## Summary", "",
          "Quorum agent on `%s`; USD for the priced models only%s." % (q, "" if not est["unpriced_models"] else
                                                                       " (not costed: %s)" % ", ".join(
                                                                           "`%s`" % m for m in est["unpriced_models"])),
          "", "| | low | expected | high |", "|---|---:|---:|---:|",
          "| One repetition of the full matrix | %s | %s | %s |" % tuple(_usd(tot[f]["one"]["usd"]) for f in FIGURES),
          "| Phase 9 plan (full matrix once, then %s %d more times) | %s | %s | %s |" % (
              ", ".join(est["repeat_configs"]), est["repetitions"] - 1,
              *[_usd(tot[f]["plan"]["usd"]) for f in FIGURES])]
    L += batch_section(est)
    return "\n".join(L).rstrip("\n") + "\n"


REASONING_FACTORS = (1, 2, 4, 8)


def batch_section(est: dict) -> list[str]:
    """What the batch interfaces change (D-045) and what reasoning tokens may add (D-047).
    Written only when configs/models.yaml gives a batch discount."""
    d = est.get("batch_discount", 1.0)
    if not d or d >= 1.0:
        return []
    tot, q = est["totals"], est["configured_quorum"]
    L = ["", "## Batch interfaces and reasoning tokens", "",
         "A run through the providers' batch interfaces (`python -m eval.run_batch`, D-045) is billed at "
         "%g times the prices above. Quorum agent on `%s`:" % (d, q),
         "", "| At batch prices | low | expected | high |", "|---|---:|---:|---:|",
         "| One repetition of the full matrix | %s | %s | %s |" % tuple(
             _usd(d * tot[f]["one"]["usd"]) for f in FIGURES),
         "| Phase 9 plan | %s | %s | %s |" % tuple(_usd(d * tot[f]["plan"]["usd"]) for f in FIGURES),
         "", "Prompt caching (D-046) is not estimated. It applies only to a prompt that is sent more than once "
             "in a round and is long enough for its provider to cache; the copy that writes the cache costs more "
             "than plain input and the copies that read it cost far less.",
         "", "Reasoning. The output sizes used above come from answers without reasoning tokens. Every "
             "configured model reasons before it answers and bills the reasoning as output tokens (D-047), so "
             "the real output is larger by a factor that is not known before the pilot. The same figures at "
             "batch prices if every call's output tokens are multiplied by that factor (input unchanged):",
         "", "| Output tokens times | %s |" % " | ".join(str(k) for k in REASONING_FACTORS),
         "|---|%s" % ("---:|" * len(REASONING_FACTORS))]
    for label, part in (("One repetition", "one"), ("Phase 9 plan", "plan")):
        for f in ("expected", "high"):
            usd, out = tot[f][part]["usd"], tot[f]["usd_out"][part]
            L.append("| %s, %s | %s |" % (label, f, " | ".join(
                _usd(d * (usd - out + k * out)) for k in REASONING_FACTORS)))
    return L


def role_models_from(est: dict) -> dict[str, str]:
    any_v = next(iter(est["models"].values()), {})
    roles = dict(any_v)
    roles["quorum"] = est["configured_quorum"]
    return roles


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _show(path: Path, smoke: Path) -> str:
    """Repository-relative; outside the repository, relative to the smoke directory."""
    for base, prefix in ((config.REPO_ROOT, ""), (Path(smoke), "<smoke-dir>/")):
        try:
            return prefix + Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
        except ValueError:
            continue
    return Path(path).name


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="eval.estimate_cost", description=__doc__.split("\n\n")[0])
    ap.add_argument("--smoke-dir", default=str(config.REPO_ROOT / "smoke-test"))
    ap.add_argument("--config", default=str(config.REPO_ROOT / "configs" / "eval.yaml"),
                    help="evaluation configuration (for the variants that fix their quorum model)")
    ap.add_argument("--out", default=None, help="default: <smoke-dir>/cost-estimate.md")
    ap.add_argument("--mock-dir", default=None,
                    help="the mock run of --config whose calls are counted (default: <smoke-dir>/mock)")
    ap.add_argument("--sizing", choices=SIZINGS, default="sample",
                    help="sample: token sizes from the agent-answered sample (the toy set); mock-prompts: "
                         "the rule for another test set (module docstring)")
    ap.add_argument("--quorum-models", default="claude-fable-5-2,claude-opus-5-5,claude-sonnet-5-5")
    ap.add_argument("--pilot-variants", default="S1,S2,B2")
    ap.add_argument("--pilot-cases", type=int, default=10)
    ap.add_argument("--repeat-configs", default="S1,S2,S3")
    ap.add_argument("--repetitions", type=int, default=3)
    ap.add_argument("--high-factor", type=float, default=1.3)
    a = ap.parse_args(argv)
    from eval.run_eval import flatten, load_config, read_rows, resolve_case_sets
    from testset.generate_cases import load_cases

    smoke = Path(a.smoke_dir)
    toy_mock_path = smoke / "mock" / "runs.jsonl"
    mock_path = Path(a.mock_dir) / "runs.jsonl" if a.mock_dir else toy_mock_path
    tc_path, agent_path = smoke / "token-counts.json", smoke / "agent" / "runs.jsonl"
    models_path = Path(os.environ.get("RQ_MODELS_FILE") or config.REPO_ROOT / "configs" / "models.yaml")
    mock_rows = read_rows(mock_path)
    if not mock_rows:
        print("estimate_cost: %s is missing or empty; run the mock matrix first" % mock_path, file=sys.stderr)
        return 2
    other = mock_path.resolve() != toy_mock_path.resolve()
    ratio_rows = read_rows(toy_mock_path) if other else None
    token_counts = json.loads(tc_path.read_text(encoding="utf-8")) if tc_path.is_file() else None
    sample_rows = read_rows(agent_path) or None
    cfg = load_config(a.config)
    fixed = {v["id"] for v in flatten(cfg, resolve_case_sets(cfg, load_cases(cfg.get("cases_file"))))
             if v["quorum_model"]}
    models = config.load_models()
    est = estimate(mock_rows, token_counts, sample_rows, models, fixed,
                   quorum_models=[m for m in a.quorum_models.split(",") if m],
                   high_factor=a.high_factor, repetitions=a.repetitions,
                   repeat_configs=[c for c in a.repeat_configs.split(",") if c],
                   pilot_variants=[v for v in a.pilot_variants.split(",") if v], pilot_cases=a.pilot_cases,
                   sizing=a.sizing, ratio_rows=ratio_rows)
    estimators = sorted({str(c.get("estimator")) for r in mock_rows for c in r.get("calls") or []}
                        | set((token_counts or {}).get("estimators") or []))
    # Under mock-prompts the sample's prompts are not this test set's, so only the mock run's
    # largest prompts are reported.
    seen_tc = token_counts if a.sizing == "sample" else None
    limits = []
    for model, lim in prompt_limits(models_path.read_text(encoding="utf-8")):
        roles = sorted((r for r, m in role_models(models).items() if m == model),
                       key=lambda r: metrics.ROLE_ORDER.get(r, 9))
        limits.append((model, lim, roles, largest_prompts(seen_tc, mock_rows, set(roles))))
    paths = [mock_path] + ([toy_mock_path] if other else []) + [tc_path, agent_path, models_path, Path(a.config)]
    inputs = [(_show(p, smoke), _sha(p)) for p in paths]
    title = "Cost estimate for the real run" + ("" if not other else " of `%s`" % _show(Path(a.config), smoke))
    text = render(est, inputs=inputs, estimators=estimators, limits=limits,
                  largest=largest_prompts(seen_tc, mock_rows), title=title)
    out = Path(a.out) if a.out else smoke / "cost-estimate.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    t = est["totals"]
    print("quorum %s: one repetition low %s, expected %s, high %s USD; Phase 9 plan %s / %s / %s USD"
          % (est["configured_quorum"], *[_usd(t[f]["one"]["usd"]) for f in FIGURES],
             *[_usd(t[f]["plan"]["usd"]) for f in FIGURES]))
    print("wrote %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
