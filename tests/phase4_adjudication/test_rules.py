"""rules.py — precheck() and decide(): the policy, in code (plan §3 Decision 3, §4).

These are pure functions, so every branch is tested on hand-built facts, and
decide() is checked against the benchmark labeller on EVERY combination the
labeller can produce: if they ever disagree, Phase 5 would report a
definition error as model error.
"""

from __future__ import annotations

import itertools

import pytest

from phase2_benchmark.make_benchmark import ALLOWED_ATTRIBUTES, expected_outcome
from phase2_benchmark.perturbations import ENTITY_PERTURBATIONS, INDIVIDUAL_PERTURBATIONS
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.rules import (
    Customer,
    Facts,
    decide,
    precheck,
    query_disposition,
)
from phase4_adjudication.schemas import NameVerdict

IND = "individual"
ENT = "entity"


def person(**kw) -> CandidateProfile:
    base = dict(uid=1, entry_type=IND, primary_name="Hassan Mofakhami SHAHRESTANI",
                names=["Hassan Mofakhami SHAHRESTANI"], birth_years=[1960], n_birth_years=1,
                dob_texts=["1960"], locations=[Location(city="Tehran", country="Iran", text="Tehran, Iran",
                                                        source="address")],
                registration_countries=[])
    return CandidateProfile(**(base | kw))


def company(**kw) -> CandidateProfile:
    base = dict(uid=2, entry_type=ENT, primary_name="SINA COMPOSITE DELIJAN COMPANY",
                names=["SINA COMPOSITE DELIJAN COMPANY"], birth_years=[], n_birth_years=0, dob_texts=[],
                locations=[Location(city="Tehran", country="Iran", text="Tehran, Iran", source="address")],
                registration_countries=["Iran"])
    return CandidateProfile(**(base | kw))


def cust(st=IND, **attrs) -> Customer:
    return Customer.from_query({"subject_type": st, "query_name": "X", "query_attributes": attrs})


# =============================================================================
# precheck: may only CLEAR, never confirm
# =============================================================================

def test_entity_vs_vessel_is_a_conflict():
    r = precheck(cust(ENT, registration_country="Iran"), company(entry_type="vessel"))
    assert r.conflict == "entry_type"


@pytest.mark.parametrize("yob, years, status", [
    (1960, [1960], "agree"), (1961, [1960], "agree"), (1959, [1960], "agree"),   # ±1 tolerance
    (1962, [1960], "disagree"), (1985, [1960, 1961], "disagree"),
    (1985, [1960, 1984], "agree"),                     # agrees with ANY listed year
    (None, [1960], "absent"), (1960, [], "absent"),    # missing on either side: absent, never disagree
])
def test_year_of_birth(yob, years, status):
    r = precheck(cust(year_of_birth=yob) if yob else cust(), person(birth_years=years, n_birth_years=len(years)))
    assert r.yob == status
    assert (r.conflict == "year_of_birth") == (status == "disagree")


@pytest.mark.parametrize("customer_country, listed, status", [
    ("Iran", ["Iran"], "agree"),
    ("Iran, Islamic Republic of", ["Iran"], "agree"),          # normalised before comparing
    ("Russian Federation", ["Russia"], "agree"),
    ("Canada", ["Iran"], "disagree"),
    ("Canada", ["Iran", "Region: Crimea"], "unknown"),          # an unnormalisable listed country: not decisive
    ("Atlantis", ["Iran"], "unknown"),                          # unnormalisable customer country: not decisive
    ("Canada", [], "absent"),                                   # nothing listed
])
def test_individual_country(customer_country, listed, status):
    locs = [Location(city=None, country=c, text=c, source="address") for c in listed]
    r = precheck(cust(country=customer_country), person(locations=locs))
    assert r.country == status
    assert (r.conflict == "location") == (status == "disagree")


def test_country_absent_on_customer_side():
    assert precheck(cust(), person()).country == "absent"


def test_place_of_birth_counts_as_a_location():
    locs = [Location(city="Damascus", country="Syria", text="Damascus, Syria", source="place_of_birth")]
    assert precheck(cust(country="Syria"), person(locations=locs)).country == "agree"


@pytest.mark.parametrize("reg, listed_reg, address_countries, status", [
    ("Iran", ["Iran"], [], "agree"),
    ("Iran", [], ["Iran"], "agree"),                 # address country counts as registration evidence
    ("Canada", ["Iran"], ["UAE"], "disagree"),
    ("Canada", ["Iran"], ["Region: Crimea"], "unknown"),
    (None, ["Iran"], [], "absent"),
    ("Canada", [], [], "absent"),
])
def test_entity_registration(reg, listed_reg, address_countries, status):
    locs = [Location(city=None, country=c, text=c, source="address") for c in address_countries]
    c = cust(ENT, registration_country=reg) if reg else cust(ENT)
    r = precheck(c, company(registration_countries=listed_reg, locations=locs))
    assert r.registration == status
    assert (r.conflict == "registration") == (status == "disagree")


def test_first_conflict_wins_in_a_fixed_order():
    r = precheck(cust(year_of_birth=1990, country="Canada"), person())
    assert r.conflict == "year_of_birth"


def test_precheck_never_confirms():
    """Even when everything agrees, precheck only says 'no conflict' — the name
    has not been judged yet."""
    r = precheck(cust(year_of_birth=1960, country="Iran", city="Tehran"), person())
    assert r.conflict is None


# =============================================================================
# decide: the match rule
# =============================================================================

def facts(**kw) -> Facts:
    base = dict(subject_type=IND, conflict=None, name_verdict=NameVerdict.MATCH, yob="agree",
                n_birth_years=1, country="agree", city="agree", registration="absent",
                ambiguous=False, llm_unreliable=False)
    return Facts(**(base | kw))


def test_individual_all_agree_is_true_match():
    assert decide(facts()).outcome == "true_match"


@pytest.mark.parametrize("change", [
    {"name_verdict": NameVerdict.PARTIAL},
    {"yob": "absent"}, {"n_birth_years": 2},           # several listed DOBs: undetermined
    {"country": "absent"}, {"country": "unknown"},
    {"city": "absent"},                                 # country-only location
    {"city": "disagree"},                               # same country, other city: NOT a conflict
])
def test_individual_possible_match(change):
    assert decide(facts(**change)).outcome == "possible_match"


@pytest.mark.parametrize("change, rule", [
    ({"conflict": "year_of_birth"}, "rules:year_of_birth"),
    ({"conflict": "location"}, "rules:location"),
    ({"name_verdict": NameVerdict.MISMATCH}, "llm:name_mismatch"),
])
def test_false_positive(change, rule):
    d = decide(facts(**change))
    assert (d.outcome, d.decided_by) == ("false_positive", rule)


def test_entity_rules():
    e = dict(subject_type=ENT, yob="absent", n_birth_years=0, country="absent", city="absent")
    assert decide(facts(**e, registration="agree")).outcome == "true_match"
    assert decide(facts(**e, registration="absent")).outcome == "possible_match"
    assert decide(facts(**e, registration="unknown")).outcome == "possible_match"
    assert decide(facts(**e, registration="agree", name_verdict=NameVerdict.PARTIAL)).outcome == "possible_match"
    assert decide(facts(**e, registration="agree", ambiguous=True)).outcome == "possible_match"


def test_llm_failure_fails_safe():
    """Decision 6: no usable verdict -> possible_match, flagged. Never false_positive."""
    d = decide(facts(name_verdict=None, llm_unreliable=True))
    assert d.outcome == "possible_match" and "llm_unreliable" in d.flags


def test_precheck_conflict_beats_llm_failure():
    """A code-settled conflict needs no LLM, so an LLM failure does not undo it."""
    assert decide(facts(conflict="year_of_birth", name_verdict=None, llm_unreliable=True)).outcome == "false_positive"


@pytest.mark.parametrize("outcomes, expected", [
    (["false_positive", "possible_match", "true_match"], "true_match"),
    (["false_positive", "possible_match"], "possible_match"),
    (["false_positive"], "false_positive"),
    ([], "false_positive"),                      # nothing shortlisted: nothing to escalate
])
def test_query_disposition(outcomes, expected):
    assert query_disposition(outcomes) == expected


# =============================================================================
# decide() == the benchmark labeller, on every combination
# =============================================================================

PARTIAL = {"acronym", "initialize"}


def _labeller_cases():
    for st, perts in ((IND, INDIVIDUAL_PERTURBATIONS), (ENT, ENTITY_PERTURBATIONS)):
        allowed = sorted(ALLOWED_ATTRIBUTES[st])
        subsets = [set(c) for n in range(len(allowed) + 1) for c in itertools.combinations(allowed, n)]
        for attrs, n_years, pert in itertools.product(subsets, (0, 1, 2, 3), perts):
            if st == IND and ("year_of_birth" in attrs) != (n_years >= 1):
                continue   # a customer YOB is only ever derived from a listed one
            if st == ENT and n_years:
                continue
            yield st, frozenset(attrs), n_years, pert


@pytest.mark.parametrize("st, attrs, n_years, pert", list(_labeller_cases()))
def test_decide_agrees_with_the_benchmark_labeller(st, attrs, n_years, pert):
    """For a TRUE entity every present attribute agrees; absent ones are absent."""
    f = Facts(
        subject_type=st, conflict=None,
        name_verdict=NameVerdict.PARTIAL if pert in PARTIAL else NameVerdict.MATCH,
        yob="agree" if "year_of_birth" in attrs else "absent", n_birth_years=n_years,
        country="agree" if "country" in attrs else "absent",
        city="agree" if "city" in attrs else "absent",
        registration="agree" if "registration_country" in attrs else "absent",
        ambiguous=False, llm_unreliable=False)
    assert decide(f).outcome == expected_outcome(st, dict.fromkeys(attrs, "x"), n_years, pert)
