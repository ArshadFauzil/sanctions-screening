"""rules_adjudicator.py — A1, the rules-only baseline the LLM must beat (Phase 5 §7).

It answers the same questions as the LLM, through the same schema, so it plugs
into the same graph and its answers go through the same validation.
"""

from __future__ import annotations

import pytest

from phase4_adjudication.llm import build_case_input
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.rules import Customer, precheck
from phase4_adjudication.rules_adjudicator import RulesJudge, city_verdict, name_verdict
from phase4_adjudication.validate import validate


@pytest.mark.parametrize("customer, listed, verdict, reason", [
    ("Hassan Mofakhami Shahrestani", "Hassan Mofakhami SHAHRESTANI", "match", "identical"),
    ("AL-FAISAL, Turki", "Turki AL FAISAL", "match", "word_order"),
    ("Shahrestani Hassan Mofakhami", "Hassan Mofakhami SHAHRESTANI", "match", "word_order"),
    ("Vadim Yevgendevich Dengin", "Vadim Yevgenyevich DENGIN", "match", "typo"),
    ("Mohammed Omar", "Muhammad OMAR", "match", "transliteration"),     # table pair
    ("Pepe Lopez", "Jose LOPEZ", "match", "nickname"),
    ("Vadim Dengin", "Vadim Yevgenyevich DENGIN", "match", "token_missing"),
    ("Turki Alfaisal", "Turki AL FAISAL", "match", "identical"),        # only spacing differs
    ("V. Dengin", "Vadim Yevgenyevich DENGIN", "partial", "initial"),
    ("Hussein Ali", "Hassan ALI", "mismatch", "different_given_name"),  # a different name, not a spelling
    ("Hassan Karimi", "Hassan ALI", "mismatch", "different_surname"),
])
def test_individual_name_verdicts(customer, listed, verdict, reason):
    v, r, best = name_verdict(customer, [listed], "individual")
    assert (v.value, r.value, best) == (verdict, reason, listed)


@pytest.mark.parametrize("customer, listed, verdict, reason", [
    ("SINA COMPOSITE DELIJAN COMPANY", "SINA COMPOSITE DELIJAN COMPANY", "match", "identical"),
    ("Sina Composite Delijan LLC", "SINA COMPOSITE DELIJAN COMPANY", "match", "legal_form"),
    ("SCD", "SINA COMPOSITE DELIJAN COMPANY", "partial", "acronym"),
    ("Alpha Trading (Dubai Branch)", "ALPHA TRADING FZE", "match", "legal_form"),
    ("Smith and Sons Trading", "SMITH & SONS TRADING", "match", "identical"),
    ("Sina Composit Delijan", "SINA COMPOSITE DELIJAN COMPANY", "match", "typo"),
    ("Pars Gas Company", "PARS OIL COMPANY", "mismatch", "different_entity_name"),
])
def test_entity_name_verdicts(customer, listed, verdict, reason):
    v, r, best = name_verdict(customer, [listed], "entity")
    assert (v.value, r.value) == (verdict, reason)


@pytest.mark.parametrize("customer, listed", [
    # Real dev-split cases A1 first got wrong (it called them mismatches: missed hits).
    ("dndrey Igoryevich Kislov", "Andrey Igoryevich KISLOV"),               # typo in the first letter
])
def test_individual_regressions_from_the_dev_split(customer, listed):
    assert name_verdict(customer, [listed], "individual")[0].value == "match"


@pytest.mark.parametrize("customer, listed", [
    ("INTERNATIONAL TRADE AND INDUSTRIAL TECHNOLOGY ITRITEC GMBH (Dusseldorf Branch)",
     "INTERNATIONAL TRADE AND INDUSTRIAL TECHNOLOGY ITRITEC GMBH"),          # legal form no longer last
    ("SIMATIC DEVELOPMENT CO. (Tehran Branch)", "SIMATIC DEVELOPMENT CO."),
    ("GLOBAL VISINESS PTE. LTD. (Hong Kong Branch)", "GLOBAL VISINESS PTE. LTD."),   # two-word city
    ("LbMITED LIABILITY COMPANY ARMOR ENGINEERING", "LIMITED LIABILITY COMPANY ARMOR ENGINEERING"),
    ("uAO REESTR", "ZAO REESTR"),
    ("APEKSGRUP LIMITED LIABILITY COMPAYN", "APEKSGRUP LIMITED LIABILITY COMPANY"),
    ("FORTIA BAJA SUR, S.p. DE C.V.", "FORTIA BAJA SUR, S.A. DE C.V."),
    ("cAROC INTERNATIONAL PVT LTD", "MAROC INTERNATIONAL PVT LTD"),
    ("GLOBAL VISINESS TE. LTD.", "GLOBAL VISINESS PTE. LTD."),
    ("MAJORY LPL", "MAJORY LLP"),
])
def test_entity_regressions_from_the_dev_split(customer, listed):
    assert name_verdict(customer, [listed], "entity")[0].value == "match"


@pytest.mark.parametrize("customer, listed, verdict", [
    # Real dev-split wrong-entity confirmations A1 first made (Tier 1 gate): a
    # different listed company with the same registration country.
    ("AO REESTR FZCO", "JSC SERVICE REESTR", "partial"),                  # listed has an extra word
    ("AO REESTR FZCO", "OOO REESTR RN", "partial"),
    ("GHADIR INVESTMENT JSC", "GHADIR ETEZAD INVESTMENT", "partial"),
    ("JOINT STOCK COMPANY NEW HOLDING 1 CO", "JOINT STOCK COMPANY NEW HOLDING 2", "mismatch"),   # digits count
    ("AUTM", "LIMITED LIABILITY COMPANY ATM GRUPP", "mismatch"),
    ("AUTM", "OOO ATM", "mismatch"),          # one-letter slips are not forgiven in 3-4 letter words
    # ...and the typo'd generic words that made it miss three true hits
    ("GHADIR INVESTMNET COMPANY", "GHADIR INVESTMENT COMPANY", "match"),
    ("SIMATIC DEVELOPMENg CO.", "SIMATIC DEVELOPMENT CO.", "match"),
    # articles and conjunctions never decide anything
    ("ALPHA AND OMEGA TRADING", "THE ALPHA & OMEGA TRADING", "match"),
])
def test_entity_precision_regressions(customer, listed, verdict):
    assert name_verdict(customer, [listed], "entity")[0].value == verdict


def test_missing_entity_word_is_partial_word_missing():
    v, r, _ = name_verdict("Ghadir Investment", ["GHADIR ETEZAD INVESTMENT"], "entity")
    assert (v.value, r.value) == ("partial", "word_missing")


def test_best_listed_name_wins():
    """Primary 'Hassan ALI' is a mismatch; the alias is a match — the alias is chosen."""
    v, r, best = name_verdict("Hussein Ali", ["Hassan ALI", "Hussein ALI"], "individual")
    assert (v.value, best) == ("match", "Hussein ALI")


@pytest.mark.parametrize("customer_city, places, verdict", [
    ("Tehran", ["Tehran, Iran"], "agree"),
    ("TEHRAN", ["Street 1, Tehran, Iran"], "agree"),
    ("Teheran", ["Tehran, Iran"], "agree"),          # spelling variant
    ("Qom", ["Tehran, Iran"], "disagree"),
    (None, ["Tehran, Iran"], "absent"),
    ("Tehran", ["Iran"], "absent"),                 # country-only listing: nothing to compare
    ("Tehran", [], "absent"),
])
def test_city_verdict(customer_city, places, verdict):
    locs = [Location(p.split(", ")[-2] if p.count(",") else None, p.split(", ")[-1], p, "address") for p in places]
    v, evidence = city_verdict(customer_city, locs)
    assert v == verdict
    assert (evidence is None) == (verdict == "absent")


def test_rules_judge_output_always_validates():
    """Same schema, same grounding checks as the LLM."""
    prof = CandidateProfile(uid=1, entry_type="individual", primary_name="x",
                            names=["Hassan Mofakhami SHAHRESTANI", "Hassan Mofakhmi SHAHRASHTANI"],
                            birth_years=[1960], n_birth_years=1, dob_texts=["1960"],
                            locations=[Location("Tehran", "Iran", "Tehran, Iran", "address")])
    other = CandidateProfile(uid=2, entry_type="individual", primary_name="y", names=["Hussein ALI"],
                             birth_years=[], n_birth_years=0, dob_texts=[], locations=[])
    c = Customer("individual", "Hassen Mofakhami Shahrestani", 1960, "Tehran", "Iran")
    case = build_case_input(c, [("C1", prof, precheck(c, prof)), ("C2", other, precheck(c, other))])
    r = RulesJudge()(case)
    assert validate(r.adjudication, case) == []
    j1, j2 = r.adjudication.judgements
    assert (j1.name_verdict.value, j1.city_verdict) == ("match", "agree")
    assert j2.name_verdict.value == "mismatch"
    assert r.meta["model"] == "rules" and r.meta["input_tokens"] == 0
