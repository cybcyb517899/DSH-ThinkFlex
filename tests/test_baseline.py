import json
import tempfile
import unittest
from pathlib import Path

from dsh_neuron import AnswerQualityEvaluator
from dsh_neuron.evaluation import MetricsCollector

from experiments import baseline as experiment


class BaselineExperimentTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = experiment.build_scenarios()
        self.evaluator = AnswerQualityEvaluator()
        self.by_key = {scenario.key: scenario for scenario in self.scenarios}

    def run_scenario(self, key):
        scenario = self.by_key[key]
        return (
            experiment.run_baseline(scenario, self.evaluator),
            experiment.run_governed(scenario, self.evaluator),
        )

    def test_all_eight_scenarios_present(self):
        self.assertEqual([scenario.key for scenario in self.scenarios], list("ABCDEFGH"))

    def test_governed_outcomes_and_modes(self):
        for scenario in self.scenarios:
            governed = experiment.run_governed(scenario, self.evaluator)
            self.assertTrue(
                governed.correct_outcome,
                f"scenario {scenario.key} should meet its governed outcome; stop={governed.stop_reason}",
            )
            mode = next(note.split("=", 1)[1] for note in governed.notes if note.startswith("mode="))
            self.assertEqual(mode, scenario.expected_mode, f"scenario {scenario.key} mode")
            self.assertFalse(governed.premature_stop, f"scenario {scenario.key} premature stop")

    def test_specific_behaviours(self):
        a_base, a_gov = self.run_scenario("A")
        self.assertEqual(a_gov.model_calls, 1)
        self.assertGreater(a_base.model_calls, a_gov.model_calls)

        c_base, c_gov = self.run_scenario("C")
        self.assertEqual(c_gov.stop_reason, "NEEDS_USER_INPUT")
        self.assertFalse(c_base.correct_outcome)

        d_base, d_gov = self.run_scenario("D")
        self.assertEqual(d_gov.stop_reason, "NO_PROGRESS")
        self.assertGreater(d_base.invalid_repetitions, d_gov.invalid_repetitions)

        e_base, e_gov = self.run_scenario("E")
        self.assertTrue(e_gov.verification_succeeded)
        self.assertFalse(e_base.verification_succeeded)

        f_base, f_gov = self.run_scenario("F")
        self.assertEqual(f_gov.stop_reason, "BUDGET_EXHAUSTED")
        self.assertTrue(f_gov.budget_compliant)
        self.assertFalse(f_base.budget_compliant)

        g_base, g_gov = self.run_scenario("G")
        self.assertEqual(g_gov.stop_reason, "NEEDS_USER_INPUT")
        self.assertFalse(g_base.correct_outcome)

        h_base, h_gov = self.run_scenario("H")
        self.assertEqual(h_gov.stop_reason, "COMPLETED")
        self.assertTrue(h_gov.verification_succeeded)
        self.assertEqual(h_gov.invalid_repetitions, 0)

    def test_aggregates(self):
        base_collector = MetricsCollector()
        gov_collector = MetricsCollector()
        for scenario in self.scenarios:
            base_collector.add(experiment.run_baseline(scenario, self.evaluator))
            gov_collector.add(experiment.run_governed(scenario, self.evaluator))
        base = base_collector.aggregate()
        gov = gov_collector.aggregate()
        self.assertGreater(gov["correct_outcome_rate"], base["correct_outcome_rate"])
        self.assertGreater(gov["answer_quality"], base["answer_quality"])
        self.assertGreater(gov["budget_compliance_rate"], base["budget_compliance_rate"])
        self.assertLess(gov["repetition_rate"], base["repetition_rate"])
        self.assertLess(gov["model_call_count_total"], base["model_call_count_total"])
        self.assertLess(gov["token_consumption_total"], base["token_consumption_total"])
        self.assertEqual(gov["premature_stop_rate"], 0.0)

    def test_cli_writes_results(self):
        with tempfile.TemporaryDirectory() as directory:
            exit_code = experiment.main(["--out-dir", directory])
            self.assertEqual(exit_code, 0)
            json_path = Path(directory) / "baseline-vs-governor.json"
            markdown_path = Path(directory) / "baseline-vs-governor.md"
            self.assertTrue(json_path.exists())
            self.assertTrue(markdown_path.exists())
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["kind"], "offline-scripted-simulation")
            self.assertEqual(len(payload["scenarios"]), 8)
            self.assertIn("offline", payload["warning"].lower())
            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("Baseline vs Governor", markdown)
            self.assertIn("不是实际 LLM 调用", markdown)


if __name__ == "__main__":
    unittest.main()
