import math
import unittest

from dsh_neuron.complexity import (
    DEFAULT_WEIGHTS,
    ComplexityEstimator,
    ComplexityMetrics,
    clamp01,
)
from dsh_neuron.models import BudgetLevel


class ComplexityTests(unittest.TestCase):
    def test_default_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(DEFAULT_WEIGHTS.values()), 1.0)
        estimator = ComplexityEstimator()
        self.assertAlmostEqual(sum(estimator.weights.values()), 1.0)

    def test_zero_metrics(self):
        estimate = ComplexityEstimator().estimate(ComplexityMetrics())
        self.assertEqual(estimate.score, 0.0)
        self.assertEqual(estimate.level, BudgetLevel.LOW)

    def test_all_ones(self):
        estimate = ComplexityEstimator().estimate(ComplexityMetrics(1, 1, 1, 1, 1))
        self.assertAlmostEqual(estimate.score, 1.0)
        self.assertEqual(estimate.level, BudgetLevel.CRITICAL)

    def test_individual_weights(self):
        estimator = ComplexityEstimator()
        self.assertAlmostEqual(
            estimator.estimate(ComplexityMetrics(logical_depth=1)).score, 0.25
        )
        self.assertAlmostEqual(
            estimator.estimate(ComplexityMetrics(information_uncertainty=1)).score, 0.20
        )
        self.assertAlmostEqual(
            estimator.estimate(ComplexityMetrics(dependency_count=1)).score, 0.20
        )
        self.assertAlmostEqual(
            estimator.estimate(ComplexityMetrics(error_cost=1)).score, 0.20
        )
        self.assertAlmostEqual(
            estimator.estimate(ComplexityMetrics(verification_need=1)).score, 0.15
        )

    def test_spec_example_combination(self):
        # 0.25*0.8 + 0.20*0.4 + 0.20*0.6 + 0.20*0.2 + 0.15*0.5 = 0.515
        estimate = ComplexityEstimator().estimate(
            ComplexityMetrics(0.8, 0.4, 0.6, 0.2, 0.5)
        )
        self.assertAlmostEqual(estimate.score, 0.515)

    def test_levels(self):
        estimator = ComplexityEstimator()
        self.assertEqual(estimator.estimate(ComplexityMetrics(0.30, 0.30, 0.30, 0.30, 0.30)).level, BudgetLevel.LOW)
        self.assertEqual(estimator.estimate(ComplexityMetrics(0.50, 0.50, 0.50, 0.50, 0.50)).level, BudgetLevel.MEDIUM)
        self.assertEqual(estimator.estimate(ComplexityMetrics(0.70, 0.70, 0.70, 0.70, 0.70)).level, BudgetLevel.HIGH)
        self.assertEqual(estimator.estimate(ComplexityMetrics(0.90, 0.90, 0.90, 0.90, 0.90)).level, BudgetLevel.CRITICAL)
        self.assertEqual(estimator.estimate(ComplexityMetrics(1, 1, 1, 1, 1)).level, BudgetLevel.CRITICAL)

    def test_clamps_and_nan(self):
        self.assertEqual(clamp01(-3), 0.0)
        self.assertEqual(clamp01(5), 1.0)
        self.assertEqual(clamp01(float("nan")), 0.0)
        estimate = ComplexityEstimator().estimate(ComplexityMetrics(5, -2, 1, 1, 1))
        self.assertLessEqual(estimate.score, 1.0)
        self.assertGreaterEqual(estimate.score, 0.0)

    def test_mapping_input(self):
        estimate = ComplexityEstimator().estimate(
            {"logical_depth": 1, "uncertainty": 0.5, "dependency_count": 0.5,
             "error_cost": 0.5, "verification_need": 0.5}
        )
        self.assertAlmostEqual(estimate.score, 0.25 + 0.10 + 0.10 + 0.10 + 0.075)

    def test_custom_weights(self):
        estimator = ComplexityEstimator(
            weights={"logical_depth": 1, "information_uncertainty": 0,
                     "dependency_count": 0, "error_cost": 0, "verification_need": 0}
        )
        estimate = estimator.estimate(ComplexityMetrics(logical_depth=0.5))
        self.assertAlmostEqual(estimate.score, 0.5)

    def test_custom_level_thresholds(self):
        estimator = ComplexityEstimator(low_max=0.1, medium_max=0.2, high_max=0.3)
        self.assertEqual(
            estimator.estimate(ComplexityMetrics(1, 0, 0, 0, 0)).level, BudgetLevel.HIGH
        )


if __name__ == "__main__":
    unittest.main()
