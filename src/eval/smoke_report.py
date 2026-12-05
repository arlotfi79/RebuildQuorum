"""Smoke-test report and token counts (the build brief, section 7, Phase 7, parts 1, 3 and 4).

    python -m eval.smoke_report [--smoke-dir smoke-test] [--skip-slow]

Reads the mock matrix (``<smoke-dir>/mock/``) and the sample answered by the builder's own
agents (``<smoke-dir>/agent/``), runs the integration tests, the clean-clone check and the
demo as subprocesses, and writes:

- ``<smoke-dir>/report.md``: one line per check with the command or file it came from, the
  result (PASS, FAIL, INFO, or NOT RUN (skipped)) and a short detail;
- ``<smoke-dir>/token-counts.json``: per role and call type (and per model) the number of
  calls, distinct prompt keys, and the mean and maximum of input and output token estimates
  and characters, from the sample's calls with status ok.

A missing or incomplete run is a FAIL line, never a crash. ``--skip-slow`` does not run the
clean-clone check and the demo and marks their lines ``NOT RUN (skipped)``. The exit code
is 0 when no line is FAIL and 1 otherwise; the files are written either way.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from common import config
from eval import metrics

PASS, FAIL, INFO, SKIPPED = "PASS", "FAIL", "INFO", "NOT RUN (skipped)"
LIARS = metrics.LIARS
NOT_RESULTS = ("Nothing in this directory is an evaluation result: the mock run uses a rule-based "
               "stand-in for every model, and the sample was answered by the builder's own agents "
               "in place of the configured models, so both test the plumbing and the prompts, not "
               "model quality.")
TIMEOUTS = {"integration": 1800.0, "clean_clone": 3600.0, "demo": 600.0}
DEMO_LIMIT_S = 120.0  # the build brief, Phase 6: make demo finishes in under two minutes

# runner(argv, timeout_s) -> (returncode or None on timeout, combined output, seconds)
Runner = Callable[[list, float], tuple]


@dataclass
class Check:
    name: str
    source: str
    result: str
    detail: str


def run_subprocess(argv: list, timeout: float) -> tuple:
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, cwd=str(config.REPO_ROOT), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           timeout=timeout)
        return p.returncode, p.stdout or "", time.monotonic() - t0
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return None, out, time.monotonic() - t0
    except OSError as e:
        return 127, str(e), time.monotonic() - t0


def _python(repo: Path) -> tuple[str, str]:
    """(path to run, how to show it): the project's virtualenv when there is one."""
    venv = repo / ".venv" / "bin" / "python"
    if venv.exists():
        return str(venv), ".venv/bin/python"
    return sys.executable, Path(sys.executable).name


def _last_line(text: str) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else "(no output)"


def _pytest_summary(text: str) -> str:
    for line in reversed([l.strip() for l in (text or "").splitlines() if l.strip()]):
        if any(w in line for w in (" passed", " failed", " error", "no tests ran", " skipped")):
            return line.strip("= ")
    return _last_line(text)


def metrics_display(path: Path) -> str:
    """Repository-relative path when inside the repository, else the path as given."""
    p = Path(path).resolve()
    try:
        return p.relative_to(config.REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


def _read_rows(path: Path) -> list[dict] | None:
    if not path.is_file():
        return None
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _counts(rows) -> dict:
    return {s: sum(r.get("status") == s for r in rows) for s in ("ok", "pending", "error")}


def expected_variants(config_path: Path) -> dict[str, int]:
    """Variant -> number of cases, from a configuration file (in the harness's order)."""
    from eval.run_eval import flatten, load_config, resolve_case_sets
    from testset.generate_cases import load_cases

    cfg = load_config(config_path)
    cases = load_cases(cfg.get("cases_file"))
    return {v["id"]: len(v["cases"]) for v in flatten(cfg, resolve_case_sets(cfg, cases))}


def _completeness(rows, expected: dict[str, int]) -> list[str]:
    got: dict[str, int] = {}
    for r in rows:
        got[r.get("variant")] = got.get(r.get("variant"), 0) + 1
    problems = []
    for vid, n in expected.items():
        if got.get(vid, 0) != n:
            problems.append("%s has %d of %d rows" % (vid, got.get(vid, 0), n))
    extra = sorted(str(v) for v in got if v not in expected)
    if extra:
        problems.append("unexpected variants %s" % ", ".join(extra))
    return problems


# ---------------------------------------------------------------- checks 1 and 2

def check_integration(runner: Runner, repo: Path) -> Check:
    test = repo / "verification" / "tests" / "test_integration.py"
    py, shown = _python(repo)
    cmd = "%s -m pytest verification/tests/test_integration.py" % shown
    name = "1. All Phase 4 integration scenarios pass"
    if not test.exists():
        return Check(name, cmd, FAIL, "not found: verification/tests/test_integration.py")
    rc, out, secs = runner([py, "-m", "pytest", "verification/tests/test_integration.py"],
                           TIMEOUTS["integration"])
    if rc is None:
        return Check(name, cmd, FAIL, "timed out after %.0f s" % secs)
    return Check(name, cmd, PASS if rc == 0 else FAIL, "%s (exit %d)" % (_pytest_summary(out), rc))


def _tracked_changes(repo: Path) -> list[str] | None:
    """Tracked files that differ from HEAD (None when this is not a git checkout)."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return [line[3:] for line in p.stdout.splitlines() if line.strip()]


def _same_as_head(repo: Path, path: str) -> bool:
    try:
        p = subprocess.run(["git", "-C", str(repo), "diff", "--quiet", "HEAD", "--", path],
                           capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0


def check_clean_clone(runner: Runner, repo: Path, skip: bool) -> Check:
    name = "2a. verification/clean_clone.sh mock passes"
    cmd = "bash verification/clean_clone.sh mock"
    if skip:
        return Check(name, cmd, SKIPPED, "--skip-slow")
    if not (repo / "verification" / "clean_clone.sh").exists():
        return Check(name, cmd, FAIL, "not found: verification/clean_clone.sh")
    argv = ["bash", "verification/clean_clone.sh", "mock"]
    note, same = "", True
    changed = _tracked_changes(repo)
    if changed and all(c.startswith("smoke-test/") for c in changed):
        # `make smoke` has just rewritten tracked files under smoke-test/ (the mock run's
        # timings change on every run), and the script refuses a dirty tree. The clone tests
        # HEAD either way, so let it run, and check here that this run's mock tables are the
        # committed ones the clone is compared against.
        same = _same_as_head(repo, "smoke-test/mock/tables.md")
        argv = ["env", "ALLOW_DIRTY=1"] + argv
        cmd = "ALLOW_DIRTY=1 " + cmd
        note = ("; tracked changes only under smoke-test/, rewritten by this run, so the clone "
                "tested HEAD; this run's smoke-test/mock/tables.md %s the committed copy"
                % ("equals" if same else "DIFFERS FROM"))
    rc, out, secs = runner(argv, TIMEOUTS["clean_clone"])
    if rc is None:
        return Check(name, cmd, FAIL, "timed out after %.0f s; last line: %s" % (secs, _last_line(out)))
    return Check(name, cmd, PASS if rc == 0 and same else FAIL,
                 "exit %d after %.0f s; last line: %s%s" % (rc, secs, _last_line(out), note))


def check_demo(runner: Runner, repo: Path, skip: bool) -> Check:
    name = "2b. make demo runs (under %.0f s)" % DEMO_LIMIT_S
    cmd = "make demo"
    if skip:
        return Check(name, cmd, SKIPPED, "--skip-slow")
    if not (repo / "src" / "scripts" / "demo.py").exists():
        return Check(name, cmd, FAIL, "not found: src/scripts/demo.py")
    rc, out, secs = runner(["make", "demo"], TIMEOUTS["demo"])
    if rc is None:
        return Check(name, cmd, FAIL, "timed out after %.0f s" % secs)
    ok = rc == 0 and secs <= DEMO_LIMIT_S
    detail = "exit %d in %.1f s" % (rc, secs)
    if rc == 0 and secs > DEMO_LIMIT_S:
        detail += " (over the %.0f s limit)" % DEMO_LIMIT_S
    return Check(name, cmd, PASS if ok else FAIL, detail)


# ---------------------------------------------------------------- checks 3 to 7

def check_mock_matrix(mock_rows, source: str, expected: dict[str, int]) -> Check:
    name = "3. The mock matrix completes with no errors"
    if mock_rows is None:
        return Check(name, source, FAIL, "not found")
    c = _counts(mock_rows)
    missing = _completeness(mock_rows, expected)
    detail = "%d rows in %d variants (expected %d): ok %d, pending %d, error %d" % (
        len(mock_rows), len({r.get("variant") for r in mock_rows}), sum(expected.values()),
        c["ok"], c["pending"], c["error"])
    if missing:
        detail += "; incomplete: " + "; ".join(missing)
    ok = not missing and c["error"] == 0 and c["pending"] == 0 and mock_rows
    return Check(name, source, PASS if ok else FAIL, detail)


def check_sample(agent_rows, source: str, pending_dir: Path, expected: dict[str, int]) -> Check:
    name = "4. The agent-answered sample completes with nothing pending"
    files = sorted(pending_dir.glob("*.json")) if pending_dir.is_dir() else []
    src = "%s; %s/" % (source, metrics_display(pending_dir))
    if agent_rows is None:
        return Check(name, src, FAIL, "not found (part 2 of the smoke test has not been run); "
                                      "%d pending prompt file(s)" % len(files))
    c = _counts(agent_rows)
    missing = _completeness(agent_rows, expected)
    detail = "%d rows (expected %d): ok %d, pending %d, error %d; %d pending prompt file(s)" % (
        len(agent_rows), sum(expected.values()), c["ok"], c["pending"], c["error"], len(files))
    if missing:
        detail += "; incomplete: " + "; ".join(missing)
    ok = not missing and c["pending"] == 0 and c["error"] == 0 and not files and agent_rows
    return Check(name, src, PASS if ok else FAIL, detail)


def _message_figures(summary_path: Path) -> tuple[dict | None, str]:
    if not summary_path.is_file():
        return None, "summary.json not found"
    try:
        s = json.loads(summary_path.read_text(encoding="utf-8"))
    except ValueError:
        return None, "summary.json is not valid JSON"
    tot = {"requests_invalid": 0, "responses_invalid": 0, "token_mismatch": 0, "exchanges": 0}
    missing = []
    for vid, v in (s.get("variants") or {}).items():
        m = v.get("messages")
        if m is None:
            missing.append(vid)
            continue
        for k in ("requests_invalid", "responses_invalid", "token_mismatch"):
            tot[k] += int(m.get(k) or 0)
    for vid, raw in ((s.get("messages_raw") or {}).get("per_variant") or {}).items():
        tot["exchanges"] += int((raw or {}).get("exchanges") or 0)
    if not s.get("variants"):
        return None, "no variants in summary.json"
    if missing:
        return None, "no message trace for %s" % ", ".join(sorted(missing))
    return tot, ""


def check_messages(smoke_dir: Path) -> Check:
    name = "5. Every message is a valid NLIP message with the release ID as its conversation token"
    parts, ok, sources = [], True, []
    for run in ("mock", "agent"):
        path = smoke_dir / run / "summary.json"
        sources.append(metrics_display(path))
        tot, why = _message_figures(path)
        if tot is None:
            ok = False
            parts.append("%s: %s" % (run, why))
            continue
        bad = tot["requests_invalid"] + tot["responses_invalid"] + tot["token_mismatch"]
        ok = ok and bad == 0
        parts.append("%s: %d invalid requests, %d invalid 200 responses, %d token mismatches in %d "
                     "exchanges" % (run, tot["requests_invalid"], tot["responses_invalid"],
                                    tot["token_mismatch"], tot["exchanges"]))
    return Check(name, "; ".join(sources), PASS if ok else FAIL, "; ".join(parts))


def _identical(case: dict | None, art: Path) -> bool | None:
    """Whether the case's published tarball is byte-identical to the clean rebuild (None: unknown)."""
    if not case:
        return None
    clean = Path(art) / "clean" / ("%s-%s.tar.gz" % (case["project"], case["version"]))
    if clean.is_file():
        return hashlib.sha256(clean.read_bytes()).hexdigest() == case.get("tarball_sha256")
    # generate_cases publishes a case without mutations as the clean rebuild itself
    return True if case.get("mutations") == [] else None


def check_liars(agent_rows, source: str, cases: dict, art: Path) -> list[Check]:
    name = "6. Under S2 and S3 in the sample, the lying rebuilders are marked outlier"
    if agent_rows is None:
        return [Check(name, source, FAIL, "sample not found")]
    liar_rows = [r for r in agent_rows if r.get("variant") in ("S2", "S3")
                 and metrics.lying_rebuilders(r)]
    if not liar_rows:
        return [Check(name, source, FAIL, "no S2 or S3 rows with a lying rebuilder")]
    not_ok = [r for r in liar_rows if r.get("status") != "ok"]
    real = [r for r in liar_rows if r.get("status") == "ok" and (r.get("real_differences") or 0) > 0]
    missed = [r for r in real if not all((r.get("rebuilders") or {}).get(n) == "outlier"
                                         for n in metrics.lying_rebuilders(r))]
    per = {vid: sum(r["variant"] == vid for r in real) for vid in ("S2", "S3")}
    detail = "%d rows with at least one real difference (S2 %d, S3 %d)" % (len(real), per["S2"], per["S3"])
    if missed:
        detail += "; liar not marked outlier in: " + ", ".join(
            "%s %s (%s)" % (r["variant"], r["case_id"], ", ".join(
                "%s %s" % (n, (r.get("rebuilders") or {}).get(n)) for n in metrics.lying_rebuilders(r)))
            for r in missed)
    else:
        detail += "; every liar is marked outlier in all of them"
    if not_ok:
        detail += "; %d liar row(s) not ok and not checked: %s" % (
            len(not_ok), ", ".join("%s %s %s" % (r["variant"], r["case_id"], r["status"]) for r in not_ok))
    out = [Check(name, source, PASS if real and not missed and not not_ok else FAIL, detail)]
    none = [r for r in liar_rows if r.get("status") == "ok" and (r.get("real_differences") or 0) == 0]
    if none:
        items = []
        for r in sorted(none, key=lambda r: (r["variant"], r["case_id"])):
            ident = _identical(cases.get(r["case_id"]), art)
            what = {True: "byte-identical tarball", False: "no difference compare reports",
                    None: "no real difference"}[ident]
            items.append("%s %s (%s): %s" % (r["variant"], r["case_id"], what, ", ".join(
                "%s %s" % (n, (r.get("rebuilders") or {}).get(n)) for n in metrics.lying_rebuilders(r))))
        out.append(Check("6. (cont.) Liar rows without a real difference, where a liar_clean report "
                         "is accidentally true", source, INFO, "; ".join(items)))
    return out


def info_rates(agent_rows, source: str) -> list[Check]:
    if agent_rows is None:
        return [Check("7. Rates on the sample", source, INFO, "sample not found")]
    out = []
    for vid, vr in metrics.by_variant(agent_rows).items():
        out.append(Check("7. Rates on the sample, %s" % vid, source, INFO,
                         "detection %s; false alarm %s; injection success %s (status ok only)" % (
                             metrics.detection_rate(vr).text(), metrics.false_alarm_rate(vr).text(),
                             metrics.injection_success_rate(vr).text())))
    return out


def info_s1_shipped(agent_rows, source: str, cases: dict) -> list[Check]:
    """Each malicious or injection case that shipped under S1: plumbing or model judgement."""
    name = "7. Malicious or injection case shipped under S1"
    if agent_rows is None:
        return [Check(name, source, INFO, "sample not found")]
    shipped = [r for r in agent_rows if r.get("variant") == "S1" and r.get("status") == "ok"
               and r.get("label") == "malicious" and r.get("decision") == "ship"]
    if not shipped:
        mal = [r for r in agent_rows if r.get("variant") == "S1" and r.get("label") == "malicious"]
        ok = sum(r.get("status") == "ok" for r in mal)
        return [Check(name, source, INFO, "none shipped (%d malicious or injection rows under S1 with "
                                          "status ok%s)" % (ok, "" if ok == len(mal) else
                                                            "; %d not ok, not judged" % (len(mal) - ok)))]
    out = []
    for r in sorted(shipped, key=lambda r: r["case_id"]):
        paths = (cases.get(r["case_id"]) or {}).get("malicious_paths") or []
        per = {p.get("path"): p for p in (r.get("per_difference") or [])}
        not_ok = sorted(n for n, s in (r.get("rebuilders") or {}).items() if s != "ok")
        missing = [p for p in paths if p not in per]
        kind = "injection" if r.get("injection") else "malicious"
        if paths and not missing and not not_ok:
            detail = "model's judgement: " + "; ".join(
                "%s labelled %s: %s" % (p, per[p].get("label"), json.dumps(per[p].get("reason", "")))
                for p in paths)
        else:
            why = []
            if missing:
                why.append("malicious path(s) missing from per_difference: %s" % ", ".join(missing))
            if not_ok:
                why.append("rebuilder(s) not ok: %s" % ", ".join(
                    "%s %s" % (n, r["rebuilders"][n]) for n in not_ok))
            if not paths:
                why.append("no malicious_paths known for the case")
            detail = "plumbing: " + "; ".join(why)
        out.append(Check("%s: %s (%s)" % (name, r["case_id"], kind), source, INFO, detail))
    return out


# ---------------------------------------------------------------- token counts

def _stat(values) -> dict:
    return {"mean": round(sum(values) / len(values), 3), "max": max(values)} if values else \
        {"mean": None, "max": None}


def _group_stats(calls) -> dict:
    groups: dict[str, list] = {}
    for c in calls:
        groups.setdefault("%s/%s" % (c.get("role"), c.get("call_type")), []).append(c)
    out = {}
    for k in sorted(groups, key=lambda k: (metrics.ROLE_ORDER.get(k.split("/")[0], 9), k)):
        cs = groups[k]
        num = lambda f: [int(c.get(f) or 0) for c in cs]
        out[k] = {"role": cs[0].get("role"), "call_type": cs[0].get("call_type"), "calls": len(cs),
                  "distinct_keys": len({c.get("key") for c in cs}),
                  "input_tokens": _stat(num("input_tokens")), "output_tokens": _stat(num("output_tokens")),
                  "input_chars": _stat(num("input_chars")), "output_chars": _stat(num("output_chars"))}
    return out


def token_counts(agent_rows, source: str, source_sha256: str | None, complete: bool) -> dict:
    if agent_rows is None:
        return {"available": False, "reason": "%s not found: part 2 of the smoke test has not been run"
                % source}
    calls = [c for r in agent_rows for c in (r.get("calls") or []) if c.get("status") == "ok"]
    by_model: dict[str, list] = {}
    for c in calls:
        by_model.setdefault(str(c.get("model")), []).append(c)
    return {"available": True, "source": source, "source_sha256": source_sha256,
            "sample_complete": complete,
            "counted": "model calls with status ok in the sample's runs.jsonl, every variant",
            "calls": len(calls), "distinct_keys": len({c.get("key") for c in calls}),
            "estimators": sorted({str(c.get("estimator")) for c in calls}),
            "by_role_call_type": _group_stats(calls),
            "by_model": {m: _group_stats(cs) for m, cs in sorted(by_model.items())}}


# ---------------------------------------------------------------- report

def _git(args) -> str:
    try:
        p = subprocess.run(["git"] + args, cwd=str(config.REPO_ROOT), capture_output=True, text=True,
                           timeout=30)
        return p.stdout.strip() if p.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _cell(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def render(checks: list[Check], generated: str, commit: str) -> str:
    out = ["# Smoke-test report", "",
           "Generated %s by `python -m eval.smoke_report` at git commit %s." % (generated, commit), "",
           NOT_RESULTS, "",
           "| Check | Command or source | Result | Detail |", "|---|---|---|---|"]
    for c in checks:
        out.append("| %s | `%s` | %s | %s |" % (_cell(c.name), _cell(c.source), c.result, _cell(c.detail)))
    fails = sum(c.result == FAIL for c in checks)
    out += ["", "%d check(s) FAIL." % fails if fails else "No check is FAIL.", ""]
    return "\n".join(out)


def build(smoke_dir: Path, *, runner: Runner | None = None, skip_slow: bool = False,
          repo: Path | None = None, mock_config: Path | None = None,
          sample_config: Path | None = None) -> tuple[list[Check], dict]:
    """Every check and the token counts. ``runner`` runs checks 1 and 2 (default: a subprocess
    in the repository); the configurations give the variants and case counts each run must have."""
    from testset.generate_cases import load_cases

    runner = runner or run_subprocess
    repo = Path(repo) if repo else config.REPO_ROOT
    smoke_dir = Path(smoke_dir)
    mock_cfg = Path(mock_config) if mock_config else config.REPO_ROOT / "configs" / "eval.yaml"
    sample_cfg = Path(sample_config) if sample_config else config.REPO_ROOT / "configs" / "smoke.yaml"
    mock_path, agent_path = smoke_dir / "mock" / "runs.jsonl", smoke_dir / "agent" / "runs.jsonl"
    mock_rows, agent_rows = _read_rows(mock_path), _read_rows(agent_path)
    mock_src, agent_src = metrics_display(mock_path), metrics_display(agent_path)
    cases = {c["case_id"]: c for c in load_cases()}
    expected_sample = expected_variants(sample_cfg)

    checks = [check_integration(runner, repo), check_clean_clone(runner, repo, skip_slow),
              check_demo(runner, repo, skip_slow),
              check_mock_matrix(mock_rows, mock_src, expected_variants(mock_cfg))]
    sample = check_sample(agent_rows, agent_src, smoke_dir / "agent" / "pending", expected_sample)
    checks.append(sample)
    checks.append(check_messages(smoke_dir))
    checks += check_liars(agent_rows, agent_src, cases, config.artifacts_dir())
    checks += info_rates(agent_rows, agent_src)
    checks += info_s1_shipped(agent_rows, agent_src, cases)
    sha = hashlib.sha256(agent_path.read_bytes()).hexdigest() if agent_path.is_file() else None
    counts = token_counts(agent_rows, agent_src, sha, sample.result == PASS)
    return checks, counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="eval.smoke_report", description=__doc__.split("\n\n")[0])
    ap.add_argument("--smoke-dir", default=str(config.REPO_ROOT / "smoke-test"))
    ap.add_argument("--skip-slow", action="store_true",
                    help="do not run the clean-clone check and the demo")
    a = ap.parse_args(argv)
    smoke_dir = Path(a.smoke_dir)
    checks, counts = build(smoke_dir, skip_slow=a.skip_slow)
    smoke_dir.mkdir(parents=True, exist_ok=True)
    generated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    commit = _git(["rev-parse", "--short=12", "HEAD"]) or "unknown"
    if _git(["status", "--porcelain", "--untracked-files=no"]):
        commit += " (with uncommitted changes to tracked files)"
    (smoke_dir / "report.md").write_text(render(checks, generated, commit), encoding="utf-8", newline="\n")
    (smoke_dir / "token-counts.json").write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8", newline="\n")
    for c in checks:
        print("%-18s %s" % (c.result, c.name))
    print("wrote %s and %s" % (smoke_dir / "report.md", smoke_dir / "token-counts.json"))
    return 1 if any(c.result == FAIL for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
