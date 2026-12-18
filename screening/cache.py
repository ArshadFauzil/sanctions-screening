"""The cache interface, an in-memory implementation, and the rule for what may be cached.

Every implementation stores entries as {"record": <output record>, "cached_at":
<unix seconds>} and returns them only while they are younger than the TTL.
Freshness is checked on every read, so expiry is exact to the second whatever
the storage does underneath (Kafka deletes old data only approximately).
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Protocol

TTL_SECONDS = 3600


class AdjudicationCache(Protocol):
    def get(self, key: str) -> dict | None:
        """A fresh entry {"record", "cached_at"}, or None (absent or expired)."""

    def put(self, key: str, record: dict) -> None:
        """Store a record, stamped with the current time."""


def is_fresh(entry: dict | None, now: float, ttl: float) -> bool:
    return entry is not None and now - entry["cached_at"] < ttl


class InMemoryCache:
    """A dict with expiry. Used by tests, and when no Kafka is configured."""

    def __init__(self, ttl: float = TTL_SECONDS, clock=time.time):
        self.ttl, self.clock = ttl, clock
        self._data: dict[str, dict] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> dict | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            if not is_fresh(entry, self.clock(), self.ttl):
                del self._data[key]
                return None
            return copy.deepcopy(entry)

    def put(self, key: str, record: dict) -> None:
        with self._lock:
            self._data[key] = {"record": copy.deepcopy(record), "cached_at": self.clock()}

    def __len__(self) -> int:
        return len(self._data)


def cacheable(record: dict) -> bool:
    """Only clean, system-made answers are cached.

    Never cached:
    * results of a judge failure (fail_safe / llm_unreliable / judge_error):
      they describe a provider outage, and would be served for an hour after
      the provider recovers;
    * records carrying an analyst's review: that decision belongs to the case,
      not to the request.
    """
    if (record.get("audit") or {}).get("judge_error"):
        return False
    if record.get("review"):
        return False
    for c in record.get("candidates", []):
        if c.get("decided_by") == "fail_safe" or "llm_unreliable" in c.get("flags", []):
            return False
    return True
