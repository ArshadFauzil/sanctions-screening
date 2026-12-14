"""What OFAC lists about each candidate: names, birth years, places, registration.

The adjudicator compares a customer with these facts. They are read from the
Phase 1 tables (sdn_entries, sdn_names, sdn_features, sdn_addresses) in one
round of queries per case, and kept as plain dataclasses so rules.py and the
prompt never touch the database.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from common.names import normalize_country

_YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
_RANGE = re.compile(r"\b(1[89]\d\d|20\d\d)\s*(?:to|-|–)\s*(1[89]\d\d|20\d\d)\b", re.I)


@dataclass(frozen=True)
class Location:
    city: str | None
    country: str | None          # as OFAC writes it; compared after normalize_country()
    text: str                    # the full listed string, the only thing evidence may quote
    source: str                  # "address" | "place_of_birth"


@dataclass(frozen=True)
class CandidateProfile:
    uid: int
    entry_type: str
    primary_name: str
    names: list[str]                       # primary + every alias, natural order (sdn_names.display)
    birth_years: list[int]                 # every year a listed DOB allows, ranges expanded
    n_birth_years: int                     # distinct years written in the DOBs (the labeller's count)
    dob_texts: list[str]
    locations: list[Location]
    registration_countries: list[str] = field(default_factory=list)


def birth_years(texts: list[str]) -> tuple[list[int], int]:
    """('1946 to 1948', 'circa 1951') -> ([1946, 1947, 1948, 1951], 3).

    The first value is what the ±1 tolerance is checked against: a person
    'born 1946 to 1948' may well be 1947. The second counts the years actually
    written, exactly as make_benchmark.distinct_birth_years() does, so 'several
    listed DOBs -> possible_match' means the same thing in both places.
    """
    allowed, written = set(), set()
    for t in texts:
        for a, b in _RANGE.findall(t):
            lo, hi = sorted((int(a), int(b)))
            if hi - lo <= 10:
                allowed.update(range(lo, hi + 1))
        for y in _YEAR.findall(t):
            written.add(int(y))
            allowed.add(int(y))
    return sorted(allowed), len(written)


def parse_place_of_birth(text: str) -> Location:
    """'Pyongyang, Korea, North' -> city Pyongyang, country 'Korea, North'.

    Read from the RIGHT: the country is the shortest trailing run of
    comma-separated parts that names a country (OFAC writes 'Korea, North' and
    'Congo, Democratic Republic of the' with commas). If nothing does, the last
    part is kept as written and normalises to None — not decisive.
    """
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return Location(None, None, text, "place_of_birth")
    for n in (1, 2, 3):
        if n <= len(parts):
            cand = ", ".join(parts[-n:])
            if normalize_country(cand):
                rest = parts[:-n]
                return Location(rest[0] if rest else None, cand, text, "place_of_birth")
    return Location(parts[0] if len(parts) > 1 else None, parts[-1], text, "place_of_birth")


ENTRIES_SQL = "SELECT uid, entry_type, primary_name FROM sdn_entries WHERE uid = ANY(%s)"
NAMES_SQL = "SELECT uid, display FROM sdn_names WHERE uid = ANY(%s) ORDER BY uid, name_kind DESC, id"
FEATURES_SQL = ("SELECT uid, feature_type, value_text, value_country FROM sdn_features "
                "WHERE uid = ANY(%s) ORDER BY id")
ADDRESSES_SQL = "SELECT uid, address, city, country FROM sdn_addresses WHERE uid = ANY(%s) ORDER BY id"


def load_profiles(conn, uids: list[int]) -> dict[int, CandidateProfile]:
    """One profile per uid, from four queries (not four per candidate)."""
    if not uids:
        return {}
    uids = sorted(set(uids))
    with conn.cursor() as cur:
        cur.execute(ENTRIES_SQL, (uids,))
        entries = {u: (et, pn) for u, et, pn in cur.fetchall()}
        cur.execute(NAMES_SQL, (uids,))
        names = defaultdict(list)
        for u, disp in cur.fetchall():
            if disp not in names[u]:
                names[u].append(disp)
        cur.execute(FEATURES_SQL, (uids,))
        feats = defaultdict(list)
        for u, ft, vt, vc in cur.fetchall():
            feats[u].append((ft, vt, vc))
        cur.execute(ADDRESSES_SQL, (uids,))
        addrs = defaultdict(list)
        for u, address, city, country in cur.fetchall():
            addrs[u].append((address, city, country))

    out = {}
    for u in uids:
        if u not in entries:
            continue
        et, primary = entries[u]
        dobs = [vt for ft, vt, _ in feats[u] if ft == "dob" and vt]
        years, n_years = birth_years(dobs)
        locs = []
        for address, city, country in addrs[u]:
            if not (city or country or address):
                continue
            text = ", ".join(x for x in (address, city, country) if x)
            locs.append(Location(city or None, country or None, text, "address"))
        for ft, vt, _ in feats[u]:
            if ft == "place_of_birth" and vt:
                locs.append(parse_place_of_birth(vt))
        reg = [vc for _, _, vc in feats[u] if vc] if et != "individual" else []
        out[u] = CandidateProfile(uid=u, entry_type=et, primary_name=primary,
                                  names=names[u] or [primary], birth_years=years, n_birth_years=n_years,
                                  dob_texts=dobs, locations=locs, registration_countries=reg)
    return out
