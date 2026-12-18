"""cache.py — the cache interface, the in-memory implementation, and what may be cached."""

from __future__ import annotations

import pytest

from screening.cache import TTL_SECONDS, InMemoryCache, cacheable


class Clock:
    """A clock the test moves by hand, so expiry is tested without waiting an hour."""

    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


REC = {"query_id": "Q1", "disposition": "false_positive", "candidates": [], "audit": {"judge_error": None}}


def test_ttl_is_one_hour():
    assert TTL_SECONDS == 3600


def test_miss_then_hit():
    c = InMemoryCache(clock=Clock())
    assert c.get("k") is None
    c.put("k", REC)
    entry = c.get("k")
    assert entry["record"] == REC and entry["cached_at"] == 1_000_000.0


@pytest.mark.parametrize("age, fresh", [(0, True), (3599, True), (3600, False), (3601, False), (86_400, False)])
def test_entries_expire_exactly_one_hour_after_they_were_written(age, fresh):
    clock = Clock()
    c = InMemoryCache(clock=clock)
    c.put("k", REC)
    clock.t += age
    assert (c.get("k") is not None) == fresh


def test_expired_entries_are_removed_from_memory():
    clock = Clock()
    c = InMemoryCache(clock=clock)
    c.put("k", REC)
    clock.t += 3601
    c.get("k")
    assert len(c) == 0


def test_a_later_put_restarts_the_hour():
    clock = Clock()
    c = InMemoryCache(clock=clock)
    c.put("k", REC)
    clock.t += 3000
    c.put("k", REC | {"disposition": "possible_match"})
    clock.t += 3000                                    # 6000 s after the first write, 3000 after the second
    assert c.get("k")["record"]["disposition"] == "possible_match"


def test_returned_entry_is_a_copy():
    """A caller editing the returned record (e.g. setting its own query_id) must not change the cache."""
    c = InMemoryCache(clock=Clock())
    c.put("k", REC)
    c.get("k")["record"]["query_id"] = "MUTATED"
    assert c.get("k")["record"]["query_id"] == "Q1"


def test_ttl_is_configurable():
    clock = Clock()
    c = InMemoryCache(ttl=60, clock=clock)
    c.put("k", REC)
    clock.t += 61
    assert c.get("k") is None


# ---- what may be cached ----------------------------------------------------------------

def cand(outcome="possible_match", decided_by="llm+rules", flags=()):
    return {"uid": 1, "outcome": outcome, "decided_by": decided_by, "flags": list(flags)}


@pytest.mark.parametrize("record, ok", [
    (REC, True),                                                                     # nothing shortlisted
    (REC | {"candidates": [cand("true_match")]}, True),
    (REC | {"candidates": [cand("false_positive", "rules:year_of_birth")]}, True),
    (REC | {"candidates": [cand(flags=["ambiguous_acronym"])]}, True),              # a property of the list
    # never cached: results of a provider failure would be served for an hour after it recovers
    (REC | {"candidates": [cand(flags=["llm_unreliable"])]}, False),
    (REC | {"candidates": [cand(decided_by="fail_safe")]}, False),
    (REC | {"audit": {"judge_error": "429 after 5 tries"}}, False),
    # never cached: an analyst's decision belongs to the case, not to the request
    (REC | {"review": {"analyst": "AF", "decisions": {}}}, False),
])
def test_cacheable(record, ok):
    assert cacheable(record) is ok
