"""Shared test setup: a key set for the six agents and the harness (D-050).

The agent modules load their own key when they are imported (``serve()`` at import), and the
test modules import them at collection, so the keys are written before collection, into a
temporary directory, and RQ_KEY_DIR points at it for the whole session. RQ_KEY_FILE and
RQ_TRUST_FILE are removed, so every in-process agent loads its key from that directory. A
test that needs to sign as an agent loads the key from there (``auth.Keyring.from_dir``).
"""
import os
import shutil
import tempfile
from pathlib import Path

_KEY_DIR: Path | None = None


def pytest_configure(config):
    global _KEY_DIR
    from common import auth
    _KEY_DIR = Path(tempfile.mkdtemp(prefix="rq-test-keys-"))
    auth.write_key_set(_KEY_DIR)
    os.environ["RQ_KEY_DIR"] = str(_KEY_DIR)
    for var in ("RQ_KEY_FILE", "RQ_TRUST_FILE"):
        os.environ.pop(var, None)


def pytest_unconfigure(config):
    if _KEY_DIR is not None:
        shutil.rmtree(_KEY_DIR, ignore_errors=True)
