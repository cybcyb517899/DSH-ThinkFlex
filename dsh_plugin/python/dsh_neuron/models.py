"""Shared data structures for the DSH-ThinkFlex Cognitive Governor.

The four public records follow section 6 of the Phase 1 specification:
TaskContext, ReasoningBudget, CognitionState and GovernorDecision.  Additional
fields are additive extensions kept explicitly separate from the specified
fields so callers can serialise the whole record into an audit log.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(timezone.utc).isoformat()


class TaskType(str, Enum):
    SIMPLE_QA = "simple_qa"
    INFORMATION_EXTRACTION = "information_extraction"
    MATH_CALCULATION = "math_calculation"
    CODING = "coding"
    TECHNICAL_ANALYSIS = "technical_analysis"
    MULTI_STEP_PLANNING = "multi_step_planning"
    RESEARCH = "research"
    HIGH_UNCERTAINTY = "high_uncertainty"


class ReasoningMode(str, Enum):
    FAST = "fast"
    STANDARD = "standard"
    DEEP = "deep"
    VERIFICATION = "verification"


class BudgetLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {
            BudgetLevel.LOW: 0,
            BudgetLevel.MEDIUM: 1,
            BudgetLevel.HIGH: 2,
            BudgetLevel.CRITICAL: 3,
        }[self]


class Action(str, Enum):
    CONTINUE = "continue"
    STOP = "stop"
    VERIFY = "verify"
    ASK_USER = "ask_user"
    PAUSE = "pause"
    FAIL = "fail"


class StopReason(str, Enum):
    COMPLETED = "COMPLETED"
    NEEDS_VERIFICATION = "NEEDS_VERIFICATION"
    NEEDS_USER_INPUT = "NEEDS_USER_INPUT"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    NO_PROGRESS = "NO_PROGRESS"
    PAUSED = "PAUSED"
    FAILED = "FAILED"


class VerificationStatus(str, Enum):
    UNVERIFIED = "unverified"
    PARTIALLY_VERIFIED = "partially_verified"
    VERIFIED = "verified"
    CONFLICTING = "conflicting"
    NEEDS_EXTERNAL_INFO = "needs_external_info"


@dataclass
class TaskContext:
    """The immutable identity/decision context of one task.

    Specified fields: task_id, user_input, task_type, complexity, uncertainty,
    error_cost, reasoning_mode, created_at.
    Extensions: complexity_metrics, required_verification, budget_level,
    missing_information.
    """

    task_id: str
    user_input: str
    task_type: TaskType
    complexity: float
    uncertainty: float
    error_cost: float
    reasoning_mode: ReasoningMode
    created_at: str = field(default_factory=utc_now_iso)
    complexity_metrics: dict[str, float] = field(default_factory=dict)
    required_verification: bool = False
    budget_level: BudgetLevel = BudgetLevel.MEDIUM
    missing_information: bool = False

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass
class ReasoningBudget:
    """Hard budget for one governed task plus consumption counters.

    Extensions: consumed_retries (max_retries had no matching consumed field in
    the specification).
    """

    max_model_calls: int
    max_output_tokens: int
    max_tool_calls: int
    max_duration_seconds: float
    max_retries: int
    consumed_model_calls: int = 0
    consumed_tokens: int = 0
    consumed_tool_calls: int = 0
    elapsed_seconds: float = 0.0
    consumed_retries: int = 0

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class CognitionState:
    """Mutable per-task cognition state exposed to the Stop Controller."""

    current_stage: str = "input"
    progress_estimate: float = 0.0
    evidence_coverage: float = 0.0
    confidence_estimate: float = 0.0
    confidence_estimate_kind: str = "heuristic_estimate"
    confidence_calibrated: bool = False
    repetition_score: float = 0.0
    unresolved_questions: list[str] = field(default_factory=list)
    stop_reason: Optional[StopReason] = None
    consecutive_invalid_repetitions: int = 0
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    model_self_confidence: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass
class GovernorDecision:
    """One schedule/stop decision produced by the governor."""

    action: Action
    reason: str
    next_mode: Optional[ReasoningMode] = None
    remaining_budget: dict[str, float] = field(default_factory=dict)
    requires_user_confirmation: bool = False
    stop_reason: Optional[StopReason] = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


def jsonable(value: Any) -> Any:
    """Recursively convert enums/dataclasses to JSON-serialisable values."""
    if isinstance(value, Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        result = {}
        for item in dataclasses.fields(value):
            result[item.name] = jsonable(getattr(value, item.name))
        return result
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    return value
