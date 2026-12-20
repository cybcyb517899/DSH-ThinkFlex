"""Reasoning budget allocation and consumption accounting."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .models import BudgetLevel, ReasoningBudget


BUDGET_FIELDS = (
    "max_model_calls",
    "max_output_tokens",
    "max_tool_calls",
    "max_duration_seconds",
    "max_retries",
)


class BudgetExceeded(RuntimeError):
    """Raised by callers that want a hard pre-flight admission check."""

    def __init__(self, dimension: str) -> None:
        super().__init__(f"budget dimension exhausted: {dimension}")
        self.dimension = dimension


@dataclass(frozen=True)
class BudgetPolicy:
    max_model_calls: int
    max_output_tokens: int
    max_tool_calls: int
    max_duration_seconds: float
    max_retries: int

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "BudgetPolicy":
        return cls(
            max_model_calls=int(value["max_model_calls"]),
            max_output_tokens=int(value["max_output_tokens"]),
            max_tool_calls=int(value["max_tool_calls"]),
            max_duration_seconds=float(value["max_duration_seconds"]),
            max_retries=int(value["max_retries"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_model_calls": self.max_model_calls,
            "max_output_tokens": self.max_output_tokens,
            "max_tool_calls": self.max_tool_calls,
            "max_duration_seconds": self.max_duration_seconds,
            "max_retries": self.max_retries,
        }


DEFAULT_POLICIES: dict[BudgetLevel, BudgetPolicy] = {
    BudgetLevel.LOW: BudgetPolicy(2, 1200, 1, 60.0, 0),
    BudgetLevel.MEDIUM: BudgetPolicy(4, 4000, 3, 180.0, 1),
    BudgetLevel.HIGH: BudgetPolicy(8, 12000, 8, 600.0, 2),
    BudgetLevel.CRITICAL: BudgetPolicy(12, 20000, 12, 900.0, 2),
}


def _pick_policy(level: str | BudgetLevel) -> Optional[BudgetPolicy]:
    try:
        return DEFAULT_POLICIES.get(BudgetLevel(str(level).lower()))
    except ValueError:
        return None


class BudgetManager:
    """Allocate a known policy and never allow user hard caps to be exceeded.

    Allocation is the only place limits are chosen.  Model-initiated requests
    cannot raise them; only the human user may pass ``hard_caps``.
    """

    def __init__(self, policies: Optional[Mapping[Any, BudgetPolicy]] = None) -> None:
        self.policies: dict[BudgetLevel, BudgetPolicy] = dict(DEFAULT_POLICIES)
        if policies:
            for key, policy in policies.items():
                level = key if isinstance(key, BudgetLevel) else BudgetLevel(str(key).lower())
                self.policies[level] = policy

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "BudgetManager":
        policies: dict[BudgetLevel, BudgetPolicy] = {}
        budgets = config.get("budgets") or {}
        for level, policy in budgets.items():
            level_enum = level if isinstance(level, BudgetLevel) else BudgetLevel(str(level).lower())
            policies[level_enum] = BudgetPolicy.from_mapping(policy)
        return cls(policies)

    def allocate(self, level: str | BudgetLevel, hard_caps: Optional[Mapping[str, Any]] = None) -> ReasoningBudget:
        level_enum = level if isinstance(level, BudgetLevel) else BudgetLevel(str(level).lower())
        policy = self.policies[level_enum]
        values = {
            "max_model_calls": policy.max_model_calls,
            "max_output_tokens": policy.max_output_tokens,
            "max_tool_calls": policy.max_tool_calls,
            "max_duration_seconds": policy.max_duration_seconds,
            "max_retries": policy.max_retries,
        }
        if hard_caps:
            for key in BUDGET_FIELDS:
                if key in hard_caps and hard_caps[key] is not None:
                    candidate = float(hard_caps[key]) if key == "max_duration_seconds" else int(hard_caps[key])
                    if candidate < 0:
                        raise ValueError(f"hard cap {key} must be non-negative")
                    values[key] = min(values[key], candidate)
        return ReasoningBudget(**values)

    # -------------------------------------------------------------- accounting
    def remaining(self, budget: ReasoningBudget) -> dict[str, float]:
        return {
            "model_calls": max(0, budget.max_model_calls - budget.consumed_model_calls),
            "output_tokens": max(0, budget.max_output_tokens - budget.consumed_tokens),
            "tool_calls": max(0, budget.max_tool_calls - budget.consumed_tool_calls),
            "duration_seconds": max(0.0, budget.max_duration_seconds - budget.elapsed_seconds),
            "retries": max(0, budget.max_retries - budget.consumed_retries),
        }

    def exhausted_dimensions(self, budget: ReasoningBudget) -> list[str]:
        dimensions: list[str] = []
        if budget.consumed_model_calls >= budget.max_model_calls:
            dimensions.append("model_calls")
        if budget.consumed_tokens >= budget.max_output_tokens:
            dimensions.append("output_tokens")
        if budget.consumed_tool_calls >= budget.max_tool_calls:
            dimensions.append("tool_calls")
        if budget.elapsed_seconds >= budget.max_duration_seconds:
            dimensions.append("duration_seconds")
        # max_retries == 0 means "no retries allowed", not "already exhausted".
        if budget.consumed_retries > budget.max_retries:
            dimensions.append("retries")
        return dimensions

    def is_exhausted(self, budget: ReasoningBudget) -> bool:
        return bool(self.exhausted_dimensions(budget))

    def admit_model_call(self, budget: ReasoningBudget, estimated_tokens: int = 1) -> bool:
        """Pre-flight admission check; does not mutate the budget."""
        if budget.consumed_model_calls + 1 > budget.max_model_calls:
            return False
        if budget.consumed_tokens + max(0, int(estimated_tokens)) > budget.max_output_tokens:
            return False
        return True

    def require_model_call(self, budget: ReasoningBudget, estimated_tokens: int = 1) -> None:
        if not self.admit_model_call(budget, estimated_tokens):
            dimension = (
                "model_calls"
                if budget.consumed_model_calls + 1 > budget.max_model_calls
                else "output_tokens"
            )
            raise BudgetExceeded(dimension)

    def record_model_call(self, budget: ReasoningBudget, tokens_used: int = 0) -> None:
        budget.consumed_model_calls += 1
        budget.consumed_tokens += max(0, int(tokens_used))

    def record_tokens(self, budget: ReasoningBudget, tokens_used: int = 0) -> None:
        """Add token usage reported by the provider without counting a new model call."""
        budget.consumed_tokens += max(0, int(tokens_used))

    def record_tool_call(self, budget: ReasoningBudget, count: int = 1) -> None:
        budget.consumed_tool_calls += max(0, int(count))

    def record_elapsed(self, budget: ReasoningBudget, seconds: float) -> None:
        budget.elapsed_seconds += max(0.0, float(seconds))

    def record_retry(self, budget: ReasoningBudget) -> None:
        budget.consumed_retries += 1

    def can_retry(self, budget: ReasoningBudget) -> bool:
        return budget.consumed_retries < budget.max_retries
