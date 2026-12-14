"""A1 — the rules-only adjudicator (Phase 5 plan §7): the baseline the LLM must beat.

It answers the same factual questions as the LLM (is it the same name? the same
city?) through the same schema, so it plugs into the same graph, passes the
same validation, and feeds the same decide(). Only the source of the verdicts
differs, which is exactly what the A1-vs-A2 comparison needs.

How a name verdict is reached (individuals):
  1. normalised equality (spacing and punctuation aside)  -> match / identical
  2. token alignment: each customer token links to at most one listed token if
     they are equal, nickname or spelling siblings in the reference tables, a
     consistent initial, or Jaro-Winkler >= TAU_MATCH (a typo)
  3. an unlinked given name (first customer token) -> mismatch / different_given_name;
     an unlinked surname (last) -> mismatch / different_surname; particles
     (AL, BIN, ...) are ignored
  4. otherwise match (or partial for an initial), with the most specific reason
Entities compare their identifying words: legal forms, articles and a branch
qualifier ('(Dubai Branch)') are ignored; an unlinked customer word is a
mismatch; a listed word the customer lacks makes the name partial
(word_missing); a one-token customer name equal to the listed initials is an
acronym.

TAU_MATCH is a starting value. Phase 5 tunes it on dev (zero missed hits, fewest
escalations) with the same effort budget as the prompt.
"""

from __future__ import annotations

import re

from rapidfuzz.distance import OSA, JaroWinkler

from common.names import normalize, strip_legal_forms, strip_legal_suffix
from common.reference_tables import (
    DROPPABLE_PARTICLES,
    GENERIC_CORPORATE_TOKENS,
    LEADING_LEGAL_FORMS,
    LEGAL_SUFFIXES,
    NICKNAME_MAP,
    TRANSLITERATION_MAP,
)
from phase3_blocking.blocking import individual_score
from phase4_adjudication.llm import JudgeResult
from phase4_adjudication.schemas import Adjudication, CandidateJudgement, NameReason, NameVerdict

TAU_MATCH = 0.88        # a token pair at or above this Jaro-Winkler is the same token, misspelt
TAU_CITY = 0.90
# Words that never identify a company: every word of every legal form
# ('LIMITED LIABILITY COMPANY' -> LIMITED, LIABILITY, COMPANY), articles and
# conjunctions, and branch labels. GENERIC words (TRADING, INVESTMENT) are NOT
# ignored: 'JSC SERVICE REESTR' is not 'ZAO REESTR'. They are only forgiven when
# the CUSTOMER adds one the listed name lacks.
LEGAL_FORM_WORDS = frozenset(t for f in (*LEGAL_SUFFIXES, *LEADING_LEGAL_FORMS) for t in normalize(f).split())
STOPWORDS = frozenset({"THE", "AND", "OF", "FOR", "BRANCH", "BR", "OFFICE"})
IGNORABLE_ENTITY_TOKENS = LEGAL_FORM_WORDS | STOPWORDS
_BRANCH = re.compile(r"\([^)]*\bbranch\b[^)]*\)", re.I)          # '(Dubai Branch)', '(Hong Kong Branch)'
VERDICT_RANK = {NameVerdict.MATCH: 2, NameVerdict.PARTIAL: 1, NameVerdict.MISMATCH: 0}


def _link(a: str, b: str, min_fuzzy_len: int = 3) -> tuple[float, str] | None:
    """How two tokens are the same token, if they are. Fuzzy links (typos) only
    between words of at least min_fuzzy_len letters: 3 for people's names (a
    typo in 'Kim' must not clear a hit), 4 for company words, where short tokens
    are mostly codes and acronyms (AUTM vs ATM are different companies)."""
    if a == b:
        return 1.0, "exact"
    if b in NICKNAME_MAP.get(a, ()):
        return 0.95, "nickname"
    if b in TRANSLITERATION_MAP.get(a, ()):
        return 0.95, "transliteration"
    if (len(a) == 1 or len(b) == 1) and a[0] == b[0]:
        return 0.9, "initial"
    if min(len(a), len(b)) < min_fuzzy_len:
        return None
    jw = JaroWinkler.similarity(a, b)
    if jw >= TAU_MATCH:
        return jw, "typo"
    # One slip — a substitution, insertion, deletion or swap. Jaro-Winkler
    # punishes a wrong FIRST letter ('dndrey' / 'Andrey') far more than an
    # analyst would.
    if OSA.distance(a, b) <= 1:
        return TAU_MATCH, "typo"
    return None


def _compact(q: list[str], t: list[str]) -> list[str]:
    """Join adjacent listed tokens that a customer token spells as one word
    (ALFAISAL vs AL FAISAL)."""
    out, i = [], 0
    while i < len(t):
        if i + 1 < len(t) and t[i] + t[i + 1] in q:
            out.append(t[i] + t[i + 1])
            i += 2
        else:
            out.append(t[i])
            i += 1
    return out


def _align(q: list[str], t: list[str], min_fuzzy_len: int = 3) -> tuple[dict[int, tuple[int, str]], set[int]]:
    """Greedy one-to-one token links, best first. Returns {q index: (t index, kind)}
    and the set of linked t indices."""
    pairs = []
    for i, a in enumerate(q):
        for j, b in enumerate(t):
            link = _link(a, b, min_fuzzy_len)
            if link:
                pairs.append((-link[0], i, j, link[1]))
    links, used_t = {}, set()
    for _, i, j, kind in sorted(pairs):
        if i not in links and j not in used_t:
            links[i] = (j, kind)
            used_t.add(j)
    return links, used_t


def _individual(customer: str, listed: str) -> tuple[NameVerdict, NameReason]:
    q, t = normalize(customer).split(), normalize(listed).split()
    t = _compact(q, t)
    q = _compact(t, q)
    if q == t:
        return NameVerdict.MATCH, NameReason.IDENTICAL
    links, used_t = _align(q, t)
    unlinked = [i for i in range(len(q)) if i not in links and q[i] not in DROPPABLE_PARTICLES]
    if 0 in unlinked:
        return NameVerdict.MISMATCH, NameReason.DIFFERENT_GIVEN_NAME
    if len(q) > 1 and len(q) - 1 in unlinked:
        return NameVerdict.MISMATCH, NameReason.DIFFERENT_SURNAME
    kinds = {k for _, k in links.values()}
    missing = [j for j in range(len(t)) if j not in used_t and t[j] not in DROPPABLE_PARTICLES]
    if "initial" in kinds:
        return NameVerdict.PARTIAL, NameReason.INITIAL
    for kind, reason in (("nickname", NameReason.NICKNAME), ("transliteration", NameReason.TRANSLITERATION),
                         ("typo", NameReason.TYPO)):
        if kind in kinds:
            return NameVerdict.MATCH, reason
    if missing or unlinked:
        return NameVerdict.MATCH, NameReason.TOKEN_MISSING
    return NameVerdict.MATCH, NameReason.WORD_ORDER if sorted(q) == sorted(t) else NameReason.IDENTICAL


def _initials(s: str) -> str:
    return "".join(tok[0] for tok in s.split())


def _content_tokens(norm: str, other_norm: str) -> list[str]:
    """The words that identify the company. Dropped: legal-form words, stopwords,
    single LETTERS (S.A. -> S A; digits are kept: NEW HOLDING 1 is not NEW
    HOLDING 2), and any word one typo away from a legal-form word that the OTHER
    name actually contains ('uAO' when the listed name has ZAO). Context matters:
    'GAS' is one letter from the legal form SAS, so without it 'PARS GAS' would
    lose its distinguishing word."""
    other_forms = {w for w in other_norm.split() if w in LEGAL_FORM_WORDS}
    out = []
    for tok in norm.split():
        if (len(tok) == 1 and tok.isalpha()) or tok in IGNORABLE_ENTITY_TOKENS:
            continue
        if any(OSA.distance(tok, w) <= 1 for w in other_forms):
            continue
        out.append(tok)
    return out


def _entity(customer: str, listed: str) -> tuple[NameVerdict, NameReason]:
    customer, listed = _BRANCH.sub(" ", customer), _BRANCH.sub(" ", listed)
    qn, tn = normalize(customer), normalize(listed)
    if qn == tn:
        return NameVerdict.MATCH, NameReason.IDENTICAL
    if len(qn.split()) == 1 and len(qn) >= 3 and qn in {
            _initials(tn), _initials(strip_legal_suffix(listed)), _initials(strip_legal_forms(listed))}:
        return NameVerdict.PARTIAL, NameReason.ACRONYM
    q, t = _content_tokens(qn, tn), _content_tokens(tn, qn)
    t = _compact(q, t)
    q = _compact(t, q)
    links, used_t = _align(q, t, min_fuzzy_len=4)
    if any(i not in links and q[i] not in GENERIC_CORPORATE_TOKENS for i in range(len(q))):
        return NameVerdict.MISMATCH, NameReason.DIFFERENT_ENTITY_NAME
    if any(j not in used_t for j in range(len(t))):
        return NameVerdict.PARTIAL, NameReason.WORD_MISSING
    kinds = {k for _, k in links.values()}
    if "transliteration" in kinds:
        return NameVerdict.MATCH, NameReason.TRANSLITERATION
    if "typo" in kinds:
        return NameVerdict.MATCH, NameReason.TYPO
    if q != t and sorted(q) == sorted(t):
        return NameVerdict.MATCH, NameReason.WORD_ORDER
    return NameVerdict.MATCH, NameReason.LEGAL_FORM


def name_verdict(customer: str, listed_names: list[str], subject_type: str) -> tuple[NameVerdict, NameReason, str]:
    """Best verdict over the candidate's names: match beats partial beats mismatch;
    ties go to the most similar name, then to the earlier one."""
    judge = _individual if subject_type == "individual" else _entity
    q = normalize(customer).split()
    best = None
    for pos, name in enumerate(listed_names):
        v, r = judge(customer, name)
        key = (VERDICT_RANK[v], individual_score(q, normalize(name).split()), -pos)
        if best is None or key > best[0]:
            best = (key, v, r, name)
    return best[1], best[2], best[3]


def _listed_cities(places) -> list[str]:
    out = []
    for p in places:
        if isinstance(p, str):
            out += [part.strip() for part in p.split(",")[:-1] if part.strip()]
        elif p.city:
            out.append(p.city)
    return out


def city_verdict(customer_city: str | None, places) -> tuple[str, str | None]:
    """('agree' | 'disagree' | 'absent', the listed city quoted as evidence)."""
    cities = _listed_cities(places)
    if not customer_city or not cities:
        return "absent", None
    mine = normalize(customer_city)
    for c in cities:
        if normalize(c) == mine or JaroWinkler.similarity(normalize(c), mine) >= TAU_CITY:
            return "agree", c
    return "disagree", cities[0]


class RulesJudge:
    """Same call signature as llm.LLMJudge: (case input, errors) -> JudgeResult.

    kind 'a1' labels its decisions 'a1:name_mismatch' / 'a1+rules', distinct
    from the precheck's 'rules:<rule>' and the LLM's 'llm:...'."""

    kind = "a1"

    def __call__(self, case: dict, errors: list[str] | None = None) -> JudgeResult:
        cust = case["customer"]
        out = []
        for c in case["candidates"]:
            v, r, best = name_verdict(cust["name"], c["names"], cust["type"])
            if cust["type"] == "individual":
                cv, ev = city_verdict(cust.get("city"), c.get("listed_places", []))
            else:
                cv, ev = "absent", None
            out.append(CandidateJudgement(candidate_id=c["id"], name_verdict=v, name_reason=r,
                                          customer_name_evidence=cust["name"], listed_name_evidence=best,
                                          city_verdict=cv, city_evidence=ev))
        meta = {"model": "rules", "prompt_sha": None, "cache_hit": False,
                "input_tokens": 0, "output_tokens": 0, "latency_ms": 0}
        return JudgeResult(Adjudication(judgements=out), None, meta)
