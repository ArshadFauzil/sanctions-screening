"""keys.py — the cache key decides whether reusing an answer is SAFE.

A cached answer may be reused only if nothing that produced it has changed:
the customer record (as the pipeline sees it), the sanctions list, and the
pipeline itself. Two requests that the pipeline cannot tell apart must share a
key; any difference that could change the outcome must change it.
"""

from __future__ import annotations

import re

import pytest

from screening.keys import cache_key, customer_fingerprint

LIST_V, PIPE_V = "list-1", "pipe-1"


def person(name="Hassan Mofakhami Shahrestani", **attrs):
    a = {"year_of_birth": 1960, "city": "Tehran", "country": "Iran"} | attrs
    return {"query_id": "Q1", "subject_type": "individual", "query_name": name,
            "query_attributes": {k: v for k, v in a.items() if v is not None}}


def company(name="Sina Composite Delijan Company", reg="Iran"):
    return {"query_id": "E1", "subject_type": "entity", "query_name": name,
            "query_attributes": {"registration_country": reg} if reg else {}}


def key(rec, list_v=LIST_V, pipe_v=PIPE_V):
    return cache_key(rec, list_v, pipe_v)


def test_key_is_a_sha256_hex_digest():
    assert re.fullmatch(r"[0-9a-f]{64}", key(person()))


@pytest.mark.parametrize("variant", [
    person("HASSAN MOFAKHAMI SHAHRESTANI"),             # case
    person("  Hassan   Mofakhami-Shahrestani "),        # spacing and punctuation
    person(city="TEHRAN"),
    person(country="Iran, Islamic Republic of"),        # same country, other spelling
    person(country="IRN"),
    person() | {"query_id": "SOMEONE-ELSE"},            # who asked does not matter
    person() | {"source_uid": 44962, "expected_outcome": "true_match"},   # benchmark labels are ignored
])
def test_requests_the_pipeline_cannot_tell_apart_share_a_key(variant):
    assert key(variant) == key(person())


@pytest.mark.parametrize("variant", [
    person("Hassan Mofakhami Shahrestan"),              # one letter
    person("Mofakhami Shahrestani Hassan"),             # word order: a different string reaches the LLM
    person(year_of_birth=1961),
    person(year_of_birth=None),                         # missing is not the same as present
    person(city="Qom"),
    person(city=None),
    person(country="Iraq"),
    person(country=None),
])
def test_any_difference_that_can_change_the_outcome_changes_the_key(variant):
    assert key(variant) != key(person())


def test_subject_type_is_part_of_the_key():
    as_person = {"subject_type": "individual", "query_name": "Mar Azul", "query_attributes": {}}
    as_company = {"subject_type": "entity", "query_name": "Mar Azul", "query_attributes": {}}
    assert key(as_person) != key(as_company)


def test_entity_registration_country():
    assert key(company(reg="Iran")) == key(company(reg="Iran, Islamic Republic of"))
    assert key(company(reg="Iran")) != key(company(reg="UAE"))
    assert key(company(reg="Iran")) != key(company(reg=None))


def test_list_and_pipeline_versions_are_part_of_the_key():
    """A list update or a prompt change must make every old entry unreachable."""
    assert key(person(), list_v="list-2") != key(person())
    assert key(person(), pipe_v="pipe-2") != key(person())


def test_unnormalisable_country_is_kept_as_written():
    """'Region: Crimea' has no ISO code; it must still separate keys, not collapse to 'unknown'."""
    assert key(person(country="Region: Crimea")) != key(person(country="Jalisco"))


def test_fingerprint_is_readable():
    """The fingerprint (pre-hash) is what the key is made from — readable for debugging."""
    assert customer_fingerprint(person()) == "individual|HASSAN MOFAKHAMI SHAHRESTANI|1960|TEHRAN|IRN"
    assert customer_fingerprint(company()) == "entity|SINA COMPOSITE DELIJAN COMPANY|IRN"
