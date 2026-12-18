#!/usr/bin/env python3
"""Screen customers through the cached request path and print what happened.

    # one customer, rules judge (no LLM), in-memory cache, screened twice to show the hit
    uv run python -m screening.cli --judge rules --repeat 2 \\
        --customer '{"subject_type":"individual","query_name":"Hassan Mofakhami Shahrestani",
                     "query_attributes":{"year_of_birth":1960,"city":"Tehran","country":"Iran"}}'

    # many customers from a JSONL file, shared Kafka cache
    KAFKA_BOOTSTRAP=localhost:9092 uv run python -m screening.cli --cache kafka --file customers.jsonl

With --cache kafka, a second run of the same command (a new process) starts
by loading the topic, so its requests are hits: that is the cross-instance
sharing the Kafka cache exists for.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main(argv=None) -> None:
    from dotenv import load_dotenv
    import psycopg

    from screening.cache import InMemoryCache
    from screening.pipeline import build_screener

    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--customer", help="one customer as JSON")
    src.add_argument("--file", type=Path, help="JSONL, one customer per line")
    ap.add_argument("--judge", choices=("llm", "rules"), default="llm")
    ap.add_argument("--cache", choices=("memory", "kafka"), default="kafka" if os.environ.get("KAFKA_BOOTSTRAP") else "memory")
    ap.add_argument("--topic", default="adjudication-cache")
    ap.add_argument("--repeat", type=int, default=1, help="screen each customer this many times")
    ap.add_argument("--full", action="store_true", help="print the whole record, not a summary line")
    args = ap.parse_args(argv)

    customers = [json.loads(args.customer)] if args.customer else \
        [json.loads(l) for l in args.file.read_text(encoding="utf-8").splitlines() if l.strip()]

    if args.judge == "rules":
        from phase4_adjudication.rules_adjudicator import RulesJudge
        judge = RulesJudge()
    else:
        from phase4_adjudication.llm import LLMJudge, get_llm
        chat, model = get_llm()
        judge = LLMJudge(chat, model)

    if args.cache == "kafka":
        from screening.kafka_cache import KafkaCache
        bootstrap = os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")
        cache = KafkaCache(bootstrap=bootstrap, topic=args.topic)
        cache.ensure_topic()
        cache.start()
        print(f"kafka cache: {len(cache)} live entries loaded from {args.topic}", file=sys.stderr)
    else:
        cache = InMemoryCache()

    try:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            screener = build_screener(conn, judge, cache)
            for c in customers:
                for _ in range(args.repeat):
                    rec = screener.screen(dict(c))
                    if args.full:
                        print(json.dumps(rec, ensure_ascii=False, indent=2))
                    else:
                        s = rec["screening"]
                        print(f"{rec['query_id']:<18} {rec['disposition']:<15} cache={s['cache']:<10} "
                              f"{s['latency_ms']:>8.1f} ms  matched={rec.get('matched_uids')}")
    finally:
        if hasattr(cache, "close"):
            cache.close()


if __name__ == "__main__":
    main()
