"""Screener: the request path. Cache lookup happens BEFORE blocking.

Most tests use a fake blocker and a fake graph app that count calls, so they
pin the ordering and the caching rules without Postgres or an LLM. Two tests
run the real Phase 4 graph (with the fake judge from the graph tests), and one
db test runs the real Blocker and the rules judge end to end.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import pytest

from phase4_adjudication.graph import build_graph
from screening.cache import InMemoryCache
from screening.keys import cache_key
from screening.pipeline import Screener
from tests.phase4_adjudication.test_graph import FakeJudge, jg, profiles, res


class Clock:
    def __init__(self, t=1_800_000_000.0): self.t = t
    def __call__(self): return self.t


@dataclass
class Cand:
    uid: int
    score: float
    ambiguous: bool = False
    matched_name: str = "Hassan Mofakhami SHAHRESTANI"

    def to_dict(self):
        return {"uid": self.uid, "score": self.score, "ambiguous": self.ambiguous, "matched_name": self.matched_name}


class FakeBlocker:
    def __init__(self, cands=(), delay=0.0):
        self.cands, self.delay, self.calls = list(cands), delay, []

    def block(self, name, subject_type):
        self.calls.append((name, subject_type))
        time.sleep(self.delay)
        return list(self.cands)


class FakeApp:
    """Stands in for the compiled graph: records what it was given."""

    def __init__(self, outcome="false_positive", flags=(), decided_by="rules:yob", judge_error=None):
        self.calls = []
        self.outcome, self.flags, self.decided_by, self.judge_error = outcome, list(flags), decided_by, judge_error

    def invoke(self, state, config):
        self.calls.append(state)
        cands = [{"uid": c["uid"], "outcome": self.outcome, "decided_by": self.decided_by, "flags": self.flags}
                 for c in state["shortlist"]]
        return {"record": {"query_id": state["query"]["query_id"], "disposition": self.outcome,
                           "candidates": cands, "audit": {"judge_error": self.judge_error}, "review": None,
                           "note": "n"}}


def customer(qid="REQ-1", **attrs):
    a = {"year_of_birth": 1960, "city": "Tehran", "country": "Iran"} | attrs
    return {"query_id": qid, "subject_type": "individual", "query_name": "Hassen Mofakhami Shahrestani",
            "query_attributes": {k: v for k, v in a.items() if v is not None}}


def screener(blocker=None, app=None, cache=None, clock=None, list_v=lambda: "L1", **kw):
    clock = clock or Clock()
    cache = InMemoryCache(clock=clock) if cache is None else cache    # an empty cache is falsy: no `or`
    return Screener(blocker or FakeBlocker([Cand(1, 0.9)]), app or FakeApp(), cache,
                    list_version_fn=list_v, pipeline_version="P1", clock=clock, **kw)


# --- order: cache first ---------------------------------------------------------------------------

def test_miss_runs_blocking_and_adjudication_then_caches():
    b, app, cache = FakeBlocker([Cand(1, 0.9)]), FakeApp(), InMemoryCache(clock=Clock())
    rec = screener(b, app, cache).screen(customer())
    assert len(b.calls) == 1 and len(app.calls) == 1
    assert rec["screening"]["cache"] == "miss"
    assert cache.get(rec["screening"]["key"]) is not None


def test_hit_skips_blocking_and_adjudication():
    b, app = FakeBlocker([Cand(1, 0.9)]), FakeApp()
    s = screener(b, app)
    s.screen(customer("REQ-1"))
    rec = s.screen(customer("REQ-2"))
    assert len(b.calls) == 1 and len(app.calls) == 1
    assert rec["screening"]["cache"] == "hit"


def test_hit_carries_new_request_id_and_points_to_the_original():
    clock = Clock()
    s = screener(clock=clock)
    first = s.screen(customer("REQ-1"))
    clock.t += 120
    rec = s.screen(customer("REQ-2"))
    assert rec["query_id"] == "REQ-2"
    sc = rec["screening"]
    assert sc["original_query_id"] == "REQ-1"
    assert sc["adjudicated_at"] == first["screening"]["adjudicated_at"]
    assert sc["age_seconds"] == 120


def test_hit_does_not_change_the_cached_copy():
    s = screener()
    s.screen(customer("REQ-1"))
    s.screen(customer("REQ-2"))["candidates"].clear()
    assert s.screen(customer("REQ-3"))["candidates"]


def test_equivalent_spelling_hits():
    s = screener()
    s.screen(customer())
    c = customer("REQ-2")
    c["query_name"] = "HASSEN  mofakhami-shahrestani"
    c["query_attributes"]["country"] = "IRN"
    assert s.screen(c)["screening"]["cache"] == "hit"


def test_different_attributes_miss():
    s = screener()
    s.screen(customer())
    assert s.screen(customer("REQ-2", year_of_birth=1961))["screening"]["cache"] == "miss"


def test_key_matches_keys_module():
    rec = screener().screen(customer())
    assert rec["screening"]["key"] == cache_key(customer(), "L1", "P1")


# --- what is not cached ---------------------------------------------------------------------------

@pytest.mark.parametrize("app", [
    FakeApp(outcome="possible_match", flags=["llm_unreliable"], decided_by="fail_safe"),
    FakeApp(judge_error="provider down"),
])
def test_fail_safe_results_are_returned_but_not_cached(app):
    b = FakeBlocker([Cand(1, 0.9)])
    s = screener(b, app)
    first = s.screen(customer())
    assert first["screening"]["cache"] == "not_cached"
    s.screen(customer("REQ-2"))
    assert len(b.calls) == 2


def test_no_candidates_is_cached():
    b = FakeBlocker([])
    s = screener(b)
    s.screen(customer())
    assert s.screen(customer("REQ-2"))["screening"]["cache"] == "hit"


# --- invalidation ---------------------------------------------------------------------------------

def test_list_reload_forces_recompute():
    version = {"v": "L1"}
    b = FakeBlocker([Cand(1, 0.9)])
    s = screener(b, list_v=lambda: version["v"], list_version_ttl=0)
    s.screen(customer())
    version["v"] = "L2"
    assert s.screen(customer("REQ-2"))["screening"]["cache"] == "miss"
    assert len(b.calls) == 2


def test_list_version_is_checked_at_most_once_per_interval():
    calls, clock = [], Clock()
    s = screener(clock=clock, list_v=lambda: calls.append(1) or "L1", list_version_ttl=60)
    for i in range(5):
        s.screen(customer(f"R{i}"))
    assert len(calls) == 1
    clock.t += 61
    s.screen(customer("R9"))
    assert len(calls) == 2


def test_expired_entry_recomputes():
    clock = Clock()
    b = FakeBlocker([Cand(1, 0.9)])
    s = screener(b, clock=clock)
    s.screen(customer())
    clock.t += 3600
    assert s.screen(customer("REQ-2"))["screening"]["cache"] == "miss"


def test_cache_failure_does_not_break_screening():
    class Broken:
        def get(self, k): raise RuntimeError("down")
        def put(self, k, r): raise RuntimeError("down")
    rec = screener(cache=Broken()).screen(customer())
    assert rec["disposition"] == "false_positive" and rec["screening"]["cache"] == "error"


# --- operating point and request shape ------------------------------------------------------------

def test_operating_point_applied_before_adjudication():
    cands = [Cand(i, 0.9 - i * 0.05) for i in range(1, 8)] + [Cand(50, 0.3), Cand(60, 0.55, ambiguous=True)]
    app = FakeApp()
    screener(FakeBlocker(cands), app).screen(customer())
    uids = [c["uid"] for c in app.calls[0]["shortlist"]]
    assert uids == [1, 2, 3, 4, 5, 60]          # top 5 >= 0.5, plus the ambiguous tie, not the 0.3


def test_labels_and_extra_fields_never_reach_the_graph():
    app = FakeApp()
    c = customer() | {"is_positive": True, "target_uid": 44962}
    screener(app=app).screen(c)
    assert set(app.calls[0]["query"]) == {"query_id", "subject_type", "query_name", "query_attributes"}


def test_missing_query_id_gets_one():
    c = customer()
    del c["query_id"]
    rec = screener().screen(c)
    assert rec["query_id"]


@pytest.mark.parametrize("bad", [{"subject_type": "vessel", "query_name": "X"},
                                 {"subject_type": "individual", "query_name": "  "},
                                 {"subject_type": "individual"}])
def test_invalid_request_rejected(bad):
    with pytest.raises(ValueError):
        screener().screen(bad)


# --- concurrency ----------------------------------------------------------------------------------

def test_identical_concurrent_requests_compute_once():
    b = FakeBlocker([Cand(1, 0.9)], delay=0.2)
    s = screener(b)
    out = []
    threads = [threading.Thread(target=lambda i=i: out.append(s.screen(customer(f"R{i}")))) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(b.calls) == 1
    assert sorted(r["screening"]["cache"] for r in out) == ["hit"] * 7 + ["miss"]


# --- with the real Phase 4 graph ------------------------------------------------------------------

def test_real_graph_true_match_cached_and_judge_not_called_again():
    judge = FakeJudge(res(jg("C1")))
    s = Screener(FakeBlocker([Cand(44962, 0.95)]), build_graph(profiles, judge), InMemoryCache(clock=Clock()),
                 list_version_fn=lambda: "L1", pipeline_version="P1", clock=Clock())
    first = s.screen(customer())
    second = s.screen(customer("REQ-2"))
    assert first["disposition"] == second["disposition"] == "true_match"
    assert len(judge.cases) == 1
    assert second["screening"]["cache"] == "hit"


def test_real_graph_provider_down_is_not_cached():
    from phase4_adjudication.llm import LLMUnavailable
    judge = FakeJudge(LLMUnavailable("429"), res(jg("C1")))
    s = Screener(FakeBlocker([Cand(44962, 0.95)]), build_graph(profiles, judge), InMemoryCache(clock=Clock()),
                 list_version_fn=lambda: "L1", pipeline_version="P1", clock=Clock())
    first = s.screen(customer())
    assert first["disposition"] == "possible_match" and first["screening"]["cache"] == "not_cached"
    second = s.screen(customer("REQ-2"))
    assert second["disposition"] == "true_match" and second["screening"]["cache"] == "miss"


# --- end to end against the database (rules judge, no LLM) ----------------------------------------

@pytest.mark.db
def test_end_to_end_with_real_blocker_and_rules_judge():
    import os
    import psycopg
    from dotenv import load_dotenv
    from screening.pipeline import build_screener
    from phase4_adjudication.rules_adjudicator import RulesJudge
    load_dotenv()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        s = build_screener(conn, RulesJudge(), InMemoryCache())
        c = {"query_id": "E2E-1", "subject_type": "individual", "query_name": "Hassan Mofakhami Shahrestani",
             "query_attributes": {"year_of_birth": 1960, "city": "Tehran", "country": "Iran"}}
        t0 = time.perf_counter()
        first = s.screen(c)
        t1 = time.perf_counter()
        second = s.screen(c | {"query_id": "E2E-2"})
        t2 = time.perf_counter()
    assert first["screening"]["cache"] == "miss" and second["screening"]["cache"] == "hit"
    assert 44962 in [x["uid"] for x in first["candidates"]]
    assert second["disposition"] == first["disposition"]
    assert (t2 - t1) < (t1 - t0)
