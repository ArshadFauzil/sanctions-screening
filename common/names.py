"""Name normalisation shared by the benchmark generator (section 2) and blocking (section 3).

Both stages must normalise identically or blocking recall is measured against
names that were never indexed the same way. Hence one module, imported by both.
"""

from __future__ import annotations

import re
import unicodedata

from common.reference_tables import COUNTRY_ALIASES, GENERIC_CORPORATE_TOKENS, LEADING_LEGAL_FORMS, LEGAL_SUFFIXES

# Longest suffix first, so "L.L.C." is matched before "L".
_SUFFIX_PATTERNS = sorted(LEGAL_SUFFIXES, key=len, reverse=True)
_NON_ALNUM = re.compile(r"[^A-Z0-9 ]+")
_MULTISPACE = re.compile(r"\s+")


def strip_diacritics(s: str) -> str:
    """NFKD splits 'ñ' into 'n' + combining tilde; drop the combining marks.

    Legacy banking systems frequently store names ASCII-folded, so the same
    person appears as MUNOZ in one record and MUÑOZ in another.
    """
    decomposed = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize(name: str) -> str:
    """Uppercase, fold diacritics, drop punctuation, collapse whitespace.

    Punctuation removal is what makes AL-FAISAL, AL FAISAL and AL.FAISAL
    converge. ALFAISAL does not converge here — that is the hyphen/spacing
    perturbation's job to test, and an acronym/compaction index to fix.
    """
    s = strip_diacritics(name).upper().replace("&", " AND ")
    s = _NON_ALNUM.sub(" ", s)
    return _MULTISPACE.sub(" ", s).strip()


def find_legal_suffix(name: str) -> str | None:
    """Return the trailing legal-form token if present, else None."""
    norm = normalize(name)
    for suffix in _SUFFIX_PATTERNS:
        tok = normalize(suffix)
        if tok and (norm == tok or norm.endswith(" " + tok)):
            return tok
    return None


def strip_legal_suffix(name: str) -> str:
    """Canonical entity stem: the name with its legal form removed.

    ALPHA GENERAL TRADING FZE, Alpha General Trading L.L.C. and
    ALPHA GENERAL TRADING all reduce to ALPHA GENERAL TRADING, which is what
    blocking compares. Keep the suffix separately — it hints at jurisdiction.
    """
    norm = normalize(name)
    suffix = find_legal_suffix(name)
    if suffix:
        norm = norm[: -len(suffix)].strip()
    return norm


def tokens(name: str) -> list[str]:
    return normalize(name).split()


def distinctive_tokens(name: str) -> list[str]:
    """Tokens that actually carry identity: not generic, not a legal form, len > 1.

    'ALPHA GENERAL TRADING FZE' -> ['ALPHA']. This is the hand-written floor;
    section 3 replaces the judgement with IDF computed over the real list.
    """
    suffix = find_legal_suffix(name)
    out = []
    for tok in strip_legal_suffix(name).split():
        if tok in GENERIC_CORPORATE_TOKENS or tok == suffix or len(tok) < 2:
            continue
        out.append(tok)
    return out


_LEADING = sorted((normalize(x) for x in LEADING_LEGAL_FORMS), key=len, reverse=True)
_TRAILING = sorted({normalize(x) for x in LEGAL_SUFFIXES if normalize(x)}, key=len, reverse=True)


def strip_legal_forms(name: str) -> str:
    """Entity stem with EVERY legal form removed, from both ends, repeatedly.

    strip_legal_suffix() removes one trailing form, which leaves "PVT" behind in
    "MAROC INTERNATIONAL PVT LTD" and "CO" in "CHINA 49 GROUP CO., LIMITED", and
    ignores Russian-style leading forms ("OOO STROYINVEST"). Blocking needs the
    bare identity, so this keeps stripping until nothing changes. If stripping
    would leave nothing (a firm literally named "TRUST"), the name is returned
    as-is.
    """
    s = normalize(name)
    original = s
    changed = True
    while changed and s:
        changed = False
        for form in _TRAILING:
            if s == form:
                break
            if s.endswith(" " + form):
                s, changed = s[: -len(form) - 1].strip(), True
                break
        for form in _LEADING:
            if s.startswith(form + " "):
                s, changed = s[len(form) + 1:].strip(), True
                break
    return s or original


def normalize_country(raw: str | None) -> str | None:
    """ISO 3166 alpha-3 code for a country string, or None if it is not one.

    'Russia', 'Russian Federation' and 'RUS' all give 'RUS'. OFAC's 'Region: X'
    prefix is ignored. None means "cannot say": a state or province ('Jalisco'),
    a historic state ('USSR'), a disputed region ('Crimea') or noise. Callers
    must treat None as NOT DECISIVE — failing to normalise a country must never
    turn into a conflict that clears a sanctions hit.
    """
    if not raw or not raw.strip():
        return None
    norm = normalize(raw)
    if norm.startswith("REGION "):
        norm = norm[len("REGION "):]
    if norm in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[norm]
    import pycountry  # local import: only the adjudicator needs it

    for candidate in (raw.strip(), norm):
        try:
            return pycountry.countries.lookup(candidate).alpha_3
        except LookupError:
            continue
    return None

