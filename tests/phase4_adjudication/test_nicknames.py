"""Nicknames (Phase 4 plan §7): carried forward from Phase 3's known limitation.

Blocking measured 16/20 'nickname + one surname' records shortlisted (Pepe
Lopez, Paco Gonzalez missed). The fix is in blocking (query expansion +
nickname-aware token_sim) and in the adjudicator prompt (nickname facts).
"""

from __future__ import annotations

import pytest

from common.names import normalize
from common.reference_tables import NICKNAME_GROUPS, NICKNAME_MAP
from phase3_blocking.blocking import Blocker, nickname_variants, token_sim
from tests.phase3_blocking.helpers import FakeConnection, name_row


# ---- the table ------------------------------------------------------------------

def test_groups_are_well_formed():
    for g in NICKNAME_GROUPS:
        assert len(g) >= 2
        assert all(t == normalize(t) and t.isalpha() for t in g), g


def test_no_token_in_two_groups():
    """Each nickname must point at exactly one name, or expansion would be ambiguous
    (BETO could be Alberto or Roberto — such tokens stay out of the table)."""
    seen = {}
    for i, g in enumerate(NICKNAME_GROUPS):
        for t in g:
            assert t not in seen, f"{t} in groups {seen[t]} and {i}"
            seen[t] = i


@pytest.mark.parametrize("nick, full", [
    ("BILL", "WILLIAM"), ("WILL", "WILLIAM"), ("JACK", "JOHN"), ("BOB", "ROBERT"),
    ("PEPE", "JOSE"), ("PACO", "FRANCISCO"), ("CHUCHO", "JESUS"), ("LUPE", "GUADALUPE"),
    ("SASHA", "ALEKSANDR"), ("SASHA", "ALEXANDER"), ("DIMA", "DMITRY"), ("VOLODYA", "VLADIMIR"),
    ("MISHA", "MIKHAIL"), ("KOLYA", "NIKOLAI"), ("ZHENYA", "YEVGENIY"),
])
def test_plan_pairs_present(nick, full):
    """Every pair named in the Phase 4 plan §7."""
    assert full in NICKNAME_MAP[nick] and nick in NICKNAME_MAP[full]


def test_map_is_symmetric():
    for a, sibs in NICKNAME_MAP.items():
        for b in sibs:
            assert a in NICKNAME_MAP[b]


# ---- token_sim -----------------------------------------------------------------

@pytest.mark.parametrize("a, b", [("PEPE", "JOSE"), ("JOSE", "PEPE"), ("PACO", "FRANCISCO"), ("BILL", "WILLIAM")])
def test_nickname_pair_scores_095(a, b):
    assert token_sim(a, b) == 0.95


def test_identity_still_one_and_non_nicknames_unchanged():
    assert token_sim("PEPE", "PEPE") == 1.0
    assert token_sim("PEPE", "PEDRO") < 0.95


# ---- query expansion -------------------------------------------------------------------

@pytest.mark.parametrize("norm, expected", [
    ("PEPE LOPEZ", {"JOSE LOPEZ", "CHEPE LOPEZ"}),
    ("JOSE LOPEZ", {"PEPE LOPEZ", "CHEPE LOPEZ"}),     # symmetric: a list alias may be the nickname
    ("MOHAMMED HASSAN", set()),                       # no nickname tokens: no extra queries
    ("BILL SMITH", {"WILL SMITH", "WILLIAM SMITH"}),
])
def test_nickname_variants(norm, expected):
    assert set(nickname_variants(norm)) == expected


def test_variants_are_capped_and_deterministic():
    norm = "BILL BOB JACK PEPE PACO SASHA"
    v = nickname_variants(norm)
    assert v == nickname_variants(norm)
    assert len(v) <= 8
    assert norm not in v


def test_blocker_runs_generation_for_each_variant():
    names = [name_row(24705, "Jose Lopez"), name_row(9, "Pepe Garcia")]
    conn = FakeConnection(generated=[(24705, "trigram")], names=names, stems=["X"])
    b = Blocker(conn)
    out = b.block("Pepe Lopez", "individual")
    queries = [p["q"] for sql, p in conn.executed if p and "q" in p]
    assert queries[0] == "PEPE LOPEZ" and "JOSE LOPEZ" in queries[1:]
    assert out[0].uid == 24705
    assert out[0].score == pytest.approx(0.975)          # (0.95 + 1.0) / 2 in both directions


def test_entities_are_not_expanded():
    conn = FakeConnection(generated=[], names=[], stems=["X"])
    Blocker(conn).block("Bill Trading", "entity")
    assert [p["q"] for sql, p in conn.executed if p and "q" in p] == ["BILL TRADING"]


# ---- the documented misses, against the real list ------------------------------------------

CROWDED_SURNAME = pytest.mark.xfail(strict=True, reason=(
    "Not a nickname problem: 40 listed people are named LOPEZ, and the entry's full name has "
    "a middle name the query lacks ('Jose Francisco LOPEZ'). Even the full-name query "
    "'Jose Lopez' ranks it only 7th; 'Pepe Lopez' ranks it 11th, one past k=10."))


@pytest.mark.parametrize("query, uid", [
    pytest.param("Pepe Lopez", 24705, marks=CROWDED_SURNAME),
    ("Pepe Rodriguez", 49765), ("Paco Gonzalez", 58038), ("Paco Flores", 46492),
])
def test_documented_nickname_misses_now_found(blocker, query, uid):
    """The four misses listed in blocking.md 'Known limitation: nicknames'."""
    assert any(c.uid == uid for c in blocker.block(query, "individual"))

