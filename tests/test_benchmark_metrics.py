import unittest

from dsh_neuron.evaluation.benchmark import (
    aggregate_by_profile,
    repetition_from_tool_calls,
    run_metrics_from_result,
    tool_call_details_from_events,
    verification_from_snapshot,
)


class RepetitionTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(repetition_from_tool_calls([]), (0, 0))

    def test_duplicate_name_and_arguments(self):
        calls = [
            {"name": "read_file", "arguments": {"path": "a"}},
            {"name": "read_file", "arguments": {"path": "a"}},
            {"name": "read_file", "arguments": {"path": "b"}},
        ]
        self.assertEqual(repetition_from_tool_calls(calls), (1, 3))

    def test_same_name_different_arguments_is_not_repeated(self):
        calls = [
            {"name": "read_file", "arguments": {"path": "a"}},
            {"name": "read_file", "arguments": {"path": "b"}},
        ]
        self.assertEqual(repetition_from_tool_calls(calls), (0, 2))


class VerificationTests(unittest.TestCase):
    def test_no_snapshot(self):
        self.assertEqual(verification_from_snapshot(None), (False, False))

    def test_attempted_but_unverified_status(self):
        snapshot = {
            "verification": {
                "attempted": True,
                "total_key_steps": 2,
                "verified_key_steps": 2,
                "conflicts": 0,
                "status": "unverified",
            }
        }
        self.assertEqual(verification_from_snapshot(snapshot), (True, False))

    def test_verified_status(self):
        snapshot = {
            "verification": {
                "attempted": True,
                "total_key_steps": 2,
                "verified_key_steps": 2,
                "conflicts": 0,
                "status": "verified",
            }
        }
        self.assertEqual(verification_from_snapshot(snapshot), (True, True))

    def test_missing_status_uses_counts(self):
        snapshot = {
            "verification": {
                "attempted": True,
                "total_key_steps": 1,
                "verified_key_steps": 1,
                "conflicts": 0,
            }
        }
        self.assertEqual(verification_from_snapshot(snapshot), (True, True))


class RunMetricTests(unittest.TestCase):
    def test_budget_exhausted_is_flagged(self):
        result = {
            "scenario": "F",
            "profile": "governor",
            "final_text": "",
            "budget_exhausted": True,
            "auto_score": 1,
            "successful_model_calls": 5,
            "usage": {"totalTokens": 1000},
            "all_tool_names": ["neuron_start", "neuron_round"],
            "elapsed_seconds": 12.5,
            "tool_call_details": [
                {"name": "neuron_start", "arguments": {"task": "x"}},
            ],
        }
        metrics = run_metrics_from_result(result)
        self.assertFalse(metrics.completed)
        self.assertTrue(metrics.premature_stop)
        self.assertEqual(metrics.stop_reason, "BUDGET_EXHAUSTED")
        self.assertEqual(metrics.task_id, "F:governor")
        self.assertEqual(metrics.model_calls, 5)
        self.assertEqual(metrics.tool_calls, 2)
        self.assertEqual(metrics.output_tokens, 1000)
        self.assertEqual(metrics.latency_seconds, 12.5)

    def test_aggregate_by_profile(self):
        runs = [
            {
                "scenario": "A", "profile": "baseline", "final_text": "x",
                "auto_score": 1, "successful_model_calls": 1,
                "usage": {"totalTokens": 10}, "all_tool_names": [],
                "elapsed_seconds": 1.0, "tool_call_details": [],
            },
            {
                "scenario": "A", "profile": "governor", "final_text": "x",
                "auto_score": 1, "successful_model_calls": 2,
                "usage": {"totalTokens": 20},
                "all_tool_names": ["neuron_start"],
                "elapsed_seconds": 2.0,
                "tool_call_details": [{"name": "neuron_start", "arguments": {}}],
            },
        ]
        aggregates = aggregate_by_profile(runs)
        self.assertEqual(set(aggregates), {"baseline", "governor"})
        self.assertEqual(aggregates["baseline"]["token_consumption_total"], 10)
        self.assertEqual(aggregates["governor"]["token_consumption_total"], 20)
        self.assertAlmostEqual(aggregates["governor"]["task_completion_rate"], 1.0)


class ToolEventTests(unittest.TestCase):
    def test_extracts_tool_call_details(self):
        events = [
            {"type": "tool_call", "tool": "neuron_start", "input": {"task": "x"}},
            {"type": "status", "phase": "step_start"},
        ]
        self.assertEqual(
            tool_call_details_from_events(events),
            [{"name": "neuron_start", "arguments": {"task": "x"}}],
        )


if __name__ == "__main__":
    unittest.main()
