"""Hand-curated reference data for name perturbation and blocking (plan sections 2.1, 3).

These three tables are the domain knowledge in this project. A generic
implementation would omit them and its recall on transliteration and
legal-suffix variants would be poor. They belong in version control where a
reviewer can see them.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 1. Transliteration equivalence groups.
#
# Each frozenset is a set of spellings that refer to the same underlying name.
# Romanisation of Arabic, Persian, Cyrillic and Chinese names is not
# standardised, so the same person is spelled differently by different banks,
# news outlets and government agencies. This is the single largest source of
# real name variance in sanctions screening.
#
# Used in two directions:
#   - perturbation: replace a token with a sibling from its group
#   - blocking (optional): expand a query token to its whole group
# ---------------------------------------------------------------------------
TRANSLITERATION_GROUPS: tuple[frozenset[str], ...] = (
    # Arabic / Persian given names
    frozenset({"MOHAMMED", "MOHAMED", "MUHAMMAD", "MUHAMED", "MOHAMMAD", "MEHMET", "MOHD"}),
    frozenset({"AHMED", "AHMAD", "AHMET", "AHMOUD"}),
    frozenset({"ABDUL", "ABDEL", "ABD AL", "ABDALLA", "ABDULLAH", "ABDALLAH", "ABDULLA"}),
    frozenset({"HUSSEIN", "HUSSAIN", "HUSAYN", "HUSEIN", "HOSSEIN"}),
    frozenset({"HASSAN", "HASAN", "HASSEN"}),
    frozenset({"YUSUF", "YOUSEF", "YOUSSEF", "YUSSEF", "JOSEPH"}),
    frozenset({"IBRAHIM", "IBRAHEEM", "EBRAHIM"}),
    frozenset({"KHALID", "KHALED", "HALID"}),
    frozenset({"OMAR", "UMAR", "OMER"}),
    frozenset({"ALI", "ALY", "ALEE"}),
    frozenset({"SAEED", "SAID", "SAYYID", "SAYED", "SAEID"}),
    frozenset({"JAMAL", "GAMAL", "DJAMAL"}),
    frozenset({"FAISAL", "FAYSAL", "FEISAL"}),
    frozenset({"MAHMOUD", "MAHMUD", "MAHMOOD"}),
    frozenset({"RASHID", "RASHEED", "RACHID"}),
    frozenset({"SULEIMAN", "SULAIMAN", "SOLEIMANI", "SULAYMAN"}),
    frozenset({"TARIQ", "TAREQ", "TARIK", "TAREK"}),
    frozenset({"ZAYN", "ZAIN", "ZEIN", "ZAYNE"}),
    # Arabic particles (also handled as droppable tokens)
    frozenset({"BIN", "IBN", "BEN"}),
    frozenset({"AL", "EL", "AL-", "EL-"}),
    # Cyrillic-origin
    frozenset({"ALEKSANDR", "ALEXANDER", "ALEXANDR", "OLEKSANDR"}),
    frozenset({"DMITRY", "DMITRI", "DMITRII", "DIMITRY"}),
    frozenset({"SERGEY", "SERGEI", "SERGUEI", "SERHIY"}),
    frozenset({"YEVGENY", "EVGENY", "EVGENII", "YEVGENIY"}),
    frozenset({"MIKHAIL", "MICHAIL", "MYKHAILO"}),
    frozenset({"VIKTOR", "VICTOR"}),
    frozenset({"IGOR", "IHOR"}),
    frozenset({"OOO", "LLC", "O.O.O."}),          # Russian limited-liability form
    frozenset({"ZAO", "OAO", "PAO", "JSC", "OJSC"}),
    frozenset({"STROY", "STROI"}),
    frozenset({"NEFT", "NEFTE", "NAFT"}),
    # Chinese romanisation
    frozenset({"ZHANG", "CHANG"}),
    frozenset({"LI", "LEE", "LY"}),
    frozenset({"WANG", "WONG"}),
    frozenset({"CHEN", "CHAN"}),
    frozenset({"HUANG", "HWANG"}),
)

# token -> sorted list of sibling spellings
TRANSLITERATION_MAP: dict[str, tuple[str, ...]] = {}
for _group in TRANSLITERATION_GROUPS:
    for _tok in _group:
        TRANSLITERATION_MAP[_tok] = tuple(sorted(_group - {_tok}))

# Name particles that customer records frequently omit.
DROPPABLE_PARTICLES = frozenset({"BIN", "IBN", "BEN", "AL", "EL", "ABU", "BINT", "VAN", "VON", "DE", "DA", "DEL"})


# ---------------------------------------------------------------------------
# 2. Legal-form suffixes.
#
# Canonicalised away before entity name comparison, but kept as a separate
# field: a suffix implies a jurisdiction (OOO -> Russia, FZE -> UAE), which is
# weak corroborating evidence the adjudicator may use. Never discard it.
# ---------------------------------------------------------------------------
LEGAL_SUFFIXES: tuple[str, ...] = (
    "LLC", "L.L.C.", "L L C", "LTD", "LTD.", "LIMITED", "CO", "CO.", "COMPANY",
    "INC", "INC.", "INCORPORATED", "CORP", "CORP.", "CORPORATION",
    "PLC", "GMBH", "MBH", "AG", "SA", "S.A.", "SAS", "SARL", "S.A.R.L.",
    "BV", "B.V.", "NV", "N.V.", "AB", "AS", "A/S", "OY", "SPA", "S.P.A.", "SRL",
    "PJSC", "JSC", "OJSC", "CJSC", "OOO", "ZAO", "OAO", "PAO",
    "FZE", "FZCO", "FZ-LLC", "DMCC", "LLP", "LP", "PTE", "PTE.", "PVT", "PVT.",
    "SDN BHD", "BHD", "TRUST", "FOUNDATION", "GROUP HOLDING",
)

# Suffixes safe to substitute for one another when perturbing (same rough role).
SUBSTITUTABLE_SUFFIXES: tuple[str, ...] = (
    "LLC", "LTD", "LIMITED", "INC", "CORP", "CO", "GMBH", "SA", "BV",
    "PJSC", "JSC", "OOO", "FZE", "FZCO", "DMCC", "PTE", "PLC",
)

# Suffix -> jurisdiction it implies. Weak evidence only.
SUFFIX_JURISDICTION_HINT: dict[str, str] = {
    "OOO": "Russia", "ZAO": "Russia", "OAO": "Russia", "PAO": "Russia",
    "GMBH": "Germany", "AG": "Germany/Switzerland", "MBH": "Austria",
    "FZE": "United Arab Emirates", "FZCO": "United Arab Emirates",
    "DMCC": "United Arab Emirates", "PJSC": "United Arab Emirates/Russia",
    "SARL": "France/Luxembourg", "SAS": "France", "BV": "Netherlands",
    "NV": "Netherlands/Belgium", "PTE": "Singapore", "SDN BHD": "Malaysia",
    "SPA": "Italy", "SRL": "Italy", "OY": "Finland", "AB": "Sweden",
}


# ---------------------------------------------------------------------------
# 3. Generic corporate tokens.
#
# These carry no identity. Two unrelated firms both called "... General
# Trading ..." are not related. Kept as a hand-written floor; the real weights
# come from the IDF table computed over the loaded entity names (build_idf in
# make_benchmark.py), because "PETROLEUM" is generic on a list dominated by
# energy sanctions but distinctive elsewhere. Use both: IDF for scoring, this
# list for the prompt rule and for choosing acronym letters.
# ---------------------------------------------------------------------------
GENERIC_CORPORATE_TOKENS: frozenset[str] = frozenset({
    "GENERAL", "TRADING", "TRADE", "INTERNATIONAL", "INTL", "GROUP", "HOLDING",
    "HOLDINGS", "COMPANY", "ENTERPRISE", "ENTERPRISES", "INDUSTRIES",
    "INDUSTRIAL", "SERVICES", "SERVICE", "SUPPLY", "IMPORT", "EXPORT",
    "COMMERCIAL", "COMMERCE", "BUSINESS", "DEVELOPMENT", "INVESTMENT",
    "INVESTMENTS", "MANAGEMENT", "PARTNERS", "ASSOCIATES", "SOLUTIONS",
    "SYSTEMS", "TECHNOLOGY", "TECHNOLOGIES", "GLOBAL", "WORLD", "WORLDWIDE",
    "NATIONAL", "STATE", "PUBLIC", "PRIVATE", "JOINT", "STOCK", "AND", "OF",
    "THE", "FOR", "CENTER", "CENTRE", "OFFICE", "AGENCY", "BUREAU", "FIRM",
})


# Shortest acronym blocking will look up, and the benchmark will generate
# (domain-owner decision, Oct 2026). A 2-letter "acronym" such as AS or TS is
# shared by dozens of listed entities (AS: 100) and is a long shot for a true
# match: the name carries almost no evidence, so the shortlist would be a tie
# group the adjudicator can only escalate. Applied in three places:
#   build_name_index.acronyms()            what the index stores
#   Blocker._query_acronym_inputs()        what a query may be / expand to
#   perturbations.p_acronym()              what the benchmark tests
MIN_ACRONYM_LENGTH = 3


# Legal forms written BEFORE the name (Russian/CIS convention): "OOO STROYINVEST",
# "LIMITED LIABILITY COMPANY INVENT". Used only by strip_legal_forms() for
# blocking; the benchmark generator is unaffected.
LEADING_LEGAL_FORMS: tuple[str, ...] = (
    "PUBLIC JOINT STOCK COMPANY", "OPEN JOINT STOCK COMPANY", "CLOSED JOINT STOCK COMPANY",
    "JOINT STOCK COMPANY", "LIMITED LIABILITY COMPANY", "STATE UNITARY ENTERPRISE",
    "FEDERAL STATE UNITARY ENTERPRISE", "OOO", "ZAO", "OAO", "PAO", "AO", "PJSC", "OJSC",
    "CJSC", "JSC", "LLC", "TOO", "IP", "CHP",
)


# ---------------------------------------------------------------------------
# 4. Country aliases (Phase 4).
#
# The precheck compares a customer's country with the countries an SDN entry
# lists. pycountry knows ISO names and codes; this table adds what it does not:
# OFAC's own spellings ("Burma", "Korea, North", "Congo, Democratic Republic
# of the"), common short forms ("UAE", "UK", "DPRK") and territories. Keys are
# normalize()d strings; values are ISO 3166 alpha-3 codes (XKX for Kosovo, the
# code banks and the EU use; it has no ISO entry).
#
# Deliberately absent: historic states (USSR, ex-Yugoslavia, Serbia and
# Montenegro) and disputed regions (Crimea, Kashmir). They cannot be mapped to
# one present-day country, so they normalise to None — "not decisive" — and the
# precheck never clears on them.
# ---------------------------------------------------------------------------
COUNTRY_ALIASES: dict[str, str] = {
    "RUSSIA": "RUS", "THE RUSSIAN FEDERATION": "RUS",
    "BURMA": "MMR",
    "DPRK": "PRK", "NORTH KOREA": "PRK", "KOREA NORTH": "PRK", "DEMOCRATIC PEOPLE S REPUBLIC OF KOREA": "PRK",
    "SOUTH KOREA": "KOR", "KOREA SOUTH": "KOR",
    "DRC": "COD", "CONGO DEMOCRATIC REPUBLIC OF THE": "COD", "DEMOCRATIC REPUBLIC OF THE CONGO": "COD",
    "CONGO REPUBLIC OF THE": "COG", "REPUBLIC OF THE CONGO": "COG",
    "THE GAMBIA": "GMB", "GAMBIA THE": "GMB", "BAHAMAS THE": "BHS", "THE BAHAMAS": "BHS",
    "COMOROS ISLANDS": "COM", "CURACAO": "CUW", "MAN ISLE OF": "IMN", "MACAU": "MAC",
    "UK": "GBR", "U K": "GBR", "ENGLAND": "GBR", "SCOTLAND": "GBR", "WALES": "GBR", "GREAT BRITAIN": "GBR",
    "UAE": "ARE", "U A E": "ARE", "U S A": "USA", "U S": "USA", "UNITED STATES": "USA",
    "HOLLAND": "NLD", "THE NETHERLANDS": "NLD",
    "KOSOVO": "XKX",
    "PALESTINE": "PSE", "PALESTINIAN": "PSE", "PALESTINIAN TERRITORIES": "PSE",
    "WEST BANK": "PSE", "WEST BANK PALESTINIAN AUTHORITY": "PSE",
    "GAZA": "PSE", "GAZA STRIP": "PSE", "GAZA PALESTINIAN AUTHORITY": "PSE", "NORTH GAZA": "PSE",
    "NORTHERN GAZA": "PSE",
    "BOSNIA": "BIH", "BOSNIA HERZEGOVINA": "BIH", "BOSINA HERZEGOVINA": "BIH",
    "PHILLIPINES": "PHL", "THE PHILIPPINES": "PHL",
    "COTE D IVOIRE": "CIV", "IVORY COAST": "CIV",
    "MACEDONIA": "MKD", "NORTH MACEDONIA THE REPUBLIC OF": "MKD",
    "TURKEY": "TUR", "TURKIYE": "TUR",
    "CZECH REPUBLIC": "CZE", "VIETNAM": "VNM", "LAOS": "LAO", "SYRIA": "SYR", "IRAN": "IRN",
    "BOLIVIA": "BOL", "VENEZUELA": "VEN", "TANZANIA": "TZA", "MOLDOVA": "MDA", "TAIWAN": "TWN",
}


# ---------------------------------------------------------------------------
# 5. Nicknames (Phase 4 plan section 7).
#
# A nickname is not a spelling variant, so neither trigram nor phonetic
# similarity connects it: PEPE and JOSE share no letters' worth of trigrams and
# no metaphone key. Phase 3 measured the cost: 'nickname + one surname' records
# were shortlisted 16 times in 20. Each group is one name and its common
# diminutives in the languages that dominate this list (Spanish, Russian) plus
# English. A token belongs to ONE group only: diminutives shared by two names
# (BETO = Alberto or Roberto, ALEX = Aleksandr or Aleksei) are left out, because
# expanding them would be a guess.
#
# Used by blocking (query expansion; token_sim scores a pair 0.95) and by the
# adjudicator prompt, which receives matching pairs as facts.
# ---------------------------------------------------------------------------
NICKNAME_GROUPS: tuple[frozenset[str], ...] = (
    # English
    frozenset({"WILLIAM", "BILL", "WILL"}),
    frozenset({"JOHN", "JACK", "JOHNNY"}),
    frozenset({"ROBERT", "BOB", "BOBBY"}),
    frozenset({"JAMES", "JIM", "JIMMY"}),
    frozenset({"THOMAS", "TOM", "TOMMY"}),
    frozenset({"RICHARD", "DICK", "RICK"}),
    frozenset({"MICHAEL", "MIKE"}),
    frozenset({"EDWARD", "TED", "EDDIE"}),
    # Spanish
    frozenset({"JOSE", "PEPE", "CHEPE"}),
    frozenset({"FRANCISCO", "PACO", "PANCHO", "FRANCO"}),
    frozenset({"JESUS", "CHUCHO", "CHUY"}),
    frozenset({"GUADALUPE", "LUPE", "LUPITA"}),
    frozenset({"IGNACIO", "NACHO"}),
    frozenset({"GUILLERMO", "MEMO"}),
    frozenset({"EDUARDO", "LALO"}),
    frozenset({"ENRIQUE", "QUIQUE"}),
    frozenset({"ANTONIO", "TONO"}),
    frozenset({"ROSARIO", "CHARO"}),
    frozenset({"MANUEL", "MANOLO"}),
    # Russian / Ukrainian
    frozenset({"ALEKSANDR", "ALEXANDER", "ALEXANDR", "OLEKSANDR", "SASHA"}),
    frozenset({"DMITRY", "DMITRI", "DMITRII", "DIMITRY", "DIMA"}),
    frozenset({"VLADIMIR", "VOLODYA", "VOVA"}),
    frozenset({"MIKHAIL", "MICHAIL", "MYKHAILO", "MISHA"}),
    frozenset({"NIKOLAI", "NIKOLAY", "KOLYA"}),
    frozenset({"YEVGENY", "YEVGENIY", "EVGENY", "EVGENII", "ZHENYA"}),
    frozenset({"SERGEY", "SERGEI", "SERGUEI", "SERYOZHA"}),
    frozenset({"ALEKSEI", "ALEKSEY", "ALEXEI", "LYOSHA"}),
    frozenset({"IVAN", "VANYA"}),
    frozenset({"PYOTR", "PETYA"}),
    frozenset({"KONSTANTIN", "KOSTYA"}),
    frozenset({"ANATOLY", "ANATOLIY", "TOLYA"}),
    frozenset({"YURI", "YURIY", "YURA"}),
    frozenset({"GRIGORY", "GRIGORIY", "GRISHA"}),
    frozenset({"BORIS", "BORYA"}),
)

NICKNAME_MAP: dict[str, tuple[str, ...]] = {}
for _group in NICKNAME_GROUPS:
    for _tok in _group:
        NICKNAME_MAP[_tok] = tuple(sorted(_group - {_tok}))

