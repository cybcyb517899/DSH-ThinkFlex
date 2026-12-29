"""Memory v2 (vNext P0) tests: Chinese paraphrase recall + conclusion-first."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from dsh_neuron.memory import MemoryRecord, SQLiteMemoryEngine, record_from_session
from dsh_neuron.memory.tokenize import (
    DEFAULT_INJECT_THRESHOLD,
    concepts_in,
    tokenize,
)
from dsh_neuron.sidecar import Sidecar


def payment_record(record_id="payment-1"):
    return MemoryRecord(
        record_id=record_id,
        task_id="t1",
        kind="episode",
        summary=(
            "问题：排查支付服务重复扣款，根因是回调没有做幂等处理；"
            "结论：回调按订单号加幂等键（任务已完成）"
        ),
        problem="排查支付服务重复扣款，根因是回调没有做幂等处理",
        root_cause="回调没有做幂等处理",
        fix="回调按订单号加幂等键",
        outcome="completed",
        tags=["episode", "debug"],
    )


class TokenizeTests(unittest.TestCase):
    def test_chinese_concepts_and_bigrams(self):
        terms = tokenize("支付回调重复扣款")
        self.assertIn("支付", terms)
        self.assertIn("回调", terms)
        self.assertIn("幂等", concepts_in("幂等键"))
        self.assertIn("扣款", concepts_in("被扣了两次钱"))
        self.assertIn("重复", concepts_in("被扣了两次钱"))

    def test_stopwords_and_function_bigrams_are_dropped(self):
        terms = tokenize("是不是又出问题了")
        self.assertNotIn("问题", terms)
        self.assertNotIn("是不", terms)

    def test_latin_identifiers_are_split(self):
        terms = tokenize("fixSessionTimeout bug")
        self.assertIn("session", terms)
        self.assertIn("timeout", terms)

    def test_generic_concept_groups_bridge_colloquial_terms(self):
        # 2026-12-29 补的 4 组通用概念：口语说法与术语说法同一概念。
        self.assertIn("垃圾回收", concepts_in("垃圾回收停太久"))
        self.assertIn("垃圾回收", concepts_in("内存回收那一下拖的"))
        self.assertIn("垃圾回收", concepts_in("Full GC 停顿"))
        self.assertIn("分页", concepts_in("往下翻页又看到重复的"))
        self.assertIn("分页", concepts_in("游标分页怎么改"))
        self.assertIn("密码哈希", concepts_in("密码存的散列值"))
        self.assertIn("密码哈希", concepts_in("bcrypt 加盐存储"))
        self.assertIn("限流", concepts_in("入口怎么限流"))
        self.assertIn("限流", concepts_in("网关加令牌桶"))

    def test_empty_input(self):
        self.assertEqual(tokenize(""), [])
        self.assertEqual(concepts_in(""), frozenset())


class ChineseRecallTests(unittest.TestCase):
    def setUp(self):
        self.engine = SQLiteMemoryEngine(":memory:")
        self.engine.store(payment_record())

    def tearDown(self):
        self.engine.close()

    def test_paraphrase_recalls_payment_record(self):
        hits = self.engine.search("用户被扣了两次钱，支付回调那边是不是又出问题了")
        self.assertEqual([record.record_id for record in hits], ["payment-1"])

    def test_second_paraphrase_recalls(self):
        hits = self.engine.search("支付回调重复触发会不会重复扣款")
        self.assertEqual([record.record_id for record in hits], ["payment-1"])

    def test_keyword_query_recalls(self):
        hits = self.engine.search("支付服务 重复扣款 幂等")
        self.assertEqual([record.record_id for record in hits], ["payment-1"])

    def test_unrelated_query_does_not_recall(self):
        self.assertEqual(self.engine.search("帮我写一首关于秋天落叶的诗"), [])

    def test_recall_hint_contains_conclusion(self):
        scored = self.engine.search_scored(
            "用户被扣了两次钱，支付回调那边是不是又出问题了",
            min_score=DEFAULT_INJECT_THRESHOLD,
        )
        self.assertTrue(scored)
        record, score = scored[0]
        self.assertGreaterEqual(score, DEFAULT_INJECT_THRESHOLD)
        self.assertIn("幂等键", record.summary)

    def test_english_paraphrase_recalls(self):
        self.engine.store(
            MemoryRecord(
                record_id="sess-1",
                task_id="t2",
                kind="episode",
                summary="fix session timeout bug",
            )
        )
        hits = self.engine.search("the session keeps timing out")
        self.assertIn("sess-1", [record.record_id for record in hits])

    def test_long_paraphrase_is_not_diluted_by_unmatched_bigrams(self):
        # Regression: dividing by total query weight buried correct records
        # under the paraphrase's unmatched fallback bigrams (benchmark
        # recall was 4/24).  Only strong terms form the denominator now.
        for record_id, summary in (
            ("redis-1", "问题：Redis 热点缓存过期瞬间数据库被打爆。修复：热点 key 用逻辑过期加互斥锁重建。"),
            ("kafka-1", "问题：Kafka 消费延迟持续上涨，消费者反复再平衡。修复：调大 max.poll.interval.ms。"),
            ("nginx-1", "问题：Nginx 高峰期出现 502，上游连接被拒。修复：调大 upstream 连接池。"),
        ):
            self.engine.store(
                MemoryRecord(record_id=record_id, task_id=record_id, kind="episode", summary=summary)
            )
        hits = self.engine.search("爆款商品的缓存一到期，后端数据库就被流量冲垮，怎么防")
        self.assertEqual(hits[0].record_id, "redis-1")
        scored = self.engine.search_scored(
            "消息越积越多，消费者还老是重新分配分区，是怎么回事", min_score=0.0
        )
        self.assertEqual(scored[0][0].record_id, "kafka-1")

    def test_colloquial_gc_query_recalls_gc_record(self):
        # 记录写术语（Full GC），问句说口语（垃圾回收），靠概念组互通。
        self.engine.store(
            MemoryRecord(
                record_id="gc-1",
                task_id="gc-1",
                kind="episode",
                summary="问题：老年代碎片累积触发 Full GC 停顿两秒。修复：切换 G1 收集器。",
            )
        )
        hits = self.engine.search("服务一顿一顿的，垃圾回收停得越来越久")
        self.assertIn("gc-1", [record.record_id for record in hits])

    def test_stale_records_are_not_recalled(self):
        stale = payment_record("payment-stale")
        stale.stale = True
        self.engine.store(stale)
        hits = self.engine.search("支付回调重复扣款")
        self.assertNotIn("payment-stale", [record.record_id for record in hits])


class ConclusionFirstTests(unittest.TestCase):
    def test_summary_is_conclusion_first(self):
        record = record_from_session(
            "s1",
            {
                "task": {
                    "task_id": "t1",
                    "user_input": "排查支付服务重复扣款的问题，根因是回调没有做幂等处理",
                    "task_type": "debug",
                },
                "state": {"stop_reason": "COMPLETED"},
                "rounds": [{"conclusion": "回调按订单号加幂等键"}],
                "completed": True,
            },
        )
        self.assertEqual(
            record.problem, "排查支付服务重复扣款的问题，根因是回调没有做幂等处理"
        )
        self.assertEqual(record.fix, "回调按订单号加幂等键")
        self.assertEqual(record.root_cause, "回调没有做幂等处理")
        self.assertIn("结论：回调按订单号加幂等键", record.summary)
        self.assertEqual(record.outcome, "completed")

    def test_no_conclusion_keeps_task_text(self):
        record = record_from_session(
            "s2",
            {"task": {"task_id": "t2", "user_input": "what is the capital?"}, "state": {}},
        )
        self.assertEqual(record.summary, "what is the capital?")

    def test_last_conclusion_wins(self):
        record = record_from_session(
            "s3",
            {
                "task": {"task_id": "t3", "user_input": "诊断会话超时"},
                "state": {"stop_reason": "COMPLETED"},
                "rounds": [
                    {"conclusion": "先怀疑网络抖动"},
                    {"conclusion": "根因是连接池没有回收"},
                ],
                "completed": True,
            },
        )
        self.assertEqual(record.fix, "根因是连接池没有回收")


class MetaPersistenceTests(unittest.TestCase):
    def test_v2_fields_round_trip(self):
        engine = SQLiteMemoryEngine(":memory:")
        engine.store(payment_record())
        got = engine.get("payment-1")
        self.assertEqual(got.problem, "排查支付服务重复扣款，根因是回调没有做幂等处理")
        self.assertEqual(got.root_cause, "回调没有做幂等处理")
        self.assertEqual(got.fix, "回调按订单号加幂等键")
        self.assertEqual(got.outcome, "completed")
        self.assertFalse(got.stale)
        self.assertTrue(engine.touch("payment-1"))
        got = engine.get("payment-1")
        self.assertEqual(got.use_count, 1)
        self.assertTrue(got.last_used_at)
        engine.close()

    def test_old_schema_migrates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.sqlite3"
            conn = sqlite3.connect(path)
            conn.executescript(
                """
                CREATE TABLE memories (
                    record_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    tags TEXT NOT NULL
                );
                INSERT INTO memories VALUES
                    ('old', 't', 'episode', '旧记录', '{}',
                     '2026-01-01T00:00:00+00:00', '[]');
                """
            )
            conn.commit()
            conn.close()
            with SQLiteMemoryEngine(path) as engine:
                record = engine.get("old")
                self.assertEqual(record.summary, "旧记录")
                self.assertEqual(record.fix, "")
                self.assertEqual(engine.search("旧记录")[0].record_id, "old")


class SidecarInjectionTests(unittest.TestCase):
    def test_start_injects_paraphrase_hint_with_conclusion(self):
        engine = SQLiteMemoryEngine(":memory:")
        engine.store(payment_record())
        sidecar = Sidecar(memory=engine)
        result = sidecar.handle(
            {
                "id": 1,
                "op": "start",
                "key": "k1",
                "task": "用户被扣了两次钱，支付回调那边是不是又出问题了",
            }
        )
        self.assertTrue(result["ok"])
        hints = result["result"]["memory_hints"]
        self.assertTrue(hints)
        self.assertIn("幂等键", hints[0]["summary"])
        self.assertGreaterEqual(hints[0]["score"], DEFAULT_INJECT_THRESHOLD)
        engine.close()

    def test_unrelated_start_has_no_hint(self):
        engine = SQLiteMemoryEngine(":memory:")
        engine.store(payment_record())
        sidecar = Sidecar(memory=engine)
        result = sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "帮我写一首关于秋天落叶的诗"}
        )
        self.assertEqual(result["result"]["memory_hints"], [])
        engine.close()


if __name__ == "__main__":
    unittest.main()
