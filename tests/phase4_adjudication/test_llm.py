"""llm.py — prompt, case input, cache, retries, token accounting, provider choice.

No network: the chat model is tests/phase4_adjudication/fakes.FakeChatModel.
"""

from __future__ import annotations

import json
import re

import pytest

from phase4_adjudication import llm
from phase4_adjudication.llm import (
    LLMJudge,
    LLMUnavailable,
    ResponseCache,
    build_case_input,
    get_llm,
    load_prompt,
    render_messages,
)
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.rules import Customer, precheck
from phase4_adjudication.schemas import Adjudication, CandidateJudgement, NameReason, NameVerdict
from tests.phase4_adjudication.fakes import FakeChatModel, HTTPError, malformed, ok

PERSON = CandidateProfile(
    uid=24705, entry_type="individual", primary_name="LOPEZ, Jose Francisco",
    names=["Jose Francisco LOPEZ", "Chico", "Jose Francisco LOPEZ CENTENO", "A1", "A2", "A3", "A4", "A5"],
    birth_years=[1960], n_birth_years=1, dob_texts=["1960"],
    locations=[Location("Culiacan", "Mexico", "Culiacan, Sinaloa, Mexico", "address")])
CUSTOMER = Customer("individual", "Pepe Lopez", 1960, "Culiacan", "Mexico")


def the_case():
    return build_case_input(CUSTOMER, [("C1", PERSON, precheck(CUSTOMER, PERSON))])


def answer(cid="C1"):
    return Adjudication(judgements=[CandidateJudgement(
        candidate_id=cid, name_verdict="match", name_reason="nickname", customer_name_evidence="Pepe Lopez",
        listed_name_evidence="Jose Francisco LOPEZ", city_verdict="agree", city_evidence="Culiacan")])


# ---- the prompt ------------------------------------------------------------------

def test_prompt_is_versioned_and_hashed():
    text, sha = load_prompt("adjudicate_v1")
    assert re.fullmatch(r"[0-9a-f]{12}", sha)
    assert load_prompt("adjudicate_v1")[1] == sha


def test_prompt_defines_every_verdict_and_reason():
    text, _ = load_prompt("adjudicate_v1")
    for v in list(NameVerdict) + list(NameReason):
        assert f"`{v.value}`" in text, v


def test_prompt_contains_no_policy():
    """Decision 2: the LLM judges facts; it is never told the outcomes exist."""
    text, _ = load_prompt("adjudicate_v1")
    for word in ("true_match", "possible_match", "false_positive", "sanctioned"):
        assert word not in text.lower()


# ---- the case input -------------------------------------------------------------------

def test_case_input_contents():
    c = the_case()
    assert c["customer"] == {"name": "Pepe Lopez", "type": "individual", "city": "Culiacan", "country": "Mexico"}
    [cand] = c["candidates"]
    assert cand["id"] == "C1" and cand["entry_type"] == "individual"
    assert cand["names"][0] == "Jose Francisco LOPEZ"            # primary first
    assert len(cand["names"]) == 6                                # primary + the 5 closest aliases
    assert "Jose Francisco LOPEZ CENTENO" in cand["names"]
    assert cand["listed_places"] == ["Culiacan, Sinaloa, Mexico"]
    assert cand["year_of_birth"] == "agrees"                      # settled by code: not re-litigated


def test_name_facts_are_supplied():
    """'Give the model facts instead of asking it to recall them' (plan §6)."""
    assert "nickname: PEPE = JOSE" in the_case()["candidates"][0]["name_facts"]


def test_transliteration_facts_are_supplied():
    c = Customer("individual", "Hassen Ali", None, None, None)
    p = CandidateProfile(uid=1, entry_type="individual", primary_name="x", names=["Hassan Ali"],
                         birth_years=[], n_birth_years=0, dob_texts=[], locations=[])
    facts = build_case_input(c, [("C1", p, precheck(c, p))])["candidates"][0]["name_facts"]
    assert facts == ["spelling variants: HASSEN = HASSAN"]


def test_case_input_leaks_no_labels():
    blob = json.dumps(the_case())
    for leak in ("source_uid", "expected_outcome", "is_true_match", "perturbation", "query_id", "24705"):
        assert leak not in blob


def test_render_messages_appends_validation_errors_on_retry():
    first = render_messages(the_case())
    retry = render_messages(the_case(), errors=["C1 not answered"])
    assert len(first) == 2 and first[0].type == "system"
    assert "C1 not answered" in retry[-1].content and "C1 not answered" not in first[-1].content


# ---- the judge ---------------------------------------------------------------------------

def judge(script, cache=None, **kw):
    chat = FakeChatModel(script)
    sleeps = []
    j = LLMJudge(chat, model_name="fake-1", cache=cache, sleep=sleeps.append, **kw)
    return j, chat, sleeps


def test_success_records_tokens_and_model():
    j, chat, _ = judge([ok(answer(), input_tokens=1180, output_tokens=240)])
    r = j(the_case())
    assert r.adjudication == answer()
    assert (r.meta["input_tokens"], r.meta["output_tokens"], r.meta["model"]) == (1180, 240, "fake-1")
    assert r.meta["cache_hit"] is False and chat.schema is Adjudication


def test_cache_returns_the_same_answer_without_a_call(tmp_path):
    cache = ResponseCache(tmp_path / "c.sqlite")
    j, chat, _ = judge([answer()], cache=cache)
    first = j(the_case())
    second = j(the_case())
    assert len(chat.calls) == 1
    assert second.adjudication == first.adjudication and second.meta["cache_hit"] is True


def test_cache_key_covers_model_prompt_input_and_errors():
    case = the_case()
    k = llm.cache_key("m", "sha1", case, [])
    assert k != llm.cache_key("m2", "sha1", case, [])
    assert k != llm.cache_key("m", "sha2", case, [])
    assert k != llm.cache_key("m", "sha1", case, ["C1 not answered"])
    other = json.loads(json.dumps(case))
    other["customer"]["city"] = "Tijuana"
    assert k != llm.cache_key("m", "sha1", other, [])


def test_failed_parse_is_not_cached(tmp_path):
    cache = ResponseCache(tmp_path / "c.sqlite")
    j, chat, _ = judge([malformed(), answer()], cache=cache)
    assert j(the_case()).adjudication is None
    assert j(the_case()).adjudication == answer()
    assert len(chat.calls) == 2


def test_malformed_output_reports_the_error():
    j, _, _ = judge([malformed()])
    r = j(the_case())
    assert r.adjudication is None and "invalid JSON" in r.error


@pytest.mark.parametrize("exc", [HTTPError(429, "rate limit"), HTTPError(503), TimeoutError("timed out")])
def test_transient_errors_are_retried_with_backoff(exc):
    j, chat, sleeps = judge([exc, exc, answer()])
    assert j(the_case()).adjudication == answer()
    assert len(chat.calls) == 3
    assert sleeps == [1.0, 2.0]                    # exponential


def test_gives_up_after_max_tries():
    j, chat, sleeps = judge([HTTPError(429)] * 5, max_tries=5)
    with pytest.raises(LLMUnavailable):
        j(the_case())
    assert len(chat.calls) == 5 and sleeps == [1.0, 2.0, 4.0, 8.0]


def test_permanent_errors_are_not_retried():
    j, chat, _ = judge([HTTPError(401, "invalid API key")])
    with pytest.raises(LLMUnavailable, match="401"):
        j(the_case())
    assert len(chat.calls) == 1


# ---- provider choice ------------------------------------------------------------------------------

@pytest.mark.parametrize("provider, cls", [("gemini", "ChatGoogleGenerativeAI"), ("groq", "ChatGroq")])
def test_get_llm_chooses_the_provider_from_configuration(monkeypatch, provider, cls):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    chat, name = get_llm()
    assert type(chat).__name__ == cls and name


def test_get_llm_rejects_unknown_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(ValueError):
        get_llm()
