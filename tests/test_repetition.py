import unittest

from dsh_neuron.repetition import (
    ReasoningRound,
    RepetitionClass,
    RepetitionDetector,
    summarize_round,
    text_similarity,
)


class RepetitionTests(unittest.TestCase):
    def setUp(self):
        self.detector = RepetitionDetector(
            similarity_threshold=0.85, no_progress_threshold=2, summary_max_chars=80
        )

    def test_identical_similarity(self):
        self.assertEqual(text_similarity("hello world foo", "hello world foo"), 1.0)
        self.assertGreater(text_similarity("巴黎是法国的首都", "法国的首都是巴黎"), 0.5)

    def test_first_round_with_new_info(self):
        verdict = self.detector.observe("第一轮：给出答案。", new_facts=["事实A"])
        self.assertEqual(verdict.classification, RepetitionClass.NEW_INFORMATION)
        self.assertTrue(verdict.effective_progress)
        self.assertEqual(verdict.consecutive_no_progress, 0)

    def test_reworded_no_info_is_invalid(self):
        self.detector.observe("巴黎是法国的首都。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        verdict = self.detector.observe("法国的首都是巴黎。", conclusion="巴黎")
        self.assertGreaterEqual(verdict.similarity_to_previous, 0.85)
        self.assertEqual(verdict.classification, RepetitionClass.INVALID_REPETITION)
        self.assertEqual(verdict.consecutive_no_progress, 1)
        self.assertFalse(verdict.effective_progress)

    def test_consecutive_invalid_streak(self):
        self.detector.observe("巴黎是法国的首都。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        first = self.detector.observe("法国的首都是巴黎。", conclusion="巴黎")
        second = self.detector.observe("法国的首都是巴黎。", conclusion="巴黎")
        self.assertEqual(first.consecutive_no_progress, 1)
        self.assertEqual(second.consecutive_no_progress, 2)
        self.assertEqual(self.detector.consecutive_invalid_repetitions, 2)

    def test_new_evidence_prevents_invalid_repetition(self):
        self.detector.observe("巴黎是法国的首都。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        verdict = self.detector.observe(
            "法国的首都是巴黎。", conclusion="巴黎", new_evidence=["官方资料确认"]
        )
        self.assertEqual(verdict.classification, RepetitionClass.NEW_INFORMATION)
        self.assertTrue(verdict.has_new_information)
        self.assertEqual(verdict.consecutive_no_progress, 0)

    def test_effective_recheck_not_invalid(self):
        self.detector.observe("巴黎是法国的首都。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        verdict = self.detector.observe(
            "法国的首都是巴黎。", conclusion="巴黎", purpose="recheck", verification_added=True
        )
        self.assertEqual(verdict.classification, RepetitionClass.EFFECTIVE_RECHECK)
        self.assertEqual(verdict.consecutive_no_progress, 0)

    def test_cross_validation_with_new_evidence_is_effective_recheck(self):
        self.detector.observe("假设成立。", conclusion="X")
        verdict = self.detector.observe(
            "假设成立。", conclusion="X", purpose="cross_validate",
            verification_added=True, new_evidence=["独立来源确认"]
        )
        self.assertEqual(verdict.classification, RepetitionClass.EFFECTIVE_RECHECK)
        self.assertTrue(verdict.effective_progress)

    def test_conclusion_changed_is_necessary_iteration(self):
        self.detector.observe("初步结论是 A。", conclusion="A", new_facts=["证据1"])
        verdict = self.detector.observe(
            "根据新证据，结论改为 B。", conclusion="B", conclusion_changed=True
        )
        self.assertEqual(verdict.classification, RepetitionClass.NECESSARY_ITERATION)
        self.assertTrue(verdict.effective_progress)

    def test_dissimilar_no_signal_is_inconclusive_not_invalid(self):
        self.detector.observe("讨论数据库索引的 B-tree 结构。", conclusion="索引")
        verdict = self.detector.observe(
            "另一段完全不同的内容：烹饪食谱与食材比例。", conclusion="烹饪"
        )
        self.assertEqual(verdict.classification, RepetitionClass.INCONCLUSIVE)
        self.assertEqual(verdict.consecutive_no_progress, 0)

    def test_summary_is_bounded(self):
        text = "这是一个很长的句子。" * 50
        summary = summarize_round(text, max_chars=40)
        self.assertLessEqual(len(summary), 40)

    def test_history_reset(self):
        self.detector.observe("内容", new_facts=["事实"])
        self.detector.reset()
        self.assertEqual(self.detector.history, [])
        self.assertEqual(self.detector.consecutive_invalid_repetitions, 0)

    def test_observe_wrapper(self):
        verdict = self.detector.observe(
            "内容", new_facts=["事实"], conclusion="结论", conclusion_changed=True
        )
        self.assertEqual(verdict.classification, RepetitionClass.NECESSARY_ITERATION)


if __name__ == "__main__":
    unittest.main()
