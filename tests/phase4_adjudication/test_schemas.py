"""schemas.py: what the LLM is allowed to say (plan, Decision 5)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from phase4_adjudication.schemas import (
    REASONS_FOR_VERDICT,
    Adjudication,
    CandidateJudgement,
    NameReason,
    NameVerdict,
)


def judgement(**kw):
    base = dict(candidate_id="C1", name_verdict="match", name_reason="transliteration",
                customer_name_evidence="Hassen Mofakhami", listed_name_evidence="Hassan Mofakhami",
                city_verdict="absent", city_evidence=None)
    return CandidateJudgement(**(base | kw))


def test_every_reason_belongs_to_exactly_one_verdict():
    seen = [r for rs in REASONS_FOR_VERDICT.values() for r in rs]
    assert sorted(seen, key=lambda r: r.value) == sorted(NameReason, key=lambda r: r.value)


@pytest.mark.parametrize("verdict, reason", [
    ("match", "transliteration"), ("match", "nickname"), ("match", "token_missing"),
    ("partial", "initial"), ("partial", "acronym"), ("partial", "word_missing"),
    ("mismatch", "different_given_name"),
])
def test_consistent_pairs(verdict, reason):
    assert NameReason(reason) in REASONS_FOR_VERDICT[NameVerdict(verdict)]


def test_parses_valid_json():
    raw = {"judgements": [judgement().model_dump(mode="json")]}
    adj = Adjudication.model_validate_json(json.dumps(raw))
    assert adj.judgements[0].name_verdict is NameVerdict.MATCH


@pytest.mark.parametrize("field, value", [
    ("name_verdict", "probably"), ("name_reason", "vibes"), ("city_verdict", "maybe"),
])
def test_rejects_values_outside_the_enums(field, value):
    with pytest.raises(ValidationError):
        judgement(**{field: value})


def test_schema_has_no_outcome_field():
    """The model is never asked for true_match/false_positive, so it cannot invent one."""
    schema = json.dumps(Adjudication.model_json_schema())
    for word in ("true_match", "possible_match", "false_positive", "outcome"):
        assert word not in schema
