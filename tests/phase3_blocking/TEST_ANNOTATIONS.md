# Phase 3 (blocking) — test annotations

Every test function in `tests/phase3_blocking/`, annotated GIVEN / WHEN / THEN for readability.
Parametrized tests get one GIVEN/WHEN/THEN for the general scenario, with the parametrization
axis noted separately rather than repeated per case.

## Validation status (2026-11-02)

Ran both suites against the live Postgres instance (`aml-adverse-media-db-1`, pgvector/pg16):

- **Fast suite** (`uv run pytest tests/phase3_blocking tests/phase4_adjudication`, default
  `-m "not slow"`): **1490 passed**, 5 xfailed (expected), 0 failed.
- **Slow suite** (`-m slow`, exhaustive sweeps over the real 44,013-row SDN list, ~2m16s):
  **11 passed**, 0 failed.

No regressions. The two `strict=True` xfail tests below are documented, pinned known
limitations — they are *expected* to fail and the suite would itself fail if either one
ever started passing without being un-xfailed first.

| Test | File | Known bug it documents |
|---|---|---|
| `test_acronym_with_legal_form_is_tried_as_acronym` | `test_blocker_logic.py:122` | An acronym followed by a legal form (`"SCD LLC"`, `"C4G LTD"`) is two tokens, so `_query_acronym_inputs` never tries it as an acronym. Found in 9/106 perturbation pairs. Fix proposed: also try `strip_legal_forms(query)` as a candidate acronym. |
| `test_every_variant_of_one_listed_name_ranks_it_first[Hassan Shahrestani]` (via `SINGLE_TOKEN_ALIAS` mark) | `test_generators_db.py:289` | uid 8187's one-word weak alias `"HASSAN"` scores 1.0 against *any* query containing the token "Hassan" under symmetric Monge-Elkan, so it can outrank the true two-token entry. 670 of 674 single-token individual names are weak aliases exposed to this. |

(The third xfail test the suite reports, `test_nicknames.py::...CROWDED_SURNAME`, belongs to
Phase 4 and is documented in that phase's annotation file.)

---

## test_normalization.py

Tests `normalize()`, `strip_legal_suffix()`, and `strip_legal_forms()` from `common/names.py` —
the text-cleanup functions shared by blocking and the benchmark generator. If these ever
diverged from what the index was built with, every generator would silently lose recall, so
they're pinned here first, with no database involved.

### test_normalize_examples
- **GIVEN** a raw name string covering case folding, diacritics (Spanish/French/German/Turkish/Polish/Vietnamese/Nordic), punctuation-as-boundary, ampersand, whitespace, digits, and empty/punctuation-only input.
- **WHEN** `normalize()` is called on it.
- **THEN** it returns the documented ASCII-upper, single-spaced result — e.g. `"MUÑOZ"` → `"MUNOZ"`, `"CHINA 49 GROUP CO., LIMITED"` → `"CHINA 49 GROUP CO LIMITED"`, `"M&S"` → `"M AND S"`.
- *(26 example rows under one parametrize.)*

### test_normalize_does_not_merge_compound_spellings
- **GIVEN** the two strings `"ALFAISAL"` and `"AL-FAISAL"`.
- **WHEN** both are normalized.
- **THEN** they are NOT equal — `normalize()` only splits on existing punctuation/whitespace boundaries, it never guesses where a compound name should split.

### test_letters_without_nfkd_decomposition
- **GIVEN** a letter that Unicode NFKD cannot decompose into a base letter + diacritic (`Ł ł Ø ø Đ ß`), embedded as `X<char>Y`.
- **WHEN** `normalize()` processes it.
- **THEN** the character is either folded to an ASCII letter (`ß`→`SS`) or turned into a space, which also splits the token (`XØY`→`"X Y"`) — a documented recall risk for Polish/Nordic/Vietnamese names, not a bug fix target here.

### test_normalize_output_alphabet
- **GIVEN** any string (hypothesis generates 500 arbitrary Unicode strings).
- **WHEN** `normalize()` is called.
- **THEN** the output only ever contains uppercase ASCII letters, digits, and single spaces, with no leading/trailing whitespace and no double spaces.

### test_normalize_is_idempotent
- **GIVEN** any string (500 random examples).
- **WHEN** `normalize()` is applied twice.
- **THEN** the second application changes nothing — essential because the index stores `normalize(name)` once and the query normalizes independently; if idempotence broke, index and query could drift apart.

### test_normalize_is_case_insensitive
- **GIVEN** any string made only of Unicode letters.
- **WHEN** normalized in lower-case vs. upper-case form.
- **THEN** the results are equal (modulo the known `ß`/ligature exception, which is excluded from the assertion).

### test_strip_diacritics_keeps_base_letters
- **GIVEN** the string `"ÁÉÍÓÚÑÜ"`.
- **WHEN** `strip_diacritics()` is called.
- **THEN** it returns the plain base letters `"AEIOUNU"`.

### test_every_trailing_form_is_stripped
- **GIVEN** every known trailing legal suffix (e.g. `LLC`, `LTD`, `SDN BHD`) appended to each of five representative company-name bases.
- **WHEN** `strip_legal_forms()` is applied to `"{base} {form}"`.
- **THEN** the result equals the normalized bare base name, for every suffix × base combination.

### test_every_leading_form_is_stripped
- **GIVEN** every known leading legal form (e.g. `OOO`, `PJSC`) prepended to each base.
- **WHEN** `strip_legal_forms()` is applied to `"{form} {base}"`.
- **THEN** the result equals the normalized bare base, confirming Russian/CIS-style leading forms are handled symmetrically with trailing ones.

### test_leading_and_trailing_forms_together
- **GIVEN** a base name wrapped with both a leading form and a trailing form simultaneously (cross product of 4 leading × 6 trailing × 5 bases).
- **WHEN** `strip_legal_forms()` is applied.
- **THEN** both ends are stripped in one pass, leaving just the normalized base.

### test_strip_legal_forms_documented_examples
- **GIVEN** specific real-world-shaped names documented in `blocking.md`, including the Phase 3 bug case (`"MAROC INTERNATIONAL PVT LTD"`, two legal forms in a row) and a benchmark bug case (`"OOO STROYINVEST OOO"`).
- **WHEN** `strip_legal_forms()` is applied.
- **THEN** it returns the exact documented stem (e.g. `"MAROC INTERNATIONAL"`, `"STROYINVEST"`), proving both historical bugs stay fixed.

### test_name_made_only_of_legal_forms_is_never_emptied
- **GIVEN** a name that is itself entirely legal-form tokens (`"LLC"`, `"TRUST"`, `"LLC LTD"`).
- **WHEN** `strip_legal_forms()` is applied.
- **THEN** stripping stops before the string becomes empty — a company literally named "TRUST" keeps its name; with several stackable forms, the last one remaining is kept.

### test_suffix_vs_forms
- **GIVEN** a name with multiple legal-form tokens, e.g. `"MAROC INTERNATIONAL PVT LTD"`.
- **WHEN** `strip_legal_suffix()` (removes exactly one trailing form, used by the benchmark for stability) and `strip_legal_forms()` (removes all of them, used by blocking) are each applied.
- **THEN** `strip_legal_suffix` leaves one form behind (`"MAROC INTERNATIONAL PVT"`) while `strip_legal_forms` strips everything (`"MAROC INTERNATIONAL"`); a leading `OOO` is untouched by `strip_legal_suffix` since it only looks at the end.

### test_find_legal_suffix_prefers_longest
- **GIVEN** names with overlapping possible suffix matches, e.g. `"ABC L.L.C."` and `"ABC SDN BHD"`.
- **WHEN** `find_legal_suffix()` is called.
- **THEN** it returns the longest matching legal form (`"L L C"`, `"SDN BHD"`), and `None` when there is no legal form at all.

### test_forms_only_stripped_as_whole_tokens
- **GIVEN** words that merely *contain* a legal-form substring (`"ACCO"` contains `CO`, `"BASALT"` contains `AS`).
- **WHEN** `strip_legal_forms()` is applied.
- **THEN** the word is left unchanged — legal forms are only stripped when they appear as a standalone token, never as a substring.

### test_strip_legal_forms_idempotent_and_nonempty
- **GIVEN** an arbitrary string built from uppercase letters and spaces (500 random examples).
- **WHEN** `strip_legal_forms()` is applied, then applied again to its own output.
- **THEN** the second pass changes nothing; the output is never empty for a non-empty normalized input; and the stem is always a contiguous run of tokens from the original normalized name (stripping removes tokens from the ends, never rewrites the middle).

### test_any_stack_of_forms_reduces_to_base
- **GIVEN** a random stack of up to 4 leading forms and up to 4 trailing forms wrapped around one of the five bases (500 random examples).
- **WHEN** `strip_legal_forms()` is applied.
- **THEN** it always reduces back to exactly the normalized base, regardless of how many forms were stacked or in what combination.

---

## test_index_columns.py

Tests the pure, no-database column-computation functions in `build_name_index.py`:
`natural_order()` (reorders OFAC's `LAST, First` individual names, leaves entities alone),
`phonetic_keys()` (the metaphone keys the phonetic generator looks up), `acronyms()` (initials
the acronym generator looks up), and `build_rows()` (turns raw entries/aliases into `sdn_names`
rows), using a fake cursor instead of Postgres.

### test_natural_order
- **GIVEN** OFAC-style names, some with a `LAST, First` comma format and some without (including entity names that happen to contain a comma).
- **WHEN** `natural_order()` is called with the `is_individual` flag set appropriately.
- **THEN** individual names with a `", "` are reordered to `"First LAST"`; names without a comma, or entity names (regardless of commas), pass through unchanged.

### test_natural_order_multi_comma
- **GIVEN** two real OFAC names that contain *two* commas (e.g. `"KNOWLES, JR., Samuel"`).
- **WHEN** `natural_order()` is called.
- **THEN** only the *first* comma is used to split last-name from the rest — a documented characterization, not a bug, since downstream rescoring is token-based and order-free so the stray comma costs nothing.

### test_natural_order_preserves_tokens
- **GIVEN** any two random non-empty strings used as last/first name (hypothesis-generated).
- **WHEN** they are combined as `"{last}, {first}"` and passed through `natural_order()`.
- **THEN** the reordered output contains exactly the same multiset of characters as the comma-removed original — reordering never adds or drops characters.

### test_documented_metaphone_keys
- **GIVEN** the specific words shown in the `blocking.md` worked table (`MOHAMMED`, `HASSAN`, `SHAHRESTANI`, etc.).
- **WHEN** `jellyfish.metaphone()` is called directly.
- **THEN** it returns the exact documented key (`MHMT`, `HSN`, …), pinning the library's behavior so a jellyfish upgrade that changes these is caught immediately.

### test_shahrestani_variants_do_not_share_a_key
- **GIVEN** the two spellings `"SHAHRESTANI"` and `"SHAHRASHTANI"`.
- **WHEN** `phonetic_keys()` is computed for each.
- **THEN** they produce *different* keys — documenting that the phonetic generator alone cannot connect this pair; trigram similarity has to cover it instead.

### test_phonetic_keys
- **GIVEN** normalized name strings with various token-length and digit edge cases (all tokens < 3 chars, a mix including 3-letter particles like `BIN`, duplicate tokens, digit-containing tokens, empty string).
- **WHEN** `phonetic_keys()` is called.
- **THEN** it returns the documented sorted, deduplicated key list — e.g. tokens shorter than 3 letters or containing digits contribute no key, and duplicate keys collapse to one. One case corrects an earlier documentation claim that `BIN` gets no key (it does, at exactly 3 letters).

### test_phonetic_keys_properties
- **GIVEN** a random list of up to 6 alphanumeric tokens (300 examples).
- **WHEN** `phonetic_keys()` is called on the joined string.
- **THEN** the result is always sorted and deduplicated, never contains an empty key, and never has more keys than there are tokens of length ≥ 3 that are purely alphabetic.

### test_transliteration_pairs_phonetic_matrix
- **GIVEN** every ordered pair of spellings within every `TRANSLITERATION_GROUP` (168 pairs — e.g. `MOHAMMED`/`MUHAMMAD`).
- **WHEN** checking whether the pair shares a metaphone key (phonetic generator reachable) or has trigram similarity ≥ 0.3 (trigram generator reachable).
- **THEN** every pair is reachable by at least one generator UNLESS it's explicitly listed in `KNOWN_UNREACHABLE_TOKEN_PAIRS` — this is a ratchet: a newly-unreachable pair fails as a regression, and a pinned pair that becomes reachable (e.g. after a library upgrade) also fails, demanding its removal from the list.

### test_trigram_reimplementation_matches_documented_example
- **GIVEN** the documented pair `"HASSEN"` / `"HASSAN"`.
- **WHEN** the test's own Python reimplementation of pg_trgm's trigram-similarity formula is run.
- **THEN** it returns 0.40, matching the value `blocking.md` documents and that `test_generators_db.py` separately confirms against real Postgres.

### test_acronyms
- **GIVEN** company names of varying token counts and legal-form content (e.g. `"CHINA 49 GROUP CO., LIMITED"`, single-token names, names whose initials would be below the 3-character minimum).
- **WHEN** `acronyms()` is called.
- **THEN** it returns the documented list of initial-combinations (computed over the full name, the legal-suffix-stripped form, and the fully-legal-form-stripped form), excluding any combination shorter than `MIN_ACRONYM_LENGTH`.

### test_minimum_acronym_length_is_three
- **GIVEN** the `MIN_ACRONYM_LENGTH` constant.
- **WHEN** read directly.
- **THEN** it equals 3 — pinning the domain-owner decision (2-letter acronyms like "AS" were shared by 100 entities and are too ambiguous to index).

### test_ampersand_contributes_an_A
- **GIVEN** the name `"M&S TRADING"`.
- **WHEN** `acronyms()` is called.
- **THEN** it produces `"MAST"`/`"MAS"` (because `&` normalizes to the word "AND") rather than `"MST"`/`"MS"` — a documented characterization: a customer onboarded as literally "MST" would not be found.

### test_acronym_properties
- **GIVEN** a random sequence of 1–6 tokens drawn from a small vocabulary including legal forms (300 examples).
- **WHEN** `acronyms()` is called on the joined name.
- **THEN** the result is always sorted/deduplicated and every entry meets the minimum length; the "all legal forms stripped" initials variant is present exactly when it's long enough, and the full-name initials variant is present under the same length rule.

### test_build_rows_counts
- **GIVEN** a fake cursor seeded with 6 entries (including one, uid 6, whose name normalizes to empty) and 4 aliases.
- **WHEN** `build_rows()` processes them.
- **THEN** exactly 5 primary rows are produced (uid 6 dropped because its name is empty after normalization) and 4 alias rows.

### test_primary_display
- **GIVEN** the same fake entries, covering: first+last name, last-name-only ("mononymous"), entity primary name, and an entity with no last_name field but a primary_name.
- **WHEN** `build_rows()` computes each primary row's `display` column.
- **THEN** the display text follows the documented precedence (first+last when both exist; last only; primary_name as fallback), and the empty-name entry (uid 6) is absent entirely.

### test_alias_display_and_weak_flag
- **GIVEN** the fake aliases, including a vessel alias (which must NOT be reordered) and a weak alias flag.
- **WHEN** `build_rows()` computes alias rows.
- **THEN** each alias's `display` and `is_weak` fields match exactly what was seeded, and the vessel alias keeps its OFAC comma order untouched.

### test_individual_rows_have_no_stem_or_acronyms
- **GIVEN** the built rows.
- **WHEN** filtering to `entry_type == "individual"`.
- **THEN** every individual row has `stem is None` and `acronyms == []` — these columns are entity-only.

### test_non_individual_rows_have_stem_and_acronyms
- **GIVEN** the built rows.
- **WHEN** filtering to non-individual rows (entity/vessel/aircraft).
- **THEN** each row's `stem` equals `strip_legal_forms(display)` and `acronyms` equals `acronyms(display)` — i.e. these columns are computed consistently with the standalone functions tested above.

### test_every_row_columns_consistent
- **GIVEN** every built row.
- **WHEN** cross-checking `name_norm` and `phonetic_keys` against calling `normalize()`/`phonetic_keys()` directly on `display`.
- **THEN** they always agree, and `name_norm` is never empty — confirming `build_rows()` uses the same formulas as the rest of the codebase, not a drifted copy.

---

## test_index_integrity.py *(needs Postgres — `db` marker via the `conn` fixture)*

Confirms that the real `sdn_names` table in Postgres is *exactly* what `build_rows()` would
build from today's `sdn_entries`/`sdn_aliases` — the strongest possible check against normalize()
or the legal-form tables changing without the index being rebuilt, which would otherwise cause a
silent, system-wide recall loss.

### test_pg_trgm_installed
- **GIVEN** the live database.
- **WHEN** querying `pg_extension` for `pg_trgm`.
- **THEN** the extension is present — a prerequisite for the whole trigram generator.

### test_row_counts_by_type_and_kind
- **GIVEN** the live `sdn_names` table.
- **WHEN** grouping by `(entry_type, name_kind)` and counting.
- **THEN** the counts match the exact numbers recorded for the 23 Sep 2026 `sdn.xml` load (e.g. 9,975 entity primaries, 44,013 rows total) — catching any accidental partial reload.

### test_every_entry_has_exactly_one_primary_row
- **GIVEN** `sdn_entries` and `sdn_names` where `name_kind = 'primary'`.
- **WHEN** comparing entry count to primary-row count and distinct-uid count.
- **THEN** all three numbers are equal — no entry is missing its primary row or has been duplicated.

### test_every_alias_is_indexed
- **GIVEN** `sdn_aliases` and `sdn_names` where `name_kind = 'alias'`.
- **WHEN** comparing row counts.
- **THEN** they match exactly — every alias made it into the search index.

### test_indexes_exist
- **GIVEN** the five indexes the Blocker's SQL depends on (trigram GIN, phonetic GIN, acronym GIN, uid btree, type btree).
- **WHEN** querying `pg_indexes` for each by name.
- **THEN** each one exists with the expected access method and column, for every index in the parametrized list.

### test_table_equals_a_fresh_build
- **GIVEN** every one of the 44,013 stored `sdn_names` rows and a fresh in-Python rebuild via `build_rows()` run against the live `sdn_entries`/`sdn_aliases`.
- **WHEN** comparing the two sets of rows (all columns, as a multiset) via `Counter` difference.
- **THEN** they are byte-for-byte identical — the single strongest regression check: if anyone edits `normalize()` or the legal-form tables and forgets to rebuild the index, this is where it's caught.

### test_column_invariants
- **GIVEN** the live table.
- **WHEN** searching for rows that violate basic invariants (empty `name_norm`, an individual row with a non-null `stem`/non-empty `acronyms`, a non-individual row with a null/empty `stem`, or a `name_norm` containing characters outside the allowed alphabet).
- **THEN** no such rows exist.

### test_individual_names_in_natural_order
- **GIVEN** individual rows whose `display` still contains `", "`.
- **WHEN** querying for them.
- **THEN** exactly the five documented uids appear (7223, 7866, 10851, 10853, 52352) — the known multi-comma/`JR`-suffix cases from `test_natural_order_multi_comma`, pinned so a new one appearing signals an unexpected OFAC naming pattern.

### test_no_acronym_below_minimum
- **GIVEN** every acronym stored in `sdn_names.acronyms`.
- **WHEN** taking the minimum length across all of them.
- **THEN** it equals `MIN_ACRONYM_LENGTH` (3) — confirms the 2-letter minimum is actually enforced in the loaded data, not just in the generating code.

### test_acronym_group_sizes
- **GIVEN** every acronym and the count of rows/distinct entities sharing it.
- **WHEN** finding the single largest group.
- **THEN** it is exactly `FYY7` with 62 rows / 62 entities, and that is below `ACRONYM_LIMIT` (100) — this guarantees the SQL `LIMIT` (which counts rows, not distinct entities) never silently truncates an ambiguous tie group. Before the 3-character minimum was introduced, `AS` had 124 rows over 100 entities and *did* lose 21 of them; this test exists to catch a recurrence if the list is ever reloaded with a bigger group.

---

## test_scoring.py

Tests the rescoring math: `token_sim`, Monge-Elkan (`individual_score`), the `IDF` class, and
`entity_score`. Combines worked-example tests (recomputing `blocking.md`'s documented numbers
exactly) with hypothesis property tests (symmetry, bounds, word-order invariance) over a small
synthetic IDF table — no database.

### test_token_sim_initials_rule
- **GIVEN** token pairs including a single-letter initial against a full name (`"A"` vs `"AYMAN"`), identical tokens, and inconsistent initials (`"A"` vs `"B"`).
- **WHEN** `token_sim()` is called.
- **THEN** a consistent initial scores exactly 0.9 (in either direction), identical tokens score 1.0, and an inconsistent initial scores 0.0 — overriding plain Jaro-Winkler, which would otherwise penalize the length difference.

### test_initials_rule_beats_raw_jaro_winkler
- **GIVEN** the pair `"A"` / `"AYMAN"`.
- **WHEN** comparing plain `JaroWinkler.similarity` to `token_sim`.
- **THEN** plain JW scores below 0.8 (penalized for length) while `token_sim` scores 0.9 — demonstrating why the initials special-case exists.

### test_token_sim_hassen_hassan
- **GIVEN** `"HASSEN"` / `"HASSAN"`.
- **WHEN** `token_sim()` is called.
- **THEN** it returns ≈0.933, the documented Jaro-Winkler value for this one-letter-off pair.

### test_token_sim_bounds_and_symmetry
- **GIVEN** any two random uppercase tokens (500 examples).
- **WHEN** `token_sim(a, b)` and `token_sim(b, a)` are both computed.
- **THEN** both are within [0, 1] and equal to each other — the function is a proper symmetric similarity measure.

### test_token_sim_identity
- **GIVEN** any random token.
- **WHEN** compared against itself.
- **THEN** `token_sim` returns exactly 1.0.

### test_token_sim_only_identity_scores_one
- **GIVEN** two different random tokens (assumed unequal).
- **WHEN** `token_sim()` is called.
- **THEN** the score is strictly less than 1.0 — only an exact match can score the maximum.

### test_monge_elkan_empty
- **GIVEN** an empty token list on either side.
- **WHEN** `_monge_elkan()` or `individual_score()` is called.
- **THEN** the result is 0.0, never a division-by-zero error or an undefined average.

### test_documented_hassen_example_restores_order
- **GIVEN** the query `"Hassen Mofakhami Shahrestani"` against the true primary name and a three-difference alias.
- **WHEN** comparing whole-string Jaro-Winkler to token-wise `individual_score` (Monge-Elkan).
- **THEN** whole-string JW *wrongly* ranks the more-different alias above the true primary (0.925 vs 0.912), but Monge-Elkan restores the correct order (0.978 vs 0.947) — the core justification for using token-wise scoring at all.

### test_documented_word_order_example
- **GIVEN** `"Yazbeck Ahmad Mohamad"` vs. the same three tokens in a different order.
- **WHEN** comparing whole-string JW to `individual_score`.
- **THEN** whole-string JW scores low (<0.7) while Monge-Elkan scores exactly 1.0 — token-wise scoring is word-order-free.

### test_natural_order_matters_for_whole_string_jw
- **GIVEN** a query name compared against the same name once in OFAC's `LAST, First` order and once in natural `First LAST` order.
- **WHEN** computing whole-string Jaro-Winkler similarity for each.
- **THEN** the natural-order comparison scores meaningfully higher (gap > 0.15) — the documented reason `sdn_names` stores individuals in natural order rather than OFAC's raw order.

### test_individual_score_ranges
- **GIVEN** query/target pairs covering an initial substitution, a dropped middle name, an exact match, word-order shuffling, a repeated token, and a completely different name.
- **WHEN** `individual_score()` is computed.
- **THEN** the score falls within the documented expected range for each case (e.g. a dropped middle name scores 0.88–0.95; a completely different name scores 0.0–0.6).

### test_individual_score_bounds_and_symmetry
- **GIVEN** two random token lists (500 examples).
- **WHEN** `individual_score()` is computed in both directions.
- **THEN** the result is within [0, 1] and symmetric.

### test_individual_score_word_order_invariant
- **GIVEN** a random token list and a shuffled copy of itself (300 examples).
- **WHEN** `individual_score()` compares the original to the shuffle.
- **THEN** the score is ≈1.0 regardless of the shuffle — confirms order-invariance holds generally, not just in the one worked example.

### test_extra_token_never_increases_identity_score
- **GIVEN** a token list and one extra random token appended to the target side (300 examples).
- **WHEN** `individual_score()` is computed.
- **THEN** the score never exceeds 1.0, and if the extra token doesn't happen to resemble an existing token, the score is strictly below 1.0 — adding unmatched content can only hurt, never help.

### test_individual_identity
- **GIVEN** any random token list.
- **WHEN** compared against itself.
- **THEN** `individual_score` returns ≈1.0.

### test_idf_formula
- **GIVEN** a small synthetic corpus of 9 stems with known token frequencies (`TRADING` appears in 6, `PROPITIOUS` in 1).
- **WHEN** constructing `IDF` and evaluating `idf("TRADING")` / `idf("PROPITIOUS")`.
- **THEN** the document frequency and resulting weight match the documented `ln((N+1)/(df+1)) + 1` formula exactly, and a stem repeating a token internally (`"TRADING TRADING TRADING"`) only counts once toward document frequency.

### test_idf_unseen_token_is_maximal
- **GIVEN** the same small IDF table.
- **WHEN** evaluating a token that never appears in any stem (`"NEVERSEEN"`).
- **THEN** it receives the maximum possible weight (`idf.max`), at least as high as any seen token — an unseen word is, by this formula, maximally distinctive.

### test_idf_rarer_is_heavier
- **GIVEN** three tokens of differing corpus frequency.
- **WHEN** comparing their IDF weights.
- **THEN** the rarer token always has the heavier weight: `PROPITIOUS > SINA > TRADING`.

### test_idf_minimum_is_one
- **GIVEN** a corpus where one token (`X`) appears in every single stem.
- **WHEN** evaluating `idf("X")`.
- **THEN** the weight is exactly 1.0, never 0 — even a maximally generic token still contributes something to the score, it's just the floor.

### test_entity_score_ranges
- **GIVEN** entity-name token pairs covering exact match, word-order shuffle, a typo in the rare/distinctive token, sharing only a generic token, and a subset relationship.
- **WHEN** `entity_score()` is computed against the small IDF table.
- **THEN** each case's score falls within its documented expected range (e.g. sharing only the generic "TRADING" token scores at most 0.35; a typo in the rare token still scores ≥0.9).

### test_sharing_rare_token_beats_sharing_generic_token
- **GIVEN** two token pairs — one sharing the rare token `PROPITIOUS`, one sharing the generic token `TRADING` — each paired with an equally-unrelated second token.
- **WHEN** `entity_score()` is computed for both.
- **THEN** the rare-token pair scores strictly higher, confirming the IDF weighting actually changes outcomes, not just theoretically.

### test_token_match_floor
- **GIVEN** two tokens whose Jaro-Winkler similarity falls below `TOKEN_MATCH_FLOOR` (0.85), and a third token just above it.
- **WHEN** `_weighted_me()` is computed.
- **THEN** the below-floor pair contributes exactly 0 (treated as fully unmatched, not partially matched), while the above-floor pair contributes its actual similarity score.

### test_acronym_scores_zero_by_similarity
- **GIVEN** the acronym `"SCD"` compared against its expansion `["SINA", "COMPOSITE", "DELIJAN"]`.
- **WHEN** `entity_score()` is computed.
- **THEN** it returns exactly 0.0 — no string-similarity measure can connect an acronym to its expansion, which is precisely why a dedicated acronym SQL generator exists.

### test_entity_score_empty
- **GIVEN** an empty token list on either side.
- **WHEN** `entity_score()` is called.
- **THEN** it returns 0.0.

### test_entity_score_bounds_and_symmetry
- **GIVEN** two random token lists (500 examples) and a fresh IDF table.
- **WHEN** `entity_score()` is computed both directions.
- **THEN** the result is within [0, 1] and symmetric.

### test_entity_score_identity_and_order
- **GIVEN** a random token list and a shuffled copy (300 examples).
- **WHEN** `entity_score()` compares them.
- **THEN** the score is ≈1.0 — entity scoring is also word-order-free.

---

## test_blocker_logic.py

Tests everything `Blocker.block()` does *around* the SQL using `helpers.FakeConnection` (a test
double): which parameters each generator receives, how the three generators' results merge,
best-of-names rescoring, the acronym score floor, ranking/ties, the `k` cutoff, and ambiguous
acronym tie groups. The actual SQL correctness is tested separately against real Postgres in
`test_generators_db.py`.

### test_constructor_sets_threshold_and_builds_idf
- **GIVEN** a fake connection with 6 stems (two of which, `None` and `""`, should be skipped).
- **WHEN** a `Blocker` is constructed with `trigram_threshold=0.45`.
- **THEN** the threshold-setting SQL statement is issued with `0.45`, the IDF table is built over only the 4 valid stems, and the default `k`/`limit`/`acronym_limit` are set correctly.

### test_threshold_cannot_inject_sql
- **GIVEN** a malicious string passed as `trigram_threshold` (`"0.3; DROP TABLE sdn_names"`).
- **WHEN** constructing a `Blocker`.
- **THEN** a `ValueError` is raised — the threshold is interpolated directly into SQL text, so it must be forced through `float()` first to prevent injection.

### test_empty_query_returns_nothing_and_runs_no_sql
- **GIVEN** a query name that normalizes to empty (blank, whitespace, pure punctuation) — 5 parametrized variants.
- **WHEN** `block()` is called.
- **THEN** it returns `[]` immediately and issues zero SQL statements — no wasted database round-trips on garbage input.

### test_unknown_subject_type_raises
- **GIVEN** a `subject_type` that isn't `"individual"` or `"entity"` (e.g. `"vessel"`).
- **WHEN** `block()` is called.
- **THEN** a `KeyError` is raised — `SEARCH_TYPES` has no entry for it, by design; vessels/aircraft are only ever searched as part of an entity query.

### test_generator_parameters
- **GIVEN** the query `"Mohammed al-Hassan"` for either subject type.
- **WHEN** `block()` runs.
- **THEN** the SQL parameters passed to the generator query are exactly right: normalized query text, the correct `types` list for that subject type, the correct phonetic keys (noting `AL` produces none), and the configured limit/acronym-limit values.

### test_search_types
- **GIVEN** the module-level `SEARCH_TYPES` constant.
- **WHEN** inspected directly.
- **THEN** it maps `"individual"` to `["individual"]` and `"entity"` to `["entity", "vessel", "aircraft"]`.

### test_query_keys_equal_index_keys
- **GIVEN** any random string up to 60 characters (300 examples).
- **WHEN** `block()` computes phonetic keys inline, compared against calling `phonetic_keys()` directly on the same normalized text.
- **THEN** the two formulas always agree — if they ever diverged, the phonetic generator would silently stop matching anything, since the query's keys are computed in a different place than the index's.

### test_query_acronym_inputs
- **GIVEN** a variety of entity-query strings: pure acronyms at/below the minimum length, a 13-letter single-token acronym, multi-token names that could expand to one or more acronym forms, and a case with an ampersand.
- **WHEN** `Blocker._query_acronym_inputs()` is called for `subject_type="entity"`.
- **THEN** it returns the documented `(as_acronym, expansions)` pair for each input — e.g. `"SCD"` is tried as a literal acronym, `"SINA COMPOSITE DELIJAN COMPANY"` expands to `["SCD", "SCDC"]`, and anything below the 3-character minimum (`"AB"`, `"AS"`) produces nothing.

### test_individuals_never_use_acronyms
- **GIVEN** strings that would otherwise be valid acronym candidates (`"SCD"`, `"AB"`, a multi-token name).
- **WHEN** `_query_acronym_inputs()` is called with `subject_type="individual"`.
- **THEN** it always returns `([], [])` — the acronym generator is entity/vessel/aircraft-only.

### test_acronym_with_legal_form_is_tried_as_acronym *(xfail, strict — known limitation)*
- **GIVEN** an acronym immediately followed or preceded by a legal form (`"SCD LLC"`, `"C4G LTD"`, `"OOO SCD"`).
- **WHEN** `_query_acronym_inputs()` is called.
- **THEN** it is *expected* to include the bare acronym in `as_acronym` but currently does not, because the string is two tokens and the single-token-only check rejects it. Documented fix: also try `strip_legal_forms(query)` as an acronym candidate; affects 9/106 perturbation pairs in the benchmark matrix.

### test_acronym_input_properties
- **GIVEN** a random list of 1–6 alphanumeric tokens (300 examples).
- **WHEN** `_query_acronym_inputs()` is called.
- **THEN** `as_acronym` is populated only for single-token queries meeting the minimum length; `expansions` is always sorted/deduplicated and every entry meets the minimum; and single-token queries never produce an `expansions` entry (there's nothing to abbreviate).

### test_no_generated_candidates_skips_rescoring
- **GIVEN** a fake connection configured to return zero generated candidates.
- **WHEN** `block()` is called.
- **THEN** it returns `[]` and never issues the rescoring (`NAMES_SQL`) query at all — no point fetching names for an empty candidate set.

### test_best_name_of_an_entry_wins_and_carries_its_metadata
- **GIVEN** one entry (uid 1) with two name rows — a weaker-matching alias and a better-matching primary name — generated via the `trigram` generator.
- **WHEN** `block()` rescoring runs over every name of that entry.
- **THEN** the returned `Candidate` reflects the *best-scoring* name's metadata (`matched_name`, `name_kind="primary"`, `is_weak=False`), proving generation finding a weaker alias doesn't lock the result to that alias's metadata.

### test_weak_alias_kept_when_it_is_the_best_name
- **GIVEN** one entry with a poorly-matching primary name and a perfectly-matching weak alias.
- **WHEN** `block()` runs.
- **THEN** the candidate correctly reports the alias as the matched name, with `is_weak=True` and score 1.0 — the best-name selection works in the other direction too.

### test_generators_are_merged_per_entry_and_sorted
- **GIVEN** one entry generated by both `trigram` (twice, simulating two row-level hits) and `phonetic`.
- **WHEN** `block()` runs.
- **THEN** the resulting candidate's `generators` list is the deduplicated, sorted union: `["phonetic", "trigram"]`.

### test_ranking_by_score_then_uid
- **GIVEN** four entries with varying similarity to the query, including an exact tie in score between two of them.
- **WHEN** `block()` ranks the results.
- **THEN** results are sorted by descending score, and ties are broken by ascending uid (deterministic, not by luck).

### test_k_cut
- **GIVEN** 5 generated entries with decreasing similarity, and `k` set to 1, 2, 3, or 10.
- **WHEN** `block()` runs.
- **THEN** exactly `min(k, 5)` results are returned, with the single best match always first.

### test_individual_rescoring_ignores_stem
- **GIVEN** an individual name row with a `stem` column deliberately set to something unrelated.
- **WHEN** `block()` rescoring runs for `subject_type="individual"`.
- **THEN** the score is a perfect 1.0, unaffected by the bogus stem — individual scoring uses `name_norm`, never `stem`, which is an entity-only column.

### test_entity_rescoring_uses_stems_on_both_sides
- **GIVEN** an entity row whose name includes a legal form, compared against a query also containing (different) legal-form noise.
- **WHEN** `block()` rescoring runs.
- **THEN** the score is a perfect 1.0 — both the stored name's stem and the query's legal-form-stripped tokens are compared, so legal-form noise on either side doesn't hurt the score.

### test_entity_rescoring_falls_back_to_name_norm_without_stem
- **GIVEN** a vessel row whose `stem` column is `None`.
- **WHEN** `block()` rescoring runs for that entry.
- **THEN** scoring falls back to `name_norm` and still produces a correct 1.0 score — vessels/aircraft have no stem column populated, so the fallback path must work.

### test_acronym_hit_gets_floor_score
- **GIVEN** a single entity generated purely via the `acronym` generator.
- **WHEN** `block()` scores it.
- **THEN** the score is exactly `ACRONYM_SCORE` (0.90) — an acronym match has no similarity measure of its own, so a fixed floor score is substituted — and since it's the only entity sharing that acronym, it's not flagged ambiguous.

### test_acronym_floor_never_lowers_a_better_score
- **GIVEN** an entry generated by both `acronym` and `trigram`, where the trigram similarity is a perfect 1.0.
- **WHEN** `block()` scores it.
- **THEN** the final score is 1.0, not 0.90 — the acronym floor only ever raises a score, never lowers one that's already better.

### test_floor_only_for_the_acronym_generator
- **GIVEN** an entry generated only via `trigram` (not `acronym`) whose trigram similarity against the query is 0.0.
- **WHEN** `block()` scores it.
- **THEN** the score stays at 0.0 — the floor only applies when the `acronym` generator actually fired for that entry.

### test_ambiguous_tie_group_is_returned_whole_beyond_k
- **GIVEN** 5 entities sharing the same acronym plus 2 others found only by trigram, with `k=2`.
- **WHEN** `block()` runs with query `"ASC"`.
- **THEN** the top-2 cut normally applies, but all 5 acronym-sharing entities come back (flagged `ambiguous=True`), beyond `k` if necessary — while the non-acronym trigram-only candidate beyond `k` is correctly dropped, since only acronym tie groups get this exemption.

### test_ambiguity_counts_acronym_hits_beyond_k_too
- **GIVEN** two entities sharing an acronym, where one of them was *also* found by trigram, with `k=1`.
- **WHEN** `block()` runs.
- **THEN** both are returned and both are flagged ambiguous — the ambiguity flag considers all acronym-generator hits for a shared acronym, not just the ones that would otherwise make the `k` cutoff.

### test_candidate_to_dict
- **GIVEN** a `Candidate` dataclass instance with a score of many decimal places.
- **WHEN** `.to_dict()` is called.
- **THEN** the score is rounded to 4 decimal places and the dict contains exactly the expected set of keys — no extra or missing fields, suitable for JSON serialization.

### test_block_invariants
- **GIVEN** randomly generated sets of (uid, generator) pairs, randomly generated name rows, a random `k` (1–6), and one of three fixed queries (400 examples).
- **WHEN** `block()` is run on this random data.
- **THEN** a battery of invariants always holds: no duplicate uids in the output; every returned uid was actually generated and has a name; the result size never exceeds `k` plus the size of any ambiguous acronym tie group; the head of the list (up to `k`) is sorted by `(-score, uid)`; every score is in `[0, 1]`; any acronym-generated candidate scores at least the acronym floor; the `ambiguous` flag is set if and only if the entry was an acronym hit *and* more than one entity shares that acronym; and when a shared-acronym group has more than one member, the *entire* group appears in the output.

---

## test_generators_db.py *(needs Postgres — `db` marker via the `conn`/`blocker` fixtures)*

Tests `GENERATE_SQL`'s three branches (trigram, phonetic, acronym) in isolation against the real
database, using a `branch()` helper that runs one `UNION ALL` arm on its own — properties that are
invisible once the three are merged inside `Blocker.block()` — plus tests of the merged behavior
and the overall type filter.

### test_pg_trgm_documented_numbers
- **GIVEN** the pair `"HASSEN"`/`"HASSAN"` and the pair `"Yazbeck Ahmad Mohamad"`/`"Ahmad Mohamad Yazbeck"`.
- **WHEN** querying Postgres's `similarity()` function directly.
- **THEN** it returns 0.40 for the first (confirming the documented letter-level trigram overlap) and 1.0 for the second (confirming trigram similarity is word-order-free, since trigrams are treated as an unordered bag).

### test_python_trigram_model_matches_pg_trgm
- **GIVEN** two random uppercase strings up to 10 characters (200 examples).
- **WHEN** comparing Postgres's `similarity()` to the test's own Python reimplementation (`_trigram_similarity`, used elsewhere for offline calculations).
- **THEN** the two always agree to within floating-point tolerance — confirms the Python model used in `test_index_columns.py` is a faithful stand-in for pg_trgm's actual behavior, not just an approximation.

### test_trigram_rows_respect_threshold_order_limit_and_type
- **GIVEN** 8 representative individual/entity queries.
- **WHEN** running the trigram branch alone.
- **THEN** every returned row has similarity ≥ the 0.3 threshold, rows are ordered by descending similarity, no more than the row limit (50) is returned, and every row's entry type is valid for that subject type.

### test_higher_threshold_returns_a_subset
- **GIVEN** the same 8 queries and four (lo, hi) threshold pairs.
- **WHEN** running the trigram branch at the looser and the tighter threshold.
- **THEN** the set of (uid, name_kind) pairs found at the tighter threshold is always a subset of what's found at the looser one — raising the bar can only shrink the result set.

### test_trigram_limit_counts_rows
- **GIVEN** the query `"Mohammed Hassan"` with `lim` set to 1, 5, or 20.
- **WHEN** running the trigram branch.
- **THEN** exactly that many rows come back — confirming the `LIMIT` parameter controls row count precisely (relevant because it later interacts with the acronym-tie-group-row-vs-entity distinction).

### test_dengin_trigram_rows
- **GIVEN** the query `"Vadim Yevgendevich Dengin"`.
- **WHEN** running the trigram branch alone.
- **THEN** exactly 5 rows pass the threshold, with the true entry (uid 36778) ranked first at similarity ≈0.821 — the exact numbers `blocking.md` documents.

### test_hassen_trigram_rows
- **GIVEN** the query `"Hassen Mofakhami Shahrestani"`.
- **WHEN** running the trigram branch alone.
- **THEN** exactly 3 rows pass, and all 3 belong to the single true entry (uid 44962) — its multiple name variants (primary + aliases) all clear the threshold.

### test_trigram_alone_finds_dengin_variants
- **GIVEN** 7 hand-crafted variants of the Dengin name covering exact match, word order, typos at either end, transliteration, a dropped patronymic, and punctuation noise.
- **WHEN** running the trigram branch alone.
- **THEN** the true entry (uid 36778) is found by trigram alone in every variant, with no help from the phonetic or acronym generators.

### test_phonetic_rows_share_a_key_and_respect_type
- **GIVEN** the same 8 representative queries.
- **WHEN** running the phonetic branch alone.
- **THEN** every returned row shares at least one metaphone key with the query, no more than the row limit is returned, every row's entry type is valid, and rows are ordered by descending trigram similarity (phonetic candidates are still ranked by similarity for presentation, even though the match criterion is key overlap, not similarity).

### test_no_keys_means_no_phonetic_rows
- **GIVEN** queries that produce zero phonetic keys (all tokens too short or non-alphabetic — `"AL"`, `"M. A."`, `"C4G 49"`).
- **WHEN** running the phonetic branch alone.
- **THEN** it returns an empty list — there's nothing to look up.

### test_phonetic_connects_mohammed_spellings
- **GIVEN** the query built from one of three spellings of "Mohammed" (`MOHAMMED`, `MOHAMED`, `MUHAMMAD`).
- **WHEN** running the phonetic branch alone with a very high row limit.
- **THEN** the results include rows written with at least one of the *other* spellings — confirming all three spellings genuinely share the `MHMT` metaphone key in the live data, not just in theory.

### test_phonetic_finds_what_trigram_cannot
- **GIVEN** a heavily respelled query (`"Hasan Mufakami Shahrestany"`) whose true entry's trigram similarity may fall below the 0.3 threshold.
- **WHEN** running both the trigram and phonetic branches alone.
- **THEN** the phonetic branch finds the true entry (uid 44962) — demonstrating the two generators are complementary, catching different kinds of spelling drift, and the test prints which branch(es) actually found it for visibility.

### test_china_49_group_every_acronym_variant
- **GIVEN** the three valid acronym expansions of "China 49 Group Co., Limited" (`C4G`, `C4GC`, `C4GCL`).
- **WHEN** running the acronym branch alone for each.
- **THEN** every variant finds exactly the one true entity (uid 33271).

### test_scd_acronym
- **GIVEN** the query `"SCD"`.
- **WHEN** running the acronym branch alone.
- **THEN** the true entry (uid 36004) is among the results, and every returned row genuinely has `"SCD"` in its stored `acronyms` column.

### test_long_unique_acronym
- **GIVEN** the 13-letter acronym `"GGRASPRDRLDCV"` — the case an earlier length cap (8 characters) used to miss.
- **WHEN** running the acronym branch alone.
- **THEN** it correctly finds exactly the one entity (uid 12196), confirming there is no upper length cap today.

### test_acronym_rows_ordered_by_uid_and_limited
- **GIVEN** the acronym `"AHF"`, shared across 6 entities / 26 rows.
- **WHEN** running the acronym branch alone.
- **THEN** rows come back ordered by ascending uid (not by similarity — acronym hits have none) and the row count never exceeds `ACRONYM_LIMIT`.

### test_full_name_query_finds_entity_listed_under_its_acronym
- **GIVEN** the full name `"Banco Nacional Cubano"`, where the list stores the entity under its acronym `"BNC"`.
- **WHEN** running the acronym branch alone.
- **THEN** the entity (uid 306) is found — the acronym generator also handles the reverse direction, expanding the query into possible acronym forms and matching against the stored `name_norm`.

### test_acronym_branch_ignores_two_letter_queries
- **GIVEN** 2-letter queries (`"AS"`, `"TS"`, `"AR"`).
- **WHEN** running the acronym branch alone.
- **THEN** it returns an empty list — below `MIN_ACRONYM_LENGTH`, the acronym branch never even runs the lookup.

### test_acronym_generator_never_runs_for_individuals
- **GIVEN** the query `"SCD"` with `subject_type="individual"`.
- **WHEN** running the acronym branch alone.
- **THEN** it returns an empty list — acronym matching is entity/vessel/aircraft-only by construction.

### test_acronym_branch_needs_single_token_or_expansion
- **GIVEN** the two-token query `"SCD LLC"`.
- **WHEN** running the acronym branch alone.
- **THEN** the true entity (uid 36004) is NOT found — this is the live-database confirmation of the gap documented (and xfail-pinned) in `test_blocker_logic.py`'s `test_acronym_with_legal_form_is_tried_as_acronym`.

### test_entity_query_reaches_vessels
- **GIVEN** the entity-type query `"Mar Azul"`, which happens to match a listed vessel.
- **WHEN** running the full `Blocker.block()`.
- **THEN** the vessel (uid 4238) appears in the results — confirming entity queries really do search across vessels/aircraft too, a deliberate design choice so a company named after a sanctioned ship surfaces as a real collision.

### test_individual_query_never_returns_non_individuals
- **GIVEN** several entity-shaped query strings (company names, an acronym).
- **WHEN** running `block()` with `subject_type="individual"`.
- **THEN** every returned candidate's `entry_type` is `"individual"` — the type filter holds even when the query text superficially resembles an entity name.

### test_entity_query_never_returns_individuals
- **GIVEN** several individual-shaped query strings.
- **WHEN** running `block()` with `subject_type="entity"`.
- **THEN** no returned candidate is of type `"individual"`.

### test_union_equals_the_branches
- **GIVEN** the 8 representative queries.
- **WHEN** comparing the full `Blocker.block()` output's recorded `generators` field against running each branch independently.
- **THEN** every candidate's claimed generators are exactly the branches that actually produced that uid — no phantom generator credit, and no missing one.

### test_blocking_is_deterministic
- **GIVEN** the 8 representative queries.
- **WHEN** calling `block()` twice with identical input.
- **THEN** the two result sets (serialized via `to_dict()`) are byte-for-byte identical — no hidden randomness or ordering instability.

### test_normalisation_invariance
- **GIVEN** the 8 queries, each transformed by one of 6 superficial variations (lowercase, uppercase, title case, doubled spaces, hyphens instead of spaces, extra leading/trailing whitespace and a trailing period).
- **WHEN** `block()` is run on the transformed vs. original query.
- **THEN** the results are identical — case, spacing, and basic punctuation must never change the shortlist, since both paths go through the same `normalize()`.

### test_k_is_honoured_on_real_data
- **GIVEN** the query `"Mohammed Hassan"` (a common name with many matches) with `k` set to 1, 3, 5, 10, or 25.
- **WHEN** a fresh `Blocker` is constructed with that `k` and run against the real database.
- **THEN** exactly `k` results come back and none are flagged ambiguous — confirming the cutoff behaves correctly at realistic data volumes, not just against small fakes.

### test_every_variant_of_one_listed_name_ranks_it_first
- **GIVEN** 9 variants of one real listed name (uid 44962) covering transliteration, word order, an initial, a dropped token, and punctuation — one variant (`"Hassan Shahrestani"`) marked `xfail` because it triggers the single-token-weak-alias known limitation.
- **WHEN** `block()` is run for each variant.
- **THEN** the true entry ranks *first* in every case except the marked one, where a weak one-word alias belonging to a different entity (uid 8187) incorrectly outranks it.

### test_every_variant_of_one_listed_name_is_shortlisted
- **GIVEN** the same 9 variants, including `"Hassan Shahrestani"` (this time without the xfail mark).
- **WHEN** `block()` is run.
- **THEN** the true entry is *somewhere* in the shortlist for every variant — a weaker guarantee than ranking first, confirming the known limitation only affects rank, not presence.

### test_single_token_weak_alias_inflation
- **GIVEN** the query `"Hassan Smith"` — a two-word name that merely contains the token "Hassan".
- **WHEN** `block()` is run.
- **THEN** the weak one-word alias entity (uid 8187, alias literally `"HASSAN"`) is shortlisted with `matched_name == "HASSAN"`, flagged weak, and scoring above 0.85 — a direct characterization of the single-token weak-alias inflation bug referenced by the two xfail tests above.

---

## test_documented_cases.py

Runs every worked example from `blocking.md` end-to-end against the real SDN list, using the
module-scoped `blocker`/`conn`/`idf` fixtures. Where the live-measured number has since diverged
from what the document states (because the code moved on after the doc was written), the test
asserts the current measured value and the gap is tracked in `tests/README.md`.

### test_dengin_typo
- **GIVEN** the misspelled query `"Vadim Yevgendevich Dengin"`.
- **WHEN** `blocker.block()` is run.
- **THEN** the true entry (uid 36778) ranks first, found by both the phonetic and trigram generators, scoring ≈0.989.

### test_hassen_typo_ranks_primary_first
- **GIVEN** the query `"Hassen Mofakhami Shahrestani"`.
- **WHEN** `block()` is run.
- **THEN** the true entry ranks first, matched via its primary name (not an alias), scoring ≈0.978.

### test_yazbeck_word_order
- **GIVEN** the reordered query `"Yazbeck Ahmad Mohamad"`.
- **WHEN** `block()` is run.
- **THEN** the true entry ranks first with a perfect 1.0 score.

### test_andrew_al_libi_hard_negative
- **GIVEN** a deliberately constructed negative name, `"Andrew Al-Libi"`, built from a real listed surname.
- **WHEN** `block()` is run.
- **THEN** all 5 listed AL-LIBI individuals are surfaced in the shortlist with scores between 0.80 and 0.90 — this is intended and correct behavior: blocking's job is only to shortlist plausible candidates, and the adjudicator (Phase 4) is responsible for clearing them as false positives.

### test_scd_every_similarity_measure_fails
- **GIVEN** the acronym `"SCD"` compared against its full expansion `"SINA COMPOSITE DELIJAN COMPANY"`.
- **WHEN** checking Jaro-Winkler similarity, `entity_score()`, and raw Postgres trigram similarity.
- **THEN** all three measures score it as essentially unrelated (JW ≈0.730 looks deceptively high but `entity_score` is 0.0, and pg_trgm similarity is below the 0.3 threshold) — proving no similarity measure alone could ever find this match, which is exactly why a dedicated acronym generator is necessary.

### test_scd_found_by_acronym
- **GIVEN** the query `"SCD"`.
- **WHEN** `block()` is run.
- **THEN** the true entity is found via the `acronym` generator at the floor score (0.90) and is not flagged ambiguous (it's the only entity with this acronym).

### test_china_49_group_acronym_variants
- **GIVEN** the three valid acronym forms (`C4G`, `C4GC`, `C4GCL`).
- **WHEN** `block()` is run for each.
- **THEN** each variant returns exactly the one true entity (uid 33271) and nothing else.

### test_thirteen_letter_acronym
- **GIVEN** the 13-letter acronym `"GGRASPRDRLDCV"`.
- **WHEN** `block()` is run.
- **THEN** it returns exactly the one true entity — the case that motivated removing the old 8-character acronym length cap.

### test_two_letter_acronyms_are_not_looked_up
- **GIVEN** six 2-letter query strings (`AS`, `AR`, `TS`, `SS`, `AB`, `EM`).
- **WHEN** `block()` is run with `subject_type="entity"`.
- **THEN** none of the results come from the acronym generator and none are flagged ambiguous — these short queries fall through to trigram/phonetic only, per the domain-owner decision to exclude sub-3-character acronyms (which were shared by up to 100 entities and would only produce an unresolvable tie group).

### test_largest_remaining_tie_group_is_returned_whole
- **GIVEN** the acronym `"FYY7"`, the largest group remaining after the 3-character minimum (62 entities).
- **WHEN** `block()` is run.
- **THEN** all 62 are returned, every one flagged ambiguous — confirming the tie-group mechanism scales to the largest real case.

### test_three_and_four_letter_acronyms_are_looked_up
- **GIVEN** 3- and 4-letter acronyms (`SCD`, `AHF`, `LLCA`).
- **WHEN** `block()` is run.
- **THEN** at least one result for each is attributed to the `acronym` generator — confirming the minimum length threshold is inclusive of exactly 3 characters.

### test_maroc_pvt_ltd_fixed
- **GIVEN** the query `"MAROC INTERNATIONAL PVT"` — missing the second of two stacked legal forms (`PVT LTD`).
- **WHEN** `block()` is run.
- **THEN** the true entity ranks first with a perfect 1.0 score — confirms the fix for the Phase 3 bug where `strip_legal_suffix` (one form only) used to leave `PVT` attached and depress the score.

### test_bishop_trading_negative_scores_low
- **GIVEN** a benchmark negative, `"Bishop Trading Ltd"`, sharing only the generic token `TRADING` with a real listed entity.
- **WHEN** computing `entity_score()` directly and running `block()`.
- **THEN** the direct score is ≈0.228 (an earlier version of the documentation, computed before legal-form stripping existed, printed 0.108) — in both cases well below the 0.5 operating floor, confirming generic-token sharing alone doesn't produce a false alert.

### test_idf_table
- **GIVEN** five tokens of varying frequency across the real entity corpus (`TRADING`, `INTERNATIONAL`, `GENERAL`, `SINA`, `PROPITIOUS`).
- **WHEN** reading the live IDF table's document frequency and weight for each.
- **THEN** they match the documented numbers exactly, including a corrected figure for `COMPANY` (built over legal-form-stripped stems, not raw names, since `COMPANY` is itself a legal suffix that gets stripped before counting).

### test_general_is_rarer_than_trading
- **GIVEN** the live IDF table.
- **WHEN** comparing `idf("GENERAL")` to `idf("TRADING")`.
- **THEN** `GENERAL` is rarer (heavier-weighted) — the documented point that "the list decides what is generic, not intuition."

### test_vessel_collision
- **GIVEN** the entity-type query `"Mar Azul"`.
- **WHEN** `block()` is run.
- **THEN** the top result is the listed vessel (uid 4238), entry_type `"vessel"`, score 1.0.

### test_normalize_equivalence_classes_used_in_doc
- **GIVEN** three punctuation variants of the same name (`"AL-FAISAL"`, `"AL FAISAL"`, `"AL.FAISAL"`).
- **WHEN** `normalize()` is applied to each.
- **THEN** all three produce the identical normalized string — the equivalence class `blocking.md`'s examples rely on.

---

## test_exhaustive_db.py *(slow — `-m slow`, exhaustive sweeps over the real list)*

Runs thousands of queries per test, using the **ratchet** pattern: a miss not already on a pinned
known-miss list fails as a regression, and a pinned miss that now succeeds also fails (forcing it
to be deleted from the list, so a fixed gap can never silently reopen). Sample sizes are
controlled by `SSA_SAMPLE`/`SSA_EXHAUSTIVE` environment variables; this run used the defaults
(SAMPLE=150, not exhaustive), completing in ~2m16s for all 11 slow tests combined.

### test_every_single_perturbation
- **GIVEN** 150 fresh individual entries and 150 fresh entity entries (excluded from the benchmark file, so this is independent of the dev/test numbers), each run through every single name-perturbation function registered for its type (typo, transliteration, token drop, word order, etc.).
- **WHEN** each perturbed name is fed through `blocker.block()`.
- **THEN** the true entry is shortlisted for every (entry, perturbation) pair except the two pinned known misses (an `ABDALLAH`→`ABD AL` transliteration and a common-surname token-drop case) — any *other* miss fails the build as a regression, and if either pinned miss stops happening, the test fails until it's removed from the pinned list.

### test_every_perturbation_pair
- **GIVEN** every *ordered pair* of perturbations applied in sequence (perturbation 1 then perturbation 2 on its output) across the same 300 fresh entries.
- **WHEN** aggregate recall is computed per pair-type and compared against a pinned JSON baseline (`baselines/perturbation_pairs.json`).
- **THEN** no pair's recall may be worse than the baseline (a regression) or better (an unrecorded improvement — the test forces deliberately re-locking the baseline via `SSA_UPDATE_BASELINES=1` rather than silently drifting upward), and the set of pair-types tested must match the baseline's set exactly.

### test_every_transliteration_sibling_in_real_names
- **GIVEN** every ordered substitution pair within every `TRANSLITERATION_GROUP`, substituted into up to 3 real listed primary names containing the "from" token.
- **WHEN** the substituted name is fed through `block()`.
- **THEN** the true entry is found except for the 9 pinned known misses (e.g. `MOHAMMED`→`MUHAMMAD` inside a two-of-the-commonest-tokens name, or single-token names like `YOUSEF`→`JOSEPH` that share no phonetic key or trigram overlap at all).

### test_every_name_finds_its_own_entry_with_score_one
- **GIVEN** 2,000 sampled real listed names (primary or alias).
- **WHEN** each name is queried against itself via `block()`.
- **THEN** every single one finds its own entry at a perfect 1.0 score — the most basic possible guarantee: an exact match must never be missed or scored imperfectly.

### test_every_shared_acronym_returns_its_whole_group_flagged
- **GIVEN** all 2,325 acronyms (3+ characters) shared by 2 or more entities on the real list.
- **WHEN** each shared acronym is queried.
- **THEN** every member of the sharing group is returned and flagged `ambiguous` — confirmed across every real shared group, not just the synthetic ones in `test_blocker_logic.py`.

### test_every_unique_acronym_finds_its_entry
- **GIVEN** 1,000 sampled acronyms owned by exactly one entity.
- **WHEN** each is queried.
- **THEN** that one entity is found, scored at least 0.90, and not flagged ambiguous.

### test_nickname_plus_rest_of_name
- **GIVEN** 376 real individual entries whose first name has a known nickname (e.g. `JOSE`→`Pepe`), queried using the nickname plus any remaining middle names and the surname.
- **WHEN** `block()` is run for each.
- **THEN** 100% (376/376) are found — when there's enough of the rest of the name to carry the match, the missing-nickname problem doesn't matter.

### test_full_given_name_plus_one_surname
- **GIVEN** the same 376 cases, this time queried with the *full* given name (no nickname) plus just the first surname token.
- **WHEN** `block()` is run.
- **THEN** recall is ≥0.99 (374/376) — a short-form query without any nickname substitution is still almost always found.

### test_nickname_plus_one_surname
- **GIVEN** the same 376 cases, queried using *only* the nickname plus the first surname token (the hardest case — no full name to fall back on).
- **WHEN** `block()` is run.
- **THEN** recall is ≥0.99 (375/376) — this is the Phase 3 known limitation (354/376 before the Phase 4 nickname table was added to blocking's `token_sim`/query-expansion logic); the one remaining miss, "Pepe Lopez", is separately pinned as a documented xfail in Phase 4's `test_nicknames.py`.

---

## test_run_and_eval.py

Unit-tests `eval_blocking.main()` against a tiny, fully hand-worked answer key (so every recall /
operating-point / baseline formula is checked against numbers computed by hand in the test's own
comments) and `run_blocking.main()` against a fake database/blocker. The one `slow`-marked test
re-runs the real dev split end-to-end and checks it against the numbers `blocking.md` reports.

### test_counts
- **GIVEN** a hand-built benchmark of 7 queries (4 positive, 2 negative, 1 belonging to the `test` split).
- **WHEN** `eval_blocking.main()` runs for the `dev` split.
- **THEN** the report records exactly 6 queries and 4 positives — the `test`-split query is correctly excluded.

### test_recall_at_k
- **GIVEN** the same hand-built benchmark with known candidate ranks (true entry at rank 1, 3, missing, and rank 11-but-inside-a-tie-group).
- **WHEN** reading `report["recall_at_k"]`.
- **THEN** the overall, individual-only, and entity-only recall numbers at each k (1/3/5/10/shortlist) exactly match hand-calculated values — e.g. overall recall@1 is 0.25 (only 1 of 4 positives ranked first).

### test_recall_by_perturbation
- **GIVEN** the same benchmark, where each positive query is tagged with a perturbation type (`typo`, `token_drop`, `acronym`).
- **WHEN** reading `report["recall_at_10_by_perturbation"]`.
- **THEN** recall is broken out correctly per (subject_type, perturbation) combination, matching the hand-computed values.

### test_operating_points
- **GIVEN** the same benchmark evaluated at 5 different (k, floor) operating-point combinations.
- **WHEN** reading `report["operating_points"]`.
- **THEN** each combination's recall, total (query, candidate) pairs needing adjudication, and count of queries with at least one surviving candidate match the hand-worked-out values in the parametrize table's comments — e.g. raising the floor from 0.5 to 0.8 at k=3 drops recall from 0.75 to 0.5 by excluding two borderline true hits.

### test_fuzzy_only_baseline
- **GIVEN** the same benchmark.
- **WHEN** reading `report["fuzzy_only_baseline"]` at several similarity thresholds, separately for individuals and entities.
- **THEN** the alert count, true-hit recall, false-positive count, and false-positives-per-true-hit all match hand-worked values — this baseline represents what a naive fuzzy-match-only screen (no blocking/rescoring machinery) would produce, for comparison.

### test_misses
- **GIVEN** the benchmark's one query whose true entry never appears in its candidate list (`Q3`).
- **WHEN** reading `report["misses"]`.
- **THEN** it lists exactly that one miss, with its perturbation type, query name, true source name, and whatever the top (wrong) candidate was.

### test_missing_candidates_line_is_an_error
- **GIVEN** a queries file with one entry but a completely empty candidates file (no line at all for that query).
- **WHEN** `eval_blocking.main()` runs.
- **THEN** it exits via `SystemExit` with a "no candidates line" error — a missing candidates line is treated as a fatal input error, not silently scored as zero.

### test_run_blocking_writes_one_line_per_query
- **GIVEN** the 7-query benchmark file, a fake Postgres connection, and a fake `Blocker` that records every call it receives.
- **WHEN** `run_blocking.main()` runs for the `dev` split with `--k 7`.
- **THEN** it writes exactly one output line per dev-split query, in file order (the `test`-split query excluded); each written candidate's score is rounded as expected; every blocker call used `k=7`; and critically, the blocker is called with only the query's **name and subject type** — never the ground-truth label — confirming blocking genuinely never sees the answer it's being evaluated against.

### test_run_blocking_requires_a_database_url
- **GIVEN** no `DATABASE_URL` environment variable set and no `.env` file loaded.
- **WHEN** `run_blocking.main()` runs.
- **THEN** it exits via `SystemExit` rather than attempting a connection with no credentials.

### test_dev_split_matches_blocking_md *(slow)*
- **GIVEN** the real `benchmark/queries.jsonl` dev split (skipped if the benchmark hasn't been generated yet), run through the real database via `run_blocking.main()` then `eval_blocking.main()`.
- **WHEN** reading the resulting report.
- **THEN** every headline number `blocking.md` documents is reproduced exactly: 151 individual and 95 entity dev queries; 100% shortlist recall and 100% recall@10 for both subject types (the Day-1 exit criterion: ≥0.98); the recommended operating point (k=5, floor=0.5) yields 3,229 (query, candidate) pairs across 835 queries needing adjudication, at 100% recall; raising the floor to 0.7 at k=5 drops below perfect recall (the measured "cliff"); and name-only fuzzy screening alone never reaches 100% recall for entities, which is the whole motivation for the blocking+rescoring pipeline over a naive fuzzy match.

---

**Total: 165 test functions across 9 files** (helpers.py and __init__.py contain no tests).
