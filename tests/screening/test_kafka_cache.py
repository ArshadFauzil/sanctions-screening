"""KafkaCache against a fake broker (no Kafka needed), plus one opt-in test
against a real broker (set KAFKA_BOOTSTRAP, run with -m kafka)."""

import json
import os
import time
import uuid

import pytest

from screening.kafka_cache import TOPIC_CONFIG, KafkaCache
from tests.screening.fake_kafka import FakeAdmin, FakeBroker, FakeConsumer, FakeProducer

TOPIC = "adjudication-cache"


class Clock:
    def __init__(self, t=1_000_000.0): self.t = t
    def __call__(self): return self.t


def make(broker, clock=None, ttl=3600, producer=None, start=True):
    c = KafkaCache(topic=TOPIC, ttl=ttl, clock=clock or Clock(), producer=producer or FakeProducer(broker),
                   consumer=FakeConsumer(broker), admin=FakeAdmin(broker), poll_thread=False)
    if start:
        c.start()
    return c


REC = {"query_id": "Q1", "candidates": [{"uid": 1, "disposition": "true_match"}]}


# --- topic setup ---------------------------------------------------------------------------------

def test_topic_config_is_compact_delete_one_hour():
    assert TOPIC_CONFIG["cleanup.policy"] == "compact,delete"
    assert TOPIC_CONFIG["retention.ms"] == "3600000"
    assert int(TOPIC_CONFIG["segment.ms"]) <= 3600000


def test_ensure_topic_creates_with_config_once():
    b = FakeBroker()
    c = make(b, start=False)
    c.ensure_topic(partitions=3)
    c.ensure_topic(partitions=3)      # already exists: no error
    assert len(b.created) == 1 and b.created[0]["config"] == TOPIC_CONFIG


# --- read / write --------------------------------------------------------------------------------

def test_put_then_get_locally():
    b = FakeBroker()
    c = make(b)
    c.put("k1", REC)
    assert c.get("k1")["record"] == REC


def test_put_publishes_json_keyed_by_cache_key():
    b = FakeBroker()
    p = FakeProducer(b)
    c = make(b, producer=p)
    c.put("k1", REC)
    (m,) = p.sent
    assert m.key() == b"k1"
    body = json.loads(m.value())
    assert body["record"] == REC and body["cached_at"] == 1_000_000.0


def test_missing_key_is_none():
    assert make(FakeBroker()).get("nope") is None


def test_get_returns_copy():
    c = make(FakeBroker())
    c.put("k", REC)
    c.get("k")["record"]["query_id"] = "MUTATED"
    assert c.get("k")["record"]["query_id"] == "Q1"


# --- other instances see each other's writes (the point of using Kafka) --------------------------

def test_new_instance_loads_backlog_on_start():
    b = FakeBroker()
    make(b).put("k1", REC)
    late = make(b)                                     # started after the write
    assert late.get("k1")["record"] == REC


def test_running_instance_picks_up_new_writes_on_poll():
    b = FakeBroker()
    a, other = make(b), make(b)
    a.put("k1", REC)
    assert other.get("k1") is None                     # not consumed yet
    other.poll_once()
    assert other.get("k1")["record"] == REC


def test_start_blocks_until_backlog_loaded():
    b = FakeBroker()
    w = make(b)
    for i in range(50):
        w.put(f"k{i}", {**REC, "query_id": f"Q{i}"})
    r = make(b)
    assert all(r.get(f"k{i}") is not None for i in range(50))


def test_not_ready_before_start_returns_none():
    b = FakeBroker()
    make(b).put("k1", REC)
    c = make(b, start=False)
    assert c.get("k1") is None


# --- expiry ---------------------------------------------------------------------------------------

def test_expires_after_ttl_even_if_broker_still_has_it():
    b, clock = FakeBroker(), Clock()
    c = make(b, clock=clock)
    c.put("k", REC)
    clock.t += 3599
    assert c.get("k") is not None
    clock.t += 1
    assert c.get("k") is None


def test_backlog_skips_already_expired_entries():
    b, clock = FakeBroker(), Clock()
    make(b, clock=clock).put("k", REC)
    clock.t += 7200
    late = make(b, clock=clock)
    assert late.get("k") is None and len(late) == 0


def test_latest_write_wins_per_key():
    b, clock = FakeBroker(), Clock()
    w = make(b, clock=clock)
    w.put("k", {**REC, "query_id": "OLD"})
    clock.t += 10
    w.put("k", {**REC, "query_id": "NEW"})
    assert make(b, clock=clock).get("k")["record"]["query_id"] == "NEW"


def test_older_message_does_not_overwrite_newer_local_entry():
    b, clock = FakeBroker(), Clock()
    c = make(b, clock=clock)
    b.append(TOPIC, b"k", json.dumps({"record": {"query_id": "OLD"}, "cached_at": clock.t - 100}).encode())
    c.put("k", {"query_id": "NEW"})
    c.poll_once()
    assert c.get("k")["record"]["query_id"] == "NEW"


def test_tombstone_deletes():
    b = FakeBroker()
    c = make(b)
    c.put("k", REC)
    b.append(TOPIC, b"k", None)
    c.poll_once()
    assert c.get("k") is None


def test_invalidate_publishes_tombstone_everywhere():
    b = FakeBroker()
    a, other = make(b), make(b)
    a.put("k", REC)
    other.poll_once()
    a.invalidate("k")
    other.poll_once()
    assert a.get("k") is None and other.get("k") is None


def test_corrupt_message_is_skipped():
    b = FakeBroker()
    b.append(TOPIC, b"bad", b"{not json")
    b.append(TOPIC, b"good", json.dumps({"record": REC, "cached_at": 1_000_000.0}).encode())
    c = make(b)
    assert c.get("bad") is None and c.get("good") is not None


def test_compaction_respects_purge_of_expired_entries():
    b, clock = FakeBroker(), Clock()
    c = make(b, clock=clock)
    c.put("k1", REC)
    clock.t += 4000
    c.put("k2", REC)
    c.purge_expired()
    assert len(c) == 1


# --- the cache must never break screening --------------------------------------------------------

def test_produce_failure_keeps_local_entry_and_does_not_raise():
    b = FakeBroker()
    c = make(b, producer=FakeProducer(b, fail=True))
    c.put("k", REC)                       # no exception
    assert c.get("k") is not None


def test_close_closes_consumer():
    b = FakeBroker()
    c = make(b)
    c.close()
    assert c._consumer.closed


# --- real broker (opt-in) ------------------------------------------------------------------------

@pytest.mark.kafka
@pytest.mark.skipif(not os.environ.get("KAFKA_BOOTSTRAP"), reason="set KAFKA_BOOTSTRAP to run against real Kafka")
def test_real_kafka_round_trip_between_two_instances():
    topic = f"adjudication-cache-test-{uuid.uuid4().hex[:8]}"
    bs = os.environ["KAFKA_BOOTSTRAP"]
    a = KafkaCache(bootstrap=bs, topic=topic)
    a.ensure_topic(partitions=1)
    a.start()
    try:
        a.put("k", REC)
        a.flush()
        b = KafkaCache(bootstrap=bs, topic=topic)
        b.start()
        try:
            assert b.get("k")["record"] == REC
        finally:
            b.close()
    finally:
        a.close()
