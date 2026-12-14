"""run_adjudication.py — every query in a split through the graph -> adjudications_<split>.jsonl."""

from __future__ import annotations

import json

import pytest

from phase4_adjudication import run_adjudication as ra
from phase4_adjudication.rules_adjudicator import RulesJudge
from tests.phase4_adjudication.test_graph import PROFILES, profiles


def c(uid, score, ambiguous=False):
    return {"uid": uid, "score": score, "ambiguous": ambiguous, "matched_name": "x"}


def test_operating_point():
    """Top k above the score floor, plus every ambiguous acronym tie member (blocking.md)."""
    cands = [c(1, .9), c(2, .8), c(3, .6), c(4, .4), c(5, .55), c(6, .7), c(9, .9, True)]
    assert [x["uid"] for x in ra.operating_point(cands, k=5, floor=0.5)] == [1, 2, 3, 5, 9]
    assert [x["uid"] for x in ra.operating_point(cands, k=2, floor=0.5)] == [1, 2, 9]


def test_customer_record_strips_labels():
    q = {"query_id": "P-1", "subject_type": "individual", "query_name": "X", "query_attributes": {"city": "A"},
         "is_true_match": True, "source_uid": 7, "expected_outcome": "true_match", "perturbation_type": "typo",
         "split": "dev"}
    assert ra.customer_record(q) == {"query_id": "P-1", "subject_type": "individual", "query_name": "X",
                                     "query_attributes": {"city": "A"}}


def test_adjudicate_split_writes_one_record_per_query(tmp_path):
    queries = [
        {"query_id": "Q1", "subject_type": "individual", "query_name": "Hassen Mofakhami Shahrestani",
         "query_attributes": {"year_of_birth": 1960, "city": "Tehran", "country": "Iran"}, "split": "dev",
         "source_uid": 44962, "is_true_match": True},
        {"query_id": "Q2", "subject_type": "individual", "query_name": "Nobody",
         "query_attributes": {}, "split": "dev", "is_true_match": False},
    ]
    shortlists = {"Q1": [c(44962, 0.97), c(111, 0.6)], "Q2": []}
    out = tmp_path / "adjudications_dev.jsonl"
    summary = ra.adjudicate_split(queries, shortlists, profiles, RulesJudge(), out, k=5, floor=0.5)
    recs = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["query_id"] for r in recs] == ["Q1", "Q2"]
    assert recs[0]["disposition"] == "true_match" and recs[1]["disposition"] == "false_positive"
    assert summary["queries"] == 2
    assert summary["dispositions"] == {"true_match": 1, "false_positive": 1}
    assert summary["pairs"] == 2 and summary["pairs_cleared_by_rules"] == 1 and summary["pairs_judged"] == 1
    assert summary["llm_unreliable"] == 0


def test_missing_shortlist_line_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="no candidates line"):
        ra.adjudicate_split([{"query_id": "Q9", "subject_type": "individual", "query_name": "x",
                              "query_attributes": {}}], {}, profiles, RulesJudge(), tmp_path / "o.jsonl")


@pytest.mark.slow
def test_dev_split_with_the_rules_judge(conn, tmp_path):
    """The whole dev split end to end on the real list with A1 (no LLM, no quota).
    Checks the plan's §1 claim on the real precheck: most pairs are settled by
    rules, and no true pair is cleared by them."""
    from common.paths import BENCHMARK_DIR
    from phase2_benchmark.split import load_queries
    from phase4_adjudication.profiles import load_profiles

    qpath, cpath = BENCHMARK_DIR / "queries.jsonl", BENCHMARK_DIR / "candidates_dev.jsonl"
    if not (qpath.exists() and cpath.exists()):
        pytest.skip("run phase3_blocking.run_blocking --split dev first")
    queries = load_queries(qpath, "dev")
    shortlists = {r["query_id"]: r["candidates"] for r in map(json.loads, cpath.open())}
    out = tmp_path / "adjudications_dev.jsonl"
    summary = ra.adjudicate_split(queries, shortlists, lambda u: load_profiles(conn, u), RulesJudge(), out)
    recs = {r["query_id"]: r for r in map(json.loads, out.open())}
    assert len(recs) == len(queries)
    assert summary["pairs_cleared_by_rules"] / summary["pairs"] > 0.75
    wrongly_cleared = [q["query_id"] for q in queries if q["is_true_match"]
                       for cand in recs[q["query_id"]]["candidates"]
                       if cand["uid"] == q["source_uid"] and cand["decided_by"].startswith("rules:")]
    assert wrongly_cleared == []
