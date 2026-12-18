"""versions.py — what 'nothing that produced the answer has changed' means in practice.

list_version: changes whenever the sanctions list or the name index is reloaded.
pipeline_version: changes whenever the code, prompt, model or settings that
decide an outcome change.
"""

from __future__ import annotations

import re

import pytest

from screening.versions import OUTCOME_SOURCES, code_fingerprint, list_version, pipeline_version


# ---- code fingerprint --------------------------------------------------------------

def test_code_fingerprint_changes_when_a_source_file_changes(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_text("X = 1\n")
    b.write_text("Y = 2\n")
    before = code_fingerprint([a, b])
    assert code_fingerprint([a, b]) == before                   # stable
    b.write_text("Y = 3\n")
    assert code_fingerprint([a, b]) != before


def test_code_fingerprint_depends_on_which_file_holds_what(tmp_path):
    """Moving text between files is a change too (the path is part of the hash)."""
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_text("1")
    b.write_text("2")
    first = code_fingerprint([a, b])
    a.write_text("2")
    b.write_text("1")
    assert code_fingerprint([a, b]) != first


def test_outcome_sources_cover_the_deciding_code():
    names = {p.name for p in OUTCOME_SOURCES}
    for f in ("names.py", "reference_tables.py", "blocking.py", "rules.py", "rules_adjudicator.py",
              "schemas.py", "validate.py", "llm.py", "graph.py", "profiles.py", "adjudicate_v1.md"):
        assert f in names, f
    assert all(p.exists() for p in OUTCOME_SOURCES)


# ---- pipeline version ----------------------------------------------------------------

BASE = dict(judge_kind="llm", model="gemini-2.5-flash", prompt_sha="3fa2c91d07be", k=5, floor=0.5,
            trigram_threshold=0.3, code="c0de")


@pytest.mark.parametrize("change", [
    {"judge_kind": "a1"}, {"model": "openai/gpt-oss-120b"}, {"prompt_sha": "000000000000"},
    {"k": 10}, {"floor": 0.6}, {"trigram_threshold": 0.4}, {"code": "c0de2"},
])
def test_pipeline_version_changes_with_every_setting(change):
    assert pipeline_version(**(BASE | change)) != pipeline_version(**BASE)


def test_pipeline_version_is_stable_and_short():
    v = pipeline_version(**BASE)
    assert v == pipeline_version(**BASE) and re.fullmatch(r"[0-9a-f]{16}", v)


# ---- list version (real Postgres) -----------------------------------------------------

def test_list_version_is_stable(conn):
    assert list_version(conn) == list_version(conn)


def test_list_version_changes_when_the_index_is_rebuilt(conn):
    """build_name_index drops and recreates sdn_names: a new file on disk, a new version."""
    from phase3_blocking.build_name_index import DDL, INDEXES, build_rows

    before = list_version(conn)
    with conn.cursor() as cur:
        rows = build_rows(cur)
        cur.execute(DDL)
        with cur.copy("COPY sdn_names (uid, entry_type, name_kind, is_weak, display, name_norm, "
                      "stem, phonetic_keys, acronyms) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(r)
        cur.execute(INDEXES)
    assert list_version(conn) != before
