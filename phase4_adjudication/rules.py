"""The match rule, in code: precheck() and decide() (Phase 4 plan §3 Decision 3, §4).

Pure functions — no I/O, no LLM — so every branch is unit-tested and the
policy is applied identically on every run. The LLM's only contribution is a
NameVerdict and a city verdict (schemas.py); everything else is here.

Two safety rules hold throughout:
  * precheck() may only CLEAR a candidate (a decisive conflict), never confirm;
  * a MISSING value, or one that cannot be normalised, is never a conflict.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from common.names import normalize_country
from phase4_adjudication.profiles import CandidateProfile
from phase4_adjudication.schemas import NameVerdict

Status = Literal["agree", "disagree", "absent", "unknown"]
OUTCOME_RANK = {"false_positive": 0, "possible_match": 1, "true_match": 2}
YOB_TOLERANCE = 1


@dataclass(frozen=True)
class Customer:
    subject_type: str
    name: str
    year_of_birth: int | None = None
    city: str | None = None
    country: str | None = None
    registration_country: str | None = None

    @classmethod
    def from_query(cls, q: dict) -> Customer:
        a = q.get("query_attributes") or {}
        return cls(subject_type=q["subject_type"], name=q["query_name"],
                   year_of_birth=a.get("year_of_birth"), city=a.get("city"), country=a.get("country"),
                   registration_country=a.get("registration_country"))


@dataclass(frozen=True)
class PrecheckResult:
    conflict: str | None            # "entry_type" | "year_of_birth" | "location" | "registration" | None
    yob: Status
    country: Status                 # individuals
    registration: Status            # entities
    n_birth_years: int


def compare_country(customer_raw: str | None, listed_raws: list[str | None]) -> Status:
    """agree / disagree / absent / unknown — 'unknown' whenever normalisation fails
    on either side, because 'Region: Crimea' might be the customer's Ukraine."""
    listed = [c for c in listed_raws if c and c.strip()]
    if not customer_raw or not customer_raw.strip() or not listed:
        return "absent"
    mine = normalize_country(customer_raw)
    if mine is None:
        return "unknown"
    theirs = [normalize_country(c) for c in listed]
    if mine in theirs:
        return "agree"
    if any(t is None for t in theirs):
        return "unknown"
    return "disagree"


def compare_year(yob: int | None, listed_years: list[int]) -> Status:
    if yob is None or not listed_years:
        return "absent"
    return "agree" if any(abs(yob - y) <= YOB_TOLERANCE for y in listed_years) else "disagree"


def precheck(c: Customer, p: CandidateProfile) -> PrecheckResult:
    """Deterministic checks that need no judgement. First conflict wins, in a
    fixed order (entry type, year of birth, location/registration), so the
    recorded reason is stable run to run."""
    yob = compare_year(c.year_of_birth, p.birth_years) if c.subject_type == "individual" else "absent"
    if c.subject_type == "individual":
        country = compare_country(c.country, [loc.country for loc in p.locations])
        registration: Status = "absent"
    else:
        country = "absent"
        registration = compare_country(c.registration_country,
                                       p.registration_countries + [loc.country for loc in p.locations])
    type_clash = (c.subject_type == "individual") != (p.entry_type == "individual") or \
        (c.subject_type == "entity" and p.entry_type in ("vessel", "aircraft"))
    conflict = ("entry_type" if type_clash else
                "year_of_birth" if yob == "disagree" else
                "location" if country == "disagree" else
                "registration" if registration == "disagree" else None)
    return PrecheckResult(conflict, yob, country, registration, p.n_birth_years)


@dataclass(frozen=True)
class Facts:
    """Everything decide() needs about one (customer, candidate) pair."""

    subject_type: str
    conflict: str | None
    name_verdict: NameVerdict | None     # None: no usable judgement (LLM failed, or not needed)
    yob: Status
    n_birth_years: int
    country: Status
    city: Literal["agree", "disagree", "absent"]
    registration: Status
    ambiguous: bool = False              # one of several entities sharing an acronym
    llm_unreliable: bool = False
    judge: str = "llm"                   # who supplied the name verdict: "llm" | "rules"


@dataclass(frozen=True)
class Decision:
    outcome: str
    decided_by: str
    flags: list[str] = field(default_factory=list)


def decide(f: Facts) -> Decision:
    """The match rule (plan §4). Location is decisive only at COUNTRY level:
    a different city in the same country is possible_match, because OFAC
    address data is incomplete."""
    flags = (["ambiguous_acronym"] if f.ambiguous else []) + (["llm_unreliable"] if f.llm_unreliable else [])
    if f.conflict:
        return Decision("false_positive", f"rules:{f.conflict}", flags)
    if f.name_verdict is None:
        return Decision("possible_match", "fail_safe", flags or ["llm_unreliable"])
    if f.name_verdict is NameVerdict.MISMATCH:
        return Decision("false_positive", f"{f.judge}:name_mismatch", flags)
    full_name = f.name_verdict is NameVerdict.MATCH and not f.ambiguous
    if f.subject_type == "individual":
        complete = (f.yob == "agree" and f.n_birth_years == 1 and f.country == "agree" and f.city == "agree")
    else:
        complete = f.registration == "agree"
    outcome = "true_match" if full_name and complete else "possible_match"
    return Decision(outcome, f"{f.judge}+rules", flags)


def query_disposition(outcomes: list[str]) -> str:
    """The most serious outcome among a query's candidates."""
    return max(outcomes, key=OUTCOME_RANK.__getitem__, default="false_positive")
