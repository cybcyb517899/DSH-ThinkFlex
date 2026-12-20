"""Complexity estimator implementing the Phase 1 initial scoring formula."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .models import BudgetLevel


DEFAULT_WEIGHTS = {
    "logical_depth": 0.25,
    "information_uncertainty": 0.20,
    "dependency_count": 0.20,
    "error_cost": 0.20,
    "verification_need": 0.15,
}

METRIC_KEYS = tuple(DEFAULT_WEIGHTS)


def clamp01(value: float) -> float:
    """Clamp a numeric value into the normalised 0..1 interval."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:  # NaN
        return 0.0
    return max(0.0, min(1.0, number))


@dataclass(frozen=True)
class ComplexityMetrics:
    logical_depth: float = 0.0
    information_uncertainty: float = 0.0
    dependency_count: float = 0.0
    error_cost: float = 0.0
    verification_need: float = 0.0

    def normalised(self) -> "ComplexityMetrics":
        return ComplexityMetrics(
            logical_depth=clamp01(self.logical_depth),
            information_uncertainty=clamp01(self.information_uncertainty),
            dependency_count=clamp01(self.dependency_count),
            error_cost=clamp01(self.error_cost),
            verification_need=clamp01(self.verification_need),
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "logical_depth": clamp01(self.logical_depth),
            "information_uncertainty": clamp01(self.information_uncertainty),
            "dependency_count": clamp01(self.dependency_count),
            "error_cost": clamp01(self.error_cost),
            "verification_need": clamp01(self.verification_need),
        }


@dataclass(frozen=True)
class ComplexityEstimate:
    metrics: ComplexityMetrics
    weights: dict[str, float]
    score: float
    level: BudgetLevel


class ComplexityEstimator:
    """Apply the configurable weighted heuristic.

    The formula is intentionally a heuristic, not a scientific law.  Every
    metric is normalised to 0..1 and the weights come from configuration.
    """

    def __init__(
        self,
        weights: Mapping[str, float] | None = None,
        low_max: float = 0.35,
        medium_max: float = 0.60,
        high_max: float = 0.80,
    ) -> None:
        merged = dict(DEFAULT_WEIGHTS)
        if weights:
            for key in METRIC_KEYS:
                if key in weights:
                    merged[key] = float(weights[key])
        self.weights = merged
        self.low_max = float(low_max)
        self.medium_max = float(medium_max)
        self.high_max = float(high_max)

    def estimate(self, metrics: ComplexityMetrics | Mapping[str, float]) -> ComplexityEstimate:
        if isinstance(metrics, Mapping):
            metrics = ComplexityMetrics(
                logical_depth=metrics.get("logical_depth", 0.0),
                information_uncertainty=metrics.get("information_uncertainty", metrics.get("uncertainty", 0.0)),
                dependency_count=metrics.get("dependency_count", 0.0),
                error_cost=metrics.get("error_cost", 0.0),
                verification_need=metrics.get("verification_need", 0.0),
            )
        normalised = metrics.normalised()
        values = normalised.to_dict()
        score = sum(self.weights[key] * values[key] for key in METRIC_KEYS)
        score = clamp01(score)
        if score < self.low_max:
            level = BudgetLevel.LOW
        elif score < self.medium_max:
            level = BudgetLevel.MEDIUM
        elif score < self.high_max:
            level = BudgetLevel.HIGH
        else:
            level = BudgetLevel.CRITICAL
        return ComplexityEstimate(metrics=normalised, weights=dict(self.weights), score=score, level=level)
