# Screening: the request path and the adjudication cache

`screening/` is the runtime layer. It takes one customer, screens them, and answers. If the same
customer was screened in the last hour and nothing that decides the answer has changed, it returns
the cached answer instead of running blocking and adjudication again.

```
request ─► validate ─► cache key ─► cache.get ──hit──► answer   (≈0.1 ms, marked "hit")
                                        │
                                       miss
                                        ▼
            blocking ─► operating point (k=5, score ≥ 0.5, + acronym ties) ─► Phase 4 graph
                                        │
                                        ▼
                         cache.put (only if cacheable) ─► answer   ("miss" or "not_cached")
```

The phases do not know about the cache, and the batch runners (`run_blocking`, `run_adjudication`)
never use it. Evaluation (Phase 5) therefore always measures the pipeline itself, never the cache.

## Files

| file | what it does |
|---|---|
| `keys.py` | `customer_fingerprint()` and `cache_key()`: when two requests may share an answer |
| `versions.py` | `list_version(conn)`, `pipeline_version(...)`, `code_fingerprint()`: what makes old answers stale |
| `cache.py` | the cache interface, `InMemoryCache`, `cacheable()`: what may be stored |
| `kafka_cache.py` | `KafkaCache`: the same interface, shared between processes through a Kafka topic |
| `pipeline.py` | `Screener.screen()`: the request path above; `build_screener()` wires the real parts |
| `cli.py` | screen customers from the command line and print cache status and timing |
| `docker-compose.kafka.yml` | a one-node Kafka for your laptop (512 MB heap) |

## Running

```bash
# in-memory cache, rules judge (no LLM): the second and third runs are hits
uv run python -m screening.cli --judge rules --repeat 3 \
  --customer '{"subject_type":"entity","query_name":"Sina Composite Delijan Company",
               "query_attributes":{"registration_country":"Iran"}}'

# shared Kafka cache
docker compose -f screening/docker-compose.kafka.yml up -d
export KAFKA_BOOTSTRAP=localhost:9092
uv run python -m screening.cli --judge rules --file customers.jsonl     # first run: misses
uv run python -m screening.cli --judge rules --file customers.jsonl     # new process: hits
uv run pytest -m kafka tests/screening                                   # the real-broker test
```

Measured here with the rules judge: a miss takes 26–63 ms (blocking + graph), a hit 0.1 ms. With
the LLM judge a miss takes seconds, so the saving is larger.

## 1. The key: when may an answer be reused?

An answer depends on three things. The key is a SHA-256 hash of all three, so if any one changes,
the key changes and the old entry is simply never found again. Nothing has to be deleted.

**The customer, as the pipeline sees it.** `customer_fingerprint()` builds a readable string:

```
individual|HASSAN MOFAKHAMI SHAHRESTANI|1960|TEHRAN|IRN
entity|SINA COMPOSITE DELIJAN COMPANY|IRN
```

- The name goes through the same `normalize()` as blocking. Blocking cannot tell
  `Hassan  Mofakhami-Shahrestani` from `HASSAN MOFAKHAMI SHAHRESTANI`, so neither can the cache.
- Countries become ISO codes, so `Iran`, `IRN` and `Iran, Islamic Republic of` are one key. A place
  with no ISO code is kept as text with a `?` in front, so two different unknown places never share
  a key.
- `query_id` and any extra fields are left out. Who asked does not change the answer.
- Everything else stays in: a different year of birth, city, word order or subject type is a
  different key.

**The list** (`list_version`). This is a hash of each SDN table's *filenode* plus two row counts. A
filenode is the file on disk that holds a table. Postgres gives a table a new one whenever it is
dropped and recreated, and `load_sdn --reset` and `build_name_index` both do that. Reading it costs
a few milliseconds, and the Screener asks at most once a minute. In-place `UPDATE`s would not change
it, but nothing in this project updates the list in place.

**The pipeline** (`pipeline_version`). This is a hash of the judge kind, model, prompt hash, k,
score floor, trigram threshold, and `code_fingerprint()`. That last one hashes the content of every
file that can change a disposition (`versions.OUTCOME_SOURCES`: names, reference tables, blocking,
rules, schemas, validation, graph, profiles, the prompt). Change a rule and redeploy, and every old
entry is stale at once. No version number has to be bumped by hand.

**Known limitation.** Two spellings that normalise the same share an entry, but the LLM saw the
first request's raw spelling. The cached evidence strings may therefore show the first request's
casing or punctuation. The disposition is the same, because blocking and the rules see only the
normalised form.

## 2. What is never cached (`cacheable()`)

| record | why not |
|---|---|
| any candidate `decided_by == "fail_safe"` or flagged `llm_unreliable` | it describes a provider outage. Caching it would keep answering "possible match, LLM unreliable" for an hour after the provider recovered. |
| `audit.judge_error` set | same reason |
| a `review` present (an analyst decided) | that decision belongs to one case, not to everyone with the same name |

Such answers are still returned, marked `"cache": "not_cached"`. The next identical request
computes again. Clean answers of every kind are cached, including `false_positive`, `true_match`,
`possible_match`, and "no candidates".

## 3. Expiry: "flush every hour"

Each entry stores `cached_at`. A read returns it only if `now − cached_at < 3600 s`, so expiry is
exact to the second and does not depend on when Kafka cleans up. Kafka's own one-hour retention only
reclaims disk space. Expiry is per entry, not a wall-clock flush at the top of each hour, so there is
no moment when every request misses at once.

## 4. The answer you get back

A hit is the stored record, with this request's `query_id` and a `screening` block:

```json
"screening": {
  "cache": "hit",                       // hit | miss | not_cached | error
  "key": "ae83…",
  "adjudicated_at": "2026-12-16T09:00:00+00:00",
  "original_query_id": "REQ-1",          // the request whose run produced this answer
  "age_seconds": 120,
  "list_version": "…", "pipeline_version": "…",
  "latency_ms": 0.1
}
```

For an audit, `original_query_id` and `adjudicated_at` lead back to the run that actually decided the
answer, including its LLM evidence.

Note that `audit.cache_hit` (inside the record) is a different cache: Phase 4's SQLite cache of LLM
responses. The two layers are independent.

## 5. Concurrency: "single flight"

If eight identical requests arrive together, only one should run blocking and the LLM. The others
should wait and then read its answer. Computation runs under one lock, because blocking and profile
loading share one Postgres connection. A waiting request checks the cache again once it gets the
lock, finds the answer, and returns it as a hit. Hits never touch that lock.

With a connection pool you would switch to one lock per key, so that different customers run in
parallel and identical ones still run once.

## 6. Why Kafka, and how it is used

Kafka is not a key-value store. It is an **append-only log**: producers add messages at the end, and
consumers read them in order, each remembering its own position (the *offset*). A **topic** is a
named log, split into **partitions** for parallelism. A message's **key** decides its partition, so
every message for one key is in one partition, in order.

Two topic settings turn a log into something that behaves like a table:

- **Compaction** (`cleanup.policy=compact`). Kafka eventually deletes every message for a key except
  the latest. The topic then holds about one message per live customer, not one per request.
- **Tombstones.** A message with an empty value means "delete this key". `KafkaCache.invalidate()`
  sends one.

This design adds **retention** (`delete`, `retention.ms=3600000`), so segments older than an hour
are removed too. `segment.ms=600000` closes a segment every 10 minutes. Kafka only cleans closed
segments, so without this setting old data would wait in the open segment.

**The table built from the topic (the "KTable" pattern).** Each process reads the whole topic, every
partition, from the beginning into a local dict, then keeps following it in a background thread:

- `get()` is a dict lookup with no network call. That is why a hit takes 0.1 ms.
- `put()` writes the local dict at once and sends the message. Other processes apply it on their next
  poll, normally within a second.
- `start()` blocks until the backlog is loaded. A new process therefore starts warm, with every
  answer from the last hour.

**Why not a consumer group?** A *consumer group* splits a topic's partitions among its members, so
each member sees only part of the data. That suits work queues. Here every process needs every key,
so each process uses `assign()` on all partitions, with a unique group id and no offset commits.

**Producer settings.** `acks=all` makes the broker confirm the write once all replicas have it.
`enable.idempotence=true` prevents duplicates when a send is retried.

**Failure behaviour.** The cache is best-effort:

- If a send fails, the entry stays local to that process and screening continues.
- If the cache throws on a read or write, the Screener screens without it and marks `"cache": "error"`.
- Unreadable messages are skipped.
- When two messages for one key arrive out of order, the one with the later `cached_at` wins.

**Simpler alternative.** Redis (`SET key value EX 3600`) does all of this natively and is the usual
choice for a pure cache. Kafka fits when Kafka is already the backbone, or when you also want the
cache's write history as a stream, for example to replay a day of decisions.

## 7. Tests (`tests/screening/`, 98 tests)

| file | what it pins |
|---|---|
| `test_keys.py` | equal keys for equivalent spellings, countries, request ids and extra fields; different keys for every field that matters |
| `test_versions.py` | the fingerprint changes with any outcome file; every `OUTCOME_SOURCES` file exists; `list_version` changes when `sdn_names` is rebuilt (db) |
| `test_cache.py` | exact TTL boundary (3599 fresh, 3600 expired), copies, `cacheable()` rules |
| `test_kafka_cache.py` | against `fake_kafka.py`, an in-process stand-in for a broker: backlog loading, sharing between instances, latest-wins, tombstones, expiry, corrupt messages, send failures. One opt-in real-broker test (`-m kafka`, needs `KAFKA_BOOTSTRAP`). |
| `test_pipeline.py` | the cache is read before blocking; hits never call the blocker or the judge; fail-safe results are not cached; list reload and expiry force recomputation; the operating point is applied; labels never reach the graph; 8 concurrent identical requests compute once; the real Phase 4 graph with a fake judge; end to end on Postgres with the rules judge (db) |
