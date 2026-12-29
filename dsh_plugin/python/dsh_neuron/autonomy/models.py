"""Data structures and hard limits for Phase 6 autonomous cognition.

The module models a deliberately narrow autonomy loop:

    knowledge gap -> research plan -> explicit user approval -> registered
    read-only experiment -> self-evaluation

It is heuristic and deterministic.  It does not edit source code, change
permissions, call external tools, or approve its own experiments.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from ..models import utc_now_iso


class AutonomyError(Exception):
    """Base class for Phase 6 errors."""


class ApprovalRequired(AutonomyError):
    """Raised when an experiment is requested without recorded user approval."""


class BudgetExceeded(AutonomyError):
    """Raised when an experiment would exceed the hard autonomy budget."""


class UnknownExperiment(AutonomyError):
    """Raised when a plan requests an experiment that is not registered."""


class UnsafeExperiment(AutonomyError):
    """Raised for experiments that are not explicitly read-only."""


@dataclass
class AutonomyBudget:
    """Hard budget for one autonomy cycle.

    The counters are consumed by experiment executions only.  Plans and gap
    discovery are cheap local operations and are not counted; every experiment
    execution is counted against all four caps.
    """

    max_experiments: int = 2
    max_tool_calls: int = 4
    max_tokens: int = 4000
    max_duration_seconds: float = 60.0
    consumed_experiments: int = 0
    consumed_tool_calls: int = 0
    consumed_tokens: int = 0
    consumed_duration_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.max_experiments < 0:
            raise ValueError("max_experiments must be non-negative")
        if self.max_tool_calls < 0:
            raise ValueError("max_tool_calls must be non-negative")
        if self.max_tokens < 0:
            raise ValueError("max_tokens must be non-negative")
        if self.max_duration_seconds < 0:
            raise ValueError("max_duration_seconds must be non-negative")
        for name in (
            "consumed_experiments",
            "consumed_tool_calls",
            "consumed_tokens",
            "consumed_duration_seconds",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be non-negative")

    def remaining(self) -> dict[str, float]:
        return {
            "experiments": max(0, self.max_experiments - self.consumed_experiments),
            "tool_calls": max(0, self.max_tool_calls - self.consumed_tool_calls),
            "tokens": max(0, self.max_tokens - self.consumed_tokens),
            "duration_seconds": max(
                0.0, self.max_duration_seconds - self.consumed_duration_seconds
            ),
        }

    def can_spend(
        self,
        *,
        experiments: int = 1,
        tool_calls: int = 0,
        tokens: int = 0,
        duration_seconds: float = 0.0,
    ) -> bool:
        remaining = self.remaining()
        return (
            experiments <= remaining["experiments"]
            and tool_calls <= remaining["tool_calls"]
            and tokens <= remaining["tokens"]
            and duration_seconds <= remaining["duration_seconds"]
        )

    def spend(
        self,
        *,
        experiments: int = 1,
        tool_calls: int = 0,
        tokens: int = 0,
        duration_seconds: float = 0.0,
    ) -> dict[str, float]:
        if experiments < 0 or tool_calls < 0 or tokens < 0 or duration_seconds < 0:
            raise ValueError("budget consumption must be non-negative")
        if not self.can_spend(
            experiments=experiments,
            tool_calls=tool_calls,
            tokens=tokens,
            duration_seconds=duration_seconds,
        ):
            raise BudgetExceeded("experiment exceeds the hard autonomy budget")
        self.consumed_experiments += experiments
        self.consumed_tool_calls += tool_calls
        self.consumed_tokens += tokens
        self.consumed_duration_seconds += duration_seconds
        return self.remaining()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["remaining"] = self.remaining()
        return result


@dataclass
class GapContext:
    """Signals from a governed task that may indicate a knowledge gap."""

    task: str
    known_facts: list[str] = field(default_factory=list)
    unresolved_questions: list[str] = field(default_factory=list)
    unresolved_assumptions: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    missing_verification: list[str] = field(default_factory=list)
    confidence: float = 0.0
    evidence_coverage: float = 0.0
    consecutive_no_progress: int = 0
    required_evidence: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.task.strip():
            raise ValueError("task must be non-empty")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be in [0, 1]")
        if not 0.0 <= self.evidence_coverage <= 1.0:
            raise ValueError("evidence_coverage must be in [0, 1]")
        if self.consecutive_no_progress < 0:
            raise ValueError("consecutive_no_progress must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KnowledgeGap:
    """One question whose missing answer could change the current conclusion."""

    gap_id: str
    task: str
    kind: str
    question: str
    reason: str
    priority: float
    confidence: float
    evidence_coverage: float
    evidence_needed: list[str] = field(default_factory=list)
    status: str = "open"
    context: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResearchPlan:
    """A proposed, approval-gated experiment."""

    plan_id: str
    gap_id: str
    question: str
    hypothesis: str
    method: str
    steps: list[str]
    expected_evidence: list[str]
    suggested_experiment: Optional[str] = None
    requires_approval: bool = True
    status: str = "proposed"
    risk: str = "low"
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ApprovalDecision:
    """An explicit user/host decision about one research plan."""

    approval_id: str
    plan_id: str
    approved: bool
    approver: str
    reason: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        if not self.approver.strip():
            raise ValueError("approver must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExperimentSpec:
    """A host-registered experiment.

    Execution is subprocess-isolated (audit P1-2): ``command`` specs run as
    a child process (payload JSON on stdin, result JSON on stdout) and
    ``runner`` callables run in a forked child; when both are given the
    command is preferred and the callable is the fallback.  ``read_only``
    is only the host's declaration of intent -- whether a run was actually
    read-only is derived by the executor from the isolation that really
    happened and recorded as ``read_only_verified`` on the result.  Specs
    declared non-read-only are refused outright.
    """

    name: str
    description: str
    runner: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None
    tool_calls: int = 1
    tokens: int = 0
    duration_seconds: float = 0.0
    read_only: bool = True
    tags: list[str] = field(default_factory=list)
    command: Optional[list[str]] = None
    timeout_seconds: float = 30.0
    max_output_bytes: int = 65536
    allow_network: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("experiment name must be non-empty")
        if self.runner is None and not self.command:
            raise ValueError("experiment needs a runner callable or a command")
        if self.runner is not None and not callable(self.runner):
            raise ValueError("experiment runner must be callable")
        if self.command is not None and (
                not self.command
                or not all(isinstance(part, str) and part for part in self.command)):
            raise ValueError("experiment command must be non-empty strings")
        if self.tool_calls < 0 or self.tokens < 0 or self.duration_seconds < 0:
            raise ValueError("experiment costs must be non-negative")
        if self.timeout_seconds <= 0:
            raise ValueError("experiment timeout_seconds must be positive")
        if self.max_output_bytes <= 0:
            raise ValueError("experiment max_output_bytes must be positive")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "tool_calls": self.tool_calls,
            "tokens": self.tokens,
            "duration_seconds": self.duration_seconds,
            # Declared intent only; verified status lives on the result.
            "read_only": self.read_only,
            "read_only_declared": self.read_only,
            "command": list(self.command) if self.command else None,
            "timeout_seconds": self.timeout_seconds,
            "max_output_bytes": self.max_output_bytes,
            "allow_network": self.allow_network,
            "tags": list(self.tags),
        }


@dataclass
class ExperimentResult:
    """The recorded outcome of one approved experiment."""

    experiment_id: str
    plan_id: str
    gap_id: str
    name: str
    purpose: str
    success: bool
    output: dict[str, Any]
    evidence: list[str]
    error: Optional[str] = None
    consumed_tool_calls: int = 0
    consumed_tokens: int = 0
    consumed_duration_seconds: float = 0.0
    created_at: str = field(default_factory=utc_now_iso)
    finished_at: str = field(default_factory=utc_now_iso)
    # Host-derived isolation facts (audit P1-2).  Defaults keep pre-P1-2
    # stored results loadable; "unknown"/False means not verified.
    isolation: str = "unknown"
    read_only_verified: bool = False
    write_attempts: list[str] = field(default_factory=list)
    output_truncated: bool = False
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SelfEvaluation:
    """A bounded, evidence-based judgment about one experiment."""

    evaluation_id: str
    plan_id: str
    experiment_id: str
    gap_id: str
    outcome: str
    success: bool
    confidence_before: float
    confidence_after: float
    evidence: list[str]
    lessons: list[str]
    next_action: str
    rationale: str
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
