"""Versions that go into the cache key.

list_version(conn)   changes when the sanctions list or the name index is reloaded.
pipeline_version()   changes when anything that decides an outcome changes: the
                     code, the prompt, the model, the judge, the operating point.

Both are computed, never typed by hand: a version someone has to remember to
bump is a version someone will forget to bump.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Every source file whose content can change a disposition. Docs, tests and the
# batch runners are deliberately absent: they do not decide outcomes.
OUTCOME_SOURCES: tuple[Path, ...] = tuple(ROOT / p for p in (
    "common/names.py",
    "common/reference_tables.py",
    "phase3_blocking/blocking.py",
    "phase4_adjudication/schemas.py",
    "phase4_adjudication/profiles.py",
    "phase4_adjudication/rules.py",
    "phase4_adjudication/rules_adjudicator.py",
    "phase4_adjudication/llm.py",
    "phase4_adjudication/validate.py",
    "phase4_adjudication/graph.py",
    "phase4_adjudication/prompts/adjudicate_v1.md",
))

TABLES = ("sdn_entries", "sdn_aliases", "sdn_features", "sdn_addresses", "sdn_names")


def code_fingerprint(paths=OUTCOME_SOURCES) -> str:
    """SHA-256 over each file's path and bytes, first 16 hex characters."""
    h = hashlib.sha256()
    for p in paths:
        p = Path(p).resolve()
        label = p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else p.as_posix()
        h.update(label.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def pipeline_version(*, judge_kind: str, model: str | None, prompt_sha: str | None, k: int, floor: float,
                     trigram_threshold: float, code: str) -> str:
    blob = (f"judge={judge_kind}|model={model}|prompt={prompt_sha}|k={k}|floor={floor}"
            f"|trigram={trigram_threshold}|code={code}")
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def list_version(conn) -> str:
    """A cheap fingerprint of the loaded list (a few milliseconds).

    pg_relation_filenode() is the file on disk that holds a table. It changes
    whenever the table is dropped and recreated or truncated — which is exactly
    what load_sdn --reset and build_name_index do. The row counts catch an
    append-only load. Plain UPDATEs to rows would not be caught; nothing in this
    project updates the list in place.
    """
    parts = []
    with conn.cursor() as cur:
        for t in TABLES:
            cur.execute("SELECT pg_relation_filenode(%s::regclass)", (t,))
            parts.append(f"{t}:{cur.fetchone()[0]}")
        cur.execute("SELECT (SELECT count(*) FROM sdn_entries), (SELECT count(*) FROM sdn_names)")
        parts.append("counts:%s:%s" % cur.fetchone())
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
