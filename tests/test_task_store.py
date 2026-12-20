"""Cross-restart task-session persistence tests."""
from __future__ import annotations

import os
import tempfile
import unittest

from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.sidecar import Sidecar


class TaskSessionPersistenceTest(unittest.TestCase):
    def test_resume_restores_budget_state_and_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "tasks.sqlite3")
            key = "agent-restart-test"
            first = Sidecar(task_store=TaskSessionStore(path))
            started = first.handle({
                "id": 1,
                "op": "start",
                "key": key,
                "task": "检查这个系统的缓存策略。",
                "user_limits": {"max_output_tokens": 200},
            })
            self.assertTrue(started["ok"], started)
            session_id = started["result"]["session"]["session_id"]

            recorded = first.handle({
                "id": 2,
                "op": "record",
                "key": key,
                "kind": "model_call",
                "tokens": 25,
            })
            self.assertTrue(recorded["ok"], recorded)
            evidence = first.handle({
                "id": 3,
                "op": "evidence",
                "key": key,
                "items": [{
                    "source": "tool.read_file",
                    "claim": "cap policy is 10",
                    "reliability": 0.7,
                }],
            })
            self.assertTrue(evidence["ok"], evidence)

            second = Sidecar(task_store=TaskSessionStore(path))
            resumed = second.handle({"id": 4, "op": "resume", "key": key})
            self.assertTrue(resumed["ok"], resumed)
            session = resumed["result"]["session"]
            self.assertEqual(session["session_id"], session_id)
            self.assertEqual(session["budget"]["consumed_tokens"], 25)
            self.assertEqual(len(session["evidence"]), 1)
            self.assertTrue(resumed["result"]["resumed"])
            first.task_store.close()
            second.task_store.close()

    def test_new_task_replaces_the_persisted_active_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "tasks.sqlite3")
            key = "agent-new-task-test"
            sidecar = Sidecar(task_store=TaskSessionStore(path))
            first = sidecar.handle({
                "id": 1,
                "op": "start",
                "key": key,
                "task": "解释一下旧任务。",
            })
            first_id = first["result"]["session"]["session_id"]
            second = sidecar.handle({
                "id": 2,
                "op": "start",
                "key": key,
                "task": "解释一下新任务。",
            })
            second_id = second["result"]["session"]["session_id"]
            self.assertNotEqual(first_id, second_id)
            resumed = sidecar.handle({"id": 3, "op": "resume", "key": key})
            self.assertEqual(resumed["result"]["session"]["session_id"], second_id)
            sidecar.task_store.close()


if __name__ == "__main__":
    unittest.main()
