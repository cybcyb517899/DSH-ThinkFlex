import unittest

from dsh_neuron.memory import MemoryRecord, SQLiteMemoryEngine
from dsh_neuron.memory.privacy import contains_secret, redact_secrets
from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.sidecar import Sidecar


class MemoryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = SQLiteMemoryEngine(":memory:")
        self.task_store = TaskSessionStore(":memory:")
        self.sidecar = Sidecar(memory=self.engine, task_store=self.task_store)

    def tearDown(self):
        self.task_store.close()

    def test_new_task_retrieves_relevant_memory(self):
        first = self.sidecar.handle(
            {"id": 1, "op": "start", "key": "agent-a", "task": "fix session timeout bug"}
        )
        self.assertTrue(first["ok"])
        complete = self.sidecar.handle(
            {"id": 2, "op": "complete", "key": "agent-a", "completed": True}
        )
        self.assertTrue(complete["ok"])
        self.assertGreater(self.engine.count(), 0)

        second = self.sidecar.handle(
            {"id": 3, "op": "start", "key": "agent-b", "task": "fix session timeout bug"}
        )
        self.assertTrue(second["ok"])
        hints = second["result"]["memory_hints"]
        self.assertTrue(hints, "a new task should receive relevant prior experience")
        self.assertIn("session timeout", hints[0]["summary"].lower())

    def test_completed_task_persists_once(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "agent-a", "task": "count records once"}
        )
        self.sidecar.handle(
            {"id": 2, "op": "complete", "key": "agent-a", "completed": True}
        )
        first_count = self.engine.count()
        self.sidecar.handle(
            {"id": 3, "op": "complete", "key": "agent-a", "completed": True}
        )
        self.assertEqual(self.engine.count(), first_count)

    def test_secret_redaction_and_delete_clear(self):
        self.engine.store(
            MemoryRecord(
                record_id="secret-1",
                task_id="t1",
                kind="episode",
                summary="secret task api_key=sk-abcdef1234567890 password=hunter2",
                tags=["secret"],
            )
        )
        result = self.sidecar.handle(
            {
                "id": 1,
                "op": "start",
                "key": "agent-a",
                "task": "secret task",
            }
        )
        hints = result["result"]["memory_hints"]
        self.assertTrue(hints)
        joined = " ".join(hint["summary"] for hint in hints)
        self.assertNotIn("sk-abcdef1234567890", joined)
        self.assertNotIn("hunter2", joined)
        self.assertIn("[REDACTED]", joined)

        deleted = self.sidecar.handle(
            {"id": 2, "op": "memory_delete", "record_id": "secret-1"}
        )
        self.assertTrue(deleted["result"]["deleted"])
        self.assertEqual(self.engine.count(), 0)

        self.engine.store(
            MemoryRecord(
                record_id="secret-2",
                task_id="t2",
                kind="episode",
                summary="another task",
            )
        )
        cleared = self.sidecar.handle({"id": 3, "op": "memory_clear"})
        self.assertEqual(cleared["result"]["deleted"], 1)

    def test_privacy_helper(self):
        text = "api_key=sk-abcdef1234567890 and Bearer abcdefghijklmnop"
        redacted = redact_secrets(text)
        self.assertNotIn("sk-abcdef1234567890", redacted)
        self.assertNotIn("abcdefghijklmnop", redacted)
        self.assertTrue(contains_secret(text))


if __name__ == "__main__":
    unittest.main()
