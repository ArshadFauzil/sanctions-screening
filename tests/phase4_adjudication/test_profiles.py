"""profiles.py: turning OFAC's raw feature rows into comparable facts."""

from __future__ import annotations

import pytest

from phase2_benchmark.make_benchmark import _YEAR as LABELLER_YEAR
from phase4_adjudication.profiles import Location, birth_years, load_profiles, parse_place_of_birth


@pytest.mark.parametrize("texts, allowed, n", [
    (["1960"], [1960], 1),
    (["12 Mar 1960"], [1960], 1),
    (["circa 1951"], [1951], 1),
    (["1946 to 1948"], [1946, 1947, 1948], 2),          # range: all three allowed; two WRITTEN (labeller)
    (["1960", "1961"], [1960, 1961], 2),               # two listed DOBs: undetermined
    (["1960", "01 Jan 1960"], [1960], 1),              # same year twice is one year
    ([], [], 0),
    (["unknown"], [], 0),
    (["1900 to 1990"], [1900, 1990], 2),               # absurd span: not expanded, endpoints only
])
def test_birth_years(texts, allowed, n):
    assert birth_years(texts) == (allowed, n)


@pytest.mark.parametrize("texts", [["1946 to 1948"], ["1960", "1961", "1960"], ["circa 1951"], ["x"]])
def test_written_year_count_matches_the_labeller(texts):
    """make_benchmark.distinct_birth_years() counts finditer matches; so must we."""
    expected = len({int(m.group(1)) for t in texts for m in LABELLER_YEAR.finditer(t)})
    assert birth_years(texts)[1] == expected


@pytest.mark.parametrize("text, city, country", [
    ("Tehran, Iran", "Tehran", "Iran"),
    ("Iran", None, "Iran"),
    ("Pyongyang, Korea, North", "Pyongyang", "Korea, North"),               # country contains a comma
    ("Kinshasa, Congo, Democratic Republic of the", "Kinshasa", "Congo, Democratic Republic of the"),
    ("Guadalajara, Jalisco, Mexico", "Guadalajara", "Mexico"),
    ("Culiacan, Sinaloa", "Culiacan", "Sinaloa"),                           # no country: kept, not decisive
])
def test_parse_place_of_birth(text, city, country):
    loc = parse_place_of_birth(text)
    assert (loc.city, loc.country, loc.text, loc.source) == (city, country, text, "place_of_birth")


# ---- load_profiles with a fake cursor ----------------------------------------------

class _Cur:
    def __init__(self, tables):
        self.tables, self.rows = tables, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        key = next(k for k in self.tables if f"FROM {k}" in sql)
        self.rows = [r for r in self.tables[key] if r[0] in params[0]]

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self, tables):
        self.tables = tables

    def cursor(self):
        return _Cur(self.tables)


TABLES = {
    "sdn_entries": [(1, "individual", "SHAHRESTANI, Hassan"), (2, "entity", "SINA CO"), (3, "vessel", "MAR AZUL")],
    "sdn_names": [(1, "Hassan SHAHRESTANI"), (1, "Hassen SHAHRESTANI"), (1, "Hassan SHAHRESTANI"),
                  (2, "SINA CO"), (3, "MAR AZUL")],
    "sdn_features": [(1, "dob", "1960", None), (1, "dob", "1961", None), (1, "place_of_birth", "Qom, Iran", None),
                     (1, "passport", "X123", "Iran"),
                     (2, "registration_number", "R1", "Iran"), (2, "dob", None, None)],
    "sdn_addresses": [(1, "Street 1", "Tehran", "Iran"), (1, None, None, None), (2, None, None, "United Arab Emirates")],
}


@pytest.fixture
def profiles():
    return load_profiles(_Conn(TABLES), [1, 2, 3, 99])


def test_unknown_uid_is_skipped(profiles):
    assert set(profiles) == {1, 2, 3}


def test_individual_profile(profiles):
    p = profiles[1]
    assert p.names == ["Hassan SHAHRESTANI", "Hassen SHAHRESTANI"]          # de-duplicated, order kept
    assert (p.birth_years, p.n_birth_years) == ([1960, 1961], 2)
    assert p.locations == [Location("Tehran", "Iran", "Street 1, Tehran, Iran", "address"),
                           Location("Qom", "Iran", "Qom, Iran", "place_of_birth")]   # empty address dropped
    assert p.registration_countries == []          # a passport's country is not a registration


def test_entity_profile(profiles):
    p = profiles[2]
    assert p.registration_countries == ["Iran"]
    assert p.locations[0].country == "United Arab Emirates"
    assert p.birth_years == []


def test_empty_request():
    assert load_profiles(_Conn(TABLES), []) == {}


# ---- the real list ------------------------------------------------------------------------

def test_real_profile(conn):
    p = load_profiles(conn, [44962])[44962]
    assert p.entry_type == "individual"
    assert "Hassan Mofakhami SHAHRESTANI" in p.names and "Hassan Mofakhmi SHAHRASHTANI" in p.names
    assert p.locations
