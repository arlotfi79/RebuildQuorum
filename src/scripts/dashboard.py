"""Local dashboard for the live demo: one static page and a stream of NLIP trace records.

    python -m scripts.dashboard [--port 8765] [--live-dir DIR] [--last] [--saved-dir DIR]  (make dashboard)
    python -m scripts.dashboard --replay-trace FILE [FILE ...]               (make dashboard REPLAY=...)

Live mode watches the run directories that ``scripts.demo_live`` writes (default
``output/logs/demo-live/``): every run whose ``run.json`` was started after this server (``--last``
also takes the most recent earlier one) is streamed in order, its ``run.json`` first, then each
line of its ``nlip_trace.jsonl`` as the agents append it, then its outcome once ``run.json`` says
it finished. Replay mode streams saved files instead: a file written by ``demo_live
--save-trace`` (header line, trace lines, outcome line), a plain ``nlip_trace.jsonl``, or a run
directory. The page (src/scripts/dashboard.html) paces what it receives; the server sends every
record as soon as it has it and changes nothing in it.

The page also loads whole runs on request, to replay and step through them: ``GET /api/runs``
lists the saved traces (``demo/traces/*.jsonl``), the finished runs under the live directory and,
in replay mode, the files given, each with its title, case, model mode and outcome; ``GET
/api/run?id=ID`` returns one of them (``{"id", "source", "run", "records", "end"}``). An ID is
only ever looked up in that list, so no other file can be read through it.

Routes: ``GET /`` the page; ``GET /events`` Server-Sent Events, one JSON object per event:
``{"type": "hello"}``, ``{"type": "run", "run_id", "run"}``, ``{"type": "trace", "run_id", "n",
"record"}``, ``{"type": "end", "run_id", "status", "result"}`` and, in replay mode, ``{"type":
"eof"}``. Every event but hello carries an SSE id (its position in the stream), so a page that
reconnects (``Last-Event-ID``) is not sent the same event twice. ``GET /api/info`` describes the
source. The server binds 127.0.0.1, serves the one file, and makes no outgoing request; the page
loads nothing from outside (its Content-Security-Policy forbids it).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Iterable

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from common import config

PAGE = Path(__file__).with_name("dashboard.html")
DEFAULT_PORT = 8765
TRACE_FILE = "nlip_trace.jsonl"
RUN_FILE = "run.json"
POLL_S = 0.25
KEEPALIVE_S = 10.0
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'")


def live_dir_default() -> Path:
    return config.out_dir() / "logs" / "demo-live"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _parse_line(line: bytes | str):
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


# ---------------------------------------------------------------- live: run directories

class _LiveRun:
    def __init__(self, path: Path, meta: dict):
        self.path, self.meta = path, meta
        self.run_id = str(meta.get("run_id") or path.name)
        self.sent_run = False
        self.offset = 0
        self.n = 0
        self.ended = False

    def new_records(self) -> list[dict]:
        """Complete lines appended to the trace since the last call (a line is complete once
        its newline is written; the agents write each line with one write)."""
        p = self.path / TRACE_FILE
        try:
            with open(p, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.offset += end + 1
        out = []
        for line in data[:end + 1].splitlines():
            if not line.strip():
                continue
            rec = _parse_line(line)
            if rec is not None:
                out.append(rec)
        return out


class LiveSource:
    """New events from the run directories under ``root``, in order, each time ``poll`` is
    called. Runs started before ``since`` (Unix time) are left out, except the most recent of
    them when ``last`` is set."""

    def __init__(self, root: Path, since: float, last: bool = False):
        self.root, self.since, self.last = Path(root), float(since), last
        self.runs: dict[Path, _LiveRun | None] = {}  # None: seen and left out
        self._first = True

    def _scan(self) -> list[_LiveRun]:
        found = []
        try:
            dirs = [d for d in self.root.iterdir() if d.is_dir()]
        except OSError:
            dirs = []
        for d in dirs:
            if d in self.runs:
                continue
            meta = _read_json(d / RUN_FILE)
            if not isinstance(meta, dict):
                continue  # not a run directory, or its run.json is not written yet
            found.append((float(meta.get("started_at") or 0.0), d.name, d, meta))
        found.sort(key=lambda f: (f[0], f[1]))
        older = [f for f in found if f[0] < self.since]
        for f in older:
            self.runs[f[2]] = None
        if self._first and self.last and older:
            self.runs[older[-1][2]] = _LiveRun(older[-1][2], older[-1][3])
        self._first = False
        for started, _name, d, meta in found:
            if started >= self.since:
                self.runs[d] = _LiveRun(d, meta)
        return [r for r in self.runs.values() if r is not None]

    def poll(self) -> list[dict]:
        out = []
        runs = sorted(self._scan(), key=lambda r: (float(r.meta.get("started_at") or 0.0), r.path.name))
        for run in runs:
            if run.ended:
                continue
            if not run.sent_run:
                run.sent_run = True
                out.append({"type": "run", "run_id": run.run_id, "run": run.meta})
            meta = _read_json(run.path / RUN_FILE)
            finished = isinstance(meta, dict) and meta.get("status") in ("finished", "failed")
            for rec in run.new_records():
                run.n += 1
                out.append({"type": "trace", "run_id": run.run_id, "n": run.n, "record": rec})
            if finished:
                for rec in run.new_records():  # lines written just before run.json was
                    run.n += 1
                    out.append({"type": "trace", "run_id": run.run_id, "n": run.n, "record": rec})
                run.ended = True
                out.append({"type": "end", "run_id": run.run_id, "status": meta.get("status"),
                            "result": meta.get("result")})
        return out


# ---------------------------------------------------------------- replay: saved files

def replay_events(paths: Iterable[str | Path]) -> list[dict]:
    """The events of saved traces, in the order given. Raises ValueError for a path that is
    neither a file nor a run directory."""
    out = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            meta = _read_json(p / RUN_FILE)
            if not isinstance(meta, dict):
                meta = {"run_id": p.name}
            lines = (p / TRACE_FILE).read_bytes().splitlines() if (p / TRACE_FILE).exists() else []
            footer = ({"status": meta.get("status"), "result": meta.get("result")}
                      if meta.get("status") in ("finished", "failed") else {"status": None, "result": None})
            out += _run_events(meta, lines, footer, p)
        elif p.is_file():
            lines = p.read_bytes().splitlines()
            head = _parse_line(lines[0]) if lines else None
            if isinstance(head, dict) and head.get("dashboard") == "run":
                meta, body = head, lines[1:]
            else:
                meta, body = {"run_id": p.stem}, lines
            footer = {"status": None, "result": None}
            if body:
                last = _parse_line(body[-1])
                if isinstance(last, dict) and last.get("dashboard") == "result":
                    footer, body = {"status": last.get("status"), "result": last.get("result")}, body[:-1]
            out += _run_events(meta, body, footer, p)
        else:
            raise ValueError("not a trace file or run directory: %s" % p)
    return out


def _run_events(meta: dict, lines: list, footer: dict, source: Path) -> list[dict]:
    run_id = str(meta.get("run_id") or source.stem)
    meta = dict(meta, run_id=run_id)
    meta.setdefault("replay_source", source.name)
    ev = [{"type": "run", "run_id": run_id, "run": meta}]
    n = 0
    for line in lines:
        if not line.strip():
            continue
        rec = _parse_line(line)
        if rec is None or "dashboard" in rec:
            continue
        n += 1
        ev.append({"type": "trace", "run_id": run_id, "n": n, "record": rec})
    ev.append({"type": "end", "run_id": run_id, "status": footer.get("status"), "result": footer.get("result")})
    return ev


# ---------------------------------------------------------------- the run list

def saved_dir_default() -> Path:
    return config.REPO_ROOT / "demo" / "traces"


def _show(path: Path) -> str:
    """A path as the page shows it: relative to the checkout when inside it."""
    try:
        return str(Path(path).resolve().relative_to(config.REPO_ROOT.resolve()))
    except ValueError:
        return str(Path(path).resolve())


def _scenario_rank(name) -> int:
    try:
        from scripts.demo_live import SCENARIOS
    except Exception:  # noqa: BLE001 - the order is cosmetic
        return 10 ** 6
    names = list(SCENARIOS)
    return names.index(name) if name in names else len(names)


def _file_head_tail(path: Path) -> tuple[dict, dict, int]:
    """(header, outcome, number of trace lines) of a saved trace, without parsing every line."""
    lines = [l for l in path.read_bytes().splitlines() if l.strip()]
    head = _parse_line(lines[0]) if lines else None
    tail = _parse_line(lines[-1]) if len(lines) > 1 else None
    meta = head if isinstance(head, dict) and head.get("dashboard") == "run" else {"run_id": path.stem}
    footer = tail if isinstance(tail, dict) and tail.get("dashboard") == "result" else {}
    n = len(lines) - (1 if meta is head else 0) - (1 if footer else 0)
    return meta, {"status": footer.get("status"), "result": footer.get("result")}, max(n, 0)


def _summary(rid: str, source: str, path: Path, meta: dict, footer: dict, n: int) -> dict:
    case = meta.get("case") or {}
    mm = meta.get("model_mode") or {}
    res = footer.get("result") or {}
    attempts = res.get("attempts") or []
    return {
        "id": rid, "source": source, "path": _show(path), "run_id": str(meta.get("run_id") or path.stem),
        "scenario": meta.get("scenario"), "set": meta.get("set"), "kind": meta.get("kind"),
        "title": meta.get("title") or path.name,
        "case": {k: case.get(k) for k in ("case_id", "project", "version", "label")},
        "model_mode": {"kind": mm.get("kind"), "label": mm.get("label")} if mm else None,
        "outcome": {"status": footer.get("status"), "ok": res.get("ok"), "decision": res.get("decision"),
                    "outliers": sorted(k for k, v in (res.get("rebuilders") or {}).items() if v == "outlier"),
                    "refused": sum(1 for a in attempts if a.get("ok")) if attempts else None},
        "started_at": meta.get("started_at"), "started_at_iso": meta.get("started_at_iso"),
        "records": n,
    }


def list_runs(saved_dir: Path | None, runs_dir: Path | None, replay: list | None = None) -> list[dict]:
    """The runs the page can load: the files given for replay, the saved traces (in the order of
    the scenario table) and the finished runs of the live directory (newest first). A run still
    going is not listed; the page follows it through ``/events``."""
    out = []
    for i, p in enumerate(replay or []):
        p = Path(p)
        try:
            if p.is_dir():
                meta = _read_json(p / RUN_FILE) or {"run_id": p.name}
                footer = {"status": meta.get("status"), "result": meta.get("result")}
                trace = p / TRACE_FILE
                n = sum(1 for l in trace.read_bytes().splitlines() if l.strip()) if trace.exists() else 0
            else:
                meta, footer, n = _file_head_tail(p)
        except OSError:
            continue
        out.append(dict(_summary("replay:%d" % i, "replay", p, meta, footer, n), _path=p))
    saved = []
    if saved_dir is not None and Path(saved_dir).is_dir():
        for p in sorted(Path(saved_dir).glob("*.jsonl")):
            try:
                meta, footer, n = _file_head_tail(p)
            except OSError:
                continue
            saved.append(dict(_summary("saved:%s" % p.stem, "saved", p, meta, footer, n), _path=p))
    saved.sort(key=lambda r: (_scenario_rank(r["scenario"]), r["id"]))
    live = []
    if runs_dir is not None and Path(runs_dir).is_dir():
        for d in Path(runs_dir).iterdir():
            meta = _read_json(d / RUN_FILE) if d.is_dir() else None
            if not isinstance(meta, dict) or meta.get("status") not in ("finished", "failed"):
                continue
            trace = d / TRACE_FILE
            try:
                n = sum(1 for l in trace.read_bytes().splitlines() if l.strip()) if trace.exists() else 0
            except OSError:
                continue
            footer = {"status": meta.get("status"), "result": meta.get("result")}
            live.append(dict(_summary("live:%s" % d.name, "live", d, meta, footer, n), _path=d))
    live.sort(key=lambda r: (-(float(r["started_at"] or 0.0)), r["id"]))
    return out + saved + live


def load_run(path: Path) -> dict:
    """One listed run as the page loads it: its header, its trace lines in file order, its outcome."""
    events = replay_events([path])
    run = next(e for e in events if e["type"] == "run")
    end = next(e for e in events if e["type"] == "end")
    return {"run": run["run"], "records": [e["record"] for e in events if e["type"] == "trace"],
            "end": {"status": end["status"], "result": end["result"]}}


# ---------------------------------------------------------------- the app

def _sse(event: dict, ident: int | None) -> str:
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return ("id: %d\n" % ident if ident is not None else "") + "data: %s\n\n" % data


def create_app(*, live_dir: Path | None = None, replay: list | None = None, since: float | None = None,
               last: bool = False, saved_dir: Path | None = None, runs_dir: Path | None = None) -> FastAPI:
    """The dashboard app: live over ``live_dir`` (runs started at or after ``since``, default
    now), or replay of the files in ``replay``. The run list offers the traces in ``saved_dir``
    (default demo/traces) and the finished runs in ``runs_dir`` (default: ``live_dir``, or
    output/logs/demo-live in replay mode)."""
    if (live_dir is None) == (replay is None):
        raise ValueError("give either live_dir or replay")
    saved_dir = Path(saved_dir) if saved_dir is not None else saved_dir_default()
    if runs_dir is None:
        runs_dir = live_dir if live_dir is not None else live_dir_default()
    runs_dir = Path(runs_dir)
    started = time.time() if since is None else float(since)
    replay_list = None
    if replay is not None:
        replay_list = replay_events(replay)  # read once, so a bad path fails at start
    mode = "replay" if replay is not None else "live"
    shown = ([str(p) for p in replay] if replay is not None else [str(live_dir)])
    info = {"mode": mode, "sources": shown, "server_started": started,
            "saved_dir": _show(saved_dir), "runs_dir": _show(runs_dir)}
    app = FastAPI(title="Rebuild Quorum dashboard", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    def page():
        return HTMLResponse(PAGE.read_text(encoding="utf-8"),
                            headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store",
                                     "X-Content-Type-Options": "nosniff"})

    @app.get("/api/info")
    def api_info():
        return JSONResponse(info)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/api/runs")
    def api_runs():
        rows = list_runs(saved_dir, runs_dir, replay)
        return JSONResponse({"mode": mode, "saved_dir": _show(saved_dir), "runs_dir": _show(runs_dir),
                             "runs": [{k: v for k, v in r.items() if k != "_path"} for r in rows]},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/run")
    def api_run(id: str = ""):
        found = {r["id"]: r for r in list_runs(saved_dir, runs_dir, replay)}.get(id)
        if found is None:
            return JSONResponse({"error": "no such run in the list: %s" % id[:200]}, status_code=404)
        try:
            body = load_run(found["_path"])
        except (OSError, ValueError, StopIteration) as e:
            return JSONResponse({"error": "cannot read %s: %s" % (found["path"], e)}, status_code=404)
        return JSONResponse(dict(body, id=found["id"], source=found["source"], path=found["path"]),
                            headers={"Cache-Control": "no-store"})

    @app.get("/events")
    async def events(request: Request, idle_exit: float | None = None):
        """``idle_exit`` (seconds) ends a live stream after that long with no new event; the
        page never sets it (tests do)."""
        try:
            skip = int(request.headers.get("last-event-id", "-1"))
        except ValueError:
            skip = -1

        async def stream():
            yield _sse({"type": "hello", "mode": mode, "sources": shown,
                        "server_started": started}, None)
            ident = -1
            if replay_list is not None:
                for ev in replay_list:
                    ident += 1
                    if ident > skip:
                        yield _sse(ev, ident)
                ident += 1
                yield _sse({"type": "eof"}, ident)
                return
            source = LiveSource(live_dir, started, last)
            quiet = time.monotonic()
            beat = time.monotonic()
            while True:
                if await request.is_disconnected():
                    return
                new = source.poll()
                for ev in new:
                    ident += 1
                    if ident > skip:
                        yield _sse(ev, ident)
                now = time.monotonic()
                if new:
                    quiet = now
                elif idle_exit is not None and now - quiet > idle_exit:
                    return
                if now - beat > KEEPALIVE_S:
                    beat = now
                    yield ": keepalive\n\n"
                await asyncio.sleep(POLL_S)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.dashboard", description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="127.0.0.1", help="default 127.0.0.1 (this machine only)")
    ap.add_argument("--live-dir", default=None, help="default output/logs/demo-live")
    ap.add_argument("--last", action="store_true",
                    help="live mode: also show the most recent run started before the server")
    ap.add_argument("--saved-dir", default=None, help="saved traces to offer (default demo/traces)")
    ap.add_argument("--replay-trace", nargs="+", default=None, metavar="FILE",
                    help="play saved traces (demo_live --save-trace files, nlip_trace.jsonl files "
                         "or run directories) instead of watching live runs")
    a = ap.parse_args(argv)
    try:
        if a.replay_trace:
            app = create_app(replay=a.replay_trace, saved_dir=a.saved_dir)
            what = "replay of %s" % ", ".join(a.replay_trace)
        else:
            live = Path(a.live_dir) if a.live_dir else live_dir_default()
            live.mkdir(parents=True, exist_ok=True)
            app = create_app(live_dir=live, last=a.last, saved_dir=a.saved_dir)
            what = "live: runs of scripts.demo_live under %s started from now on%s" % (
                live, " (and the most recent earlier one)" if a.last else "")
    except (ValueError, OSError) as e:
        print("dashboard: %s" % e, file=sys.stderr)
        return 2
    import uvicorn
    print("Rebuild Quorum dashboard on http://%s:%d/  (%s); Ctrl-C to stop" % (a.host, a.port, what),
          flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
