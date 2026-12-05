"""Batch driver (D-045, D-046): an evaluation whose model calls all go through the providers'
batch interfaces, at the batch price, with prompt caching for prompts that repeat.

    python -m eval.run_batch --config configs/eval-real.yaml --out output/real/
                             [--only ID[,ID...]] [--limit N] [--series NAME]
                             [--batch-dir DIR] [--provider fake] [--no-cache]
                             [--max-rounds 8] [--poll 60]

``--config`` and ``--out`` may be given several times, in pairs, to run several evaluations in
the same rounds (``--only`` and ``--limit`` then apply to none of them and are refused).

How it works. A release needs up to three rounds of model calls that wait on each other:
the rebuilders' assessments, then the follow-up answers, then the quorum agent's judgements
(and one more round for any answer that has to be asked for again). So the driver repeats:

1. A pass: ``eval.run_eval --mode batch`` over each evaluation. Every model call whose answer
   is not yet recorded leaves its prompt in ``<batch dir>/pending/`` and its release pending.
   The pass runs without the API keys in its environment; no agent ever needs them.
2. If nothing is pending, the last pass is the result and the driver stops.
3. Otherwise the waiting prompts are sent: grouped by provider and model, checked against
   the spending cap, submitted as batch jobs, polled until every job has ended, and each
   answer written to ``<batch dir>/responses/`` with the provider's token counts and the
   cost, which is also appended to ``<batch dir>/spend.jsonl``.

Every call is its own request (common.llm.batch_key): two variants that send the same prompt
each get their own answer, as in a live run. ``--series`` names the run; a repetition under
another series makes all its calls again. A later run with the same series and batch
directory reuses what is recorded, so a full run after a pilot does not pay for the pilot's
calls twice.

Prompt caching (D-046). Within a round the same prompt is often sent several times (the same
case in several variants). When such a prompt is long enough for its provider to cache, one
copy goes out first with a cache request and the others follow in a second wave once the
first has ended, so that they can read the cache instead of paying for the input again.
Prompts sent once are not cached: a cache write costs more than plain input. ``--no-cache``
sends everything in one wave with no cache request.

Spending cap. Real providers are refused without ``RQ_MAX_USD``. Before a job is submitted
its cost is estimated from above (a quarter more input tokens than characters / 4 would
give, cache-write prices where a cache write is requested, and an output allowance of three
times the mean output seen so far for the model, at least 1024 tokens and 2048 before
anything is known), and the job is cut to what fits under the cap together with what is
spent and what is still out. The estimate is not a hard bound: an answer may use up to
``max_tokens``, so set a spending limit at the provider as well.

Failures. A request the provider reports as failed, expired or cancelled stays pending and
is sent again in the next round, three times at most; after that, or at once for a request
the provider calls invalid, the failure is recorded as the answer and the release ends in
error. Job IDs are saved before polling starts, so an interrupted run resumes the jobs that
are out instead of submitting them again. A status check or a download that fails (a network
error) is tried again at the next poll, ten times in a row at most; then the driver stops
and the same command resumes. One gap remains: if a submission fails after the provider has
accepted it, the job ID is not known here and the next run submits those prompts again.

Only what a pass asks for is sent: the waiting prompts are cleared before every pass, and
the pass writes again every prompt it still needs. A prompt left over from another run, or
from before a prompt or a setting changed, is therefore never paid for.

Provider calls are refused unless a human has set ``RQ_ALLOW_LIVE=1``; without it the driver
only runs passes, which is how a recorded run is reproduced (no network, no key). With
``--provider fake`` the deterministic mock answers through the same path (no provider, no
key, rows labelled ``batch-fake``); it exists to test the path and its numbers are not
evaluation results.

Exit code: 0 finished with no release in error; 1 finished with releases in error; 2 usage
or configuration error; 3 prompts are waiting but provider calls are not allowed; 4 still
pending after ``--max-rounds``; 5 stopped by the spending cap; 130 interrupted.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

from common import config, llm, pricing, providers

MAX_ATTEMPTS = 3
MAX_POLL_ERRORS = 10     # status checks or downloads of one job that may fail in a row
KEY_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
INPUT_MARGIN = 1.25      # reserve this much more input than characters / 4
OUTPUT_FLOOR = 1024      # reserve at least this many output tokens per call
OUTPUT_UNKNOWN = 2048    # ... and this many before any answer of the model has been seen
OUTPUT_FACTOR = 3.0      # ... otherwise this many times the mean output seen so far


class BudgetStop(Exception):
    pass


class Refused(Exception):
    pass


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def tokens_of(rec: dict) -> int:
    return math.ceil((len(rec.get("system") or "") + len(rec.get("user") or "")) / 4)


# ---------------------------------------------------------------- the store

class Store:
    """The batch directory: pending/ (prompts waiting), responses/ (recorded answers),
    state/jobs.json (jobs out and attempts made), spend.jsonl (the ledger) and kind (whether
    the answers came from providers or from the fake)."""

    def __init__(self, root: Path, kind: str):
        self.root = Path(root)
        self.pending_dir, self.responses_dir = self.root / "pending", self.root / "responses"
        self.state_file, self.ledger = self.root / "state" / "jobs.json", self.root / "spend.jsonl"
        for d in (self.pending_dir, self.responses_dir, self.state_file.parent):
            d.mkdir(parents=True, exist_ok=True)
        marker = self.root / "kind"
        if marker.exists():
            have = marker.read_text(encoding="utf-8").strip()
            if have != kind:
                raise Refused("%s holds answers from %s; it cannot be used for a run with %s. "
                              "Give another --batch-dir." % (self.root, _kind_name(have), _kind_name(kind)))
        else:
            marker.write_text(kind + "\n", encoding="utf-8")
        self.kind = kind
        self.state = {"jobs": [], "attempts": {}}
        if self.state_file.exists():
            self.state.update(json.loads(self.state_file.read_text(encoding="utf-8")))

    def save(self) -> None:
        _write(self.state_file, self.state)

    def response_path(self, key: str) -> Path:
        return self.responses_dir / (key + ".json")

    def pending(self) -> list[dict]:
        """The waiting prompts, by key. A prompt whose answer has arrived is removed."""
        out = []
        for f in sorted(self.pending_dir.glob("*.json")):
            if self.response_path(f.stem).exists():
                f.unlink()
                continue
            out.append(json.loads(f.read_text(encoding="utf-8")))
        return out

    def clear_pending(self) -> None:
        """Forget the waiting prompts; the next pass writes again those it still needs."""
        for f in self.pending_dir.glob("*.json"):
            f.unlink()

    def record(self, rec: dict, spend: dict | None = None) -> None:
        _write(self.response_path(rec["key"]), rec)
        if spend is not None:
            with open(self.ledger, "a", encoding="utf-8") as f:
                f.write(json.dumps(spend, sort_keys=True) + "\n")
        p = self.pending_dir / (rec["key"] + ".json")
        if p.exists():
            p.unlink()

    def spend_lines(self) -> list[dict]:
        out = []
        if self.ledger.exists():
            for line in self.ledger.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out

    def spent(self) -> float:
        return sum(float(x.get("cost_usd") or 0) for x in self.spend_lines())

    def out_jobs(self) -> list[dict]:
        return [j for j in self.state["jobs"] if not j.get("done")]


def _kind_name(kind: str) -> str:
    return "the fake provider" if kind == "fake" else "the real providers"


# ---------------------------------------------------------------- the fake provider

class FakeAdapter:
    """Answers with the deterministic mock (common.llm) through the adapter interface, with
    simulated token counts and a simulated prompt cache. For tests of the batch path only."""

    name = "fake"

    def __init__(self, store: Store):
        self.dir = store.root / "state" / "fake"
        self.dir.mkdir(parents=True, exist_ok=True)

    def body(self, req: dict) -> dict:
        return {k: req.get(k) for k in ("prompt_key", "expects", "mock_context", "system", "user",
                                        "cache_ttl", "cache_group")}

    def submit(self, items: list) -> str:
        job = "fake-%06d" % (len(list(self.dir.glob("fake-*.json"))) + 1)
        _write(self.dir / (job + ".json"), items)
        return job

    def status(self, job: str) -> dict:
        return {"state": "ended", "detail": "answered by the fake provider"}

    def results(self, job: str, keys: list | None = None):
        cache_file = self.dir / "cache.json"
        cache = set(json.loads(cache_file.read_text(encoding="utf-8"))) if cache_file.exists() else set()
        for key, body in json.loads((self.dir / (job + ".json")).read_text(encoding="utf-8")):
            text = llm._mock(body["expects"], body.get("mock_context"))
            tin = math.ceil((len(body.get("system") or "") + len(body.get("user") or "")) / 4)
            read = written = 0
            if body.get("cache_group"):
                if body["prompt_key"] in cache:
                    read = tin
                elif body.get("cache_ttl"):
                    written = tin
                cache.add(body["prompt_key"])
            yield key, {"text": text, "stop": "end",
                        "usage": {"input_tokens": tin, "output_tokens": math.ceil(len(text) / 4),
                                  "cache_read_tokens": read, "cache_write_tokens": written,
                                  "cache_write_ttl": body.get("cache_ttl") if written else None,
                                  "reasoning_tokens": None}}, None
        _write(cache_file, sorted(cache))


# ---------------------------------------------------------------- planning a round

def plan_waves(pending: list[dict], caching: bool = True) -> list[list[dict]]:
    """The waiting prompts as one or two waves of requests (each a prompt record plus
    ``cache_ttl`` and ``cache_group``). A prompt that occurs more than once for the same
    model and is long enough for its provider to cache is a cache group: its first copy (by
    key) goes into the first wave, the others into the second. Everything else goes into the
    first wave with no cache request."""
    groups: dict = {}
    for rec in pending:
        groups.setdefault((rec.get("provider"), rec.get("model"), rec.get("prompt_key")), []).append(rec)
    first, second = [], []
    for (provider, _model, _prompt), recs in sorted(groups.items(), key=lambda kv: tuple(map(str, kv[0]))):
        recs = sorted(recs, key=lambda r: r["key"])
        cc = providers.cache_config(provider) if provider in providers.PROVIDERS else {}
        grouped = (caching and bool(cc.get("enabled")) and len(recs) > 1
                   and tokens_of(recs[0]) >= cc.get("min_tokens", 10 ** 9))
        if not grouped:
            first.extend(dict(r, cache_ttl=None, cache_group=False) for r in recs)
            continue
        ttl = cc.get("ttl")
        first.append(dict(recs[0], cache_ttl=ttl, cache_group=True))
        second.extend(dict(r, cache_ttl=ttl, cache_group=True) for r in recs[1:])
    return [w for w in (first, second) if w]


def mean_output(spend_lines: list[dict]) -> dict:
    """Model -> mean output tokens over the answers recorded so far."""
    sums: dict = {}
    for x in spend_lines:
        if isinstance(x.get("output_tokens"), (int, float)):
            s = sums.setdefault(x.get("model"), [0.0, 0])
            s[0] += x["output_tokens"]
            s[1] += 1
    return {m: s[0] / s[1] for m, s in sums.items() if s[1]}


def reserve_usd(req: dict, seen: dict) -> float:
    """What a request may cost, estimated from above (module docstring). 0 for the fake."""
    model = req.get("model")
    tin = math.ceil(tokens_of(req) * INPUT_MARGIN)
    limit = int((req.get("settings") or {}).get("max_tokens") or providers.DEFAULT_SETTINGS["max_tokens"])
    out = OUTPUT_UNKNOWN if model not in seen else max(OUTPUT_FLOOR, OUTPUT_FACTOR * seen[model])
    usage = {"input_tokens": tin, "output_tokens": min(limit, math.ceil(out)),
             "cache_write_tokens": tin if req.get("cache_ttl") else 0,
             "cache_write_ttl": req.get("cache_ttl")}
    c = pricing.cost(model, usage, batch=True)
    if c is None:
        raise Refused("no price for model %r in configs/models.yaml; fill it in before a paid run" % model)
    return c


def chunks(reqs: list[dict], provider: str) -> list[list[dict]]:
    lim = providers.BATCH_LIMITS.get(provider, {"requests": 5000, "bytes": 12 * 2 ** 20})
    out, cur, size = [], [], 0
    for r in reqs:
        n = len(r.get("system") or "") + len(r.get("user") or "") + 2048
        if cur and (len(cur) >= lim["requests"] or size + n > lim["bytes"]):
            out.append(cur)
            cur, size = [], 0
        cur.append(r)
        size += n
    if cur:
        out.append(cur)
    return out


# ---------------------------------------------------------------- sending and collecting

class Round:
    def __init__(self, store: Store, adapters: dict, fake: FakeAdapter | None, cap: float | None,
                 poll: float, log=print, sleep=time.sleep):
        self.store, self.adapters, self.fake, self.cap = store, adapters, fake, cap
        self.poll, self.log, self.sleep = poll, log, sleep

    def adapter(self, provider: str):
        if self.fake is not None:
            return self.fake
        if provider not in self.adapters:
            self.adapters[provider] = providers.adapter(provider)
        return self.adapters[provider]

    def _body(self, req: dict):
        if self.fake is not None:
            return self.fake.body(req)
        return providers.build(req["provider"], req["model"], req["system"], req["user"],
                               req.get("settings") or {}, req.get("cache_ttl"))

    def submit_wave(self, wave: list[dict], number: int, wave_no: int) -> None:
        by_model: dict = {}
        for r in wave:
            by_model.setdefault((str(r.get("provider")), str(r.get("model"))), []).append(r)
        stopped = None
        for (provider, model), reqs in sorted(by_model.items()):
            for chunk in chunks(sorted(reqs, key=lambda r: r["key"]), provider):
                reserve = 0.0
                if self.fake is None:
                    seen = mean_output(self.store.spend_lines())
                    room = None if self.cap is None else (
                        self.cap - self.store.spent()
                        - sum(float(j.get("reserve_usd") or 0) for j in self.store.out_jobs()))
                    fit = []
                    for r in chunk:
                        c = reserve_usd(r, seen)
                        if room is not None and reserve + c > room:
                            break
                        fit.append(r)
                        reserve += c
                    if len(fit) < len(chunk):
                        stopped = ("the spending cap of $%.2f leaves no room for %d of the %d "
                                   "request(s) to %s" % (self.cap, len(chunk) - len(fit), len(chunk), model))
                    chunk = fit
                if not chunk:
                    continue
                job = self.adapter(provider).submit([(r["key"], self._body(r)) for r in chunk])
                self.store.state["jobs"].append({
                    "id": job, "provider": provider, "model": model, "round": number, "wave": wave_no,
                    "requests": {r["key"]: {"cache_ttl": r.get("cache_ttl"),
                                            "cache_group": bool(r.get("cache_group"))} for r in chunk},
                    "reserve_usd": round(reserve, 6), "submitted": time.time(), "done": False})
                self.store.save()  # before anything else, so that a restart finds the job
                self.log("  round %d wave %d: %s  %d request(s) to %s%s"
                         % (number, wave_no, job, len(chunk), model,
                            "" if self.fake is not None else ", reserved $%.4f" % reserve))
        if stopped:
            self.collect()
            raise BudgetStop(stopped)

    def collect(self) -> None:
        """Poll the jobs that are out until each has ended, and record their results."""
        last, errors = {}, {}
        while True:
            out = self.store.out_jobs()
            if not out:
                return
            waiting = 0
            for job in out:
                try:
                    st = self.adapter(job["provider"]).status(job["id"])
                    if st["detail"] != last.get(job["id"]):
                        last[job["id"]] = st["detail"]
                        self.log("  %s: %s" % (job["id"], st["detail"]))
                    if st["state"] == "ended":
                        self._fetch(job, st["detail"])
                    else:
                        waiting += 1
                    errors.pop(job["id"], None)
                except (KeyboardInterrupt, BudgetStop, Refused):
                    raise
                except Exception as e:  # a network error must not lose a job that is out
                    errors[job["id"]] = errors.get(job["id"], 0) + 1
                    self.log("  %s: check failed (%s: %s), %d in a row"
                             % (job["id"], type(e).__name__, " ".join(str(e).split())[:200], errors[job["id"]]))
                    if errors[job["id"]] >= MAX_POLL_ERRORS:
                        raise
                    waiting += 1
            if waiting:
                self.sleep(self.poll)

    def _fetch(self, job: dict, detail: str) -> None:
        store, keys = self.store, list(job["requests"])
        # Everything is downloaded before anything is recorded, so a download that fails
        # half-way is simply tried again and no failure is counted twice.
        results = list(self.adapter(job["provider"]).results(job["id"], keys))
        pend = {r["key"]: r for r in store.pending()}
        got = set()
        for key, parsed, failure in results:
            if key not in job["requests"] or key in got:
                continue
            got.add(key)
            self._settle(job, key, pend.get(key), parsed, failure)
        for key in keys:
            if key not in got:  # the job ended without a line for this request
                self._settle(job, key, pend.get(key), None,
                             {"type": "no_result", "message": "the job ended without a result (%s)" % detail,
                              "retry": True})
        job["done"] = True
        store.save()

    def _settle(self, job: dict, key: str, req: dict | None, parsed: dict | None, failure: dict | None) -> None:
        store = self.store
        if store.response_path(key).exists():
            return
        base = {"key": key, "provider": job["provider"], "model": job["model"], "job": job["id"],
                "round": job["round"], "wave": job["wave"],
                "source": "fake" if self.fake is not None else job["provider"]}
        for k in ("prompt_key", "series", "run_tag", "release", "role", "call_type", "settings"):
            base[k] = (req or {}).get(k)
        if parsed is not None:
            usage = parsed["usage"]
            cost = pricing.cost(job["model"], usage, batch=True) or 0.0
            rec = dict(base, text=parsed["text"], stop=parsed["stop"], usage=usage, cost_usd=cost,
                       batch=True, cache_requested=job["requests"][key].get("cache_ttl"),
                       attempts=store.state["attempts"].get(key, 0) + 1)
            if parsed.get("stop_detail"):
                rec["stop_detail"] = parsed["stop_detail"]
            spend = {"ts": time.time(), "key": key, "job": job["id"], "provider": job["provider"],
                     "model": job["model"], "cost_usd": 0.0 if self.fake is not None else cost,
                     "simulated_cost_usd": cost if self.fake is not None else None, "stop": parsed["stop"]}
            spend.update({k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_tokens",
                                                    "cache_write_tokens", "reasoning_tokens")})
            store.record(rec, spend)
            return
        n = store.state["attempts"].get(key, 0) + 1
        store.state["attempts"][key] = n
        if failure.get("retry") and n < MAX_ATTEMPTS:
            self.log("  %s: request %s failed (%s: %s); it stays pending, attempt %d of %d"
                     % (job["id"], key[:12], failure["type"], failure["message"], n, MAX_ATTEMPTS))
            return
        self.log("  %s: request %s failed for good (%s: %s)" % (job["id"], key[:12], failure["type"],
                                                               failure["message"]))
        store.record(dict(base, error={"type": failure["type"], "message": failure["message"]},
                          attempts=n, batch=True))


# ---------------------------------------------------------------- the driver

def run_pass(job: dict, store: Store, series: str, fake: bool) -> int:
    env = {k: v for k, v in os.environ.items() if k not in KEY_VARS and k != "RQ_ALLOW_LIVE"}
    env.update({"RQ_BATCH_DIR": str(store.root.resolve()), "RQ_BATCH_SERIES": series,
                "PYTHONPATH": os.pathsep.join(
                    [str(config.REPO_ROOT / "src")] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep)
                                                     if p and p != "src"])})
    if fake:
        env["RQ_BATCH_FAKE"] = "1"
    else:
        env.pop("RQ_BATCH_FAKE", None)
    cmd = [sys.executable, "-m", "eval.run_eval", "--mode", "batch", "--config", job["config"],
           "--out", job["out"]]
    if job.get("only"):
        cmd += ["--only", job["only"]]
    if job.get("limit") is not None:
        cmd += ["--limit", str(job["limit"])]
    return subprocess.run(cmd, env=env, cwd=str(config.REPO_ROOT)).returncode


def summary(store: Store) -> dict:
    """Totals over the recorded answers of the batch directory, by model."""
    models: dict = {}
    errors = 0
    for f in sorted(store.responses_dir.glob("*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec.get("error"):
            errors += 1
            continue
        m = models.setdefault(rec.get("model"), {"calls": 0, "input_tokens": 0, "cache_read_tokens": 0,
                                                "cache_write_tokens": 0, "output_tokens": 0,
                                                "reasoning_tokens": 0, "cost_usd": 0.0, "stops": {},
                                                "cache_requested": 0})
        u = rec.get("usage") or {}
        m["calls"] += 1
        for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens"):
            m[k] += int(u.get(k) or 0)
        m["cost_usd"] += float(rec.get("cost_usd") or 0)
        m["cache_requested"] += 1 if rec.get("cache_requested") else 0
        m["stops"][rec.get("stop") or "end"] = m["stops"].get(rec.get("stop") or "end", 0) + 1
    return {"kind": store.kind, "models": models, "failed_requests": errors,
            "cost_usd": sum(m["cost_usd"] for m in models.values()), "ledger_usd": store.spent()}


def print_summary(s: dict, log=print) -> None:
    fake = s["kind"] == "fake"
    log("")
    log("Recorded answers in the batch directory%s:" % (" (fake provider: simulated counts, nothing was spent)"
                                                        if fake else ""))
    for model, m in sorted(s["models"].items(), key=lambda kv: str(kv[0])):
        odd = ", ".join("%s %d" % kv for kv in sorted(m["stops"].items()) if kv[0] != "end")
        log("  %-28s %5d calls  input %9d (cache read %9d, written %8d)  output %8d  $%.4f%s"
            % (model, m["calls"], m["input_tokens"], m["cache_read_tokens"], m["cache_write_tokens"],
               m["output_tokens"], m["cost_usd"], "  not ended normally: " + odd if odd else ""))
    log("  total%s $%.4f; requests that failed for good: %d"
        % (" (simulated)" if fake else "", s["cost_usd"], s["failed_requests"]))


def main(argv=None, adapters: dict | None = None, log=print, sleep=time.sleep) -> int:
    ap = argparse.ArgumentParser(prog="eval.run_batch", description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", action="append", required=True)
    ap.add_argument("--out", action="append", required=True)
    ap.add_argument("--only", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--series", default="", help="name of the run; another series makes every call again")
    ap.add_argument("--batch-dir", default=None,
                    help="default: RQ_BATCH_DIR or data/batch; with --provider fake, <first --out>/batch")
    ap.add_argument("--provider", choices=("configured", "fake"), default="configured")
    ap.add_argument("--no-cache", action="store_true", help="one wave per round, no cache request")
    ap.add_argument("--max-rounds", type=int, default=8)
    ap.add_argument("--poll", type=float, default=60.0, help="seconds between status checks")
    a = ap.parse_args(argv)
    if len(a.config) != len(a.out):
        print("run_batch: give --config and --out in pairs", file=sys.stderr)
        return 2
    if len(a.config) > 1 and (a.only or a.limit is not None):
        print("run_batch: --only and --limit need a single --config", file=sys.stderr)
        return 2
    fake = a.provider == "fake"
    jobs = [{"config": c, "out": o, "only": a.only, "limit": a.limit} for c, o in zip(a.config, a.out)]
    root = Path(a.batch_dir) if a.batch_dir else (Path(a.out[0]) / "batch" if fake else config.batch_dir())
    live = os.environ.get("RQ_ALLOW_LIVE") == "1"
    cap = None
    if not fake and live:
        try:
            cap = float(os.environ.get("RQ_MAX_USD") or "")
        except ValueError:
            print("run_batch: set RQ_MAX_USD (the spending cap in USD) before a run with the real "
                  "providers", file=sys.stderr)
            return 2
    try:
        store = Store(root, "fake" if fake else "provider")
    except Refused as e:
        print("run_batch: %s" % e, file=sys.stderr)
        return 2
    rnd = Round(store, dict(adapters or {}), FakeAdapter(store) if fake else None, cap, a.poll, log, sleep)
    log("run_batch: batch directory %s, series %r, %s"
        % (store.root, a.series, "fake provider" if fake else
           ("real providers, cap $%.2f, spent so far $%.4f" % (cap, store.spent()) if live
            else "provider calls not allowed (RQ_ALLOW_LIVE is not 1): passes only")))
    try:
        if store.out_jobs():
            if not (fake or live):
                print("run_batch: %d job(s) from an earlier run are still out; set RQ_ALLOW_LIVE=1 to "
                      "collect them" % len(store.out_jobs()), file=sys.stderr)
                return 3
            log("run_batch: collecting %d job(s) from an earlier run" % len(store.out_jobs()))
            rnd.collect()
        code = 0
        for number in range(1, a.max_rounds + 1):
            log("run_batch: pass %d" % number)
            store.clear_pending()
            codes = [run_pass(j, store, a.series, fake) for j in jobs]
            if any(c not in (0, 1) for c in codes):
                print("run_batch: a pass failed (exit %s); stopping" % codes, file=sys.stderr)
                return 2
            code = 1 if any(codes) else 0
            pending = store.pending()
            if not pending:
                print_summary(summary(store), log)
                _write(store.root / "state" / "summary.json", summary(store))
                log("run_batch: finished after %d pass(es); nothing is pending" % number)
                return code
            if not (fake or live):
                print("run_batch: %d prompt(s) are waiting and provider calls are not allowed. A human "
                      "sets RQ_ALLOW_LIVE=1 (and RQ_MAX_USD) to send them." % len(pending), file=sys.stderr)
                return 3
            waves = plan_waves(pending, caching=not a.no_cache)
            log("run_batch: round %d: %d prompt(s) waiting, %d wave(s)%s"
                % (number, len(pending), len(waves),
                   "" if len(waves) < 2 else " (%d repeated prompt(s) wait for the cache)" % len(waves[1])))
            for i, wave in enumerate(waves, 1):
                rnd.submit_wave(wave, number, i)
                rnd.collect()
        print_summary(summary(store), log)
        print("run_batch: still %d prompt(s) pending after %d rounds" % (len(store.pending()), a.max_rounds),
              file=sys.stderr)
        return 4
    except BudgetStop as e:
        print_summary(summary(store), log)
        print("run_batch: stopped: %s. Spent $%.4f. Raise RQ_MAX_USD and run the same command to go on."
              % (e, store.spent()), file=sys.stderr)
        return 5
    except Refused as e:
        print("run_batch: %s" % e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        store.save()
        print("run_batch: interrupted; %d job(s) are still out. Run the same command to resume."
              % len(store.out_jobs()), file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
