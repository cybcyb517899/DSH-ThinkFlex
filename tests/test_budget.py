import unittest

from dsh_neuron.budget import BudgetExceeded, BudgetManager, BudgetPolicy
from dsh_neuron.models import BudgetLevel


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.manager = BudgetManager()

    def test_allocate_levels(self):
        low = self.manager.allocate(BudgetLevel.LOW)
        high = self.manager.allocate(BudgetLevel.HIGH)
        self.assertEqual(low.max_model_calls, 2)
        self.assertEqual(high.max_model_calls, 8)
        self.assertEqual(low.consumed_model_calls, 0)

    def test_hard_caps_only_lower(self):
        budget = self.manager.allocate("high", {"max_model_calls": 100, "max_output_tokens": 50})
        self.assertEqual(budget.max_model_calls, 8)   # policy cap kept
        self.assertEqual(budget.max_output_tokens, 50)  # user lowered
        self.assertEqual(budget.max_tool_calls, 8)

    def test_hard_cap_zero(self):
        budget = self.manager.allocate("low", {"max_model_calls": 0})
        self.assertEqual(budget.max_model_calls, 0)
        self.assertFalse(self.manager.admit_model_call(budget))

    def test_negative_hard_cap_rejected(self):
        with self.assertRaises(ValueError):
            self.manager.allocate("low", {"max_output_tokens": -1})

    def test_consumption_and_remaining(self):
        budget = self.manager.allocate("medium")
        self.manager.record_model_call(budget, 100)
        self.manager.record_tool_call(budget, 2)
        self.manager.record_elapsed(budget, 10.5)
        self.manager.record_retry(budget)
        remaining = self.manager.remaining(budget)
        self.assertEqual(remaining["model_calls"], 3)
        self.assertEqual(remaining["output_tokens"], 3900)
        self.assertEqual(remaining["tool_calls"], 1)
        self.assertEqual(remaining["retries"], 0)
        self.assertAlmostEqual(remaining["duration_seconds"], 169.5)
        self.assertFalse(self.manager.is_exhausted(budget))

    def test_model_call_exhaustion(self):
        budget = self.manager.allocate("low", {"max_model_calls": 2, "max_output_tokens": 1000})
        self.manager.record_model_call(budget, 10)
        self.manager.record_model_call(budget, 10)
        self.assertTrue(self.manager.is_exhausted(budget))
        self.assertIn("model_calls", self.manager.exhausted_dimensions(budget))

    def test_token_exhaustion(self):
        budget = self.manager.allocate("low", {"max_output_tokens": 100})
        self.manager.record_model_call(budget, 100)
        self.assertIn("output_tokens", self.manager.exhausted_dimensions(budget))

    def test_tool_exhaustion(self):
        budget = self.manager.allocate("low", {"max_tool_calls": 1})
        self.manager.record_tool_call(budget)
        self.assertIn("tool_calls", self.manager.exhausted_dimensions(budget))

    def test_duration_exhaustion(self):
        budget = self.manager.allocate("low", {"max_duration_seconds": 5})
        self.manager.record_elapsed(budget, 5)
        self.assertIn("duration_seconds", self.manager.exhausted_dimensions(budget))

    def test_zero_retries_is_not_immediate_exhaustion(self):
        budget = self.manager.allocate("low")
        self.assertEqual(budget.max_retries, 0)
        self.assertEqual(self.manager.exhausted_dimensions(budget), [])
        self.assertFalse(self.manager.can_retry(budget))
        self.manager.record_retry(budget)
        self.assertIn("retries", self.manager.exhausted_dimensions(budget))

    def test_admit_and_require(self):
        budget = self.manager.allocate("low", {"max_model_calls": 1, "max_output_tokens": 10})
        self.assertTrue(self.manager.admit_model_call(budget, 5))
        self.assertFalse(self.manager.admit_model_call(budget, 11))
        self.manager.record_model_call(budget, 5)
        self.assertFalse(self.manager.admit_model_call(budget, 1))
        with self.assertRaises(BudgetExceeded) as ctx:
            self.manager.require_model_call(budget, 1)
        self.assertEqual(ctx.exception.dimension, "model_calls")

    def test_from_config(self):
        manager = BudgetManager.from_config({
            "budgets": {
                "low": {"max_model_calls": 1, "max_output_tokens": 10,
                        "max_tool_calls": 1, "max_duration_seconds": 5, "max_retries": 0}
            }
        })
        budget = manager.allocate("low")
        self.assertEqual(budget.max_model_calls, 1)

    def test_policy_round_trip(self):
        policy = BudgetPolicy(1, 2, 3, 4.5, 5)
        self.assertEqual(BudgetPolicy.from_mapping(policy.to_dict()), policy)


if __name__ == "__main__":
    unittest.main()
