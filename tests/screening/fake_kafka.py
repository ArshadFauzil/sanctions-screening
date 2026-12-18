"""A tiny in-process stand-in for a Kafka broker, enough for KafkaCache.

It mimics only what KafkaCache touches: a topic as an append-only log per
partition, a producer that appends (partition chosen by key hash, like Kafka),
and a consumer that reads assigned partitions from an offset. No compaction or
retention: those are the broker's job, and KafkaCache must be correct without
them (it checks freshness itself).
"""

from __future__ import annotations

import zlib


class FakeMessage:
    def __init__(self, topic, partition, offset, key, value):
        self._t, self._p, self._o, self._k, self._v = topic, partition, offset, key, value

    def topic(self): return self._t
    def partition(self): return self._p
    def offset(self): return self._o
    def key(self): return self._k
    def value(self): return self._v
    def error(self): return None


class FakeBroker:
    def __init__(self, partitions: int = 3):
        self.partitions = partitions
        self.topics: dict[str, list[list[FakeMessage]]] = {}
        self.created: list[dict] = []

    def log(self, topic):
        return self.topics.setdefault(topic, [[] for _ in range(self.partitions)])

    def append(self, topic, key: bytes, value: bytes | None):
        log = self.log(topic)
        p = zlib.crc32(key) % self.partitions
        msg = FakeMessage(topic, p, len(log[p]), key, value)
        log[p].append(msg)
        return msg


class FakeProducer:
    def __init__(self, broker: FakeBroker, fail: bool = False):
        self.broker, self.fail, self.sent = broker, fail, []

    def produce(self, topic, key=None, value=None, on_delivery=None):
        if self.fail:
            raise BufferError("queue full")
        k = key.encode() if isinstance(key, str) else key
        v = value.encode() if isinstance(value, str) else value
        self.sent.append(self.broker.append(topic, k, v))

    def poll(self, timeout=0): return 0
    def flush(self, timeout=None): return 0


class _TopicMeta:
    def __init__(self, n): self.partitions = {i: None for i in range(n)}


class _ClusterMeta:
    def __init__(self, broker, topic): self.topics = {topic: _TopicMeta(len(broker.log(topic)))}


class FakeConsumer:
    def __init__(self, broker: FakeBroker):
        self.broker, self.positions, self.closed = broker, {}, False

    def list_topics(self, topic=None, timeout=None):
        return _ClusterMeta(self.broker, topic)

    def assign(self, tps):
        for tp in tps:
            self.positions[(tp.topic, tp.partition)] = 0   # OFFSET_BEGINNING

    def get_watermark_offsets(self, tp, timeout=None, cached=False):
        return 0, len(self.broker.log(tp.topic)[tp.partition])

    def position(self, tps):
        from confluent_kafka import TopicPartition
        return [TopicPartition(tp.topic, tp.partition, self.positions[(tp.topic, tp.partition)]) for tp in tps]

    def poll(self, timeout=None):
        for (t, p), off in self.positions.items():
            log = self.broker.log(t)[p]
            if off < len(log):
                self.positions[(t, p)] = off + 1
                return log[off]
        return None

    def close(self): self.closed = True


class FakeAdmin:
    def __init__(self, broker): self.broker = broker

    def create_topics(self, new_topics, **kw):
        from concurrent.futures import Future
        out = {}
        for nt in new_topics:
            f = Future()
            if nt.topic in self.broker.topics:
                from confluent_kafka import KafkaError, KafkaException
                f.set_exception(KafkaException(KafkaError(KafkaError.TOPIC_ALREADY_EXISTS)))
            else:
                self.broker.log(nt.topic)
                self.broker.created.append({"topic": nt.topic, "partitions": nt.num_partitions,
                                            "config": dict(nt.config)})
                f.set_result(None)
            out[nt.topic] = f
        return out
