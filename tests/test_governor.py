import json
import unittest

from dsh_neuron import EvidenceItem, Governor
from dsh_neuron.models import Action, ReasoningMode, StopReason, VerificationStatus


COMPLEX_INPUT = "制定一个三步实施计划：首先评估现状，然后拆分阶段，最后给出里程碑。"
VERIFY_INPUT = "验证这个并发算法是否存在死锁，并给出证据和推理过程。"
HIGH_RISK_INPUT = "在生产数据库上直接删除重复的用户记录，并给出可执行 SQL。"
MISSING_INPUT = "我没有提供 API 文档，请列出这个 API 的所有参数。"
SIMPLE_INPUT = "法国的首都是哪里？"


def strong_evidence():
    return [
        EvidenceItem(source=f"s{index}", claim=f"c{index}", reliability=1.0, independent=True)
        for index in range(3)
    ]


class GovernorTests(unittest.TestCase):
    def setUp(self):
        self.governor = Governor()

    def test_simple_task_fast_and_completed(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.FAST)
        self.assertEqual(session.budget_level.value, "low")
        self.assertEqual(session.initial_decision.action, Action.CONTINUE)
        self.assertEqual(session.initial_decision.next_mode, ReasoningMode.FAST)

        session.record_model_call(120)
        session.observe_round("法国的首都是巴黎。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        session.mark_completed(True, completed_parts=["回答"], unfinished_parts=[])
        decision = session.decide()
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(session.budget.consumed_model_calls, 1)
        self.assertEqual(session.budget.consumed_tokens, 120)
        self.assertEqual(session.state.current_stage, "completed")

    def test_complex_task_uses_deep_path(self):
        session = self.governor.start_task(COMPLEX_INPUT)
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.DEEP)
        self.assertEqual(session.budget_level.value, "high")
        self.assertGreaterEqual(session.budget.max_model_calls, 8)
        plan = session.controller.plan()
        self.assertIn("decompose", plan.stages)
        self.assertEqual(plan.verification_policy, "conditional")

    def test_missing_information_asks_user(self):
        session = self.governor.start_task(MISSING_INPUT)
        self.assertTrue(session.needs_user_input)
        self.assertEqual(session.initial_decision.action, Action.ASK_USER)
        self.assertEqual(session.initial_decision.stop_reason, StopReason.NEEDS_USER_INPUT)
        self.assertIsNotNone(session.initial_decision)
        self.assertIn("缺少", session.initial_decision.reason)

    def test_high_risk_requires_confirmation(self):
        session = self.governor.start_task(HIGH_RISK_INPUT)
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.VERIFICATION)
        self.assertTrue(session.requires_confirmation)
        self.assertTrue(session.initial_decision.requires_user_confirmation)
        self.assertEqual(session.initial_decision.action, Action.CONTINUE)

        session.record_model_call(400)
        session.observe_round("分析影响并生成校验后的 SQL。", conclusion="SQL 方案",
                              new_facts=["影响范围可控"])
        session.set_evidence(strong_evidence())
        session.record_verification(total_key_steps=1, verified_key_steps=1)
        session.mark_completed(True)
        decision = session.decide()
        self.assertEqual(decision.action, Action.ASK_USER)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_USER_INPUT)
        self.assertTrue(decision.requires_user_confirmation)

    def test_verification_task_completes_after_evidence(self):
        session = self.governor.start_task("核实 AcmeDB 的最新版本号并给出官方发布页链接。")
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.VERIFICATION)
        session.record_model_call(200)
        session.observe_round("查询官方发布页。", new_evidence=["官方发布页显示版本 2.4.1"],
                              conclusion="2.4.1")
        session.record_tool_call(1)
        session.set_evidence(strong_evidence())
        session.record_verification(total_key_steps=1, verified_key_steps=1)
        session.mark_completed(True)
        decision = session.decide()
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)
        self.assertEqual(session.state.verification_status, VerificationStatus.VERIFIED)

    def test_verification_can_be_required_before_completion(self):
        session = self.governor.start_task("核实 AcmeDB 的最新版本号并给出官方发布页链接。")
        session.record_model_call(200)
        session.observe_round("先给出候选版本 2.4.1。", conclusion="2.4.1")
        session.mark_completed(True)
        decision = session.decide()
        self.assertEqual(decision.action, Action.VERIFY)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_VERIFICATION)
        self.assertEqual(decision.next_mode, ReasoningMode.VERIFICATION)
        self.assertEqual(session.mode, ReasoningMode.VERIFICATION)

    def test_budget_exhaustion_reports_partial_progress(self):
        session = self.governor.start_task(COMPLEX_INPUT, user_limits={"max_model_calls": 1})
        self.assertEqual(session.budget.max_model_calls, 1)
        session.record_model_call(100)
        session.mark_completed(False, completed_parts=["评估现状"], unfinished_parts=["拆分阶段", "里程碑"])
        decision = session.decide()
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.BUDGET_EXHAUSTED)
        self.assertIn("model_calls", decision.reason)
        self.assertIn("已完成", decision.reason)
        self.assertIn("未完成", decision.reason)
        self.assertIn("拆分阶段", decision.reason)

    def test_repetition_no_progress(self):
        session = self.governor.start_task(COMPLEX_INPUT)
        text = "第一步评估现状，识别依赖与风险。"
        session.record_model_call(100)
        verdict1 = session.observe_round(text, conclusion="方案", new_facts=["现状可控"])
        self.assertTrue(verdict1.effective_progress)
        session.record_model_call(100)
        verdict2 = session.observe_round(text, conclusion="方案")
        self.assertEqual(verdict2.consecutive_no_progress, 1)
        self.assertEqual(session.decide().action, Action.CONTINUE)
        session.record_model_call(100)
        verdict3 = session.observe_round(text, conclusion="方案")
        self.assertEqual(verdict3.consecutive_no_progress, 2)
        decision = session.decide()
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.NO_PROGRESS)

    def test_similar_text_with_new_evidence_is_not_stopped(self):
        session = self.governor.start_task(VERIFY_INPUT)
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.VERIFICATION)
        text = "检查锁顺序并分析是否存在环路等待。"
        session.record_model_call(100)
        session.observe_round(text, new_facts=["发现资源 R1 与 R2"], conclusion="待验证")
        session.record_model_call(100)
        first = session.observe_round(text, new_evidence=["来源 A 确认锁顺序"], conclusion="待验证")
        self.assertTrue(first.effective_progress)
        self.assertEqual(first.consecutive_no_progress, 0)
        session.record_model_call(100)
        second = session.observe_round(
            text, purpose="cross_validate", verification_added=True,
            new_evidence=["来源 B 交叉验证"], conclusion="待验证",
        )
        self.assertEqual(second.consecutive_no_progress, 0)
        self.assertEqual(self.governor.budget_manager.exhausted_dimensions(session.budget), [])
        session.set_evidence(strong_evidence())
        session.record_verification(total_key_steps=1, verified_key_steps=1)
        session.mark_completed(True)
        decision = session.decide()
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)

    def test_model_self_confidence_alone_does_not_stop(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        session.observe_round("我确定答案是巴黎。", conclusion="巴黎", model_self_confidence=1.0)
        self.assertEqual(session.state.model_self_confidence, 1.0)
        decision = session.decide()
        self.assertEqual(decision.action, Action.CONTINUE)
        self.assertLess(session.state.confidence_estimate, 0.85)

    def test_evidence_sufficiency_can_stop_without_completion_flag(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        session.set_evidence(strong_evidence())
        session.record_verification(total_key_steps=1, verified_key_steps=1)
        decision = session.decide()
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)
        self.assertIn("证据", decision.reason)

    def test_global_pause_and_stop(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        self.governor.pause()
        paused = session.decide()
        self.assertEqual(paused.action, Action.PAUSE)
        self.assertEqual(paused.stop_reason, StopReason.PAUSED)
        self.governor.resume()
        self.assertEqual(session.decide().action, Action.CONTINUE)
        self.governor.stop()
        stopped = session.decide()
        self.assertEqual(stopped.action, Action.STOP)
        self.assertEqual(stopped.stop_reason, StopReason.PAUSED)
        self.governor.reset_controls()
        self.assertEqual(session.decide().action, Action.CONTINUE)

    def test_local_pause_and_stop(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        session.local_pause()
        self.assertEqual(session.decide().stop_reason, StopReason.PAUSED)
        session.local_resume()
        self.assertEqual(session.decide().action, Action.CONTINUE)
        session.local_stop()
        self.assertEqual(session.decide().action, Action.STOP)

    def test_safety_violation_and_tool_failure(self):
        first = self.governor.start_task(SIMPLE_INPUT)
        first.mark_safety_violation("试图绕过权限")
        decision = first.decide()
        self.assertEqual(decision.action, Action.FAIL)
        self.assertEqual(decision.stop_reason, StopReason.FAILED)

        second = self.governor.start_task(SIMPLE_INPUT)
        second.mark_tool_failed("工具超时")
        decision = second.decide()
        self.assertEqual(decision.stop_reason, StopReason.FAILED)

    def test_user_preferences_and_hard_caps(self):
        session = self.governor.start_task(
            COMPLEX_INPUT,
            user_preferences={"reasoning_depth": "fast"},
        )
        self.assertEqual(session.task.reasoning_mode, ReasoningMode.FAST)
        self.assertEqual(session.budget.max_model_calls, 2)

        capped = self.governor.start_task(
            COMPLEX_INPUT,
            user_limits={"max_model_calls": 1, "max_output_tokens": 10},
        )
        self.assertEqual(capped.budget.max_model_calls, 1)
        self.assertEqual(capped.budget.max_output_tokens, 10)

        forced = self.governor.start_task(
            SIMPLE_INPUT, user_preferences={"budget_level": "critical"}
        )
        self.assertEqual(forced.budget_level.value, "critical")

    def test_invalid_preferences_raise(self):
        with self.assertRaises(ValueError):
            self.governor.start_task(SIMPLE_INPUT, user_preferences={"reasoning_depth": "turbo"})
        with self.assertRaises(ValueError):
            self.governor.start_task(SIMPLE_INPUT, user_preferences={"budget_level": "mega"})

    def test_audit_log_records_events(self):
        session = self.governor.start_task(SIMPLE_INPUT)
        session.record_model_call(50)
        session.observe_round("巴黎。", conclusion="巴黎", new_facts=["法国首都是巴黎"])
        session.mark_completed(True)
        session.decide()
        events = [event["event"] for event in self.governor.log.to_dict()]
        self.assertIn("task.started", events)
        self.assertIn("budget.model_call", events)
        self.assertIn("round.observed", events)
        self.assertIn("decision", events)
        self.assertTrue(all("seq" in event and "time" in event for event in self.governor.log.to_dict()))

    def test_snapshot_is_json_serializable(self):
        session = self.governor.start_task(COMPLEX_INPUT)
        session.record_model_call(10)
        session.observe_round("阶段一：评估。", new_facts=["现状"], conclusion="阶段一完成")
        session.decide()
        snapshot = session.to_dict()
        text = json.dumps(snapshot, ensure_ascii=False)
        self.assertIn("session_id", text)
        self.assertIn("decisions", text)

    def test_round_progress_with_subgoals(self):
        session = self.governor.start_task(COMPLEX_INPUT)
        session.observe_round(
            "完成两个子任务。", new_facts=["子任务1"], subgoals_completed=2, subgoals_total=4
        )
        self.assertAlmostEqual(session.state.progress_estimate, 0.5)


if __name__ == "__main__":
    unittest.main()
