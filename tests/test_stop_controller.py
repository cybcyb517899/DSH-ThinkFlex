import unittest

from dsh_neuron.models import (
    Action,
    CognitionState,
    ReasoningBudget,
    ReasoningMode,
    StopReason,
    VerificationStatus,
)
from dsh_neuron.stop_controller import StopContext, StopController


def budget(**overrides):
    values = dict(
        max_model_calls=4, max_output_tokens=1000, max_tool_calls=2,
        max_duration_seconds=100, max_retries=1,
    )
    values.update(overrides)
    return ReasoningBudget(**values)


def context(**overrides):
    base = dict(
        state=CognitionState(),
        budget=budget(),
        budget_exhausted=False,
        exhausted_dimensions=[],
        completed=False,
        required_verification=False,
        verification_status=VerificationStatus.UNVERIFIED,
        confidence_estimate=0.0,
        evidence_coverage=0.0,
        invalid_repetition_streak=0,
    )
    base.update(overrides)
    return StopContext(**base)


class StopControllerTests(unittest.TestCase):
    def setUp(self):
        self.controller = StopController(no_progress_threshold=2)

    def test_continue_by_default(self):
        decision = self.controller.decide(context())
        self.assertEqual(decision.action, Action.CONTINUE)
        self.assertIsNone(decision.stop_reason)

    def test_safety_violation(self):
        decision = self.controller.decide(context(safety_violation=True, safety_reason="越权"))
        self.assertEqual(decision.action, Action.FAIL)
        self.assertEqual(decision.stop_reason, StopReason.FAILED)
        self.assertIn("越权", decision.reason)

    def test_paused(self):
        decision = self.controller.decide(context(paused=True))
        self.assertEqual(decision.action, Action.PAUSE)
        self.assertEqual(decision.stop_reason, StopReason.PAUSED)

    def test_user_stop(self):
        decision = self.controller.decide(context(user_stop=True))
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.PAUSED)

    def test_tool_failed(self):
        decision = self.controller.decide(context(tool_failed=True, tool_failure_reason="网络断开"))
        self.assertEqual(decision.action, Action.FAIL)
        self.assertEqual(decision.stop_reason, StopReason.FAILED)

    def test_needs_user_input(self):
        decision = self.controller.decide(context(needs_user_input=True, user_input_reason="请补充 API"))
        self.assertEqual(decision.action, Action.ASK_USER)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_USER_INPUT)

    def test_completed(self):
        decision = self.controller.decide(context(completed=True))
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)

    def test_completed_needs_verification(self):
        decision = self.controller.decide(context(completed=True, required_verification=True))
        self.assertEqual(decision.action, Action.VERIFY)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_VERIFICATION)
        self.assertEqual(decision.next_mode, ReasoningMode.VERIFICATION)

    def test_completed_verified(self):
        decision = self.controller.decide(context(
            completed=True, required_verification=True,
            verification_status=VerificationStatus.VERIFIED
        ))
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)

    def test_completed_requires_confirmation(self):
        decision = self.controller.decide(context(completed=True, requires_confirmation=True))
        self.assertEqual(decision.action, Action.ASK_USER)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_USER_INPUT)
        self.assertTrue(decision.requires_user_confirmation)

    def test_budget_exhausted_not_completed(self):
        decision = self.controller.decide(context(
            budget_exhausted=True, exhausted_dimensions=["model_calls"],
            completed_parts=["收集需求"], unfinished_parts=["实现功能"],
        ))
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.BUDGET_EXHAUSTED)
        self.assertIn("model_calls", decision.reason)
        self.assertIn("收集需求", decision.reason)
        self.assertIn("实现功能", decision.reason)

    def test_budget_exhausted_completed_needs_verification(self):
        decision = self.controller.decide(context(
            completed=True, required_verification=True, budget_exhausted=True,
            exhausted_dimensions=["output_tokens"],
        ))
        self.assertEqual(decision.stop_reason, StopReason.BUDGET_EXHAUSTED)

    def test_no_progress(self):
        decision = self.controller.decide(context(invalid_repetition_streak=2))
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.NO_PROGRESS)

    def test_no_progress_with_verification_turns_to_verify(self):
        decision = self.controller.decide(context(
            invalid_repetition_streak=2, required_verification=True
        ))
        self.assertEqual(decision.action, Action.VERIFY)
        self.assertEqual(decision.stop_reason, StopReason.NEEDS_VERIFICATION)

    def test_streak_below_threshold_continues(self):
        decision = self.controller.decide(context(invalid_repetition_streak=1))
        self.assertEqual(decision.action, Action.CONTINUE)

    def test_evidence_sufficiency(self):
        decision = self.controller.decide(context(
            confidence_estimate=0.9, evidence_coverage=0.8
        ))
        self.assertEqual(decision.action, Action.STOP)
        self.assertEqual(decision.stop_reason, StopReason.COMPLETED)
        self.assertIn("证据", decision.reason)

    def test_evidence_sufficiency_blocked_by_verification_requirement(self):
        decision = self.controller.decide(context(
            confidence_estimate=0.9, evidence_coverage=0.8, required_verification=True
        ))
        self.assertEqual(decision.action, Action.CONTINUE)

    def test_evidence_sufficiency_blocked_by_verified_status(self):
        decision = self.controller.decide(context(
            confidence_estimate=0.9, evidence_coverage=0.8,
            required_verification=True, verification_status=VerificationStatus.PARTIALLY_VERIFIED
        ))
        self.assertNotEqual(decision.stop_reason, StopReason.COMPLETED)


if __name__ == "__main__":
    unittest.main()
