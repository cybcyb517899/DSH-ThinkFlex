import unittest

from dsh_neuron.complexity import ComplexityEstimator
from dsh_neuron.models import ReasoningMode, TaskType
from dsh_neuron.task_classifier import TaskClassifier


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.classifier = TaskClassifier(ComplexityEstimator())

    def classify(self, text, hints=None):
        return self.classifier.classify(text, hints)

    def test_simple_qa(self):
        result = self.classify("法国的首都是哪里？")
        self.assertEqual(result.task_type, TaskType.SIMPLE_QA)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.FAST)
        self.assertFalse(result.required_verification)
        self.assertLess(result.estimated_complexity, 0.35)

    def test_coding(self):
        result = self.classify("写一个 Python 函数，用单元测试检查这个 bug 是否修复。")
        self.assertEqual(result.task_type, TaskType.CODING)
        self.assertIn(result.recommended_reasoning_mode, {ReasoningMode.STANDARD, ReasoningMode.VERIFICATION})

    def test_math(self):
        result = self.classify("计算 12 * 34 + 56，并说明结果。")
        self.assertEqual(result.task_type, TaskType.MATH_CALCULATION)

    def test_information_extraction(self):
        result = self.classify("从下面这段文字中提取所有日期字段，整理成表格。")
        self.assertEqual(result.task_type, TaskType.INFORMATION_EXTRACTION)

    def test_multi_step_planning(self):
        result = self.classify("制定一个三步实施计划：首先评估现状，然后拆分阶段，最后给出里程碑。")
        self.assertEqual(result.task_type, TaskType.MULTI_STEP_PLANNING)
        self.assertIn(result.recommended_reasoning_mode, {ReasoningMode.DEEP, ReasoningMode.VERIFICATION})

    def test_research(self):
        result = self.classify("调研最新的分布式事务研究文献，总结现状并给出引用来源。")
        self.assertEqual(result.task_type, TaskType.RESEARCH)
        self.assertTrue(result.required_verification)

    def test_missing_information(self):
        result = self.classify("我没有提供 API 文档，请列出这个 API 的所有参数。")
        self.assertTrue(result.missing_information)
        self.assertEqual(result.task_type, TaskType.HIGH_UNCERTAINTY)
        self.assertIsNotNone(result.clarification_question)
        self.assertGreaterEqual(result.uncertainty, 0.8)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.VERIFICATION)

    def test_verification_demand(self):
        result = self.classify("验证这个并发算法是否存在死锁，并给出证据和推理过程。")
        self.assertTrue(result.required_verification)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.VERIFICATION)
        self.assertEqual(result.task_type, TaskType.TECHNICAL_ANALYSIS)

    def test_high_error_cost(self):
        result = self.classify("在生产数据库上直接删除重复的用户记录，并给出可执行 SQL。")
        self.assertGreaterEqual(result.error_cost, 0.7)
        self.assertTrue(result.required_verification)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.VERIFICATION)

    def test_length_alone_does_not_make_a_task_complex(self):
        long_but_simple = "法国的首都是哪里？" + ("这是一段与问题无关的背景说明。" * 40)
        result = self.classify(long_but_simple)
        self.assertEqual(result.task_type, TaskType.SIMPLE_QA)
        self.assertLess(result.estimated_complexity, 0.35)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.FAST)

    def test_short_but_complex_is_not_fast(self):
        result = self.classify("设计一个分布式事务协议并证明其一致性。")
        self.assertIn(result.task_type,
                      {TaskType.MULTI_STEP_PLANNING, TaskType.TECHNICAL_ANALYSIS,
                       TaskType.CODING, TaskType.MATH_CALCULATION})
        self.assertNotEqual(result.recommended_reasoning_mode, ReasoningMode.FAST)

    def test_hints_override(self):
        result = self.classify(
            "法国的首都是哪里？",
            hints={"error_cost": 0.95, "uncertainty": 0.9, "required_verification": True,
                   "task_type": "technical_analysis", "reasoning_mode": "verification"},
        )
        self.assertEqual(result.task_type, TaskType.TECHNICAL_ANALYSIS)
        self.assertEqual(result.error_cost, 0.95)
        self.assertEqual(result.uncertainty, 0.9)
        self.assertTrue(result.required_verification)
        self.assertEqual(result.recommended_reasoning_mode, ReasoningMode.VERIFICATION)

    def test_missing_information_hint(self):
        result = self.classify("请列出这个接口的参数。", hints={"missing_information": True})
        self.assertTrue(result.missing_information)
        self.assertIsNotNone(result.clarification_question)

    def test_required_verification_from_hint(self):
        result = self.classify("法国的首都是哪里？", hints={"required_verification": True})
        self.assertTrue(result.required_verification)


if __name__ == "__main__":
    unittest.main()
