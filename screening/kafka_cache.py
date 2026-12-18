"""An adjudication cache shared through a compacted Kafka topic.

Kafka is a log, not a key-value store, so this uses the "table from a topic"
pattern (Kafka Streams calls it a KTable):

* Writes: every put() appends {"record", "cached_at"} to the topic, with the
  cache key as the Kafka message key.
* Reads: every instance reads the whole topic, all partitions, from the
  beginning, into a local dict. get() is a dict lookup — no network call.
* Many instances: each one consumes every partition itself (assign(), not a
  consumer group), so each holds the full table and sees the others' writes
  within one poll.
* Compaction (cleanup.policy=compact) keeps only the latest message per key,
  so the topic never grows past one message per live customer.
* Retention (delete, retention.ms=1h) drops old segments; together with the
  freshness check in get() that gives the one-hour flush.
* A message with an empty value (a "tombstone") deletes the key.

The cache is best-effort: if Kafka misbehaves, screening carries on without it.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
import uuid

from screening.cache import TTL_SECONDS, is_fresh

log = logging.getLogger(__name__)

TOPIC = "adjudication-cache"
TOPIC_CONFIG = {
    "cleanup.policy": "compact,delete",
    "retention.ms": str(TTL_SECONDS * 1000),   # segments older than 1 h are deleted
    "segment.ms": "600000",                    # roll segments every 10 min so they can be cleaned
    "min.cleanable.dirty.ratio": "0.1",
}


class KafkaCache:
    def __init__(self, bootstrap: str | None = None, topic: str = TOPIC, ttl: float = TTL_SECONDS,
                 clock=time.time, producer=None, consumer=None, admin=None, poll_thread: bool = True):
        self.topic, self.ttl, self.clock = topic, ttl, clock
        self._bootstrap = bootstrap
        self._producer = producer or self._make_producer()
        self._consumer = consumer or self._make_consumer()
        self._admin = admin
        self._data: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._ready = False
        self._stop = threading.Event()
        self._thread = None
        self._poll_thread = poll_thread

    # --- clients ---------------------------------------------------------------------------------

    def _make_producer(self):
        from confluent_kafka import Producer
        return Producer({"bootstrap.servers": self._bootstrap, "acks": "all", "enable.idempotence": True,
                         "linger.ms": 5})

    def _make_consumer(self):
        from confluent_kafka import Consumer
        # A unique group id and no commits: this instance always replays the whole topic.
        return Consumer({"bootstrap.servers": self._bootstrap, "group.id": f"adj-cache-{uuid.uuid4().hex}",
                         "enable.auto.commit": False, "auto.offset.reset": "earliest"})

    def ensure_topic(self, partitions: int = 3, replication: int = 1) -> None:
        from confluent_kafka import KafkaError
        from confluent_kafka.admin import AdminClient, NewTopic
        admin = self._admin or AdminClient({"bootstrap.servers": self._bootstrap})
        futures = admin.create_topics([NewTopic(self.topic, num_partitions=partitions,
                                                replication_factor=replication, config=TOPIC_CONFIG)])
        try:
            futures[self.topic].result()
        except Exception as e:
            err = e.args[0] if e.args else None
            if getattr(err, "code", lambda: None)() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise

    # --- lifecycle -------------------------------------------------------------------------------

    def start(self, timeout: float = 30.0) -> None:
        """Read the topic up to its current end, then keep following it."""
        from confluent_kafka import OFFSET_BEGINNING, TopicPartition
        meta = self._consumer.list_topics(self.topic, timeout=10)
        tps = [TopicPartition(self.topic, p, OFFSET_BEGINNING) for p in meta.topics[self.topic].partitions]
        self._consumer.assign(tps)
        ends = {tp.partition: self._consumer.get_watermark_offsets(tp, timeout=10)[1] for tp in tps}
        deadline = time.monotonic() + timeout
        while any(ends[p.partition] > max(p.offset, 0) for p in self._consumer.position(tps)):
            if time.monotonic() > deadline:
                log.warning("cache backlog not fully loaded after %ss; continuing", timeout)
                break
            self.poll_once(timeout=0.5)
        self._ready = True
        if self._poll_thread:
            self._thread = threading.Thread(target=self._follow, name="kafka-cache", daemon=True)
            self._thread.start()

    def _follow(self):
        while not self._stop.is_set():
            try:
                self.poll_once(timeout=0.5)
            except Exception:                     # never kill the thread
                log.exception("cache consumer error")
                time.sleep(1)

    def poll_once(self, timeout: float = 0.0) -> int:
        """Apply every message currently available. Returns how many were applied."""
        n = 0
        while (msg := self._consumer.poll(timeout)) is not None:
            if msg.error():
                log.warning("cache consumer: %s", msg.error())
                continue
            self._apply(msg.key().decode(), msg.value())
            n += 1
            timeout = 0
        return n

    def _apply(self, key: str, value: bytes | None) -> None:
        with self._lock:
            if value is None:                       # tombstone
                self._data.pop(key, None)
                return
            try:
                entry = json.loads(value)
                entry["record"], float(entry["cached_at"])
            except Exception:
                log.warning("skipping unreadable cache message for key %s", key[:12])
                return
            if not is_fresh(entry, self.clock(), self.ttl):
                return
            current = self._data.get(key)
            if current is None or entry["cached_at"] >= current["cached_at"]:
                self._data[key] = entry

    def flush(self, timeout: float = 10.0) -> None:
        self._producer.flush(timeout)

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        try:
            self._producer.flush(5)
        finally:
            self._consumer.close()

    # --- cache interface -------------------------------------------------------------------------

    def get(self, key: str) -> dict | None:
        if not self._ready:
            return None
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            if not is_fresh(entry, self.clock(), self.ttl):
                del self._data[key]
                return None
            return copy.deepcopy(entry)

    def put(self, key: str, record: dict) -> None:
        entry = {"record": copy.deepcopy(record), "cached_at": self.clock()}
        with self._lock:
            self._data[key] = entry
        self._send(key, json.dumps(entry, default=str))

    def invalidate(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)
        self._send(key, None)

    def _send(self, key: str, value: str | None) -> None:
        try:
            self._producer.produce(self.topic, key=key, value=value, on_delivery=_report)
            self._producer.poll(0)
        except Exception:
            log.exception("could not publish cache entry; it stays local to this instance")

    def purge_expired(self) -> None:
        now = self.clock()
        with self._lock:
            for k in [k for k, e in self._data.items() if not is_fresh(e, now, self.ttl)]:
                del self._data[k]

    def __len__(self) -> int:
        return len(self._data)


def _report(err, msg):
    if err is not None:
        log.warning("cache entry not delivered: %s", err)
