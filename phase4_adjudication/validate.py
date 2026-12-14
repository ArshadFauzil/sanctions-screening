"""Grounding checks on the model's answer (plan Decision 5).

Every error is a short sentence naming the candidate, because the graph sends
the list back to the model on its one retry. Quotes are compared after
normalize() — case, spacing and punctuation may differ, words may not — so a
model that copies 'HASSAN MOFAKHMI SHAHRASHTANI' passes and a model that
invents 'Hassan SHAHRESTANI-TEHRANI' fails.
"""

from __future__ import annotations

from collections import Counter

from common.names import normalize
from phase4_adjudication.schemas import REASONS_FOR_VERDICT, Adjudication


def validate(adj: Adjudication | None, case: dict) -> list[str]:
    if adj is None:
        return ["no parseable output"]
    cands = {c["id"]: c for c in case["candidates"]}
    customer = case["customer"]
    errors: list[str] = []

    counts = Counter(j.candidate_id for j in adj.judgements)
    for cid, n in counts.items():
        if cid not in cands:
            errors.append(f"{cid} is not a candidate id")
        elif n > 1:
            errors.append(f"{cid} answered {n} times")
    errors += [f"{cid} not answered" for cid in cands if cid not in counts]

    for j in adj.judgements:
        c = cands.get(j.candidate_id)
        if c is None:
            continue
        cid = j.candidate_id
        if j.name_reason not in REASONS_FOR_VERDICT[j.name_verdict]:
            errors.append(f"{cid}: reason {j.name_reason.value} cannot justify verdict {j.name_verdict.value}")
        if normalize(j.customer_name_evidence) != normalize(customer["name"]):
            errors.append(f"{cid}: customer_name_evidence {j.customer_name_evidence!r} is not the customer's name")
        if normalize(j.listed_name_evidence) not in {normalize(n) for n in c["names"]}:
            errors.append(f"{cid}: listed_name_evidence {j.listed_name_evidence!r} is not one of the "
                          f"candidate's names")
        errors += _city_errors(j, c, customer)
    return errors


def _city_errors(j, c: dict, customer: dict) -> list[str]:
    cid = j.candidate_id
    if customer["type"] == "entity":
        return [] if j.city_verdict == "absent" else [f"{cid}: city_verdict must be absent for an entity"]
    if j.city_verdict == "absent":
        return []
    if not customer.get("city"):
        return [f"{cid}: the customer has no city, so city_verdict must be absent"]
    if not j.city_evidence:
        return [f"{cid}: city_verdict {j.city_verdict} needs city_evidence"]
    places = set()
    for text in c.get("listed_places", []):
        places.add(normalize(text))
        places.update(normalize(part) for part in text.split(","))
    if normalize(j.city_evidence) not in places:
        return [f"{cid}: city_evidence {j.city_evidence!r} is not one of the candidate's listed places"]
    return []
