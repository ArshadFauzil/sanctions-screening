"""graph.py — the whole LangGraph workflow, with a fake judge and fake profiles.

These tests pin the control flow the plan specifies (§2, §5): precheck before
any LLM call, one retry with the validation errors, fail-safe on a second
failure or an unreachable provider, chunking, the human-review pause and
resume, and the shape of the output record.
"""

from __future__ import annotations

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from phase4_adjudication.graph import build_graph, run_case
from phase4_adjudication.llm import JudgeResult, LLMUnavailable
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.schemas import Adjudication, CandidateJudgement

TEHRAN = [Location("Tehran", "Iran", "Tehran, Iran", "address")]


def person(uid, names, years=(1960,), locs=TEHRAN, et="individual"):
    return CandidateProfile(uid=uid, entry_type=et, primary_name=names[0], names=list(names),
                            birth_years=list(years), n_birth_years=len(years), dob_texts=[str(y) for y in years],
                            locations=list(locs))


PROFILES = {
    44962: person(44962, ["Hassan Mofakhami SHAHRESTANI"]),
    111: person(111, ["Hassan KARIMI"], years=(1985,)),                       # cleared by year of birth
    222: person(222, ["Hussein Mofakhami SHAHRESTANI"]),                     # survives precheck
}


def profiles(uids):
    return {u: PROFILES[u] for u in uids if u in PROFILES}


def query(**attrs):
    a = {"year_of_birth": 1960, "city": "Tehran", "country": "Iran"} | attrs
    return {"query_id": "Q1", "subject_type": "individual", "query_name": "Hassen Mofakhami Shahrestani",
            "query_attributes": {k: v for k, v in a.items() if v is not None}}


def short(*uids, ambiguous=()):
    return [{"uid": u, "score": 0.9, "matched_name": PROFILES[u].names[0] if u in PROFILES else "?",
             "ambiguous": u in ambiguous} for u in uids]


def jg(cid, verdict="match", reason="transliteration", listed="Hassan Mofakhami SHAHRESTANI", city="agree"):
    return CandidateJudgement(candidate_id=cid, name_verdict=verdict, name_reason=reason,
                              customer_name_evidence="Hassen Mofakhami Shahrestani", listed_name_evidence=listed,
                              city_verdict=city, city_evidence="Tehran" if city != "absent" else None)


def res(*judgements, error=None):
    adj = Adjudication(judgements=list(judgements)) if judgements else None
    return JudgeResult(adj, error, {"model": "fake", "prompt_sha": "abc123", "cache_hit": False,
                                    "input_tokens": 100, "output_tokens": 20, "latency_ms": 5})


class FakeJudge:
    kind = "llm"

    def __init__(self, *script):
        self.script, self.cases = list(script), []

    def __call__(self, case, errors=None):
        self.cases.append((case, errors))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def run(shortlist, judge, q=None, **kw):
    app = build_graph(profiles, judge, **kw)
    return run_case(app, q or query(), shortlist)


def by_uid(rec):
    return {c["uid"]: c for c in rec["candidates"]}


# ---- precheck and routing ------------------------------------------------------------------

def test_precheck_clears_without_any_llm_call():
    judge = FakeJudge()
    rec = run(short(111), judge)
    assert judge.cases == []
    assert rec["disposition"] == "false_positive"
    assert by_uid(rec)[111]["decided_by"] == "rules:year_of_birth"
    assert rec["audit"]["attempts"] == 0


def test_empty_shortlist():
    rec = run([], FakeJudge())
    assert rec["disposition"] == "false_positive" and rec["candidates"] == [] and rec["matched_uids"] == []


def test_true_match_end_to_end():
    judge = FakeJudge(res(jg("C1")))
    rec = run(short(44962, 111), judge)
    c = by_uid(rec)
    assert c[44962]["outcome"] == "true_match" and c[44962]["decided_by"] == "llm+rules"
    assert c[111]["outcome"] == "false_positive"
    assert rec["disposition"] == "true_match" and rec["matched_uids"] == [44962]
    case, _ = judge.cases[0]
    assert [x["id"] for x in case["candidates"]] == ["C1"]          # only the survivor goes to the LLM
    assert "44962" not in json.dumps(case)                         # uids never reach the model


def test_mismatch_is_a_false_positive():
    rec = run(short(222), FakeJudge(res(jg("C1", "mismatch", "different_given_name",
                                            listed="Hussein Mofakhami SHAHRESTANI"))))
    assert by_uid(rec)[222]["outcome"] == "false_positive"
    assert by_uid(rec)[222]["decided_by"] == "llm:name_mismatch"


def test_city_absent_is_possible_match():
    rec = run(short(44962), FakeJudge(res(jg("C1", city="absent"))), q=query(city=None))
    assert rec["disposition"] == "possible_match" and rec["escalated"] is True


# ---- validation, retry, fail-safe --------------------------------------------------------

def test_invalid_answer_is_retried_once_with_the_errors():
    bad = jg("C1", listed="Invented NAME")
    judge = FakeJudge(res(bad), res(jg("C1")))
    rec = run(short(44962), judge)
    assert rec["disposition"] == "true_match" and rec["audit"]["attempts"] == 2
    _, errors = judge.cases[1]
    assert errors == ["C1: listed_name_evidence 'Invented NAME' is not one of the candidate's names"]
    assert rec["audit"]["validation_errors"] == errors


def test_second_failure_fails_safe_only_for_affected_candidates():
    good, bad = jg("C1"), jg("C2", listed="Invented NAME")
    judge = FakeJudge(res(good, bad), res(good, bad))
    rec = run(short(44962, 222), judge)
    c = by_uid(rec)
    assert c[44962]["outcome"] == "true_match"                                # its answer was valid
    assert (c[222]["outcome"], c[222]["flags"]) == ("possible_match", ["llm_unreliable"])
    assert len(judge.cases) == 2


def test_unparseable_output_twice_fails_safe_for_all():
    judge = FakeJudge(res(error="output did not parse"), res(error="output did not parse"))
    rec = run(short(44962, 222, 111), judge)
    c = by_uid(rec)
    assert c[44962]["outcome"] == c[222]["outcome"] == "possible_match"
    assert c[111]["outcome"] == "false_positive"          # settled by code; the LLM failure does not undo it
    assert all("llm_unreliable" in c[u]["flags"] for u in (44962, 222))


def test_provider_down_fails_safe_never_clears():
    rec = run(short(44962, 222), FakeJudge(LLMUnavailable("429 after 5 tries")))
    assert {c["outcome"] for c in rec["candidates"]} == {"possible_match"}
    assert rec["audit"]["judge_error"] == "429 after 5 tries"


# ---- chunking and ambiguity -------------------------------------------------------------------

def test_large_tie_groups_are_sent_in_chunks_of_20():
    many = {1000 + i: person(1000 + i, [f"SCD {i}"], years=(), locs=[], et="entity") for i in range(45)}

    def big_profiles(uids):
        return {u: many[u] for u in uids}

    class EchoJudge:
        kind = "llm"

        def __init__(self):
            self.sizes = []

        def __call__(self, case, errors=None):
            self.sizes.append(len(case["candidates"]))
            return res(*[CandidateJudgement(candidate_id=c["id"], name_verdict="partial", name_reason="acronym",
                                            customer_name_evidence="SCD", listed_name_evidence=c["names"][0],
                                            city_verdict="absent") for c in case["candidates"]])

    judge = EchoJudge()
    q = {"query_id": "Q2", "subject_type": "entity", "query_name": "SCD", "query_attributes": {}}
    sl = [{"uid": u, "score": 0.9, "matched_name": "x", "ambiguous": True} for u in many]
    rec = run_case(build_graph(big_profiles, judge), q, sl)
    assert judge.sizes == [20, 20, 5]
    assert {c["outcome"] for c in rec["candidates"]} == {"possible_match"}
    assert all("ambiguous_acronym" in c["flags"] for c in rec["candidates"])
    assert rec["audit"]["input_tokens"] == 300                     # summed over the three calls


# ---- the record --------------------------------------------------------------------------------

def test_record_shape_and_note():
    rec = run(short(44962), FakeJudge(res(jg("C1"))))
    c = rec["candidates"][0]
    assert set(rec) >= {"query_id", "disposition", "matched_uids", "escalated", "candidates", "audit", "note"}
    assert c["evidence"] == {"customer": "Hassen Mofakhami Shahrestani", "listed": "Hassan Mofakhami SHAHRESTANI",
                             "city": "Tehran"}
    assert (c["name_verdict"], c["name_reason"], c["yob"], c["country"], c["city"]) == \
        ("match", "transliteration", "agree", "agree", "agree")
    assert rec["audit"]["judge"] == "llm" and rec["audit"]["prompt_sha"] == "abc123"
    assert "Hassan Mofakhami SHAHRESTANI" in rec["note"] and "true_match" in rec["note"]
    json.dumps(rec)                                                       # serialisable as a JSONL line


# ---- human in the loop ---------------------------------------------------------------------------

def test_batch_mode_never_interrupts():
    app = build_graph(profiles, FakeJudge(res(jg("C1", city="absent"))), mode="batch")
    rec = run_case(app, query(city=None), short(44962))
    assert rec["escalated"] and rec["review"] is None


def test_interactive_mode_pauses_and_resumes_with_the_analyst_decision():
    app = build_graph(profiles, FakeJudge(res(jg("C1", city="absent"))), mode="interactive",
                      checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "Q1"}}
    first = app.invoke({"query": query(city=None), "shortlist": short(44962)}, cfg)
    assert "__interrupt__" in first
    payload = first["__interrupt__"][0].value
    assert payload["query_id"] == "Q1" and payload["candidates"][0]["uid"] == 44962

    final = app.invoke(Command(resume={"decisions": {"44962": "true_match"}, "analyst": "AF",
                                       "comment": "City confirmed from KYC file"}), cfg)
    rec = final["record"]
    assert rec["review"]["analyst"] == "AF"
    assert rec["candidates"][0]["outcome"] == "possible_match"               # the system's answer is kept
    assert rec["candidates"][0]["final_outcome"] == "true_match"             # the analyst's decision is added
    assert rec["final_disposition"] == "true_match"


def test_interactive_mode_without_possible_matches_does_not_pause():
    app = build_graph(profiles, FakeJudge(), mode="interactive", checkpointer=InMemorySaver())
    out = app.invoke({"query": query(), "shortlist": short(111)}, {"configurable": {"thread_id": "Q3"}})
    assert "__interrupt__" not in out and out["record"]["disposition"] == "false_positive"
