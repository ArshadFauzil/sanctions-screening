"""The cache key: when may a previous answer be reused?

Only when nothing that produced it has changed. Three things produce an answer:

  1. the customer record, as the pipeline sees it (customer_fingerprint),
  2. the sanctions list and its name index      (versions.list_version),
  3. the pipeline: code, prompt, model, settings (versions.pipeline_version).

The key is SHA-256 over all three. If any part changes, the key changes, and
the old entry is simply never found again: no explicit invalidation needed.
"""

from __future__ import annotations

import hashlib

from common.names import normalize, normalize_country


def _country(raw: str | None) -> str:
    """ISO code when one exists ('Iran', 'IRN', 'Iran, Islamic Republic of' -> IRN).
    A string with no ISO code ('Region: Crimea') is kept, normalised and marked
    with '?', so two different unknown places never share a key."""
    if not raw or not raw.strip():
        return ""
    iso = normalize_country(raw)
    return iso if iso else "?" + normalize(raw)


def customer_fingerprint(record: dict) -> str:
    """The customer as the pipeline sees it, in a readable canonical form.

    Uses the same normalize() as blocking, so 'Hassan  Mofakhami-Shahrestani'
    and 'HASSAN MOFAKHAMI SHAHRESTANI' — which blocking cannot tell apart —
    share a fingerprint. query_id and any benchmark labels are ignored: who
    asked does not change the answer.
    """
    a = record.get("query_attributes") or {}
    st = record["subject_type"]
    name = normalize(record["query_name"])
    if st == "individual":
        yob = a.get("year_of_birth")
        parts = [st, name, "" if yob is None else str(int(yob)), normalize(a.get("city") or ""),
                 _country(a.get("country"))]
    else:
        parts = [st, name, _country(a.get("registration_country"))]
    return "|".join(parts)


def cache_key(record: dict, list_version: str, pipeline_version: str) -> str:
    blob = f"{customer_fingerprint(record)}|list:{list_version}|pipeline:{pipeline_version}"
    return hashlib.sha256(blob.encode()).hexdigest()
