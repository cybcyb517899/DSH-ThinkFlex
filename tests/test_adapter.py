import unittest

from dsh_neuron import Governor
from dsh_neuron.adapters import DshAdapter, InMemoryBridge
from dsh_neuron.models import Action, StopReason, VerificationStatus


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.governor = Governor()
        self.bridge = InMemoryBridge()
        self.adapter = DshAdapter(self.governor, self.bridge, "session-1")

    def test_simple_flow(self):
        started = self.adapter.on_user_input("法国的首都是哪里？")
        self.assertEqual(started.decision.action, Action.CONTINUE)
        outcome = self.adapter.on_assistant_round(
            "法国的首都是巴黎。", conclusion="巴黎", new_facts=["法国首都是巴黎"], tokens_used=50
        )
        self.assertEqual(outcome.decision.action, Action.CONTINUE)
        ended = self.adapter.on_turn_end(completed=True, answer="巴黎")
        self.assertEqual(ended.decision.stop_reason, StopReason.COMPLETED)
        kinds = [event.kind for event in self.bridge.events]
        self.assertIn("governor/classified", kinds)
        self.assertIn("governor/decision", kinds)
        self.assertEqual(ended.session.budget.consumed_model_calls, 1)

    def test_missing_information_requests_user_input(self):
        self.adapter.on_user_input("我没有提供 API 文档，请列出这个 API 的所有参数。")
        self.assertEqual(len(self.bridge.user_requests), 1)
        self.assertEqual(self.bridge.user_requests[0][0], "session-1")
        self.assertIn("缺少", self.bridge.user_requests[0][1])

    def test_tool_failure_cancels(self):
        self.adapter.on_user_input("法国的首都是哪里？")
        decision = self.adapter.on_tool_result("web_fetch", succeeded=False, detail="超时")
        self.assertEqual(decision.stop_reason, StopReason.FAILED)
        self.assertEqual(len(self.bridge.cancellations), 1)

    def test_verification_action_steers(self):
        self.adapter.on_user_input("核实 AcmeDB 的最新版本号并给出官方发布页链接。")
        ended = self.adapter.on_turn_end(completed=True, answer="候选版本 2.4.1")
        self.assertEqual(ended.decision.action, Action.VERIFY)
        self.assertEqual(ended.decision.next_mode.value, "verification")
        self.assertEqual(len(self.bridge.steers), 1)

    def test_model_call_accounting(self):
        self.adapter.on_user_input("法国的首都是哪里？")
        decision = self.adapter.on_model_call(tokens_used=10, elapsed_seconds=0.5)
        self.assertEqual(decision.action, Action.CONTINUE)
        session = self.adapter.current_session
        self.assertEqual(session.budget.consumed_model_calls, 1)
        self.assertEqual(session.budget.consumed_tokens, 10)
        self.assertAlmostEqual(session.budget.elapsed_seconds, 0.5)

    def test_requires_started_session(self):
        with self.assertRaises(RuntimeError):
            self.adapter.on_model_call(1)


if __name__ == "__main__":
    unittest.main()
