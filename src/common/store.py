"""Thread-safe in-memory record store keyed by release ID (docs/message-profile.md section 1).

The NLIP server builds a new session for every request, so per-release state lives on the
application object in a Store. ``get`` and ``update`` return copies, so a caller cannot
change a stored record by accident; write changes back with ``put`` or ``update``.
"""
from __future__ import annotations

import copy
import threading


class Store:
    def __init__(self):
        self._lock = threading.RLock()
        self._records: dict[str, dict] = {}
        self.settings: dict = {}  # process-wide values such as the fault mode

    def get(self, release: str) -> dict | None:
        with self._lock:
            rec = self._records.get(release)
            return copy.deepcopy(rec) if rec is not None else None

    def put(self, release: str, record: dict) -> None:
        if not isinstance(record, dict):
            raise TypeError("record must be a dict")
        with self._lock:
            self._records[release] = copy.deepcopy(record)

    def update(self, release: str, **fields) -> dict:
        """Merge ``fields`` into the record (creating it if missing); returns a copy."""
        with self._lock:
            rec = self._records.setdefault(release, {})
            rec.update(copy.deepcopy(fields))
            return copy.deepcopy(rec)

    def releases(self) -> list[str]:
        with self._lock:
            return list(self._records)

    def __contains__(self, release: str) -> bool:
        with self._lock:
            return release in self._records

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)
