import tempfile
import unittest
from pathlib import Path

from dsh_neuron import Governor
from dsh_neuron.memory import (
    MemoryRecord,
    MemoryService,
    SQLiteMemoryEngine,
    record_from_session,
)
from dsh_neuron.sidecar import Sidecar


def make_record(record_id="r1", summary="AcmeDB 2.4.1 release", created_at="2026-01-01T00:00:00+00:00"):
    return MemoryRecord(
        record_id=record_id,
        task_id="task-1",
        kind="episode",
        summary=summary,
        payload={"version": "2.4.1", "notes": "verified release"},
        created_at=created_at,
        tags=["database", "release"],
    )


class SQLiteMemoryTests(unittest.TestCase):
    def setUp(self):
        self.engine = SQLiteMemoryEngine(":memory:")

    def tearDown(self):
        self.engine.close()

    def test_store_get_and_count(self):
        self.engine.store(make_record())
        record = self.engine.get("r1")
        self.assertIsNotNone(record)
        self.assertEqual(record.summary, "AcmeDB 2.4.1 release")
        self.assertEqual(record.payload["version"], "2.4.1")
        self.assertEqual(record.tags, ["database", "release"])
        self.assertEqual(self.engine.count(), 1)

    def test_upsert_updates_existing_record(self):
        self.engine.store(make_record())
        self.engine.store(make_record(summary="AcmeDB 2.5.0 release"))
        self.assertEqual(self.engine.count(), 1)
        self.assertEqual(self.engine.get("r1").summary, "AcmeDB 2.5.0 release")

    def test_search_requires_all_tokens_and_scores(self):
        self.engine.store(make_record())
        self.engine.store(make_record("r2", "unrelated note", "2026-01-02T00:00:00+00:00"))
        hits = self.engine.search("acmedb 2.4.1")
        self.assertEqual([record.record_id for record in hits], ["r1"])
        self.assertEqual(self.engine.search("2.4.1")[0].record_id, "r1")
        self.assertEqual(self.engine.search("missing token"), [])

    def test_search_tags_and_kind(self):
        self.engine.store(make_record())
        self.assertEqual(self.engine.search("acmedb", tags=["database"])[0].record_id, "r1")
        self.assertEqual(self.engine.search("acmedb", tags=["missing"]), [])
        self.assertEqual(self.engine.search("acmedb", kind="reasoning"), [])

    def test_recent_is_descending_and_limited(self):
        self.engine.store(make_record("r1", "first", "2026-01-01T00:00:00+00:00"))
        self.engine.store(make_record("r2", "second", "2026-01-02T00:00:00+00:00"))
        self.engine.store(make_record("r3", "third", "2026-01-03T00:00:00+00:00"))
        self.assertEqual([record.record_id for record in self.engine.recent(2)], ["r3", "r2"])
        self.assertEqual([record.record_id for record in self.engine.recent(10, kind="episode")],
                         ["r3", "r2", "r1"])

    def test_delete(self):
        self.engine.store(make_record())
        self.assertTrue(self.engine.delete("r1"))
        self.assertFalse(self.engine.delete("r1"))
        self.assertIsNone(self.engine.get("r1"))

    def test_file_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "memory.sqlite3"
            with SQLiteMemoryEngine(path) as engine:
                engine.store(make_record())
            with SQLiteMemoryEngine(path) as reopened:
                self.assertEqual(reopened.get("r1").summary, "AcmeDB 2.4.1 release")


class MemoryServiceTests(unittest.TestCase):
    def test_remember_snapshot_stores_episode_and_reasoning(self):
        engine = SQLiteMemoryEngine(":memory:")
        service = MemoryService(engine)
        snapshot = {
            "task": {
                "task_id": "task-1",
                "user_input": "AcmeDB 2.4.1 的版本是否可验证？",
                "task_type": "research",
                "reasoning_mode": "verification",
            },
            "state": {"stop_reason": "COMPLETED", "progress_estimate": 1.0},
            "rounds": [{"summary": "checked release page"}],
            "decisions": [],
            "verification": {"attempted": True, "status": "verified"},
            "final_reason": "confirmed AcmeDB 2.4.1",
        }
        records = service.remember_snapshot("session-1", snapshot)
        self.assertEqual([record.kind for record in records], ["episode", "reasoning"])
        self.assertEqual(engine.count(), 2)
        self.assertEqual(service.search("AcmeDB 2.4.1")[0].record_id, "session-1")
        reasoning = service.recent(10, kind="reasoning")
        self.assertEqual(len(reasoning), 1)
        self.assertIn("rounds=1", reasoning[0].summary)
        engine.close()

    def test_semantic_record_helper(self):
        engine = SQLiteMemoryEngine(":memory:")
        service = MemoryService(engine)
        record = service.remember_semantic(
            "fact-1",
            "task-1",
            "AcmeDB 2.4.1 is the latest release",
            payload={"version": "2.4.1"},
            tags=["database"],
        )
        self.assertEqual(record.kind, "semantic")
        self.assertEqual(service.search("latest release")[0].record_id, "fact-1")
        engine.close()


class GovernorMemoryTests(unittest.TestCase):
    def test_session_persists_episode_and_reasoning(self):
        engine = SQLiteMemoryEngine(":memory:")
        governor = Governor(memory=engine)
        session = governor.start_task("法国的首都是哪里？")
        records = session.persist_memory()
        self.assertEqual(len(records), 2)
        self.assertEqual(engine.count(), 2)
        hit = session.recall("法国")
        self.assertTrue(hit)
        self.assertEqual(hit[0].kind, "episode")
        engine.close()

    def test_null_memory_is_safe(self):
        governor = Governor()
        session = governor.start_task("法国的首都是哪里？")
        records = session.persist_memory()
        self.assertEqual(len(records), 2)
        self.assertEqual(session.recall("法国"), [])


class SessionRecordTests(unittest.TestCase):
    def test_summary_falls_back_to_user_input(self):
        record = record_from_session(
            "s1",
            {
                "task": {"task_id": "t1", "user_input": "what is the capital?", "task_type": "qa"},
                "state": {},
                "final_reason": None,
            },
        )
        self.assertEqual(record.summary, "what is the capital?")
        self.assertIn("episode", record.tags)
        self.assertEqual(record.kind, "episode")


class SidecarMemoryTests(unittest.TestCase):
    def test_sidecar_memory_ops_round_trip(self):
        engine = SQLiteMemoryEngine(":memory:")
        sidecar = Sidecar(memory=engine)
        started = sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "法国的首都是哪里？"}
        )
        self.assertTrue(started["ok"])
        persisted = sidecar.handle({"id": 2, "op": "memory_persist", "key": "k1"})
        self.assertTrue(persisted["ok"])
        self.assertEqual(len(persisted["result"]["records"]), 2)
        searched = sidecar.handle(
            {"id": 3, "op": "memory_search", "query": "法国", "limit": 5}
        )
        self.assertTrue(searched["ok"])
        self.assertGreaterEqual(len(searched["result"]["records"]), 1)
        recent = sidecar.handle({"id": 4, "op": "memory_recent", "limit": 5})
        self.assertEqual(len(recent["result"]["records"]), 2)
        engine.close()


if __name__ == "__main__":
    unittest.main()
