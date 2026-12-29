"""Autonomy state must survive a sidecar restart (audit P0-2)."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from dsh_neuron.autonomy import (
    AutonomyBudget,
    AutonomyEngine,
    ExperimentRegistry,
    ExperimentSpec,
    GapContext,
)
from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.sidecar import Sidecar


def make_engine(db_path, budget=None):
    registry = ExperimentRegistry(
        [
            ExperimentSpec(
                name="probe",
                description="test probe",
                runner=lambda payload: {
                    "verdict": "supported",
                    "evidence": ["probe evidence"],
                },
                tool_calls=1,
                tokens=10,
                duration_seconds=1.0,
            )
        ]
    )
    return AutonomyEngine(
        budget=budget
        or AutonomyBudget(
            max_experiments=2,
            max_tool_calls=3,
            max_tokens=100,
            max_duration_seconds=10.0,
        ),
        registry=registry,
        db_path=db_path,
    )


def discover_and_plan(engine, task="Does the hypothesis hold?"):
    gaps = engine.discover_gaps(
        GapContext(
            task=task,
            unresolved_questions=["Does the hypothesis hold?"],
            confidence=0.4,
            evidence_coverage=0.4,
        )
    )
    return gaps, engine.propose_plan(gaps[0].gap_id)


class AutonomyPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_unfinished_plan_survives_restart(self):
        first = make_engine(self.db_path)
        gaps, plan = discover_and_plan(first)
        self.assertTrue(first.status()["persistent"])

        second = make_engine(self.db_path)
        status = second.status()
        self.assertEqual(status["gaps"], len(gaps))
        self.assertEqual(status["plans"], 1)
        self.assertEqual(status["awaiting_approval"], 1)
        self.assertEqual(second.plans[plan.plan_id].status, "proposed")
        self.assertEqual(second.gaps[gaps[0].gap_id].status, "planned")
        self.assertGreaterEqual(status["audit_entries"], 2)

    def test_full_loop_and_budget_survive_restart(self):
        first = make_engine(self.db_path)
        gaps, plan = discover_and_plan(first)
        approval = first.record_approval(
            plan.plan_id, approved=True, approver="user", reason="go"
        )
        result = first.execute(
            plan.plan_id, "probe", approval_id=approval.approval_id
        )
        evaluation = first.evaluate(result.experiment_id)

        second = make_engine(self.db_path)
        status = second.status()
        self.assertEqual(status["experiments"], 1)
        self.assertEqual(status["evaluations"], 1)
        self.assertEqual(second.plans[plan.plan_id].status, "evaluated")
        self.assertEqual(
            second.approvals[approval.approval_id].approver, "user"
        )
        self.assertEqual(
            second.results[result.experiment_id].evidence, ["probe evidence"]
        )
        self.assertEqual(
            second.evaluations[evaluation.evaluation_id].outcome,
            evaluation.outcome,
        )
        # Consumed budget counters are restored, not refilled.
        self.assertEqual(second.budget.consumed_experiments, 1)
        self.assertEqual(second.budget.consumed_tokens, 10)

    def test_corrupt_rows_do_not_crash_restore(self):
        first = make_engine(self.db_path)
        gaps, plan = discover_and_plan(first)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO autonomy_state VALUES ('gap', 'broken', 'not json', 'x')"
        )
        conn.execute(
            "INSERT INTO autonomy_state VALUES ('plan', 'broken2', '[1,2]', 'x')"
        )
        conn.execute(
            "INSERT INTO autonomy_state VALUES ('gap', 'broken3', '{\"nope\": 1}', 'x')"
        )
        conn.execute("INSERT INTO autonomy_audit (payload, created_at) VALUES ('junk', 'x')")
        conn.commit()
        conn.close()

        second = make_engine(self.db_path)
        self.assertIn(plan.plan_id, second.plans)
        self.assertIn(gaps[0].gap_id, second.gaps)
        self.assertNotIn("broken", second.gaps)

    def test_unwritable_path_falls_back_to_memory(self):
        # A directory as the db path forces the store open to fail.
        engine = make_engine(self.tmp.name)
        self.assertIsNotNone(engine.persistence_error)
        gaps, plan = discover_and_plan(engine)
        self.assertEqual(engine.status()["plans"], 1)

    def test_concurrent_writers_do_not_lose_state(self):
        engines = [make_engine(self.db_path) for _ in range(4)]

        def work(index):
            discover_and_plan(engines[index], task=f"task number {index}?")

        threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        restored = make_engine(self.db_path)
        self.assertEqual(restored.status()["plans"], 4)
        self.assertGreaterEqual(restored.status()["audit_entries"], 8)

    def test_state_survives_across_processes(self):
        writer = (
            "import sys;"
            "from dsh_neuron.autonomy import AutonomyEngine, GapContext;"
            "e = AutonomyEngine(db_path=sys.argv[1]);"
            "g = e.discover_gaps(GapContext(task='t?',"
            " unresolved_questions=['q?'], confidence=0.4,"
            " evidence_coverage=0.4));"
            "e.propose_plan(g[0].gap_id)"
        )
        reader = (
            "import json, sys;"
            "from dsh_neuron.autonomy import AutonomyEngine;"
            "e = AutonomyEngine(db_path=sys.argv[1]);"
            "print(json.dumps({'plans': e.status()['plans'],"
            " 'awaiting': e.status()['awaiting_approval']}))"
        )
        subprocess.run(
            [sys.executable, "-c", writer, self.db_path], check=True,
            capture_output=True, text=True,
        )
        out = subprocess.run(
            [sys.executable, "-c", reader, self.db_path], check=True,
            capture_output=True, text=True,
        )
        self.assertEqual(json.loads(out.stdout), {"plans": 1, "awaiting": 1})

    def test_sidecar_defaults_to_memory_database(self):
        memory = SQLiteMemoryEngine(self.db_path)
        first = Sidecar(memory=memory)
        response = first.handle(
            {
                "op": "autonomy_discover",
                "task": "check the thing",
                "unresolved_questions": ["is it true?"],
                "confidence": 0.4,
                "evidence_coverage": 0.4,
            }
        )
        self.assertTrue(response["ok"], response)
        gap_id = response["result"]["gaps"][0]["gap_id"]
        response = first.handle({"op": "autonomy_plan", "gap_id": gap_id})
        self.assertTrue(response["ok"], response)

        # A fresh sidecar on the same memory file sees the unfinished plan
        # without any autonomy tool having been called on it.
        second = Sidecar(memory=SQLiteMemoryEngine(self.db_path))
        status = second.handle({"op": "autonomy_status"})["result"]
        self.assertTrue(status["persistent"])
        self.assertEqual(status["plans"], 1)
        self.assertEqual(status["awaiting_approval"], 1)


if __name__ == "__main__":
    unittest.main()
