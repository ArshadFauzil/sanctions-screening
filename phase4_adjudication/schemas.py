"""What the LLM is allowed to say (Phase 4 plan, Decision 5).

The model answers narrow factual questions — is this the same name? the same
city? — through enumerated fields, each backed by a quote from the input. It is
never asked for an outcome, so it cannot hallucinate a true_match: outcomes are
computed by rules.decide() from these facts.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class NameVerdict(str, Enum):
    MATCH = "match"          # same name: transliteration, word order, dropped middle name,
                             # legal form / punctuation differences, a known nickname
    PARTIAL = "partial"      # consistent but incomplete: an initial, an acronym
    MISMATCH = "mismatch"    # a different name (Hassan vs Hussein)


class NameReason(str, Enum):
    IDENTICAL = "identical"
    TRANSLITERATION = "transliteration"
    WORD_ORDER = "word_order"
    TOKEN_MISSING = "token_missing"
    TYPO = "typo"
    NICKNAME = "nickname"
    LEGAL_FORM = "legal_form"
    INITIAL = "initial"
    ACRONYM = "acronym"
    WORD_MISSING = "word_missing"            # entities: a word of the listed name is missing
    DIFFERENT_GIVEN_NAME = "different_given_name"
    DIFFERENT_SURNAME = "different_surname"
    DIFFERENT_ENTITY_NAME = "different_entity_name"


# Which reasons may justify which verdict. validate.py rejects any other pairing:
# "match because different_given_name" is a self-contradiction worth a retry.
REASONS_FOR_VERDICT: dict[NameVerdict, frozenset[NameReason]] = {
    NameVerdict.MATCH: frozenset({NameReason.IDENTICAL, NameReason.TRANSLITERATION, NameReason.WORD_ORDER,
                                  NameReason.TOKEN_MISSING, NameReason.TYPO, NameReason.NICKNAME,
                                  NameReason.LEGAL_FORM}),
    NameVerdict.PARTIAL: frozenset({NameReason.INITIAL, NameReason.ACRONYM, NameReason.WORD_MISSING}),
    NameVerdict.MISMATCH: frozenset({NameReason.DIFFERENT_GIVEN_NAME, NameReason.DIFFERENT_SURNAME,
                                     NameReason.DIFFERENT_ENTITY_NAME}),
}

CityVerdict = Literal["agree", "disagree", "absent"]


class CandidateJudgement(BaseModel):
    """The model's answer for ONE listed candidate."""

    candidate_id: str = Field(description="One of the candidate IDs given in the input, e.g. 'C1'.")
    name_verdict: NameVerdict
    name_reason: NameReason
    customer_name_evidence: str = Field(description="The customer name exactly as given in the input.")
    listed_name_evidence: str = Field(description="The listed name or alias you compared, copied exactly "
                                                  "from this candidate's names in the input.")
    city_verdict: CityVerdict = Field(description="Individuals: does the customer's city match one of the "
                                                  "candidate's listed places? 'absent' if either side has "
                                                  "no city, and always 'absent' for entities.")
    city_evidence: str | None = Field(default=None, description="The listed place you compared, copied "
                                                                "exactly from the input; null when absent.")


class Adjudication(BaseModel):
    judgements: list[CandidateJudgement]
