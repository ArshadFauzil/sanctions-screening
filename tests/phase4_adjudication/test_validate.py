"""validate.py — grounding checks (plan Decision 5): a model that invents an alias,
skips a candidate or contradicts itself is caught here, before decide() runs."""

from __future__ import annotations

import pytest

from phase4_adjudication.llm import build_case_input
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.rules import Customer, precheck
from phase4_adjudication.schemas import Adjudication, CandidateJudgement
from phase4_adjudication.validate import validate

PERSON = CandidateProfile(
    uid=44962, entry_type="individual", primary_name="SHAHRESTANI, Hassan Mofakhami",
    names=["Hassan Mofakhami SHAHRESTANI", "Hassan Mofakhmi SHAHRASHTANI"], birth_years=[1960],
    n_birth_years=1, dob_texts=["1960"],
    locations=[Location("Tehran", "Iran", "Tehran, Iran", "address")])
FIRM = CandidateProfile(
    uid=36004, entry_type="entity", primary_name="SINA COMPOSITE DELIJAN COMPANY",
    names=["SINA COMPOSITE DELIJAN COMPANY"], birth_years=[], n_birth_years=0, dob_texts=[],
    locations=[], registration_countries=["Iran"])


def case(customer, profiles):
    return build_case_input(customer, [(f"C{i}", p, precheck(customer, p)) for i, p in enumerate(profiles, 1)])


IND_CASE = case(Customer("individual", "Hassen Mofakhami Shahrestani", 1960, "Tehran", "Iran"), [PERSON, PERSON])
ENT_CASE = case(Customer("entity", "SCD", registration_country="Iran"), [FIRM])


def j(cid="C1", **kw):
    base = dict(candidate_id=cid, name_verdict="match", name_reason="transliteration",
                customer_name_evidence="Hassen Mofakhami Shahrestani",
                listed_name_evidence="Hassan Mofakhami SHAHRESTANI", city_verdict="agree", city_evidence="Tehran")
    return CandidateJudgement(**(base | kw))


def adj(*js):
    return Adjudication(judgements=list(js))


def test_valid_answer_has_no_errors():
    assert validate(adj(j("C1"), j("C2")), IND_CASE) == []


def test_missing_output():
    assert validate(None, IND_CASE) == ["no parseable output"]


def test_every_candidate_answered_exactly_once():
    errs = validate(adj(j("C1"), j("C1"), j("C9")), IND_CASE)
    assert "C1 answered 2 times" in errs
    assert "C2 not answered" in errs
    assert "C9 is not a candidate id" in errs


def test_verdict_and_reason_must_agree():
    errs = validate(adj(j("C1", name_verdict="match", name_reason="different_given_name"), j("C2")), IND_CASE)
    assert errs == ["C1: reason different_given_name cannot justify verdict match"]


def test_invented_alias_is_rejected():
    errs = validate(adj(j("C1", listed_name_evidence="Hassan SHAHRESTANI-TEHRANI"), j("C2")), IND_CASE)
    assert errs == ["C1: listed_name_evidence 'Hassan SHAHRESTANI-TEHRANI' is not one of the candidate's names"]


def test_evidence_matching_ignores_case_and_punctuation():
    """'HASSAN MOFAKHMI SHAHRASHTANI' quotes the alias; only formatting differs."""
    assert validate(adj(j("C1", listed_name_evidence="HASSAN MOFAKHMI SHAHRASHTANI"), j("C2")), IND_CASE) == []


def test_customer_evidence_must_be_the_customer_name():
    errs = validate(adj(j("C1", customer_name_evidence="Hassan Shahrestani"), j("C2")), IND_CASE)
    assert errs == ["C1: customer_name_evidence 'Hassan Shahrestani' is not the customer's name"]


def test_invented_city_is_rejected():
    errs = validate(adj(j("C1", city_evidence="Isfahan"), j("C2")), IND_CASE)
    assert errs == ["C1: city_evidence 'Isfahan' is not one of the candidate's listed places"]


def test_full_place_text_is_acceptable_city_evidence():
    assert validate(adj(j("C1", city_evidence="Tehran, Iran"), j("C2")), IND_CASE) == []


def test_city_verdict_needs_evidence():
    errs = validate(adj(j("C1", city_evidence=None), j("C2")), IND_CASE)
    assert errs == ["C1: city_verdict agree needs city_evidence"]


def test_customer_without_city_must_be_absent():
    c = case(Customer("individual", "Hassen Mofakhami Shahrestani", 1960, None, "Iran"), [PERSON])
    errs = validate(adj(j("C1", customer_name_evidence="Hassen Mofakhami Shahrestani")), c)
    assert errs == ["C1: the customer has no city, so city_verdict must be absent"]


def test_entities_have_no_city_verdict():
    good = j("C1", customer_name_evidence="SCD", listed_name_evidence="SINA COMPOSITE DELIJAN COMPANY",
             name_verdict="partial", name_reason="acronym", city_verdict="absent", city_evidence=None)
    assert validate(adj(good), ENT_CASE) == []
    bad = good.model_copy(update={"city_verdict": "agree", "city_evidence": "Tehran"})
    assert "C1: city_verdict must be absent for an entity" in validate(adj(bad), ENT_CASE)
