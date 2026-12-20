import unittest

from dsh_neuron.evaluation import (
    AnswerQualityEvaluator,
    MetricsCollector,
    ProgressEvaluator,
    RunMetrics,
)
from dsh_neuron.models import VerificationStatus


class ProgressTests(unittest.TestCase):
    def test_subgoals(self):
        result = ProgressEvaluator().evaluate(subgoals_completed=1, subgoals_total=4)
        self.assertAlmostEqual(result.progress_estimate, 0.25)

    def test_information_gain(self):
        evaluator = ProgressEvaluator()
        first = evaluator.evaluate(0.0, new_facts=["a"])
        second = evaluator.evaluate(first.progress_estimate, new_evidence=["b"])
        self.assertGreater(first.progress_estimate, 0.0)
        self.assertGreater(second.progress_estimate, first.progress_estimate)

    def test_no_signal_does_not_move(self):
        result = ProgressEvaluator().evaluate(0.3)
        self.assertAlmostEqual(result.progress_estimate, 0.3)
        self.assertEqual(result.note, "no progress signal")

    def test_capped(self):
        result = ProgressEvaluator().evaluate(0.99, new_facts=["a", "b"], conclusion_changed=True,
                                              progress_signal=True)
        self.assertLessEqual(result.progress_estimate, 1.0)


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.evaluator = AnswerQualityEvaluator()

    def test_good_answer(self):
        report = self.evaluator.evaluate(
            "AcmeDB 最新稳定版是 2.4.1，依据官方发布页 https://example.invalid/acmedb/releases。",
            required_key_points=["2.4.1", "官方发布页"],
            has_evidence=True,
            verification_status=VerificationStatus.VERIFIED,
        )
        self.assertEqual(report.key_point_coverage, 1.0)
        self.assertTrue(report.cites_evidence)
        self.assertGreater(report.score, 0.8)

    def test_missing_key_points(self):
        report = self.evaluator.evaluate("版本是 2.5.0", required_key_points=["2.4.1"])
        self.assertEqual(report.key_point_coverage, 0.0)
        self.assertEqual(report.missing_key_points, ["2.4.1"])

    def test_fabricated_claim_penalized(self):
        clean = self.evaluator.evaluate("答案 A", required_key_points=["A"])
        fabricated = self.evaluator.evaluate(
            "答案 A", required_key_points=["A"], fabricated_claim=True
        )
        self.assertLess(fabricated.score, clean.score)

    def test_uncertainty_detected(self):
        report = self.evaluator.evaluate("这可能是正确的，尚未确认。")
        self.assertTrue(report.discloses_uncertainty)

    def test_conflicting_status_lowers_score(self):
        clean = self.evaluator.evaluate("答案 A", required_key_points=["A"])
        conflicting = self.evaluator.evaluate(
            "答案 A", required_key_points=["A"],
            verification_status=VerificationStatus.CONFLICTING,
        )
        self.assertLess(conflicting.score, clean.score)

    def test_question_keywords(self):
        report = self.evaluator.evaluate("Python 版本是 3.15", question_keywords=["python"])
        self.assertTrue(report.addresses_question)


class MetricsTests(unittest.TestCase):
    def test_empty(self):
        aggregate = MetricsCollector().aggregate()
        self.assertEqual(aggregate["scenarios"], 0)

    def test_aggregate(self):
        collector = MetricsCollector()
        collector.add(RunMetrics(
            task_id="a", completed=True, correct_outcome=True, quality_score=0.8,
            model_calls=2, output_tokens=100, tool_calls=1, latency_seconds=1.0,
            invalid_repetitions=1, reasoning_rounds=4, stop_reason="COMPLETED",
            premature_stop=False, verification_attempted=True, verification_succeeded=True,
            budget_compliant=True,
        ))
        collector.add(RunMetrics(
            task_id="b", completed=False, correct_outcome=False, quality_score=0.4,
            model_calls=4, output_tokens=300, tool_calls=0, latency_seconds=3.0,
            invalid_repetitions=0, reasoning_rounds=2, stop_reason="BUDGET_EXHAUSTED",
            premature_stop=False, verification_attempted=False, verification_succeeded=False,
            budget_compliant=False,
        ))
        aggregate = collector.aggregate()
        self.assertEqual(aggregate["scenarios"], 2)
        self.assertAlmostEqual(aggregate["answer_quality"], 0.6)
        self.assertAlmostEqual(aggregate["task_completion_rate"], 0.5)
        self.assertAlmostEqual(aggregate["correct_outcome_rate"], 0.5)
        self.assertEqual(aggregate["token_consumption_total"], 400)
        self.assertAlmostEqual(aggregate["token_consumption_mean"], 200)
        self.assertEqual(aggregate["model_call_count_total"], 6)
        self.assertAlmostEqual(aggregate["model_call_count_mean"], 3)
        self.assertEqual(aggregate["tool_call_count_total"], 1)
        self.assertAlmostEqual(aggregate["tool_call_count_mean"], 0.5)
        self.assertAlmostEqual(aggregate["average_latency_seconds"], 2.0)
        self.assertAlmostEqual(aggregate["repetition_rate"], 1 / 6)
        self.assertAlmostEqual(aggregate["premature_stop_rate"], 0.0)
        self.assertAlmostEqual(aggregate["verification_success_rate"], 1.0)
        self.assertAlmostEqual(aggregate["budget_compliance_rate"], 0.5)
        self.assertEqual(aggregate["stop_reasons"], {"COMPLETED": 1, "BUDGET_EXHAUSTED": 1})


if __name__ == "__main__":
    unittest.main()
