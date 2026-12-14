# Phase 4 — the adjudicator: what was built, and how to run it

The design and its reasoning are in `phase4-adjudication-plan.md`. This file covers what was
built, how to run it, and what was measured. Everything was written test-first: each module's
tests were written and failing before the module existed (`tests/phase4_adjudication/`, 424 tests).

## What runs where

```
run_adjudication.py         every query in a split: operating point (k=5, floor 0.50, + acronym ties),
        │                   labels stripped, one graph run per customer → adjudications_<split>.jsonl
        ▼
graph.py  (LangGraph StateGraph, fixed edges)
  load_case       profiles.load_profiles()      names, birth years, places, registration countries
  precheck        rules.precheck()              entry type, year of birth ±1, country / registration
  adjudicate      llm.LLMJudge  or              one call per customer (chunks of 20); cache; retries
                  rules_adjudicator.RulesJudge  A1: the rules-only baseline, same interface
  validate        validate.validate()           ids answered once; quotes found in the input
                                                 → one retry with the errors, then fail safe
  decide          rules.decide()                the match rule (policy lives here, never in the LLM)
  human_review    interrupt()                   interactive mode only: pause for an analyst
  finalize        graph.render_note()           output record + template-written note
```

| file | contents |
|---|---|
| `schemas.py` | `NameVerdict`, `NameReason` (and which reasons fit which verdict), `CandidateJudgement`, `Adjudication` |
| `profiles.py` | `load_profiles()`: one round of 4 queries per case; `birth_years()` (ranges expanded, labeller-compatible count); `parse_place_of_birth()` (reads the country from the right: "Pyongyang, Korea, North") |
| `rules.py` | `precheck()`, `decide()`, `query_disposition()`: pure functions |
| `prompts/adjudicate_v1.md` | the prompt; its SHA-256 (first 12 hex) goes into every output record |
| `llm.py` | `get_llm()` (Gemini / Groq / Ollama from `LLM_PROVIDER`), `build_case_input()`, `render_messages()`, `ResponseCache` (SQLite), `LLMJudge` (retries with backoff, token accounting) |
| `validate.py` | grounding checks; every error names the candidate, so the retry can fix it |
| `rules_adjudicator.py` | A1: deterministic name and city verdicts; the LLM has to beat this to ship (Phase 5 §7) |
| `graph.py` | `build_graph()`, `run_case()`, the output record, `render_note()` |
| `run_adjudication.py` | the batch runner (CLI) |

Supporting changes outside this folder:
- **`common/names.py`**: `normalize_country()`.
- **`common/reference_tables.py`**: `COUNTRY_ALIASES` and `NICKNAME_GROUPS`.
- **`phase3_blocking/blocking.py`**: nickname query expansion, plus `token_sim` = 0.95 for a nickname pair.

## Running it

```bash
# once
uv add langgraph langgraph-checkpoint-postgres langchain-core langchain-google-genai langchain-groq pycountry
uv add --dev pytest hypothesis

# re-run blocking first: nicknames changed its shortlists
uv run python -m phase3_blocking.build_name_index
uv run python -m phase3_blocking.run_blocking --split dev

# 1. rules-only (A1): no LLM, no API key, ~5 s for the whole dev split
uv run python -m phase4_adjudication.run_adjudication --split dev --judge rules
#    -> benchmark/adjudications_dev_rules.jsonl

# 2. the LLM adjudicator: put GOOGLE_API_KEY (or GROQ_API_KEY + LLM_PROVIDER=groq) in .env
uv run python -m phase4_adjudication.run_adjudication --split dev --limit 20   # smoke run: read the output
uv run python -m phase4_adjudication.run_adjudication --split dev              # ~270 calls; cached
#    -> benchmark/adjudications_dev.jsonl ; responses cached in benchmark/llm_cache.sqlite

# options: --no-cache (Phase 5 consistency runs), --checkpoint (save every node's state in
# Postgres, thread_id = query_id), --k / --floor (operating point)
```

Before running the full split, check the token count of your first 20 calls (`audit.input_tokens`,
`audit.output_tokens` in each record) against your provider's daily quota.

**Interactive review** (an analyst resolves a `possible_match`). Build the graph with
`mode="interactive"` and a checkpointer:

```python
from langgraph.checkpoint.memory import InMemorySaver      # or PostgresSaver for real use
from langgraph.types import Command
app = build_graph(profile_source, judge, mode="interactive", checkpointer=InMemorySaver())
cfg = {"configurable": {"thread_id": "P-44962-typo"}}
out = app.invoke({"query": customer, "shortlist": shortlist}, cfg)
out["__interrupt__"][0].value          # what the analyst sees: the note and the possible matches
# ...later, possibly days later with PostgresSaver:
app.invoke(Command(resume={"decisions": {"44962": "true_match"}, "analyst": "AF",
                           "comment": "City confirmed from KYC file"}), cfg)
```
The record keeps the system's `outcome` and adds the analyst's `final_outcome` and
`final_disposition`, so the audit trail shows both.

## Output record (one line per query)

```json
{"query_id": "P-44962-typo", "disposition": "true_match", "matched_uids": [44962], "escalated": false,
 "candidates": [{"uid": 44962, "outcome": "true_match", "decided_by": "llm+rules", "flags": [],
                 "name_verdict": "match", "name_reason": "typo",
                 "evidence": {"customer": "...", "listed": "Hassan Mofakhami SHAHRESTANI", "city": "Tehran"},
                 "yob": "agree", "country": "agree", "city": "agree", "listed_name": "...", "blocking_score": 0.98}],
 "audit": {"judge": "llm", "model": "gemini-2.5-flash", "prompt_sha": "…", "attempts": 1, "llm_calls": 1,
           "cache_hit": false, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0,
           "validation_errors": [], "judge_error": null},
 "review": null, "note": "Customer '…' (individual; born 1960; Tehran, Iran) screened against 1 listed party. …"}
```

`decided_by` says who settled each candidate:
- `rules:<rule>`: the precheck cleared it; no LLM involved.
- `llm:name_mismatch` or `a1:name_mismatch`: the judge said it is a different name.
- `llm+rules` or `a1+rules`: the judge's facts went through `decide()`.
- `fail_safe`: no usable verdict, so `possible_match` with the flag `llm_unreliable`.

## Measured on the dev split (28 Oct 2026)

**The precheck**, as plan §1 predicted:

| | |
|---|---|
| dev queries | 996 (246 true entities, 750 innocent customers) |
| shortlisted pairs (k = 5, floor 0.50) | 3,229 |
| settled by the code precheck | **2,727 (84.5%)** |
| queries that need the judge | **267** (502 pairs) |
| true pairs wrongly cleared by the precheck | **0** |

**A1, the rules-only judge** (no LLM):

| | |
|---|---|
| missed hits (true entity ends `false_positive`) | **0 of 246** |
| wrong-entity confirmations | **0** |
| expected `true_match` → `true_match` | 124 / 124 |
| expected `possible_match` → `possible_match` | 121 / 122 (the 1 is a benchmark bug, below) |

**Read these numbers with care.** A1 was improved *on dev* while it was being built: early
versions missed up to 14 true hits and confirmed up to 14 wrong entities, and each fix was driven
by a dev case. The cases are now unit tests in `test_rules_adjudicator.py`. So A1's dev score is
optimistic by construction. The honest comparison with the LLM is on the test split and on the
Phase 5 strata the rules never saw (OFAC aliases, held-out table entries, near-miss names). This
is exactly the circularity trap Phase 5 §1b describes.

**The LLM judge** hasn't been run yet; it needs your API key. Everything except the network call
is tested with a fake chat model.

**Nicknames in blocking:** "nickname + one surname" queries are now shortlisted 375 times out of
376 (354 before). The remaining miss, `Pepe Lopez`, is a crowded-surname case: even the full name
`Jose Lopez` ranks the entry 7th.

## Findings while building

1. **Benchmark bug (Phase 2).** The `initialize` perturbation takes the first *character* of the
   given name, so `'Ali` (with a leading apostrophe) becomes `'.`. normalize() then drops it, and
   the query has no given name at all (`P-10330-initialize`). Fix: initialise on the first letter.
2. **Label noise.** A customer name equal to a listed alias (e.g. an acronym that OFAC also lists
   as an alias) is labelled `possible_match` by perturbation type, but it is a full name match.
   `summary.json` already counts these (`positive_equals_known_alias`: 3).
3. **`decided_by` naming.** The rules judge first used the prefix `rules:`, which collided with
   the precheck's `rules:<rule>`. It is now `a1:` — the dev-split test caught the mix-up.
4. **The precheck must use real country normalisation.** 51 country-position strings on the list
   are not countries (states such as "Jalisco", "USSR", "Region: Crimea"). They normalise to None
   — not decisive — and the precheck never clears on them.
