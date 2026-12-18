"""Screen one customer at request time, with the adjudication cache in front.

    request ─► validate ─► cache key ─► cache.get ──hit──► answer (marked as a hit)
                                            │
                                           miss
                                            ▼
                         blocking ─► operating point ─► Phase 4 graph ─► cache.put (if cacheable) ─► answer

The cache is looked up before blocking, because blocking is a pure function
of the customer record and the list: if the answer is cached, the shortlist
that produced it is not needed again.

The phases know nothing about the cache; this module wires them together.
Batch runs (run_blocking, run_adjudication) do not go through here.
"""

from __future__ import annotations

import copy
import logging
import threading
import time
import uuid
from datetime import datetime, timezone

from phase4_adjudication.graph import build_graph, run_case
from phase4_adjudication.run_adjudication import CUSTOMER_FIELDS, operating_point
from screening.cache import TTL_SECONDS, cacheable
from screening.keys import cache_key

log = logging.getLogger(__name__)

SUBJECT_TYPES = ("individual", "entity")


class Screener:
    def __init__(self, blocker, app, cache, *, list_version_fn, pipeline_version: str, k: int = 5,
                 floor: float = 0.5, clock=time.time, list_version_ttl: float = 60.0, ttl: float = TTL_SECONDS):
        self.blocker, self.app, self.cache = blocker, app, cache
        self.list_version_fn, self.pipeline_version = list_version_fn, pipeline_version
        self.k, self.floor, self.clock, self.ttl = k, floor, clock, ttl
        self.list_version_ttl = list_version_ttl
        self._list_v: tuple[float, str] | None = None
        self._list_lock = threading.Lock()
        # One computation at a time: blocking and profile loading share one DB connection.
        # Waiting requests re-check the cache once they get the lock, so N identical
        # concurrent requests compute once ("single flight"). Cache hits never wait here.
        self._compute_lock = threading.Lock()

    # --- versions --------------------------------------------------------------------------------

    def list_version(self) -> str:
        """Asked of the database at most once per list_version_ttl seconds."""
        with self._list_lock:
            now = self.clock()
            if self._list_v is None or now - self._list_v[0] >= self.list_version_ttl:
                self._list_v = (now, self.list_version_fn())
            return self._list_v[1]

    # --- request path ----------------------------------------------------------------------------

    def screen(self, request: dict) -> dict:
        t0 = time.perf_counter()
        query = _customer(request)
        key = cache_key(query, self.list_version(), self.pipeline_version)

        hit, status = self._lookup(key)
        if hit is None:
            with self._compute_lock:
                hit, status = self._lookup(key)          # someone else may have just computed it
                if hit is None:
                    return self._compute(query, key, status, t0)
        return self._from_cache(hit, query, key, t0)

    def _lookup(self, key):
        try:
            return self.cache.get(key), "miss"
        except Exception:
            log.exception("cache read failed; screening without the cache")
            return None, "error"

    def _compute(self, query, key, status, t0) -> dict:
        shortlist = [c.to_dict() for c in self.blocker.block(query["query_name"], query["subject_type"])]
        record = run_case(self.app, query, operating_point(shortlist, self.k, self.floor))
        now = self.clock()
        info = {"key": key, "adjudicated_at": _iso(now), "original_query_id": query["query_id"], "age_seconds": 0}
        if not cacheable(record):
            status = "not_cached"
        elif status != "error":
            try:
                self.cache.put(key, record | {"screening": info})
            except Exception:
                log.exception("cache write failed")
                status = "error"
        record["screening"] = {"cache": status, **info, **self._versions(), "latency_ms": _ms(t0)}
        return record

    def _from_cache(self, entry, query, key, t0) -> dict:
        record = copy.deepcopy(entry["record"])
        original = record.pop("screening", {})
        record["query_id"] = query["query_id"]
        record["screening"] = {"cache": "hit", "key": key,
                               "adjudicated_at": original.get("adjudicated_at", _iso(entry["cached_at"])),
                               "original_query_id": original.get("original_query_id"),
                               "age_seconds": round(self.clock() - entry["cached_at"]),
                               **self._versions(), "latency_ms": _ms(t0)}
        return record

    def _versions(self):
        return {"list_version": self.list_version(), "pipeline_version": self.pipeline_version}


def _customer(request: dict) -> dict:
    """Only the customer fields reach the pipeline (labels or extra fields never do)."""
    q = {k: request[k] for k in CUSTOMER_FIELDS if k in request}
    if q.get("subject_type") not in SUBJECT_TYPES:
        raise ValueError(f"subject_type must be one of {SUBJECT_TYPES}")
    if not str(q.get("query_name") or "").strip():
        raise ValueError("query_name is required")
    q.setdefault("query_attributes", {})
    if not q.get("query_id"):
        q["query_id"] = f"REQ-{uuid.uuid4().hex[:12]}"
    return q


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def build_screener(conn, judge, cache, *, k: int = 5, floor: float = 0.5, trigram_threshold: float = 0.3,
                   blocking_k: int = 10, **kw) -> Screener:
    """The production wiring: real Blocker, real profiles, Phase 4 graph in batch mode."""
    from phase3_blocking.blocking import Blocker
    from phase4_adjudication.profiles import load_profiles
    from screening.versions import code_fingerprint, list_version, pipeline_version

    blocker = Blocker(conn, k=blocking_k, trigram_threshold=trigram_threshold)
    app = build_graph(lambda uids: load_profiles(conn, uids), judge, mode="batch")
    pv = pipeline_version(judge_kind=judge.kind, model=getattr(judge, "model_name", None),
                          prompt_sha=getattr(judge, "prompt_sha", None), k=k, floor=floor,
                          trigram_threshold=trigram_threshold, code=code_fingerprint())
    return Screener(blocker, app, cache, list_version_fn=lambda: list_version(conn), pipeline_version=pv,
                    k=k, floor=floor, **kw)
