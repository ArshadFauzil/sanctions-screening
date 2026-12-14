#!/usr/bin/env python3
"""Adjudicate every query in a split -> benchmark/adjudications_<split>.jsonl.

    uv run python -m phase4_adjudication.run_adjudication --split dev --judge rules   # no LLM, no quota
    uv run python -m phase4_adjudication.run_adjudication --split dev                 # LLM (LLM_PROVIDER)
    uv run python -m phase4_adjudication.run_adjudication --split dev --limit 20      # first 20 queries

Reads blocking's shortlists (benchmark/candidates_<split>.jsonl), keeps the
operating point chosen in Phase 3 (top k = 5, score >= 0.50, plus ambiguous
acronym ties), and runs each customer through the graph in batch mode.
The judge only ever sees the customer record (name + attributes), never the
benchmark's labels. Phase 5 reads the output.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

from common.paths import BENCHMARK_DIR
from phase4_adjudication.graph import build_graph, run_case

CUSTOMER_FIELDS = ("query_id", "subject_type", "query_name", "query_attributes")


def operating_point(cands: list[dict], k: int = 5, floor: float = 0.5) -> list[dict]:
    """Top k at or above the score floor, plus every ambiguous acronym tie member."""
    return [c for i, c in enumerate(cands) if (i < k or c.get("ambiguous")) and c["score"] >= floor]


def customer_record(q: dict) -> dict:
    """What a bank would hand the screening system: no labels."""
    return {k: q[k] for k in CUSTOMER_FIELDS if k in q}


def adjudicate_split(queries, shortlists, profile_source, judge, out_path: Path, *, k: int = 5,
                     floor: float = 0.5, checkpointer=None, progress: int = 0) -> dict:
    missing = [q["query_id"] for q in queries if q["query_id"] not in shortlists]
    if missing:
        raise SystemExit(f"{len(missing)} queries have no candidates line — run phase3_blocking.run_blocking")
    app = build_graph(profile_source, judge, mode="batch", checkpointer=checkpointer)
    s = Counter()
    disp = Counter()
    t0 = time.time()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for n, q in enumerate(queries, 1):
            rec = run_case(app, customer_record(q), operating_point(shortlists[q["query_id"]], k, floor))
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            disp[rec["disposition"]] += 1
            s["pairs"] += len(rec["candidates"])
            s["pairs_cleared_by_rules"] += sum(c["decided_by"].startswith("rules:") for c in rec["candidates"])
            s["llm_unreliable"] += sum("llm_unreliable" in c["flags"] for c in rec["candidates"])
            a = rec["audit"]
            s["queries_judged"] += a["llm_calls"] > 0 or a["cache_hit"]
            s["judge_calls"] += a["llm_calls"]
            s["retries"] += max(0, a["attempts"] - 1)
            s["input_tokens"] += a["input_tokens"]
            s["output_tokens"] += a["output_tokens"]
            if progress and n % progress == 0:
                print(f"  {n:,}/{len(queries):,} adjudicated")
    s["pairs_judged"] = s["pairs"] - s["pairs_cleared_by_rules"]
    return {"queries": len(queries), "dispositions": dict(disp), **dict(s),
            "seconds": round(time.time() - t0, 1)}


def main() -> None:
    from dotenv import load_dotenv
    import psycopg

    from phase2_benchmark.split import load_queries
    from phase4_adjudication.profiles import load_profiles

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=("dev", "test", "all"), default="dev")
    ap.add_argument("--judge", choices=("llm", "rules"), default="llm",
                    help="llm = the adjudicator; rules = A1, the rules-only baseline (Phase 5)")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--floor", type=float, default=0.5)
    ap.add_argument("--limit", type=int, default=None, help="only the first N queries (smoke runs)")
    ap.add_argument("--no-cache", action="store_true", help="always call the LLM (Phase 5 consistency runs)")
    ap.add_argument("--cache-path", type=Path, default=BENCHMARK_DIR / "llm_cache.sqlite")
    ap.add_argument("--checkpoint", action="store_true",
                    help="save every node's state in Postgres (LangGraph PostgresSaver), thread_id = query_id")
    ap.add_argument("--queries", type=Path, default=BENCHMARK_DIR / "queries.jsonl")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        ap.error("$DATABASE_URL is not set")

    queries = load_queries(args.queries, None if args.split == "all" else args.split)[: args.limit]
    cand_path = args.queries.parent / f"candidates_{args.split}.jsonl"
    shortlists = {r["query_id"]: r["candidates"] for r in map(json.loads, cand_path.open(encoding="utf-8"))}
    suffix = "" if args.judge == "llm" else "_rules"
    out = args.out or args.queries.parent / f"adjudications_{args.split}{suffix}.jsonl"

    if args.judge == "rules":
        from phase4_adjudication.rules_adjudicator import RulesJudge
        judge = RulesJudge()
    else:
        from phase4_adjudication.llm import LLMJudge, ResponseCache, get_llm
        chat, model = get_llm()
        judge = LLMJudge(chat, model, cache=None if args.no_cache else ResponseCache(args.cache_path))

    with psycopg.connect(url, connect_timeout=10) as conn:
        def profile_source(uids):
            return load_profiles(conn, uids)

        if args.checkpoint:
            from langgraph.checkpoint.postgres import PostgresSaver
            with PostgresSaver.from_conn_string(url) as saver:
                saver.setup()
                summary = adjudicate_split(queries, shortlists, profile_source, judge, out, k=args.k,
                                           floor=args.floor, checkpointer=saver, progress=100)
        else:
            summary = adjudicate_split(queries, shortlists, profile_source, judge, out, k=args.k,
                                       floor=args.floor, progress=100)
    print(json.dumps(summary, indent=2))
    print(f"\n{summary['queries']:,} queries -> {out}")


if __name__ == "__main__":
    main()
