import unittest

from dsh_neuron.confidence import ConfidenceEvaluator, EvidenceItem
from dsh_neuron.models import VerificationStatus


class ConfidenceTests(unittest.TestCase):
    def setUp(self):
        self.evaluator = ConfidenceEvaluator()

    def strong_evidence(self, count=3, reliability=1.0):
        return [
            EvidenceItem(source=f"source-{index}", claim=f"claim-{index}", reliability=reliability, independent=True)
            for index in range(count)
        ]

    def test_no_evidence(self):
        assessment = self.evaluator.evaluate([])
        self.assertEqual(assessment.evidence_coverage, 0.0)
        self.assertEqual(assessment.verification_status, VerificationStatus.UNVERIFIED)
        self.assertLess(assessment.confidence_estimate, 0.2)

    def test_all_verified(self):
        assessment = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=2, verified_key_steps=2,
            required_verification=True,
        )
        self.assertEqual(assessment.evidence_coverage, 1.0)
        self.assertAlmostEqual(assessment.confidence_estimate, 1.0)
        self.assertEqual(assessment.verification_status, VerificationStatus.VERIFIED)

    def test_self_confidence_does_not_change_objective(self):
        without = self.evaluator.evaluate([])
        with_self = self.evaluator.evaluate([], model_self_confidence=1.0)
        self.assertEqual(without.confidence_estimate, with_self.confidence_estimate)
        self.assertEqual(with_self.model_self_confidence, 1.0)

    def test_conflicting_evidence(self):
        assessment = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=2, verified_key_steps=2, conflicts=1
        )
        self.assertEqual(assessment.verification_status, VerificationStatus.CONFLICTING)
        self.assertLess(assessment.confidence_estimate, 1.0)

    def test_external_info_needed(self):
        assessment = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=1, verified_key_steps=1,
            external_info_needed=True
        )
        self.assertEqual(assessment.verification_status, VerificationStatus.NEEDS_EXTERNAL_INFO)
        self.assertLess(assessment.confidence_estimate, 0.9)

    def test_partially_verified(self):
        assessment = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=4, verified_key_steps=2
        )
        self.assertEqual(assessment.verification_status, VerificationStatus.PARTIALLY_VERIFIED)
        self.assertEqual(assessment.verified_fraction, 0.5)

    def test_required_verification_needs_coverage(self):
        assessment = self.evaluator.evaluate(
            [EvidenceItem("s", "c", reliability=0.4)],
            total_key_steps=1, verified_key_steps=1, required_verification=True,
        )
        self.assertEqual(assessment.verification_status, VerificationStatus.PARTIALLY_VERIFIED)

    def test_duplicate_sources_count_once(self):
        evidence = [
            EvidenceItem("same", "a", reliability=1.0, independent=True),
            EvidenceItem("same", "b", reliability=1.0, independent=True),
        ]
        assessment = self.evaluator.evaluate(evidence)
        self.assertAlmostEqual(assessment.evidence_coverage, 1 / 3)

    def test_non_independent_evidence_discounted(self):
        evidence = [
            EvidenceItem("same", "a", reliability=1.0, independent=True),
            EvidenceItem("same-2", "b", reliability=1.0, independent=False),
        ]
        assessment = self.evaluator.evaluate(evidence)
        self.assertAlmostEqual(assessment.evidence_coverage, (1.0 + 0.3) / 3)

    def test_unresolved_assumptions_penalize(self):
        clean = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=1, verified_key_steps=1
        )
        assumed = self.evaluator.evaluate(
            self.strong_evidence(), total_key_steps=1, verified_key_steps=1,
            unresolved_assumptions=["假设输入非空"]
        )
        self.assertLess(assumed.confidence_estimate, clean.confidence_estimate)

    def test_unresolved_questions_preserved(self):
        assessment = self.evaluator.evaluate(
            [], unresolved_questions=["缺少 X", "  "]
        )
        self.assertEqual(assessment.unresolved_questions, ["缺少 X"])

    def test_mapping_evidence_accepted(self):
        assessment = self.evaluator.evaluate(
            [{"source": "s", "claim": "c", "reliability": 0.9}]
        )
        self.assertGreater(assessment.evidence_coverage, 0)

    def test_invalid_evidence_type(self):
        with self.assertRaises(TypeError):
            self.evaluator.evaluate([123])


if __name__ == "__main__":
    unittest.main()
