# Phase 4 (Adjudication) — Test Annotations

Every `def test_...` in `tests/phase4_adjudication/` (101 test functions across 10 files),
annotated as **GIVEN / WHEN / THEN** for readability. `fakes.py` is test infrastructure
(`FakeChatModel`, `HTTPError`, `ok()`, `malformed()`) rather than a test file and is not
annotated separately, but is referenced below where tests use it.

## Validation status (2026-11-02)

Ran the full suite from the project root:

```
uv run pytest tests/phase3_blocking tests/phase4_adjudication -q            # fast
uv run pytest tests/phase3_blocking tests/phase4_adjudication -m slow -q    # exhaustive
```

Result: **1490 passed** (fast run) + **11 passed** (slow run) + **5 xfailed** (strict,
expected) across the whole suite, **0 failures, 0 errors**. Postgres (`aml-adverse-media-db-1`)
was up and the `db`-marked tests ran against the real SDN list.

Of the whole suite's 5 strict `xfail`s, exactly **one belongs to Phase 4**:

- `test_nicknames.py::test_documented_nickname_misses_now_found[Pepe Lopez-24705]` — marked
  `CROWDED_SURNAME`, `strict=True`. It documents a known, accepted miss: 40 people on the SDN
  list are surnamed LOPEZ, and candidate 24705's full listed name carries a middle name
  ("Jose Francisco LOPEZ") the query lacks. Even the un-nicknamed query "Jose Lopez" ranks it
  7th; the nickname-expanded "Pepe Lopez" ranks it 11th — one place past the `k=10` operating
  point. It is `strict=True` so the test will fail loudly (telling you to update the
  annotation) if a future blocking change happens to fix it.

(The other 4 xfails — `test_generators_db.py::SINGLE_TOKEN_ALIAS`,
`test_blocker_logic.py` line 122, and one more in `test_generators_db.py`/`test_blocker_logic.py`
— are Phase 3 blocking limitations, out of scope for this document.)

---

## test_countries.py

Tests `normalize_country()` from `common/names.py`, which every precheck country/registration
comparison in `rules.py` depends on. The governing safety rule: a country string that cannot be
normalised must return `None`, and `None` must never be treated as a conflict — "I couldn't tell"
is not "they disagree."

### test_known_spellings (test_countries.py)
- **GIVEN** a large parametrized table of country strings — OFAC's own spellings (e.g. "Burma",
  "Korea, North") and the way a bank's own KYC record might write the same country (e.g. "UAE",
  "Myanmar", "DPRK", "Türkiye", "  Germany ", "DE").
- **WHEN** each raw string is passed to `normalize_country()`.
- **THEN** it returns the expected ISO-3166 alpha-3 code, so the two sides of a comparison can be
  spelled differently and still agree. Parametrized over ~45 raw/code pairs covering case,
  whitespace, abbreviations, historical/renamed countries, and OFAC's distinctive multi-word forms.

### test_unknown_or_region_returns_none (test_countries.py)
- **GIVEN** inputs that are missing, blank, nonsensical, or name a region/era rather than a
  present-day country (`None`, `""`, `"   "`, `"Atlantis"`, `"region: Crimea"`, `"undetermined"`,
  `"Europe"`).
- **WHEN** each is passed to `normalize_country()`.
- **THEN** it returns `None` — "cannot say," which `precheck()` must treat as not decisive, never
  as a conflict.

### test_every_country_on_the_list_normalises (test_countries.py)
- **GIVEN** the real SDN list in Postgres: every country string ever used in an address, an
  identity document, or the country portion of a place-of-birth feature (needs the `db` fixture).
- **WHEN** each distinct string is run through `normalize_country()`.
- **THEN** the set of strings that fail to normalise matches `NOT_COUNTRIES` exactly — a
  hand-reviewed allow-list of states/provinces/cities that appear in the country slot (e.g.
  "Jalisco", "Shanghai"), historic states with no present-day equivalent ("USSR",
  "ex-Yugoslavia"), and disputed/supranational regions ("Crimea", "Region: Kashmir"). This is a
  regression guard: if OFAC's next list adds a new un-normalisable string, this test fails and
  flags it for review rather than silently becoming "unknown" in production.

---

## test_graph.py

Exercises the whole LangGraph workflow (`build_graph`, `run_case`) with a fake judge and
in-memory fake profiles, pinning the control flow the plan specifies: precheck runs before any
LLM call, a failed validation earns exactly one retry with the errors attached, a second failure
(or an unreachable provider) fails safe rather than guessing, large tie groups are chunked, and
`human_review` can pause and later resume with an analyst's decision.

### test_precheck_clears_without_any_llm_call (test_graph.py)
- **GIVEN** a shortlist of one candidate (uid 111) whose year of birth (1985) disagrees with the
  customer's (1960) — a case `precheck()` can settle outright.
- **WHEN** the case is run through the graph with a `FakeJudge` that has no scripted answers.
- **THEN** the judge is never called (`judge.cases == []`), the candidate is decided
  `false_positive` by `rules:year_of_birth`, and the audit log shows zero LLM attempts — proving
  the graph really does skip the LLM when code alone can clear a candidate.

### test_empty_shortlist (test_graph.py)
- **GIVEN** an empty shortlist (blocking found nothing).
- **WHEN** the case is run.
- **THEN** the disposition is `false_positive`, there are no candidates, and no uid is reported
  matched — the "nothing to see" path produces a well-formed, empty record rather than erroring.

### test_true_match_end_to_end (test_graph.py)
- **GIVEN** two candidates, one (44962) that survives precheck and one (111) cleared by year of
  birth, and a judge scripted to return a `match` verdict for the survivor.
- **WHEN** the case runs end to end.
- **THEN** candidate 44962 is `true_match` (decided by `"llm+rules"`), candidate 111 stays
  `false_positive`, the query's overall disposition is `true_match`, and — critically — only the
  survivor (`C1`) was ever sent to the LLM, and the raw SDN `uid` never appears anywhere in the
  JSON sent to the model. This pins both the precheck-first routing and the "the model never sees
  identifying database keys" privacy property.

### test_mismatch_is_a_false_positive (test_graph.py)
- **GIVEN** a candidate that survives precheck (close transliteration, same city) but the judge
  rules the name a `mismatch` with reason `different_given_name`.
- **WHEN** the case runs.
- **THEN** the outcome is `false_positive`, decided by `"llm:name_mismatch"` — a confident name
  mismatch overrides everything else the precheck could not settle.

### test_city_absent_is_possible_match (test_graph.py)
- **GIVEN** a customer query with no city attribute, and a judge that returns `city_verdict:
  "absent"` (nothing to compare).
- **WHEN** the case runs.
- **THEN** the disposition is `possible_match` and the query is marked `escalated` — an
  otherwise-matching name with no city evidence can never resolve to `true_match`, by design
  (country-only location is explicitly insufficient).

### test_invalid_answer_is_retried_once_with_the_errors (test_graph.py)
- **GIVEN** a judge scripted to first answer with an invented alias (`listed_name_evidence:
  "Invented NAME"`, which `validate()` will reject), then to answer correctly on a second call.
- **WHEN** the case runs.
- **THEN** the final disposition is `true_match`, exactly 2 attempts are recorded, and the second
  call to the judge receives the specific validation error from the first — proving the
  "one retry with the errors appended" bounded-revision loop actually wires the errors back in.

### test_second_failure_fails_safe_only_for_affected_candidates (test_graph.py)
- **GIVEN** two candidates in one chunk; the judge answers correctly for C1 but invents an alias
  for C2 on *both* attempts (exhausting the retry budget).
- **WHEN** the case runs.
- **THEN** C1 — whose answer was always valid — still resolves to `true_match`, while only C2
  fails safe to `possible_match` flagged `llm_unreliable`. This confirms validation failures are
  scoped per-candidate, not per-chunk: one bad answer doesn't poison a chunkmate's good one.

### test_unparseable_output_twice_fails_safe_for_all (test_graph.py)
- **GIVEN** three candidates — two that survive precheck and one (111) already cleared by rules —
  and a judge whose output fails to parse on both attempts.
- **WHEN** the case runs.
- **THEN** both survivors fail safe to `possible_match` with `llm_unreliable` flagged, while the
  rules-cleared candidate (111) is untouched and stays `false_positive` — an LLM outage degrades
  only the candidates that actually needed the LLM, never undoing a decision code already made.

### test_provider_down_fails_safe_never_clears (test_graph.py)
- **GIVEN** a judge that raises `LLMUnavailable` (simulating the provider being unreachable, e.g.
  after exhausting retries) for both survivors.
- **WHEN** the case runs.
- **THEN** every candidate resolves to `possible_match` (never `false_positive` or `true_match`)
  and the provider's error message is captured in `audit.judge_error` — an outage can only ever
  escalate for human review, never silently clear a party.

### test_large_tie_groups_are_sent_in_chunks_of_20 (test_graph.py)
- **GIVEN** 45 entity candidates all tied on the same ambiguous acronym ("SCD"), and an
  `EchoJudge` that records how many candidates it was asked about each call.
- **WHEN** the case runs.
- **THEN** the judge is called three times with chunk sizes `[20, 20, 5]` (respecting
  `CHUNK_SIZE`), every candidate ends up `possible_match` flagged `ambiguous_acronym`, and the
  audit's `input_tokens` is the sum across all three calls — pinning that large tie groups (which
  blocking intentionally returns whole, beyond `k`) are neither dropped nor sent in one
  oversized LLM call.

### test_record_shape_and_note (test_graph.py)
- **GIVEN** one matching candidate, judged `match`/`transliteration` with agreeing city.
- **WHEN** the case runs and the output record is inspected.
- **THEN** the record has all the expected top-level keys, the per-candidate `evidence` block
  carries the exact customer/listed/city quotes the model gave, the facts
  (`name_verdict`, `name_reason`, `yob`, `country`, `city`) all read back correctly, the audit
  records the judge kind and prompt hash, the analyst-facing `note` mentions the listed name and
  the outcome, and the whole record round-trips through `json.dumps` — i.e. it is a valid JSONL
  line, not just a Python object that happens to look right.

### test_batch_mode_never_interrupts (test_graph.py)
- **GIVEN** a graph built with `mode="batch"` and a candidate that resolves to `possible_match`
  (city absent).
- **WHEN** the case runs.
- **THEN** the query is `escalated` but `rec["review"]` is `None` — batch mode (used for
  evaluation runs) never pauses for a human, it just records the escalation and moves on.

### test_interactive_mode_pauses_and_resumes_with_the_analyst_decision (test_graph.py)
- **GIVEN** a graph built with `mode="interactive"` and an `InMemorySaver` checkpointer, and a
  candidate that resolves to `possible_match`.
- **WHEN** the graph is first invoked (it should pause at `human_review`) and then resumed with
  `Command(resume=...)` carrying an analyst's decision (`"true_match"`, analyst "AF", a comment).
- **THEN** the first invocation surfaces a LangGraph `__interrupt__` payload naming the query and
  the candidate needing review; the second invocation (the resume) produces a final record where
  the system's own `outcome` is preserved (`possible_match`) alongside a separate
  `final_outcome` reflecting the analyst's override, and `final_disposition` reflects that
  override — the audit trail keeps both the automated answer and the human one, rather than
  overwriting either.

### test_interactive_mode_without_possible_matches_does_not_pause (test_graph.py)
- **GIVEN** interactive mode, but a candidate that is cleared outright (`false_positive`) with no
  `possible_match` among the decisions.
- **WHEN** the graph runs.
- **THEN** there is no `__interrupt__` in the output and the record resolves straight through to
  `false_positive` — the human-in-the-loop pause is conditional on there being something to
  review, not a fixed step of every run.

---

## test_llm.py

Tests `llm.py`'s prompt loading/hashing, the case-input builder that turns a `Customer` +
candidate profiles into the JSON the model sees, and `LLMJudge` itself (caching, retry/backoff,
provider selection) — all against `fakes.FakeChatModel`, so no network call or API key is needed.

### test_prompt_is_versioned_and_hashed (test_llm.py)
- **GIVEN** the prompt file "adjudicate_v1".
- **WHEN** `load_prompt()` is called twice.
- **THEN** it returns a 12-hex-character hash each time, and the hash is identical across calls —
  the prompt's content is deterministically fingerprinted (used in the cache key and the audit
  record so a prompt edit is traceable).

### test_prompt_defines_every_verdict_and_reason (test_llm.py)
- **GIVEN** the loaded prompt text and every value of `NameVerdict` and `NameReason`.
- **WHEN** each enum value is checked for a literal backtick-quoted mention in the prompt.
- **THEN** every one is present — if a new verdict/reason is ever added to the schema without
  updating the prompt, this test catches the omission immediately rather than letting the model
  silently never use it.

### test_prompt_contains_no_policy (test_llm.py)
- **GIVEN** the loaded prompt text.
- **WHEN** it is searched (case-insensitively) for the outcome words (`true_match`,
  `possible_match`, `false_positive`, `sanctioned`).
- **THEN** none appear — enforcing Decision 2: the model is asked only about facts (is this the
  same name/city?), never told that an outcome or a sanctions determination exists, so it
  structurally cannot claim to decide a match.

### test_case_input_contents (test_llm.py)
- **GIVEN** a customer ("Pepe Lopez") and one candidate profile with several aliases.
- **WHEN** `build_case_input()` builds the LLM-facing case.
- **THEN** the customer block has exactly the expected fields, the candidate's primary name comes
  first in `names`, the list is capped to primary + 5 closest aliases, a specific alias is
  present, `listed_places` reflects the profile's locations, and `year_of_birth` is reported as
  the pre-computed string `"agrees"` rather than raw numbers — confirming facts settled by code
  are handed to the model as settled facts, not re-derived by it.

### test_name_facts_are_supplied (test_llm.py)
- **GIVEN** a customer named "Pepe Lopez" against a candidate named "Jose Francisco LOPEZ".
- **WHEN** the case input is built.
- **THEN** the candidate's `name_facts` include the literal string `"nickname: PEPE = JOSE"` —
  the plan's "give the model facts instead of asking it to recall them" principle, applied to
  nickname knowledge the model might otherwise get wrong.

### test_transliteration_facts_are_supplied (test_llm.py)
- **GIVEN** a customer "Hassen Ali" against a listed name "Hassan Ali" (a spelling variant, no
  other attributes).
- **WHEN** the case input is built.
- **THEN** `name_facts` contains exactly `"spelling variants: HASSEN = HASSAN"` — the same
  fact-supplying mechanism, triggered by a different kind of name variation.

### test_case_input_leaks_no_labels (test_llm.py)
- **GIVEN** the case input built from a real customer/candidate pair.
- **WHEN** the whole case is serialised to JSON.
- **THEN** none of the benchmark's internal labels (`source_uid`, `expected_outcome`,
  `is_true_match`, `perturbation`, `query_id`, and the literal raw `uid` 24705) appear anywhere in
  the text — the model gets the facts it needs to judge the name, never the answer key or a
  database key.

### test_render_messages_appends_validation_errors_on_retry (test_llm.py)
- **GIVEN** a case input, rendered once with no errors and once with a validation error attached.
- **WHEN** `render_messages()` is called in each mode.
- **THEN** the first render is a 2-message conversation (a system message plus the case) with no
  error text; the retry render appends the specific error (`"C1 not answered"`) to the final
  message, and that text is absent from the first render — confirming the retry message really
  carries the concrete reason for the retry back to the model.

### test_success_records_tokens_and_model (test_llm.py)
- **GIVEN** an `LLMJudge` wired to a `FakeChatModel` scripted to return a valid answer with known
  token counts.
- **WHEN** the judge is called once.
- **THEN** the returned adjudication matches what was scripted, the token counts and model name
  are recorded in `.meta` exactly, `cache_hit` is `False`, and the chat model was asked for the
  `Adjudication` schema — the judge's bookkeeping (needed for the audit trail and cost tracking)
  is correct on the straightforward success path.

### test_cache_returns_the_same_answer_without_a_call (test_llm.py)
- **GIVEN** a judge backed by a real `ResponseCache` (sqlite) and scripted with exactly one
  answer.
- **WHEN** the same case is judged twice.
- **THEN** the underlying chat model is called only once, and the second call's result matches
  the first with `cache_hit` set to `True` — caching really avoids a second LLM call for an
  identical (model, prompt, input, errors) combination, which matters under the project's
  free-tier daily-quota constraint.

### test_cache_key_covers_model_prompt_input_and_errors (test_llm.py)
- **GIVEN** one case input.
- **WHEN** `llm.cache_key()` is computed for variations: a different model name, a different
  prompt hash, a different validation-error list, and a case with one field changed (customer's
  city).
- **THEN** every variation produces a different cache key from the baseline — the cache can never
  conflate answers that depend on a different model, prompt version, retry state, or input data.

### test_failed_parse_is_not_cached (test_llm.py)
- **GIVEN** a cache-backed judge scripted to first return malformed output, then a valid answer.
- **WHEN** the same case is judged twice.
- **THEN** the first call returns no adjudication (parse failure), the second returns the valid
  answer, and the chat model was actually called twice — a failed parse must never be cached as
  if it were a real (negative) answer, or the judge would be stuck returning no result forever
  for that input.

### test_malformed_output_reports_the_error (test_llm.py)
- **GIVEN** a judge scripted to return malformed (non-JSON) output.
- **WHEN** the judge is called.
- **THEN** `adjudication` is `None` and the returned error mentions "invalid JSON" — parse
  failures are surfaced as a readable error rather than raising or silently returning nothing.

### test_transient_errors_are_retried_with_backoff (test_llm.py)
- **GIVEN** a judge scripted to raise a transient error (HTTP 429, HTTP 503, or a timeout) twice,
  then succeed.
- **WHEN** the judge is called.
- **THEN** it eventually returns the successful answer, the chat model was called 3 times, and
  the recorded sleep durations show exponential backoff (`[1.0, 2.0]`) — parametrized over the
  three transient-error types to confirm all of them are retried the same way.

### test_gives_up_after_max_tries (test_llm.py)
- **GIVEN** a judge configured with `max_tries=5` and scripted to always raise HTTP 429.
- **WHEN** the judge is called.
- **THEN** it raises `LLMUnavailable` after exactly 5 calls, with backoff sleeps
  `[1.0, 2.0, 4.0, 8.0]` — retries are bounded, not infinite, so a persistently rate-limited
  provider surfaces as a fail-safe `possible_match` upstream rather than hanging.

### test_permanent_errors_are_not_retried (test_llm.py)
- **GIVEN** a judge scripted to raise HTTP 401 (invalid API key — not a transient condition).
- **WHEN** the judge is called.
- **THEN** it raises `LLMUnavailable` immediately, after exactly one call — retrying a permanent
  auth failure would just waste quota for no chance of success.

### test_get_llm_chooses_the_provider_from_configuration (test_llm.py)
- **GIVEN** the `LLM_PROVIDER` environment variable set to either `"gemini"` or `"groq"`, with
  matching API key env vars present.
- **WHEN** `get_llm()` is called.
- **THEN** it constructs the matching LangChain chat class (`ChatGoogleGenerativeAI` or
  `ChatGroq`) and returns a non-empty model name — parametrized over both supported providers,
  confirming provider choice is a pure function of configuration (the "provider is an ablation
  dimension" design goal).

### test_get_llm_rejects_unknown_provider (test_llm.py)
- **GIVEN** `LLM_PROVIDER` set to an unrecognised value (`"nope"`).
- **WHEN** `get_llm()` is called.
- **THEN** it raises `ValueError` — a misconfiguration fails loudly at startup rather than
  silently falling back to some default provider.

---

## test_nicknames.py

Lives under this test directory but mostly exercises `phase3_blocking.blocking` (the `Blocker`,
`nickname_variants`, `token_sim`) plus the shared `common.reference_tables` nickname data — the
nickname fix spans both the blocking stage (query expansion, nickname-aware token similarity) and
the adjudicator's prompt facts (`test_llm.py::test_name_facts_are_supplied` above), carried
forward from a Phase 3 known limitation (16/20 "nickname + surname" records were shortlisted;
"Pepe Lopez" and "Paco Gonzalez" were missed).

### test_groups_are_well_formed (test_nicknames.py)
- **GIVEN** `NICKNAME_GROUPS`, the raw table of nickname clusters (e.g. {BILL, WILL, WILLIAM}).
- **WHEN** each group is inspected.
- **THEN** every group has at least 2 members, and every token in it is already normalized
  (uppercase, no diacritics) and alphabetic — the table itself can't introduce a token that
  wouldn't match the normalization pipeline used everywhere else.

### test_no_token_in_two_groups (test_nicknames.py)
- **GIVEN** the same `NICKNAME_GROUPS` table.
- **WHEN** every token across all groups is checked for uniqueness.
- **THEN** no token appears in two different groups — an ambiguous nickname like "BETO" (which
  could expand to either Alberto or Roberto) is deliberately excluded rather than included with a
  wrong or arbitrary mapping, because that ambiguity would make expansion unreliable.

### test_plan_pairs_present (test_nicknames.py)
- **GIVEN** the 15 nickname/full-name pairs explicitly named in the Phase 4 plan §7 (BILL/WILLIAM,
  PEPE/JOSE, SASHA/ALEKSANDR, etc., including Cyrillic-transliteration nicknames).
- **WHEN** each pair is looked up in `NICKNAME_MAP`.
- **THEN** each direction of the pair maps to the other — every pair the plan promised to handle
  is actually present and symmetric in the live table.

### test_map_is_symmetric (test_nicknames.py)
- **GIVEN** the whole `NICKNAME_MAP` (derived from `NICKNAME_GROUPS`).
- **WHEN** every entry `a -> sibs` is checked.
- **THEN** for every sibling `b` in `a`'s set, `a` is also in `b`'s set — the map can never expand
  "Pepe" to "Jose" while failing to expand "Jose" to "Pepe," which would make blocking recall
  depend on which side of the pair happened to be the customer's name.

### test_nickname_pair_scores_095 (test_nicknames.py)
- **GIVEN** four nickname/full pairs (PEPE/JOSE, JOSE/PEPE, PACO/FRANCISCO, BILL/WILLIAM).
- **WHEN** `token_sim()` scores each pair.
- **THEN** every pair scores exactly `0.95` (`NICKNAME_SCORE`) — a fixed, deliberately
  sub-1.0 score that says "this is the same name" without pretending it's a literal string match.

### test_identity_still_one_and_non_nicknames_unchanged (test_nicknames.py)
- **GIVEN** the token "PEPE" compared to itself, and to an unrelated token "PEDRO".
- **WHEN** `token_sim()` scores each.
- **THEN** identical tokens still score exactly `1.0`, and an unrelated token scores below the
  nickname score (`< 0.95`) via ordinary Jaro-Winkler — the nickname special case doesn't
  interfere with the normal similarity behaviour for non-nickname tokens.

### test_nickname_variants (test_nicknames.py)
- **GIVEN** four normalized name strings — "PEPE LOPEZ", "JOSE LOPEZ" (the reverse direction),
  "MOHAMMED HASSAN" (no nickname tokens at all), and "BILL SMITH".
- **WHEN** `nickname_variants()` generates alternate queries for each.
- **THEN** the expected variant sets come back exactly: "PEPE LOPEZ" expands to both "JOSE LOPEZ"
  and "CHEPE LOPEZ" (another sibling in the same group), the reverse works too since a listed
  alias may itself be the nickname, a name with no nickname tokens produces no extra queries at
  all (no wasted generation passes), and "BILL SMITH" expands to both of BILL's siblings.

### test_variants_are_capped_and_deterministic (test_nicknames.py)
- **GIVEN** a name with six different nickname-bearing tokens ("BILL BOB JACK PEPE PACO SASHA").
- **WHEN** `nickname_variants()` is called twice on the same input.
- **THEN** both calls return the identical list (deterministic ordering — important because each
  variant costs a generation pass, and non-determinism would make blocking recall flaky), the
  list never exceeds `MAX_NICKNAME_VARIANTS` (8), and the original un-expanded name is never
  included in its own variant list.

### test_blocker_runs_generation_for_each_variant (test_nicknames.py)
- **GIVEN** a fake Postgres connection seeded with "Jose Lopez" (uid 24705) and "Pepe Garcia"
  (uid 9), and a `Blocker` run with the query "Pepe Lopez".
- **WHEN** `block()` executes.
- **THEN** the blocker issues a generation query for the literal "PEPE LOPEZ" first, then a second
  pass for the nickname variant "JOSE LOPEZ" among others, uid 24705 is found, and its score
  reflects averaging the nickname score (0.95) with a perfect token match (1.0) in both directions
  (`≈0.975`) — proving the nickname expansion is wired all the way through generation and scoring,
  not just the standalone helper functions.

### test_entities_are_not_expanded (test_nicknames.py)
- **GIVEN** an entity query, "Bill Trading" (a company name that happens to contain a nickname
  token).
- **WHEN** `Blocker.block()` runs with `subject_type="entity"`.
- **THEN** only the literal query is issued — no nickname-variant generation pass happens, because
  nickname expansion is defined for individuals only; a word that coincidentally matches a
  person's nickname in a company name must not trigger irrelevant extra lookups.

### test_documented_nickname_misses_now_found (test_nicknames.py)
- **GIVEN** four customer/uid pairs taken from `blocking.md`'s "Known limitation: nicknames"
  section — the real cases the nickname fix was built to recover.
- **WHEN** each query is run against the real SDN list through `Blocker.block()`.
- **THEN** three of the four ("Pepe Rodriguez", "Paco Gonzalez", "Paco Flores") are now
  successfully shortlisted; the fourth ("Pepe Lopez" -> uid 24705) is marked `xfail` (see
  Validation status above) because it's a genuinely separate, accepted limitation — a crowded
  surname combined with a missing middle name — not something the nickname fix was meant to solve.

---

## test_profiles.py

Tests `profiles.py`'s job of turning OFAC's raw, free-text feature rows (DOB strings, place-of-
birth strings, address rows) into the structured `CandidateProfile`/`Location` facts the rest of
the adjudicator compares against.

### test_birth_years (test_profiles.py)
- **GIVEN** a parametrized set of raw DOB text lists OFAC might record: a single year, a full
  date, an approximate year ("circa 1951"), a range ("1946 to 1948"), two distinct listed years, a
  duplicate of the same year written two ways, no DOB at all, and an unparseable string
  ("unknown").
- **WHEN** `birth_years()` parses each list.
- **THEN** it returns the matching `(allowed_years, n_written_years)` pair in every case — e.g. a
  range becomes all three years allowed for comparison but only two *written* years for the
  "multiple listed DOBs -> possible_match" rule, and an absurd century-long span is not expanded
  into 90 years, only its two endpoints.

### test_written_year_count_matches_the_labeller (test_profiles.py)
- **GIVEN** the same kind of DOB text lists.
- **WHEN** the count is computed two ways: by `birth_years()` and independently by the
  benchmark's own labeller regex (`make_benchmark._YEAR.finditer`).
- **THEN** the two counts agree — this pins that the adjudicator's "how many distinct years were
  written" logic uses the exact same counting rule the benchmark's ground-truth labels were
  generated with, so a mismatch here can never masquerade as a real adjudication error in Phase 5.

### test_parse_place_of_birth (test_profiles.py)
- **GIVEN** six place-of-birth text formats OFAC uses: "City, Country", a bare country, a country
  that itself contains a comma ("Korea, North"), a city/province/country triple, and a
  city/province string with no country at all.
- **WHEN** `parse_place_of_birth()` parses each.
- **THEN** city and country are split correctly in every case (parsing from the right, so a
  comma-bearing country name like "Congo, Democratic Republic of the" isn't broken apart), and a
  place with no identifiable country is still kept as a location (just not decisive) rather than
  being dropped.

### test_unknown_uid_is_skipped (test_profiles.py)
- **GIVEN** `load_profiles()` called with 4 uids, one of which (99) isn't in the fake data at all.
- **WHEN** profiles are loaded.
- **THEN** the result contains exactly the 3 real uids — a uid blocking returned that no longer
  (or never did) resolve to an entry doesn't crash the pipeline, it's silently dropped.

### test_individual_profile (test_profiles.py)
- **GIVEN** fake table rows for an individual (uid 1) with a duplicated alias, two listed DOBs,
  one address, one place-of-birth, and a passport feature.
- **WHEN** the profile is loaded.
- **THEN** names are de-duplicated while preserving order, both birth years are captured
  (`n_birth_years=2`), both the address and the place-of-birth become `Location` entries (with the
  row that had no street data dropped entirely), and a passport's issuing country is *not* counted
  as a registration country — only entities have registration countries, and a passport is not
  one even for an individual.

### test_entity_profile (test_profiles.py)
- **GIVEN** fake rows for an entity (uid 2) with a registration-number feature and an address.
- **WHEN** the profile is loaded.
- **THEN** `registration_countries` picks up the registration feature's country, the address
  location is present, and `birth_years` is empty — entities simply have no birth-year axis.

### test_empty_request (test_profiles.py)
- **GIVEN** an empty uid list.
- **WHEN** `load_profiles()` is called.
- **THEN** it returns an empty dict — no accidental full-table scan or crash on a degenerate
  request (e.g. an empty shortlist).

### test_real_profile (test_profiles.py)
- **GIVEN** the real SDN list in Postgres and a known uid (44962, the running "Hassan Mofakhami
  Shahrestani" example, needs the `db` fixture).
- **WHEN** the profile is loaded from the real database.
- **THEN** the entry type, both the clean and the garbled alias spellings, and at least one
  location are present — a smoke test that the fake-table unit tests above generalise correctly
  to the real schema and real messy OFAC data.

---

## test_rules.py

Tests `precheck()` and `decide()` — the deterministic policy core. Every hand-built branch is
tested directly, and then `decide()` is checked against the benchmark's own ground-truth labeller
(`expected_outcome`) on *every combination* the labeller can produce, so that a disagreement
between the two would be caught here as a definition bug, rather than surfacing in Phase 5 as a
false "model got it wrong."

### test_entity_vs_vessel_is_a_conflict (test_rules.py)
- **GIVEN** an entity-type customer query compared against a candidate profile whose `entry_type`
  is `"vessel"`.
- **WHEN** `precheck()` runs.
- **THEN** the conflict is `"entry_type"` — a vessel/aircraft can share a name with a company
  (the collision blocking intentionally surfaces) but is never the same kind of party, so it's
  cleared immediately without needing the LLM.

### test_year_of_birth (test_rules.py)
- **GIVEN** a parametrized table of (customer YOB, listed years, expected status) covering: exact
  agreement, the ±1 tolerance in both directions, disagreement, agreement with *any* of several
  listed years, and either side missing.
- **WHEN** `precheck()` compares them.
- **THEN** the status matches, and a conflict is flagged if and only if the status is
  `"disagree"` — confirming the YOB tolerance band and the "missing is absent, never disagree"
  safety rule from the plan.

### test_individual_country (test_rules.py)
- **GIVEN** a parametrized table of customer-country / listed-countries pairs: an exact match, a
  match after normalization (e.g. "Iran, Islamic Republic of" vs "Iran"), a clear mismatch, a
  listed country that fails to normalise ("Region: Crimea" — treated as `"unknown"`, not
  `"disagree"`), a customer country that fails to normalise, and nothing listed at all.
- **WHEN** `precheck()` compares them.
- **THEN** each case produces the matching status, and only `"disagree"` ever raises a `"location"`
  conflict — an un-normalisable location on either side can never clear or confirm a candidate.

### test_country_absent_on_customer_side (test_rules.py)
- **GIVEN** a customer query with no country attribute at all.
- **WHEN** `precheck()` runs against a candidate that does have a location.
- **THEN** the country status is `"absent"` — nothing to compare means nothing is decided, not a
  default disagreement.

### test_place_of_birth_counts_as_a_location (test_rules.py)
- **GIVEN** a candidate whose only location comes from a place-of-birth feature (not an address).
- **WHEN** the customer's country is compared against it.
- **THEN** it agrees — `precheck()` treats "is or was based in" broadly enough to include place of
  birth, as the plan's match-rule definition requires, not just current addresses.

### test_entity_registration (test_rules.py)
- **GIVEN** a parametrized table covering: registration matching a listed registration country,
  registration matching only via an address country (no explicit registration feature), a clear
  mismatch, a listed country that fails to normalise, no customer registration given, and nothing
  listed.
- **WHEN** `precheck()` compares them for an entity.
- **THEN** each produces the matching status and conflict behaviour — importantly, an address
  country is accepted as registration evidence when no formal registration feature exists, since
  OFAC's registration data is often incomplete.

### test_first_conflict_wins_in_a_fixed_order (test_rules.py)
- **GIVEN** a customer whose year of birth *and* country both disagree with the candidate.
- **WHEN** `precheck()` runs.
- **THEN** the reported conflict is `"year_of_birth"` — the first conflict in the fixed
  entry-type -> year-of-birth -> location/registration order, so the recorded reason for clearing
  a candidate is stable and reproducible across runs rather than depending on dict ordering.

### test_precheck_never_confirms (test_rules.py)
- **GIVEN** a candidate where year of birth, country, *and* city all agree with the customer.
- **WHEN** `precheck()` runs.
- **THEN** `conflict` is still `None` — total attribute agreement is not itself a confirmation;
  the name has not been judged yet, and `precheck()`'s only power is to clear, never to confirm.

### test_individual_all_agree_is_true_match (test_rules.py)
- **GIVEN** a `Facts` object where the name matches and every individual attribute (YOB, single
  listed year, country, city) agrees.
- **WHEN** `decide()` is called.
- **THEN** the outcome is `true_match` — the one path where every signal lines up.

### test_individual_possible_match (test_rules.py)
- **GIVEN** seven parametrized single-field deviations from that same all-agree baseline: a
  partial (not full) name match, an absent year of birth, two listed birth years (undetermined),
  an absent or unknown country, an absent city, and a *disagreeing* city (same country, different
  city).
- **WHEN** `decide()` is called on each.
- **THEN** every one resolves to `possible_match`, not `false_positive` or `true_match` —
  confirming that any single piece of missing or ambiguous evidence, and specifically a
  same-country-different-city mismatch, escalates for review rather than deciding automatically
  (OFAC address data is known to be incomplete at the city level).

### test_false_positive (test_rules.py)
- **GIVEN** three parametrized cases: a precheck year-of-birth conflict, a precheck location
  conflict, and a name mismatch verdict from the judge.
- **WHEN** `decide()` is called on each.
- **THEN** each resolves to `false_positive`, tagged with the specific rule or judge reason that
  decided it (`rules:year_of_birth`, `rules:location`, `llm:name_mismatch`) — the `decided_by`
  field always names exactly which signal did the clearing, for the audit trail.

### test_entity_rules (test_rules.py)
- **GIVEN** a baseline entity `Facts` (no YOB/country/city applicable) varied by registration
  status, name verdict, and the ambiguous-acronym flag.
- **WHEN** `decide()` is called on each variant.
- **THEN** only agreeing registration *and* a full (non-ambiguous) name match yields `true_match`;
  absent or unknown registration, a partial name match, or an ambiguous acronym each independently
  downgrade the outcome to `possible_match` — entities have no city/YOB axis, so registration
  country does the decisive work that city/YOB does for individuals.

### test_llm_failure_fails_safe (test_rules.py)
- **GIVEN** `Facts` with no usable name verdict (`name_verdict=None`) and `llm_unreliable=True`.
- **WHEN** `decide()` is called.
- **THEN** the outcome is `possible_match`, flagged `llm_unreliable` — Decision 6: an unusable
  judgement can only ever escalate, never silently resolve to anything else.

### test_precheck_conflict_beats_llm_failure (test_rules.py)
- **GIVEN** `Facts` with *both* a precheck conflict and a failed LLM judgement.
- **WHEN** `decide()` is called.
- **THEN** the outcome is still `false_positive` — a conflict code already settled is not undone
  just because the (unnecessary) LLM call also happened to fail; code-settled decisions are final.

### test_query_disposition (test_rules.py)
- **GIVEN** four parametrized outcome lists for a single query's candidates: a mix including
  `true_match`, a mix without it, only `false_positive`s, and an empty list (nothing shortlisted).
- **WHEN** `query_disposition()` picks the overall result.
- **THEN** it returns the most serious outcome present by rank (`true_match` > `possible_match` >
  `false_positive`), defaulting to `false_positive` when there's nothing to escalate.

### test_decide_agrees_with_the_benchmark_labeller (test_rules.py)
- **GIVEN** every combination the benchmark's own ground-truth generator (`expected_outcome`) can
  produce — every subset of the attributes allowed for a subject type, every count of distinct
  written birth years (0-3), and every perturbation type, for both individuals and entities
  (filtered to combinations that are actually reachable, e.g. a YOB can only be present if at
  least one year was written) — generated programmatically and run as hundreds of parametrized
  cases.
- **WHEN** `decide()` is run on the matching `Facts` for each combination.
- **THEN** its outcome exactly matches what the benchmark labeller would assign for a TRUE
  (perturbed-from-real) entity. This is the single most load-bearing test in the file: it proves
  the adjudicator's policy, implemented independently in `rules.py`, is provably identical to the
  benchmark's definition of ground truth across the entire combinatorial space — so Phase 5's
  metrics measure the LLM/rules judge's accuracy, not an accidental mismatch between two
  independently-written definitions of "true match."

---

## test_rules_adjudicator.py

Tests `RulesJudge` — the A1 ablation baseline (plan Phase 5 §7): a deterministic, rules-only
stand-in for the LLM that answers the exact same schema questions (name verdict/reason, city
verdict), so it plugs into the same graph and goes through the same validation as the real judge,
and is meant to be the bar the LLM has to beat.

### test_individual_name_verdicts (test_rules_adjudicator.py)
- **GIVEN** 11 parametrized customer/listed-name pairs covering identical names, word order
  differences, typos, a table-known transliteration pair, a table-known nickname pair, a missing
  middle name, an initial, and two kinds of genuine mismatch (different given name, different
  surname).
- **WHEN** `name_verdict()` scores each pair as an individual.
- **THEN** the verdict and reason match exactly what's expected for each case — this is the rules
  engine's name-matching logic for people, tested exhaustively over the taxonomy of ways two
  spellings of "the same" or "a different" name can look.

### test_entity_name_verdicts (test_rules_adjudicator.py)
- **GIVEN** 7 parametrized entity name pairs: identical, a legal-form difference ("LLC" vs
  "COMPANY"), an acronym, a parenthetical branch qualifier, an ampersand-vs-"and" difference, a
  typo, and a genuinely different company name.
- **WHEN** `name_verdict()` scores each as an entity.
- **THEN** the verdict and reason match — the entity side of the same logic, which has to handle
  legal-suffix stripping and acronym detection that individual names don't.

### test_individual_regressions_from_the_dev_split (test_rules_adjudicator.py)
- **GIVEN** one real case from the dev split that A1 originally got wrong — a typo in the very
  first letter of a name ("dndrey" vs "Andrey") — which A1 had called a mismatch (a missed true
  hit).
- **WHEN** `name_verdict()` is run on it now.
- **THEN** it correctly returns `"match"` — a pinned regression test for a specific bug fix, so
  that bug can't silently come back.

### test_entity_regressions_from_the_dev_split (test_rules_adjudicator.py)
- **GIVEN** 10 real dev-split entity cases A1 originally missed: a legal form no longer at the end
  of the name, a branch qualifier with a two-word city, a specific single-letter typo pattern
  ("LbMITED" vs "LIMITED"), a case-garbled acronym ("uAO" vs "ZAO"), and several more typo/casing
  variants.
- **WHEN** `name_verdict()` is run on each.
- **THEN** every one now correctly returns `"match"` — a batch of pinned regression fixes for
  entity name matching found by running A1 against real data.

### test_entity_precision_regressions (test_rules_adjudicator.py)
- **GIVEN** 9 real dev-split cases from the *opposite* failure direction — cases where A1 was
  originally too permissive and wrongly confirmed two different companies as a match because they
  shared a registration country, including digit-sensitive company names ("HOLDING 1" vs
  "HOLDING 2") and single-letter typos in short acronyms that must NOT be forgiven.
- **WHEN** `name_verdict()` is run on each.
- **THEN** the genuinely-different pairs now correctly return `"mismatch"` or `"partial"` rather
  than `"match"`, while two typo'd-but-genuine matches and an articles/conjunctions-don't-matter
  case still correctly return `"match"` — a precision-side regression suite, the mirror image of
  the recall-side one above: fixing false matches must not come at the cost of true ones.

### test_missing_entity_word_is_partial_word_missing (test_rules_adjudicator.py)
- **GIVEN** a customer name ("Ghadir Investment") that is a strict subset of the listed name's
  words ("GHADIR ETEZAD INVESTMENT").
- **WHEN** `name_verdict()` scores it.
- **THEN** it returns `partial`/`word_missing` — consistent but incomplete, correctly distinct
  from both a full match and a mismatch.

### test_best_listed_name_wins (test_rules_adjudicator.py)
- **GIVEN** a candidate with two listed names — the primary ("Hassan ALI", which mismatches the
  customer "Hussein Ali") and an alias ("Hussein ALI", which matches exactly).
- **WHEN** `name_verdict()` is given both names to compare against.
- **THEN** it returns `match`, choosing the alias as the best evidence, rather than failing the
  candidate just because its *primary* name happens not to match — the "compare every name, keep
  the best" principle, mirrored from blocking's rescoring stage.

### test_city_verdict (test_rules_adjudicator.py)
- **GIVEN** 7 parametrized (customer city, listed places, expected verdict) cases: an exact
  match, a match embedded in a longer address string, a spelling variant ("Teheran"/"Tehran"), a
  genuine mismatch, no customer city, a country-only listed place (nothing to compare), and no
  listed places at all.
- **WHEN** `city_verdict()` is called on each.
- **THEN** the verdict matches expectations, and evidence is present if and only if the verdict
  isn't `"absent"` — mirroring the same completeness rule the LLM's structured output is held to.

### test_rules_judge_output_always_validates (test_rules_adjudicator.py)
- **GIVEN** a case built from a real-shaped customer and two candidates, one a close
  transliteration match with agreeing city and one a clear mismatch.
- **WHEN** `RulesJudge()` is run on the case.
- **THEN** its output passes `validate()` with zero errors, the matching candidate gets
  `match`/`agree`, the mismatching one gets `mismatch`, and the reported token counts are `0`
  (since no LLM call happened) — confirming A1's output is fully schema- and grounding-compliant,
  so it's a legitimate drop-in for the real judge in the graph and in Phase 5's ablation
  comparisons, not a special-cased shortcut.

---

## test_run_adjudication.py

Tests `run_adjudication.py`, the CLI-level driver that runs every query in a benchmark split
through the graph and writes one adjudication record per query to a `.jsonl` file, plus the
summary statistics it reports.

### test_operating_point (test_run_adjudication.py)
- **GIVEN** 7 candidates with mixed blocking scores, one flagged `ambiguous`.
- **WHEN** `operating_point()` selects which candidates actually go to the adjudicator, under two
  different `(k, floor)` settings.
- **THEN** it returns the top-`k` candidates above the score floor, *plus* every ambiguous
  acronym tie member regardless of rank or score — confirming the documented operating-point rule
  (top k above floor, plus the whole ambiguous tie group) is implemented exactly as specified in
  `blocking.md`, for both a generous and a tight `k`.

### test_customer_record_strips_labels (test_run_adjudication.py)
- **GIVEN** a benchmark query dict carrying both the fields the adjudicator needs and benchmark
  ground-truth/bookkeeping labels (`is_true_match`, `source_uid`, `expected_outcome`,
  `perturbation_type`, `split`).
- **WHEN** `customer_record()` extracts what the graph is allowed to see.
- **THEN** only `query_id`, `subject_type`, `query_name`, and `query_attributes` remain — the
  ground-truth labels never reach the adjudication graph (and therefore never reach the LLM),
  closing the same leakage path `test_case_input_leaks_no_labels` checks further downstream.

### test_adjudicate_split_writes_one_record_per_query (test_run_adjudication.py)
- **GIVEN** two queries (one with a real matching candidate plus a non-match, one with an empty
  shortlist) and their pre-computed shortlists.
- **WHEN** `adjudicate_split()` runs them through the graph (using `RulesJudge`, no LLM needed)
  and writes to a temp file.
- **THEN** the output file has exactly one JSON line per query in order, the dispositions are
  correct, and the returned summary's counts (`queries`, `dispositions`, `pairs`,
  `pairs_cleared_by_rules`, `pairs_judged`, `llm_unreliable`) all add up correctly — this is the
  integration test that the CLI driver's file-writing and summary bookkeeping, not just the graph
  itself, work end to end.

### test_missing_shortlist_line_is_an_error (test_run_adjudication.py)
- **GIVEN** a query whose `query_id` has no corresponding entry in the shortlists dict (as if the
  blocking output file were missing a line).
- **WHEN** `adjudicate_split()` is run.
- **THEN** it raises `SystemExit` with a message naming "no candidates line" — a data
  inconsistency between the queries file and the blocking output fails loudly and immediately
  rather than silently treating the missing query as having an empty shortlist (which would hide
  a real pipeline bug as a false "no match").

### test_dev_split_with_the_rules_judge (test_run_adjudication.py)
- **GIVEN** the real dev-split queries and blocking output on disk (skipped if
  `run_blocking --split dev` hasn't been run yet) and a real Postgres connection.
- **WHEN** the entire dev split is adjudicated end to end with `RulesJudge` (no LLM, no API
  quota spent) via `@pytest.mark.slow`.
- **THEN** one record is produced per query, more than 75% of all (query, candidate) pairs are
  settled by precheck rules alone, and — the critical safety check — not a single genuine true
  match (`is_true_match=True`, `source_uid` present among the candidates) was ever wrongly
  cleared by a `rules:*` decision. This validates the plan's §1 claim about the real list at full
  scale: the deterministic precheck does most of the work, and it never clears a real hit, which
  is exactly the "precheck may only clear, never confirm, and must be conservative" safety
  property the whole policy depends on.

---

## test_schemas.py

Tests `schemas.py`'s Pydantic models — what the LLM is structurally allowed to say. The core
design intent (Decision 5): the model answers narrow factual questions through enumerated fields,
and specifically is never given a field for the final outcome, so it cannot invent a
`true_match`/`false_positive` determination even if it wanted to.

### test_every_reason_belongs_to_exactly_one_verdict (test_schemas.py)
- **GIVEN** the `REASONS_FOR_VERDICT` mapping and the full `NameReason` enum.
- **WHEN** every reason listed across all three verdicts is collected and compared to the full
  enum.
- **THEN** the two sorted lists are identical — every `NameReason` value is assigned to exactly
  one verdict's valid-reasons set, so no reason is orphaned (unreachable) or accidentally
  double-counted under two verdicts.

### test_consistent_pairs (test_schemas.py)
- **GIVEN** 7 parametrized (verdict, reason) pairs that are supposed to be valid combinations
  (e.g. `match`/`transliteration`, `partial`/`acronym`, `mismatch`/`different_given_name`).
- **WHEN** each reason is looked up in `REASONS_FOR_VERDICT[verdict]`.
- **THEN** it's present — a straightforward confirmation that the mapping table itself contains
  the pairings the rest of the system (and the prompt) assumes are valid.

### test_parses_valid_json (test_schemas.py)
- **GIVEN** a well-formed judgement dict wrapped in a `judgements` list, serialised to JSON.
- **WHEN** `Adjudication.model_validate_json()` parses it.
- **THEN** it round-trips correctly, with the enum field coming back as the proper `NameVerdict`
  member rather than a raw string — the schema correctly deserialises the shape the LLM's
  structured-output call is expected to return.

### test_rejects_values_outside_the_enums (test_schemas.py)
- **GIVEN** three parametrized attempts to construct a `CandidateJudgement` with an out-of-enum
  value for `name_verdict` ("probably"), `name_reason` ("vibes"), or `city_verdict` ("maybe").
- **WHEN** the model is constructed.
- **THEN** Pydantic raises `ValidationError` in every case — the model's output is a closed,
  enumerated vocabulary; a hallucinated value outside the enum can never slip through silently.

### test_schema_has_no_outcome_field (test_schemas.py)
- **GIVEN** the JSON Schema Pydantic generates for `Adjudication`.
- **WHEN** it's searched for the words `true_match`, `possible_match`, `false_positive`, and
  `outcome`.
- **THEN** none appear — a schema-level guarantee (not just a prompt-level convention) that the
  structured-output contract itself gives the model no field through which it could ever state an
  outcome, reinforcing `test_prompt_contains_no_policy` from a different angle (the contract, not
  just the instructions).

---

## test_validate.py

Tests `validate()` — the grounding checks that catch a model which invents an alias, skips or
double-answers a candidate, or contradicts itself, before `decide()` ever runs on its output.

### test_valid_answer_has_no_errors (test_validate.py)
- **GIVEN** two candidates, each correctly answered with real quoted evidence.
- **WHEN** `validate()` checks the adjudication against the case.
- **THEN** it returns an empty error list — the baseline "nothing wrong" case, which every other
  test in this file perturbs one field at a time from.

### test_missing_output (test_validate.py)
- **GIVEN** `adj=None` (the model's output didn't parse at all).
- **WHEN** `validate()` is called.
- **THEN** it returns `["no parseable output"]` — a parse failure is reported as a single clear
  error rather than crashing on `None.judgements`.

### test_every_candidate_answered_exactly_once (test_validate.py)
- **GIVEN** an adjudication that answers C1 twice, never answers C2, and answers a nonexistent
  "C9".
- **WHEN** `validate()` checks it against a 2-candidate case.
- **THEN** all three problems are reported: "C1 answered 2 times", "C2 not answered", and "C9 is
  not a candidate id" — every one of the three ways a model can mis-cover the candidate list is
  caught independently, not just the first one found.

### test_verdict_and_reason_must_agree (test_validate.py)
- **GIVEN** a judgement claiming verdict `match` but reason `different_given_name` (a reason that
  only `mismatch` is allowed to use, per `REASONS_FOR_VERDICT`).
- **WHEN** `validate()` checks it.
- **THEN** it flags exactly that contradiction by name — "match because different_given_name" is
  self-contradictory and must be caught and sent back for retry rather than silently accepted.

### test_invented_alias_is_rejected (test_validate.py)
- **GIVEN** a judgement whose `listed_name_evidence` ("Hassan SHAHRESTANI-TEHRANI") is not
  actually one of the candidate's real names.
- **WHEN** `validate()` checks it.
- **THEN** it's rejected with a specific message naming the invented text — the core grounding
  guarantee: the model cannot fabricate evidence that merely sounds plausible.

### test_evidence_matching_ignores_case_and_punctuation (test_validate.py)
- **GIVEN** a judgement quoting the real alias but in different casing/spacing
  ("HASSAN MOFAKHMI SHAHRASHTANI").
- **WHEN** `validate()` checks it.
- **THEN** no error is raised — quotes are compared after `normalize()`, so cosmetic
  reformatting by the model is tolerated while a genuinely invented word is still caught (the
  complementary case to the test above).

### test_customer_evidence_must_be_the_customer_name (test_validate.py)
- **GIVEN** a judgement whose `customer_name_evidence` is a shortened/altered version of the real
  customer name.
- **WHEN** `validate()` checks it.
- **THEN** it's rejected — the model must quote the customer's name exactly as given, not
  paraphrase or abbreviate it, since this field is itself evidence that the model read the input
  correctly.

### test_invented_city_is_rejected (test_validate.py)
- **GIVEN** a judgement whose `city_evidence` ("Isfahan") is not among the candidate's actual
  listed places.
- **WHEN** `validate()` checks it.
- **THEN** it's rejected with a specific message — the same fabrication guard as the name-alias
  check, applied to the city field.

### test_full_place_text_is_acceptable_city_evidence (test_validate.py)
- **GIVEN** `city_evidence` that quotes the candidate's full listed-place string ("Tehran, Iran")
  rather than just the bare city name.
- **WHEN** `validate()` checks it.
- **THEN** no error is raised — the grounding check accepts either the bare city or the full
  address-style string the city was embedded in, since both are legitimately "in the input."

### test_city_verdict_needs_evidence (test_validate.py)
- **GIVEN** a judgement with `city_verdict="agree"` but `city_evidence=None`.
- **WHEN** `validate()` checks it.
- **THEN** it's rejected — a non-absent city verdict is a claim that must be backed by a quote; a
  verdict with no evidence is treated as ungrounded even if the verdict itself happens to be
  correct.

### test_customer_without_city_must_be_absent (test_validate.py)
- **GIVEN** a customer query that has no city attribute at all, and a judgement that nonetheless
  tries to give a city verdict other than `"absent"`.
- **WHEN** `validate()` checks it.
- **THEN** it's rejected, naming that the customer has no city — the model cannot compare a city
  that was never given to it in the first place.

### test_entities_have_no_city_verdict (test_validate.py)
- **GIVEN** an entity case; one judgement correctly sets `city_verdict="absent"`, a second
  (constructed by copying the first) sets it to `"agree"` with city evidence.
- **WHEN** both are validated against the entity case.
- **THEN** the `absent` one passes with no errors, but the `agree` one is rejected with a message
  that `city_verdict` must be absent for an entity — entities have no city concept in the match
  rule (only registration country), so the schema allows the field but validation enforces it can
  never be used for a non-individual.
