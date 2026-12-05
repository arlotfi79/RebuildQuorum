"""Start the six agents on localhost and stop them again.

    with LocalCluster(env={"RQ_POLICY": "quorum_verified"}, port_offset="auto") as cluster:
        reply = cluster.send("release", message, timeout=600)
        # or nlip_io.send(cluster.urls["release"], message, to="release")

    python -m scripts.run_local [--port-offset N|auto] [--log-dir DIR] [--agents a,b,...]
                                [--key-dir DIR]

Each agent runs as ``sys.executable -m uvicorn agents.<x>.main:app --app-dir <repo>/src
--port <port> --log-level warning``. Every child gets ``os.environ`` plus ``env`` plus
``RQ_PORT_OFFSET`` and ``RQ_LOG_DIR`` (an ``env`` value of None removes that variable), so
all processes compute the same URLs through ``config.agent_url``. Inherited ``RQ_<AGENT>_URL`` overrides are removed unless ``env`` sets
them, so a stray variable cannot point the cluster at another process. Child output goes to
``<log_dir>/<agent>.log``. Children are always stopped (terminate, then kill): on ``stop()``,
on leaving the ``with`` block, on an exception during start, on SIGINT and SIGTERM, and at
interpreter exit. A SIGKILL of the parent cannot be intercepted; nothing else leaves a child.

Keys (D-050). Unless ``key_dir`` names a key set (``python -m scripts.keys init``), each start
writes a new one into a private temporary directory, which ``stop()`` removes. Each child gets
``RQ_KEY_FILE`` (its own private key) and ``RQ_TRUST_FILE``, and no ``RQ_KEY_DIR``, so it holds
no other principal's key. While the cluster runs, this process signs as ``harness`` with the
cluster's harness key (``auth.install``), so ``nlip_io.send`` to the cluster's URLs works
without passing keys; ``keys(*principals)`` loads other principals' keys for tests.
"""
from __future__ import annotations

import argparse
import asyncio
import atexit
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from common import auth, config

AGENTS = ["release", "quorum", "gate", "rebuilder_a", "rebuilder_b", "rebuilder_c"]

_live: set = set()
_live_lock = threading.Lock()
_prev_handlers: dict = {}
_hooks_installed = False


def _stop_all() -> None:
    with _live_lock:
        clusters = list(_live)
    for c in clusters:
        c.stop()


def _on_signal(signum, frame):
    _stop_all()
    prev = _prev_handlers.get(signum)
    if callable(prev):
        prev(signum, frame)
    elif signum == signal.SIGINT:
        raise KeyboardInterrupt
    else:
        raise SystemExit(128 + signum)


def _install_hooks() -> None:
    global _hooks_installed
    if _hooks_installed:
        return
    atexit.register(_stop_all)
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            prev = signal.getsignal(sig)
            if prev is _on_signal:
                continue
            _prev_handlers[sig] = prev
            signal.signal(sig, _on_signal)
    _hooks_installed = True


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def find_free_offset(tries: int = 200) -> int:
    """An offset (multiple of 20, ports kept below 49152) at which all six agent ports are free."""
    rng = random.Random(os.getpid() ^ int(time.time() * 1000))
    for _ in range(tries):
        off = rng.randrange(1, 2000) * 20
        if all(_port_free(p + off) for p in config.AGENT_PORTS.values()):
            return off
    raise RuntimeError("no free port offset found")


class LocalCluster:
    def __init__(self, env: dict | None = None, port_offset=None, log_dir=None, agents=None,
                 key_dir=None):
        # A value of None removes that variable from the children's environment.
        self.env = {k: (None if v is None else str(v)) for k, v in (env or {}).items()}
        self.agents = list(agents) if agents else list(AGENTS)
        unknown = [a for a in self.agents if a not in AGENTS]
        if unknown:
            raise ValueError("unknown agent(s): %s" % ", ".join(unknown))
        self._port_offset_arg = port_offset
        if log_dir is not None:
            self.log_dir = Path(log_dir)
        elif self.env.get("RQ_LOG_DIR"):
            self.log_dir = Path(self.env["RQ_LOG_DIR"])
        else:
            self.log_dir = config.log_dir()
        self.port_offset: int | None = None
        self.procs: dict[str, subprocess.Popen] = {}
        self._logs: dict = {}
        self._lock = threading.RLock()
        self.urls: dict[str, str] = {}
        self.ports: dict[str, int] = {}
        self._key_dir_arg = Path(key_dir) if key_dir is not None else None
        self.key_dir: Path | None = None  # the key set in use while the cluster runs
        self._own_key_dir: Path | None = None
        self._keys: auth.Keyring | None = None  # the harness keyring installed while it runs

    # -------------------------------------------------------------- setup

    def _resolve_offset(self) -> int:
        arg = self._port_offset_arg
        if arg == "auto":
            return find_free_offset()
        if arg is None:
            return int(self.env.get("RQ_PORT_OFFSET") or os.environ.get("RQ_PORT_OFFSET") or 0)
        return int(arg)

    def child_env(self, agent: str | None = None) -> dict:
        """The environment of the child that runs ``agent`` (None: what all children share)."""
        e = dict(os.environ)
        for name in AGENTS:
            e.pop("RQ_%s_URL" % name.upper(), None)
        for k, v in self.env.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        e["RQ_PORT_OFFSET"] = str(self.port_offset)
        e["RQ_LOG_DIR"] = str(self.log_dir)
        e.setdefault("PYTHONUNBUFFERED", "1")
        # The cluster decides the keys: a child holds its own private key and the trust file.
        for var in ("RQ_KEY_DIR", "RQ_KEY_FILE", "RQ_TRUST_FILE"):
            e.pop(var, None)
        if self.key_dir is not None:
            e["RQ_TRUST_FILE"] = str(self.key_dir / auth.TRUST_FILE)
            if agent is not None:
                e["RQ_KEY_FILE"] = str(self.key_dir / (agent + auth.KEY_SUFFIX))
        return e

    def keys(self, *principals: str) -> auth.Keyring:
        """The cluster's trust and the private keys of ``principals`` (default: harness)."""
        if self.key_dir is None:
            raise RuntimeError("the cluster is not running")
        return auth.Keyring.from_dir(self.key_dir, list(principals) or [auth.HARNESS])

    def _setup_keys(self) -> None:
        if self._key_dir_arg is not None:
            self.key_dir = self._key_dir_arg
        else:
            self._own_key_dir = self.key_dir = Path(tempfile.mkdtemp(prefix="rq-keys-"))
            auth.write_key_set(self.key_dir)
        self._keys = self.keys(auth.HARNESS)
        auth.install(self._keys)

    def _drop_keys(self) -> None:
        if self._keys is not None:
            auth.uninstall(self._keys)
            self._keys = None
        if self._own_key_dir is not None:
            shutil.rmtree(self._own_key_dir, ignore_errors=True)
            self._own_key_dir = None
        self.key_dir = None

    def _compute_urls(self, env: dict) -> None:
        for name in AGENTS:
            port = config.AGENT_PORTS[name] + self.port_offset
            self.ports[name] = port
            self.urls[name] = env.get("RQ_%s_URL" % name.upper()) or "http://127.0.0.1:%d" % port

    # -------------------------------------------------------------- lifecycle

    def start(self, timeout: float = 30) -> "LocalCluster":
        with self._lock:
            if self.procs:
                raise RuntimeError("cluster already started")
            self.port_offset = self._resolve_offset()
            self._compute_urls(self.child_env())
            busy = [a for a in self.agents if not _port_free(self.ports[a])]
            if busy:
                raise RuntimeError("port(s) already in use: %s"
                                   % ", ".join("%s:%d" % (a, self.ports[a]) for a in busy))
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with _live_lock:
                _live.add(self)
            _install_hooks()
            src = str(config.REPO_ROOT / "src")
            try:
                self._setup_keys()
                for name in self.agents:
                    log = open(self.log_dir / ("%s.log" % name), "ab")
                    self._logs[name] = log
                    self.procs[name] = subprocess.Popen(
                        [sys.executable, "-m", "uvicorn", "agents.%s.main:app" % name,
                         "--app-dir", src, "--host", "127.0.0.1", "--port", str(self.ports[name]),
                         "--log-level", "warning"],
                        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                        env=self.child_env(name), cwd=str(config.REPO_ROOT))
                self._wait_healthy(timeout)
            except BaseException:
                self.stop()
                raise
        return self

    def _wait_healthy(self, timeout: float) -> None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + timeout
        waiting = list(self.agents)
        while waiting:
            for name in list(waiting):
                p = self.procs[name]
                if p.poll() is not None:
                    raise RuntimeError("agent %s exited with code %s during start:\n%s"
                                       % (name, p.returncode, self.log_tail(name)))
                try:
                    with opener.open("http://127.0.0.1:%d/health" % self.ports[name], timeout=1) as r:
                        if r.status == 200:
                            waiting.remove(name)
                except Exception:
                    pass
            if waiting:
                if time.monotonic() > deadline:
                    raise RuntimeError("agent(s) not healthy after %gs: %s\n%s" % (
                        timeout, ", ".join(waiting),
                        "\n".join("--- %s\n%s" % (n, self.log_tail(n)) for n in waiting)))
                time.sleep(0.1)

    def stop(self) -> None:
        """Terminate every child, kill any that has not exited after 5 s. Idempotent."""
        with self._lock:
            procs, self.procs = self.procs, {}
            for p in procs.values():
                if p.poll() is None:
                    try:
                        p.terminate()
                    except OSError:
                        pass
            deadline = time.monotonic() + 5
            for p in procs.values():
                try:
                    p.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    try:
                        p.kill()
                    except OSError:
                        pass
                    p.wait()
            for f in self._logs.values():
                try:
                    f.close()
                except OSError:
                    pass
            self._logs = {}
            self._drop_keys()
        with _live_lock:
            _live.discard(self)

    def __enter__(self) -> "LocalCluster":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -------------------------------------------------------------- use

    def alive(self) -> dict[str, bool]:
        return {n: p.poll() is None for n, p in self.procs.items()}

    def pids(self) -> dict[str, int]:
        return {n: p.pid for n, p in self.procs.items()}

    def log_tail(self, name: str, n: int = 40) -> str:
        try:
            lines = (self.log_dir / ("%s.log" % name)).read_text(errors="replace").splitlines()
        except OSError:
            return ""
        return "\n".join(lines[-n:])

    def send(self, agent: str, msg, timeout: float = 60.0, keys: auth.Keyring | None = None):
        """Synchronous ``nlip_io.send`` to one agent (do not call from inside an event loop),
        signed with ``keys`` (default: the cluster's harness key)."""
        from common import nlip_io
        return asyncio.run(nlip_io.send(self.urls[agent], msg, timeout=timeout, to=agent,
                                        keys=keys if keys is not None else self._keys))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.run_local", description=__doc__.split("\n\n")[0])
    ap.add_argument("--port-offset", default=None, help="integer, or 'auto' for a free offset")
    ap.add_argument("--log-dir", default=None)
    ap.add_argument("--agents", default=None, help="comma-separated subset of %s" % ",".join(AGENTS))
    ap.add_argument("--key-dir", default=None,
                    help="the key set to use (python -m scripts.keys init); default: a new one "
                         "in a temporary directory, removed at exit")
    a = ap.parse_args(argv)
    agents = a.agents.split(",") if a.agents else None
    cluster = LocalCluster(port_offset=a.port_offset, log_dir=a.log_dir, agents=agents,
                           key_dir=a.key_dir)
    try:
        cluster.start()
        for name in cluster.agents:
            print("%-12s %s" % (name, cluster.urls[name]), flush=True)
        print("keys in %s%s" % (cluster.key_dir, "" if a.key_dir else " (a new set, removed at exit)"),
              flush=True)
        print("logs in %s; Ctrl-C to stop" % cluster.log_dir, flush=True)
        while True:
            dead = [n for n, ok in cluster.alive().items() if not ok]
            if dead:
                print("agent(s) exited: %s" % ", ".join(dead), file=sys.stderr)
                for n in dead:
                    print("--- %s\n%s" % (n, cluster.log_tail(n)), file=sys.stderr)
                return 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        cluster.stop()


if __name__ == "__main__":
    sys.exit(main())
