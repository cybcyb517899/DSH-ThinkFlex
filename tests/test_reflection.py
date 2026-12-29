"""Automatic reflection triggers (audit P2).

Anomalous task signals queue a candidate reflection in the autonomy
SQLite store; the next task start processes a bounded number.  Products
are unverified candidates, never memory facts.
"""
import os
import sqlite3
import tempfile
import unittest

from dsh_neuron.autonomy import (
    AutonomyEngine,
    ReflectionConfig,
    detect_triggers,
)
from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.sidecar import Sidecar


def failed_signals(task="修复支付回调重复入账"):
    return {
        "task": task,
        "session_id": "gov-1",
        "stop_reason": "FAILED",
        "tool_failed": True,
        "tool_failure_reason": "回调签名校验失败",
        "completed": False,
        "conflicts": 0,
        "consecutive_no_progress": 0,
        "consumed_tool_calls": 5,
        "consumed_model_calls": 3,
        "consumed_retries": 0,
        "gate_spikes": {},
    }


class DetectTriggersTests(unittest.TestCase):
    def triggers(self, signals):
        return [item["trigger"] for item in detect_triggers(signals)]

    def test_clean_cheap_task_is_silent(self):
        self.assertEqual(
            self.triggers(
                {
                    "task": "把这段话翻译成英文",
                    "completed": True,
                    "required_verification": False,
                    "verification_attempted": True,
                    "conflicts": 0,
                    "confidence": 0.9,
                    "consumed_tool_calls": 0,
                    "consumed_model_calls": 1,
                    "gate_spikes": {},
                }
            ),
            [],
        )

    def test_each_existing_signal_triggers(self):
        cases = [
            ({"stop_reason": "FAILED"}, "task_failed"),
            ({"conflicts": 2}, "evidence_conflict"),
            ({"stop_reason": "BUDGET_EXHAUSTED"}, "budget_exhausted"),
            ({"consecutive_no_progress": 3}, "no_progress"),
            ({"gate_spikes": {"explosion": 1}}, "gate_intervention"),
            ({"gate_spikes": {"risk": 1}}, "gate_intervention"),
            ({"gate_spikes": {"duplicate": 2}}, "repeated_error"),
            ({"consumed_retries": 2}, "repeated_error"),
            (
                {
                    "confidence": 0.3,
                    "consumed_tool_calls": 5,
                },
                "low_confidence",
            ),
            (
                {
                    "completed": True,
                    "required_verification": True,
                    "verification_attempted": False,
                },
                "unverified_completion",
            ),
            (
                {
                    "memory_best_score": 0.8,
                    "memory_second_score": 0.78,
                    "memory_inject_threshold": 0.65,
                },
                "memory_ambiguous",
            ),
            (
                {
                    "memory_best_score": 0.5,
                    "memory_second_score": 0.1,
                    "memory_inject_threshold": 0.65,
                },
                "memory_near_miss",
            ),
        ]
        for extra, expected in cases:
            signals = {"task": "某个任务", "gate_spikes": {}}
            signals.update(extra)
            self.assertIn(expected, self.triggers(signals), extra)

    def test_low_confidence_cheap_task_does_not_trigger(self):
        # Section 16.3: simple tasks do not earn a reflection.
        self.assertNotIn(
            "low_confidence",
            self.triggers(
                {
                    "task": "简单问题",
                    "confidence": 0.2,
                    "consumed_tool_calls": 0,
                    "consumed_model_calls": 1,
                }
            ),
        )

    def test_disabled_config_is_silent(self):
        self.assertEqual(
            detect_triggers(
                failed_signals(), ReflectionConfig(enabled=False)
            ),
            [],
        )


class ReflectionEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def engine(self, **config_kwargs):
        return AutonomyEngine(
            db_path=self.db_path,
            reflection_config=ReflectionConfig(**config_kwargs),
        )

    def test_queue_survives_restart_and_processes_at_boundary(self):
        first = self.engine()
        added = first.observe_task_signals(failed_signals())
        self.assertEqual(len(added), 1)
        self.assertEqual(first.reflection_status()["pending"], 1)

        # Restart: queue restored, processed at next boundary.
        second = self.engine()
        self.assertEqual(second.reflection_status()["pending"], 1)
        entries = second.process_pending_reflections()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.trigger, "task_failed")
        self.assertEqual(entry.status, "candidate")
        self.assertFalse(entry.verified)
        self.assertFalse(entry.independent)
        self.assertTrue(entry.attribution)
        self.assertTrue(entry.method_candidates)
        self.assertEqual(second.reflection_status()["pending"], 0)

        # Entry and consumed daily budget survive another restart.
        third = self.engine()
        status = third.reflection_status()
        self.assertEqual(status["entries"], 1)
        self.assertEqual(status["daily_consumed_tokens"], entry.token_cost)
        self.assertEqual(third.process_pending_reflections(), [])

    def test_dedup_and_cooldown(self):
        engine = self.engine()
        self.assertEqual(len(engine.observe_task_signals(failed_signals())), 1)
        # Same fingerprint while pending: deduplicated.
        self.assertEqual(engine.observe_task_signals(failed_signals()), [])
        engine.process_pending_reflections()
        # Same fingerprint within cooldown: not re-queued.
        self.assertEqual(engine.observe_task_signals(failed_signals()), [])
        # Different task: new reflection.
        self.assertEqual(
            len(engine.observe_task_signals(failed_signals("另一个失败任务"))),
            1,
        )

    def test_cooldown_expiry_allows_requeue(self):
        engine = self.engine(cooldown_seconds=0)
        engine.observe_task_signals(failed_signals())
        engine.process_pending_reflections()
        self.assertEqual(len(engine.observe_task_signals(failed_signals())), 1)

    def test_daily_budget_exhaustion_stops_processing(self):
        engine = self.engine(max_tokens_per_day=1)
        engine.observe_task_signals(failed_signals())
        self.assertEqual(engine.process_pending_reflections(), [])
        # Queue stays pending; reflection stops instead of borrowing.
        self.assertEqual(engine.reflection_status()["pending"], 1)
        self.assertEqual(
            engine.reflection_status()["daily_consumed_tokens"], 0
        )

    def test_boundary_caps(self):
        engine = self.engine(max_per_boundary=1)
        engine.observe_task_signals(failed_signals("任务甲失败"))
        engine.observe_task_signals(failed_signals("任务乙失败"))
        self.assertEqual(len(engine.process_pending_reflections()), 1)
        self.assertEqual(engine.reflection_status()["pending"], 1)
        self.assertEqual(len(engine.process_pending_reflections()), 1)

    def test_old_database_without_reflection_rows_loads(self):
        # Simulate a pre-P2 database: autonomy tables exist, no
        # reflection kinds at all.
        first = self.engine()
        first.observe_task_signals(failed_signals())
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "DELETE FROM autonomy_state WHERE kind LIKE 'reflection%'"
        )
        conn.commit()
        conn.close()
        second = self.engine()
        self.assertEqual(second.reflection_status()["pending"], 0)
        self.assertEqual(second.process_pending_reflections(), [])

    def test_corrupt_reflection_rows_do_not_crash(self):
        first = self.engine()
        first.observe_task_signals(failed_signals())
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO autonomy_state VALUES "
            "('reflection', 'broken', 'not json', 'x')"
        )
        conn.execute(
            "INSERT INTO autonomy_state VALUES "
            "('reflection_entry', 'broken2', '{\"nope\": 1}', 'x')"
        )
        conn.commit()
        conn.close()
        second = self.engine()
        self.assertEqual(second.reflection_status()["pending"], 1)
        self.assertEqual(len(second.process_pending_reflections()), 1)


class ReflectionSidecarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_failed_task_reflects_at_next_start_without_model_tool(self):
        sidecar = Sidecar(memory=SQLiteMemoryEngine(self.db_path))
        started = sidecar.handle(
            {"op": "start", "key": "a", "task": "修复支付回调重复入账问题"}
        )
        self.assertTrue(started["ok"], started)
        self.assertEqual(started["result"]["reflection_hints"], [])
        failed = sidecar.handle(
            {"op": "tool_failed", "key": "a", "reason": "签名校验失败"}
        )
        self.assertTrue(failed["ok"], failed)

        # Next task start (silent profile: no autonomy tool involved)
        # surfaces one candidate reflection, labelled unverified.
        restarted = Sidecar(memory=SQLiteMemoryEngine(self.db_path))
        nxt = restarted.handle(
            {"op": "start", "key": "b", "task": "继续排查回调问题"}
        )
        self.assertTrue(nxt["ok"], nxt)
        hints = nxt["result"]["reflection_hints"]
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]["trigger"], "task_failed")
        self.assertEqual(hints[0]["status"], "candidate")
        self.assertFalse(hints[0]["verified"])

        # Reflection product is not written to memory as fact.
        found = restarted.handle(
            {"op": "memory_search", "query": "候选修正 失败点"}
        )
        self.assertTrue(found["ok"], found)
        self.assertEqual(found["result"]["records"], [])

        status = restarted.handle({"op": "reflection_status"})["result"]
        self.assertEqual(status["reflection"]["pending"], 0)
        self.assertEqual(status["reflection"]["entries"], 1)

    def test_clean_task_queues_nothing(self):
        sidecar = Sidecar(memory=SQLiteMemoryEngine(self.db_path))
        sidecar.handle({"op": "start", "key": "a", "task": "翻译一句话"})
        done = sidecar.handle(
            {
                "op": "complete",
                "key": "a",
                "completed": True,
                "conclusion": "译文如下",
            }
        )
        self.assertTrue(done["ok"], done)
        status = sidecar.handle({"op": "reflection_status"})["result"]
        self.assertEqual(status["reflection"]["pending"], 0)


if __name__ == "__main__":
    unittest.main()
