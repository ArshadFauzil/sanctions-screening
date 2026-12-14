"""The adjudicator as a LangGraph workflow (Phase 4 plan §2, §5).

    load_case -> precheck -> [adjudicate -> validate (-> adjudicate once more)] -> decide
              -> [human_review] -> finalize

A WORKFLOW, not an agent: the edges are fixed, the LLM is one node, and code
decides everything it can before and after it (Decision 1). The graph state is
plain JSON-able dicts, so a checkpointer can save it after every node — the
audit trail — and an interactive run can pause in human_review and resume days
later with the analyst's decision.

Dependencies are injected, so tests run the whole graph with fakes:
    profile_source(uids) -> {uid: CandidateProfile}     (profiles.load_profiles in production)
    judge(case, errors)  -> JudgeResult                 (llm.LLMJudge or rules_adjudicator.RulesJudge)
"""

from __future__ import annotations

import re
from dataclasses import asdict
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from phase4_adjudication.llm import LLMUnavailable, build_case_input
from phase4_adjudication.profiles import CandidateProfile, Location
from phase4_adjudication.rules import Customer, Facts, PrecheckResult, decide, precheck, query_disposition
from phase4_adjudication.schemas import Adjudication, NameVerdict
from phase4_adjudication.validate import validate

CHUNK_SIZE = 20          # candidates per LLM call (large acronym tie groups, plan §6)
MAX_ATTEMPTS = 2         # one try + one retry with the validation errors (Decision 6)
_CID = re.compile(r"^(C\d+)\b")


class CaseState(TypedDict, total=False):
    query: dict                    # the customer record (queries.jsonl line)
    shortlist: list[dict]          # blocking's candidates after the operating point
    candidates: list[dict]         # {cid, uid, ambiguous, blocking_score, matched_name, profile}
    precheck: dict                 # cid -> PrecheckResult as a dict
    survivors: list[str]           # cids the precheck could not settle
    chunks: list[dict]             # {cids, case, adjudication, errors}
    attempts: int
    judge_error: str | None
    judge_meta: dict
    validation_errors: list[str]
    decisions: dict                # cid -> {outcome, decided_by, flags, judgement}
    review: dict | None
    record: dict


def _profile(d: dict) -> CandidateProfile:
    return CandidateProfile(**{**d, "locations": [Location(**loc) for loc in d["locations"]]})


def build_graph(profile_source, judge, *, mode: str = "batch", checkpointer=None,
                chunk_size: int = CHUNK_SIZE, max_attempts: int = MAX_ATTEMPTS):
    """mode='batch': possible matches are recorded as escalated (evaluation runs).
    mode='interactive': the graph pauses in human_review until an analyst resumes it."""

    # ---- nodes ---------------------------------------------------------------
    def load_case(s: CaseState) -> dict:
        found = profile_source([c["uid"] for c in s["shortlist"]])
        cands = []
        for c in s["shortlist"]:
            if c["uid"] in found:
                cands.append({"cid": f"C{len(cands) + 1}", "uid": c["uid"], "ambiguous": bool(c.get("ambiguous")),
                              "blocking_score": c.get("score"), "matched_name": c.get("matched_name"),
                              "profile": asdict(found[c["uid"]])})
        return {"candidates": cands, "attempts": 0, "judge_error": None, "validation_errors": [],
                "judge_meta": {"model": None, "prompt_sha": None, "cache_hit": True, "input_tokens": 0,
                               "output_tokens": 0, "latency_ms": 0, "calls": 0},
                "chunks": [], "review": None}

    def precheck_node(s: CaseState) -> dict:
        cust = Customer.from_query(s["query"])
        pre = {c["cid"]: asdict(precheck(cust, _profile(c["profile"]))) for c in s["candidates"]}
        survivors = [cid for cid, p in pre.items() if p["conflict"] is None]
        return {"precheck": pre, "survivors": survivors}

    def adjudicate(s: CaseState) -> dict:
        cust = Customer.from_query(s["query"])
        by_cid = {c["cid"]: c for c in s["candidates"]}
        chunks = [dict(ch) for ch in s["chunks"]]
        if not chunks:                                   # first attempt: build the chunks
            for i in range(0, len(s["survivors"]), chunk_size):
                cids = s["survivors"][i:i + chunk_size]
                case = build_case_input(cust, [(cid, _profile(by_cid[cid]["profile"]),
                                                PrecheckResult(**s["precheck"][cid])) for cid in cids])
                chunks.append({"cids": cids, "case": case, "adjudication": None, "errors": None})
        meta = dict(s["judge_meta"])
        for ch in chunks:
            if ch["errors"] == []:                       # already valid: not asked again
                continue
            try:
                r = judge(ch["case"], ch["errors"] or None)
            except LLMUnavailable as e:
                return {"chunks": chunks, "judge_error": str(e), "attempts": s["attempts"] + 1}
            ch["adjudication"] = r.adjudication.model_dump(mode="json") if r.adjudication else None
            ch["parse_error"] = r.error
            for k in ("input_tokens", "output_tokens", "latency_ms"):
                meta[k] += r.meta.get(k, 0)
            meta["model"], meta["prompt_sha"] = r.meta.get("model"), r.meta.get("prompt_sha")
            meta["cache_hit"] = meta["cache_hit"] and r.meta.get("cache_hit", False)
            meta["calls"] += 1
        return {"chunks": chunks, "judge_meta": meta, "attempts": s["attempts"] + 1}

    def validate_node(s: CaseState) -> dict:
        chunks, seen = [], list(s["validation_errors"])
        for ch in s["chunks"]:
            ch = dict(ch)
            if ch["errors"] != []:
                adj = Adjudication.model_validate(ch["adjudication"]) if ch["adjudication"] else None
                ch["errors"] = validate(adj, ch["case"])
                seen += ch["errors"]
            chunks.append(ch)
        return {"chunks": chunks, "validation_errors": seen}

    def decide_node(s: CaseState) -> dict:
        verdicts: dict[str, dict] = {}
        for ch in s.get("chunks", []):
            errs = ch.get("errors") or []
            if s.get("judge_error") or ch.get("adjudication") is None:
                continue
            affected = {m.group(1) for e in errs if (m := _CID.match(e))}
            if any(not _CID.match(e) for e in errs):
                affected = set(ch["cids"])
            for j in ch["adjudication"]["judgements"]:
                if j["candidate_id"] in ch["cids"] and j["candidate_id"] not in affected:
                    verdicts.setdefault(j["candidate_id"], j)
        decisions = {}
        for c in s["candidates"]:
            cid, pre = c["cid"], s["precheck"][c["cid"]]
            j = verdicts.get(cid)
            f = Facts(subject_type=s["query"]["subject_type"], conflict=pre["conflict"],
                      name_verdict=NameVerdict(j["name_verdict"]) if j else None,
                      yob=pre["yob"], n_birth_years=pre["n_birth_years"], country=pre["country"],
                      city=j["city_verdict"] if j else "absent", registration=pre["registration"],
                      ambiguous=c["ambiguous"], llm_unreliable=cid in s["survivors"] and j is None,
                      judge=judge.kind)
            d = decide(f)
            decisions[cid] = {"outcome": d.outcome, "decided_by": d.decided_by, "flags": d.flags, "judgement": j}
        return {"decisions": decisions}

    def human_review(s: CaseState) -> dict:
        draft = _record(s, judge.kind)
        decision = interrupt({"query_id": draft["query_id"], "note": draft["note"],
                              "candidates": [c for c in draft["candidates"] if c["outcome"] == "possible_match"]})
        return {"review": decision}

    def finalize(s: CaseState) -> dict:
        return {"record": _record(s, judge.kind)}

    # ---- edges -----------------------------------------------------------------
    def after_precheck(s: CaseState) -> str:
        return "adjudicate" if s["survivors"] else "decide"

    def after_validate(s: CaseState) -> str:
        if s.get("judge_error"):
            return "decide"
        failing = any(ch["errors"] for ch in s["chunks"])
        return "adjudicate" if failing and s["attempts"] < max_attempts else "decide"

    def after_decide(s: CaseState) -> str:
        pm = any(d["outcome"] == "possible_match" for d in s["decisions"].values())
        return "human_review" if pm and mode == "interactive" else "finalize"

    g = StateGraph(CaseState)
    for name, fn in [("load_case", load_case), ("precheck", precheck_node), ("adjudicate", adjudicate),
                     ("validate", validate_node), ("decide", decide_node), ("human_review", human_review),
                     ("finalize", finalize)]:
        g.add_node(name, fn)
    g.add_edge(START, "load_case")
    g.add_edge("load_case", "precheck")
    g.add_conditional_edges("precheck", after_precheck, ["adjudicate", "decide"])
    g.add_edge("adjudicate", "validate")
    g.add_conditional_edges("validate", after_validate, ["adjudicate", "decide"])
    g.add_conditional_edges("decide", after_decide, ["human_review", "finalize"])
    g.add_edge("human_review", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def run_case(app, query: dict, shortlist: list[dict]) -> dict:
    """Run one customer through the graph (batch mode) and return its output record."""
    out = app.invoke({"query": query, "shortlist": shortlist},
                     {"configurable": {"thread_id": str(query.get("query_id", "case"))}})
    return out["record"]


# ---------------------------------------------------------------------------
# output record and disposition note
# ---------------------------------------------------------------------------

def _record(s: CaseState, judge_kind: str) -> dict:
    q = s["query"]
    status_key = "country" if q["subject_type"] == "individual" else "registration"
    cands = []
    for c in s["candidates"]:
        d, pre = s["decisions"][c["cid"]], s["precheck"][c["cid"]]
        j = d["judgement"] or {}
        cands.append({
            "uid": c["uid"], "outcome": d["outcome"], "decided_by": d["decided_by"], "flags": d["flags"],
            "name_verdict": j.get("name_verdict"), "name_reason": j.get("name_reason"),
            "evidence": {"customer": j.get("customer_name_evidence"), "listed": j.get("listed_name_evidence"),
                         "city": j.get("city_evidence")} if j else None,
            "yob": pre["yob"], status_key: pre[status_key], "city": j.get("city_verdict", "absent"),
            "listed_name": c["profile"]["names"][0], "blocking_score": c["blocking_score"]})
    disposition = query_disposition([c["outcome"] for c in cands])
    meta = s.get("judge_meta", {})
    rec = {
        "query_id": q.get("query_id"), "disposition": disposition,
        "matched_uids": [c["uid"] for c in cands if c["outcome"] == disposition and disposition != "false_positive"],
        "escalated": any(c["outcome"] == "possible_match" for c in cands),
        "candidates": cands,
        "audit": {"judge": judge_kind, "model": meta.get("model"), "prompt_sha": meta.get("prompt_sha"),
                  "attempts": s.get("attempts", 0), "llm_calls": meta.get("calls", 0),
                  "cache_hit": bool(meta.get("calls")) and meta.get("cache_hit", False),
                  "input_tokens": meta.get("input_tokens", 0), "output_tokens": meta.get("output_tokens", 0),
                  "latency_ms": meta.get("latency_ms", 0), "validation_errors": s.get("validation_errors", []),
                  "judge_error": s.get("judge_error")},
        "review": s.get("review"),
    }
    if rec["review"]:
        decided = rec["review"].get("decisions", {})
        for c in cands:
            c["final_outcome"] = decided.get(str(c["uid"]), c["outcome"])
        rec["final_disposition"] = query_disposition([c["final_outcome"] for c in cands])
    rec["note"] = render_note(q, rec)
    return rec


def render_note(q: dict, rec: dict) -> str:
    """The analyst-facing note, from a template — no prose the model wrote (plan §8)."""
    a = q.get("query_attributes") or {}
    if q["subject_type"] == "individual":
        about = "; ".join(x for x in (f"born {a['year_of_birth']}" if a.get("year_of_birth") else "",
                                      ", ".join(v for v in (a.get("city"), a.get("country")) if v)) if x)
    else:
        about = f"registered in {a['registration_country']}" if a.get("registration_country") else ""
    n = len(rec["candidates"])
    lines = [f"Customer '{q['query_name']}' ({q['subject_type']}{'; ' + about if about else ''}) "
             f"screened against {n} listed part{'y' if n == 1 else 'ies'}. Disposition: {rec['disposition']}."]
    for c in rec["candidates"]:
        if c["decided_by"].startswith("rules:"):
            why = f"cleared by rule: {c['decided_by'].split(':', 1)[1].replace('_', ' ')}"
        elif c["name_verdict"] is None:
            why = "name not judged (judge unavailable) — escalated"
        else:
            parts = [f"name {c['name_verdict']} ({c['name_reason'].replace('_', ' ')})", f"year of birth {c['yob']}"]
            parts += [f"country {c['country']}", f"city {c['city']}"] if "country" in c else \
                [f"registration {c['registration']}"]
            why = "; ".join(parts)
        flags = f" [{', '.join(c['flags'])}]" if c["flags"] else ""
        lines.append(f"- uid {c['uid']} '{c['listed_name']}': {c['outcome']} — {why}{flags}")
    return "\n".join(lines)
