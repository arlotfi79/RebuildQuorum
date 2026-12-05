"""The demo (python -m scripts.demo --mode mock) runs the three scenarios end to end."""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ["release", "quorum", "gate", "rebuilder_a", "rebuilder_b", "rebuilder_c"]


def _uvicorn_left(marker: str) -> list[str]:
    done = subprocess.run(["pgrep", "-fl", "uvicorn"], capture_output=True, text=True)
    return [l for l in done.stdout.splitlines() if marker in l]


def _left_by_the_demo(before: list[str]) -> list[str]:
    """Agent processes of this checkout that were not there before the demo started.

    Another run from the same checkout (an evaluation, a second test session) may have its
    own agents up; those were there before, or belong to it, and are not the demo's.
    """
    known = {l.split()[0] for l in before}
    left = []
    for _ in range(10):
        left = [l for l in _uvicorn_left(str(ROOT / "src")) if l.split()[0] not in known]
        if not left:
            break
        time.sleep(0.5)
    return left


def test_demo_mock_runs_three_scenarios():
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    env.pop("RQ_ALLOW_LIVE", None)
    before = _uvicorn_left(str(ROOT / "src"))
    t0 = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "scripts.demo", "--mode", "mock"], cwd=str(ROOT),
                          env=env, capture_output=True, text=True, timeout=120)
    took = time.monotonic() - t0
    out = done.stdout
    assert done.returncode == 0, out[-3000:] + done.stderr[-2000:]
    assert took < 120
    assert out.splitlines()[0].startswith("Rebuild Quorum demo, mode mock")
    assert "not results" in out.splitlines()[0]
    assert "DEMO PASS" in out
    rows = [l for l in out.splitlines() if l[:2] in ("1 ", "2 ", "3 ") and "[ok]" in l]
    assert len(rows) == 3, out[-1500:]
    assert "ship" in rows[0] and "hold" in rows[1] and "hold, C outlier" in rows[2]
    for a in AGENTS:  # every agent served at least one exchange in the trail
        assert ("%s  <-  " % a) in out, a
    assert "Gate, asked afterwards" in out
    assert not _left_by_the_demo(before)
