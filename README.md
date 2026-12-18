# Sanctions Screening Adjudicator

Screens customer records (individuals and businesses) against the OFAC SDN list and adjudicates
each potential hit as `true_match`, `possible_match` or `false_positive`.

## Layout

```
common/               shared by every phase
    names.py              name normalisation (one definition for benchmark and blocking)
    reference_tables.py   transliterations, legal forms, generic corporate tokens
    paths.py              project-root paths (data/, benchmark/)
phase1_data/          OFAC sdn.xml → Postgres
    schema.sql, load_sdn.py
phase2_benchmark/     labelled test queries with free ground truth
    perturbations.py, make_benchmark.py, split.py
phase3_blocking/      cheap candidate retrieval: 19k listed entries → a shortlist of ~5
    build_name_index.py, blocking.py, run_blocking.py, eval_blocking.py
    blocking.md           design, measurements, scaling notes
phase4_adjudication/  the adjudicator: precheck rules, one LLM judgement per customer, the match rule in code
    schemas.py, profiles.py, rules.py, llm.py, validate.py, rules_adjudicator.py, graph.py,
    run_adjudication.py, prompts/adjudicate_v1.md
    phase4-adjudication-plan.md   design and reasoning
    README.md                     what was built, how to run it, measurements
screening/            the request path: cache lookup → blocking → adjudication → cache write
    keys.py, versions.py, cache.py, kafka_cache.py, pipeline.py, cli.py, docker-compose.kafka.yml
    README.md                     design: cache key, expiry, what is never cached, Kafka as a table
phase5_evaluation/    evaluation of the adjudicator (planned)
    phase5-evaluation-plan.md
data/                 sdn.xml, sdn_advanced.xml — not committed (download from OFAC)
benchmark/            generated: queries.jsonl, candidates_<split>.jsonl, reports — not committed
```

## Running

Every script runs **from the project root as a module** (`-m`), so imports such as
`from common.names import normalize` resolve against the project root:

```bash
uv run python -m phase1_data.load_sdn --reset               # data/sdn.xml → Postgres
uv run python -m phase2_benchmark.make_benchmark            # → benchmark/queries.jsonl
uv run python -m phase3_blocking.build_name_index           # → sdn_names table + indexes
uv run python -m phase3_blocking.run_blocking --split dev   # → benchmark/candidates_dev.jsonl
uv run python -m phase3_blocking.eval_blocking --split dev  # → benchmark/blocking_report_dev.json
uv run python -m phase4_adjudication.run_adjudication --split dev --judge rules   # rules only, no LLM
uv run python -m phase4_adjudication.run_adjudication --split dev                 # LLM (key in .env)
uv run python -m screening.cli --judge rules --repeat 2 --customer '{...}'          # one request, cached
uv run pytest                                               # tests (-m slow for the exhaustive sweeps)
```

LLM keys go in `.env`: `GOOGLE_API_KEY` (Gemini, the default) or `GROQ_API_KEY` with
`LLM_PROVIDER=groq`.

The shared cache needs Kafka: `docker compose -f screening/docker-compose.kafka.yml up -d` and
`KAFKA_BOOTSTRAP=localhost:9092` in `.env`. Without it the CLI uses an in-memory cache.

Requires `DATABASE_URL` in `.env` (see `.env.example`).
