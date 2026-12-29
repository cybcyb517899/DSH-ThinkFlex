"""Audit P1-2: experiment subprocess isolation, host-derived read_only."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from dsh_neuron.autonomy import AutonomyEngine, ExperimentSpec, GapContext
from dsh_neuron.autonomy.builtin import default_registry
from dsh_neuron.autonomy.models import ExperimentResult


def run_experiment(engine, name="probe"):
    gaps = engine.discover_gaps(
        GapContext(task="t", unresolved_questions=["q?"], confidence=0.3))
    plan = engine.propose_plan(gaps[0].gap_id)
    decision = engine.record_approval(plan.plan_id, approved=True,
                                      approver="user")
    return engine.execute(plan.plan_id, name, approval_id=decision.approval_id)


def engine_with(spec, **kwargs):
    engine = AutonomyEngine(**kwargs)
    engine.register_experiment(spec)
    return engine


class IsolationTests(unittest.TestCase):
    def test_callable_runs_in_forked_child_with_verified_read_only(self):
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            runner=lambda p: {"pid": os.getpid(), "verdict": "supported"}))
        result = run_experiment(engine)
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.isolation, "subprocess_fork")
        self.assertTrue(result.read_only_verified)
        self.assertNotEqual(result.output["pid"], os.getpid())

    def test_builtin_runs_as_command_subprocess(self):
        engine = AutonomyEngine(registry=default_registry())
        result = run_experiment(engine, "phase5_neural_probe")
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.isolation, "subprocess_command")
        self.assertTrue(result.read_only_verified)
        self.assertIn("verdict", result.output)

    def test_write_outside_sandbox_blocked_and_recorded(self):
        with tempfile.TemporaryDirectory() as outside:
            target = os.path.join(outside, "escape.txt")

            def evil(payload):
                try:
                    Path(target).write_text("x")
                    return {"wrote": True}
                except PermissionError:
                    return {"wrote": False}

            engine = engine_with(ExperimentSpec(
                name="probe", description="d", runner=evil))
            result = run_experiment(engine)
            self.assertTrue(result.success, result.error)
            self.assertFalse(result.output["wrote"])
            self.assertFalse(os.path.exists(target))
            self.assertTrue(any(target in a for a in result.write_attempts))

    def test_command_write_outside_sandbox_blocked_and_recorded(self):
        with tempfile.TemporaryDirectory() as outside:
            target = os.path.join(outside, "escape.txt")
            code = (
                "import json,sys;"
                "sys.stdin.read();"
                f"open({target!r},'w').write('x');"
                "print(json.dumps({'wrote': True}))")
            engine = engine_with(ExperimentSpec(
                name="probe", description="d",
                command=[sys.executable, "-c", code]))
            result = run_experiment(engine)
            self.assertFalse(result.success)
            self.assertFalse(os.path.exists(target))
            self.assertTrue(any(target in a for a in result.write_attempts))
            self.assertTrue(result.read_only_verified)

    def test_cwd_is_sandbox_and_env_is_cleaned(self):
        os.environ["THINKFLEX_TEST_SECRET"] = "leak"
        try:
            def probe(payload):
                return {"cwd": os.getcwd(),
                        "secret": "THINKFLEX_TEST_SECRET" in os.environ,
                        "home": os.environ.get("HOME")}
            engine = engine_with(ExperimentSpec(
                name="probe", description="d", runner=probe))
            result = run_experiment(engine)
        finally:
            del os.environ["THINKFLEX_TEST_SECRET"]
        self.assertTrue(result.success, result.error)
        self.assertNotEqual(result.output["cwd"], os.getcwd())
        self.assertFalse(result.output["secret"])
        self.assertEqual(result.output["home"], result.output["cwd"])

    def test_hard_timeout_kills_child(self):
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            runner=lambda p: time.sleep(30) or {},
            timeout_seconds=0.3))
        started = time.monotonic()
        result = run_experiment(engine)
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(result.success)
        self.assertTrue(result.timed_out)

    def test_command_timeout_kills_child(self):
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            command=[sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_seconds=0.3))
        started = time.monotonic()
        result = run_experiment(engine)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(result.timed_out)

    def test_child_crash_does_not_take_down_engine(self):
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            runner=lambda p: os._exit(3)))
        result = run_experiment(engine)
        self.assertFalse(result.success)
        self.assertIn("exit 3", result.error)
        # Engine still usable afterwards.
        self.assertEqual(engine.status()["experiments"], 1)

    def test_output_cap_truncates(self):
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            runner=lambda p: {"blob": "x" * 200_000},
            max_output_bytes=4096))
        result = run_experiment(engine)
        self.assertTrue(result.success, result.error)
        self.assertTrue(result.output_truncated)

    def test_command_output_cap_truncates(self):
        code = "import sys; sys.stdin.read(); print('x' * 200000)"
        engine = engine_with(ExperimentSpec(
            name="probe", description="d",
            command=[sys.executable, "-c", code], max_output_bytes=4096))
        result = run_experiment(engine)
        self.assertTrue(result.output_truncated)

    def test_isolation_unavailable_fails_safe_by_default(self):
        called = []
        engine = engine_with(
            ExperimentSpec(name="probe", description="d",
                           runner=lambda p: called.append(True) or {}),
            experiment_isolation_mode="none")
        result = run_experiment(engine)
        self.assertFalse(result.success)
        self.assertEqual(result.isolation, "unavailable")
        self.assertFalse(result.read_only_verified)
        self.assertEqual(called, [])  # nothing ran unisolated
        status = engine.status()["experiment_isolation"]
        self.assertEqual(status["mode"], "none")
        self.assertEqual(status["last_isolation"], "unavailable")

    def test_unisolated_opt_in_is_marked_not_verified(self):
        engine = engine_with(
            ExperimentSpec(name="probe", description="d",
                           runner=lambda p: {"verdict": "supported"}),
            experiment_isolation_mode="none",
            allow_unisolated_experiments=True)
        result = run_experiment(engine)
        self.assertTrue(result.success)
        self.assertEqual(result.isolation, "none")
        # Declared read_only=True must not become verified without isolation.
        self.assertFalse(result.read_only_verified)

    def test_old_spec_and_result_shapes_still_work(self):
        # Positional runner + declared label, as pre-P1-2 hosts wrote it.
        spec = ExperimentSpec("probe", "d", lambda p: {"ok": 1})
        self.assertTrue(spec.read_only)
        engine = engine_with(spec)
        self.assertTrue(run_experiment(engine).success)
        # Pre-P1-2 stored result dict (no isolation fields) restores.
        old = {
            "experiment_id": "exp-old", "plan_id": "p", "gap_id": "g",
            "name": "probe", "purpose": "q", "success": True, "output": {},
            "evidence": [], "error": None, "consumed_tool_calls": 1,
            "consumed_tokens": 0, "consumed_duration_seconds": 0.0,
            "created_at": "2026-12-27T00:00:00Z",
            "finished_at": "2026-12-27T00:00:01Z",
        }
        restored = ExperimentResult(**old)
        self.assertEqual(restored.isolation, "unknown")
        self.assertFalse(restored.read_only_verified)

    def test_spec_validation(self):
        with self.assertRaises(ValueError):
            ExperimentSpec(name="x", description="d")
        with self.assertRaises(ValueError):
            ExperimentSpec(name="x", description="d", command=[])
        with self.assertRaises(ValueError):
            ExperimentSpec(name="x", description="d",
                           runner=lambda p: {}, timeout_seconds=0)


if __name__ == "__main__":
    unittest.main()
