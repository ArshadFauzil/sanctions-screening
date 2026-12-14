"""normalize_country(): the precheck's country comparisons depend on it.

Safety rule (Phase 4 plan, Decision 3): a country that cannot be normalised
returns None, and the precheck treats None as "not decisive" — failing to
normalise must never produce a conflict.
"""

from __future__ import annotations

import pytest

from common.names import normalize_country


@pytest.mark.parametrize("raw, iso3", [
    # OFAC's own spellings
    ("Iran", "IRN"), ("Russia", "RUS"), ("Burma", "MMR"), ("Syria", "SYR"),
    ("Korea, North", "PRK"), ("Korea, South", "KOR"), ("North Korea", "PRK"),
    ("Congo, Democratic Republic of the", "COD"), ("Congo, Republic of the", "COG"),
    ("Venezuela", "VEN"), ("Bolivia", "BOL"), ("Tanzania", "TZA"), ("Vietnam", "VNM"),
    ("Laos", "LAO"), ("Moldova", "MDA"), ("Turkey", "TUR"), ("Cote d'Ivoire", "CIV"),
    ("West Bank", "PSE"), ("Gaza", "PSE"), ("Palestinian", "PSE"), ("Kosovo", "XKX"),
    ("Macau", "MAC"), ("Hong Kong", "HKG"), ("Taiwan", "TWN"),
    ("United Arab Emirates", "ARE"), ("United Kingdom", "GBR"), ("United States", "USA"),
    ("Czech Republic", "CZE"), ("Netherlands", "NLD"), ("Bahamas, The", "BHS"), ("Gambia, The", "GMB"),
    # what a bank's customer record might say instead
    ("Russian Federation", "RUS"), ("Iran, Islamic Republic of", "IRN"), ("Syrian Arab Republic", "SYR"),
    ("UAE", "ARE"), ("U.A.E.", "ARE"), ("UK", "GBR"), ("USA", "USA"), ("U.S.A.", "USA"),
    ("Myanmar", "MMR"), ("Türkiye", "TUR"), ("Ivory Coast", "CIV"), ("Czechia", "CZE"),
    ("Democratic People's Republic of Korea", "PRK"), ("DPRK", "PRK"), ("DRC", "COD"),
    ("Holland", "NLD"), ("Viet Nam", "VNM"), ("Canada", "CAN"), ("canada", "CAN"),
    ("  Germany ", "DEU"), ("DE", "DEU"), ("DEU", "DEU"),
])
def test_known_spellings(raw, iso3):
    assert normalize_country(raw) == iso3


@pytest.mark.parametrize("raw", [None, "", "   ", "Atlantis", "region: Crimea", "undetermined", "Europe"])
def test_unknown_or_region_returns_none(raw):
    """None means 'cannot say' — never a conflict."""
    assert normalize_country(raw) is None


def test_every_country_on_the_list_normalises(conn):
    """Every country string OFAC uses (addresses, id-document countries, the last
    part of a place of birth) normalises — except a short, reviewed list of
    regions that are not countries."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT c FROM (
                SELECT country AS c FROM sdn_addresses
                UNION SELECT value_country FROM sdn_features
                UNION SELECT trim(split_part(value_text, ',', -1)) FROM sdn_features
                       WHERE feature_type = 'place_of_birth' AND value_text LIKE '%%,%%'
            ) t WHERE c IS NOT NULL AND c <> ''""")
        values = [r[0] for r in cur.fetchall()]
    failed = sorted(v for v in values if normalize_country(v) is None)
    assert failed == sorted(NOT_COUNTRIES), failed


# Reviewed: strings in country position that do not name a country. They stay
# None ("not decisive"), so a precheck never clears on them.
NOT_COUNTRIES: set[str] = {
    # states, provinces and cities in the country position of a place of birth
    "Antioquia", "Baja California Norte", "Coahuila", "Durango", "Guerrero", "Hidalgo", "Jalisco",
    "Jalsico", "Michoacan", "Nuevo Leon", "Puebla", "Sinaloa", "Tamaulipas", "Veracruz", "Zacatecas",
    "Valle", "Valle del Cauca", "New Mexico", "Indiana USA", "Hebei Province", "Jiangsu Province",
    "Shandong Province", "Shanghai", "Kerala", "Kigali", "Central Tehran", "Kohgiluyeh and Boyer Ahmad",
    "Sistan and Baluchistan Province", "Lakes State", "Unity State", "South Lebanon", "South Waziristan",
    "Western Uganda", "Vitez", "Vladicin Han municipality", "Pyo'ngso'ng", "(Medina) Saudi Arabia",
    # historic states: no single present-day country
    "USSR", "ex-Yugoslavia", "Serbia and Montenegro", "Chechen Ingush", "Oshkaya region of the Kirghiz SSR",
    # disputed or supranational regions
    "Crimea", "Region: Crimea", "Region: Kashmir", "Region: Jammu and Kashmir", "Region: Kafia Kingi",
    "Region: Commonwealth of Independent States", "Region: Northern Mali",
    # artefacts of splitting "Pyongyang, Korea, North" on the last comma —
    # profiles.py parses places of birth from the right, so it never produces these
    "North", "Democratic Republic of the",
}
