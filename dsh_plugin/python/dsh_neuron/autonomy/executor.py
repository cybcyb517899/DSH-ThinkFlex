"""Approval-gated, budgeted execution of registered read-only experiments."""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional

from ..models import utc_now_iso
from .models import (
    ApprovalDecision,
    ApprovalRequired,
    AutonomyBudget,
    BudgetExceeded,
    ExperimentResult,
    ExperimentSpec,
    ResearchPlan,
    UnknownExperiment,
    UnsafeExperiment,
)


class ExperimentRegistry:
    """Host-controlled allow-list of experiments the autonomy loop may run."""

    def __init__(self, specs: Iterable[ExperimentSpec] = ()) -> None:
        self._specs: dict[str, ExperimentSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ExperimentSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"experiment already registered: {spec.name!r}")
        self._specs[spec.name] = spec

    def names(self) -> list[str]:
        return sorted(self._specs)

    def get(self, name: str) -> Optional[ExperimentSpec]:
        return self._specs.get(name)

    def specs(self) -> list[dict[str, Any]]:
        return [self._specs[name].to_dict() for name in self.names()]


class ApprovedExperimentExecutor:
    """Run only registered, explicitly approved, read-only experiments."""

    def __init__(self, registry: ExperimentRegistry, budget: AutonomyBudget) -> None:
        self.registry = registry
        self.budget = budget

    def execute(
        self,
        *,
        plan: ResearchPlan,
        approval: Optional[ApprovalDecision],
        experiment_name: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> ExperimentResult:
        if approval is None or not approval.approved:
            raise ApprovalRequired("execution requires an explicit approved decision")
        if approval.plan_id != plan.plan_id:
            raise ApprovalRequired("approval does not match the research plan")
        if plan.status != "approved":
            raise ApprovalRequired("research plan is not in the approved state")

        spec = self.registry.get(experiment_name)
        if spec is None:
            raise UnknownExperiment(f"experiment is not registered: {experiment_name!r}")
        if not spec.read_only:
            raise UnsafeExperiment(
                "autonomy execution is limited to read-only experiments; "
                f"{experiment_name!r} is not read-only"
            )

        # Reserve the budget before the call so a failing or hanging experiment
        # cannot exceed the hard cap.  A failure still consumes the attempt.
        self.budget.spend(
            experiments=1,
            tool_calls=spec.tool_calls,
            tokens=spec.tokens,
            duration_seconds=spec.duration_seconds,
        )

        started = utc_now_iso()
        error: Optional[str] = None
        output: dict[str, Any] = {}
        success = True
        try:
            raw = spec.runner(dict(payload or {}))
            if isinstance(raw, dict):
                output = raw
            else:
                output = {"value": raw}
        except Exception as exc:  # the engine must record failures, not crash
            success = False
            error = f"{type(exc).__name__}: {exc}"
            output = {}

        evidence = self._evidence_from(output)
        finished = utc_now_iso()
        return ExperimentResult(
            experiment_id=f"exp-{uuid.uuid4().hex[:12]}",
            plan_id=plan.plan_id,
            gap_id=plan.gap_id,
            name=spec.name,
            purpose=plan.question,
            success=success,
            output=output,
            evidence=evidence,
            error=error,
            consumed_tool_calls=spec.tool_calls,
            consumed_tokens=spec.tokens,
            consumed_duration_seconds=spec.duration_seconds,
            created_at=started,
            finished_at=finished,
        )

    @staticmethod
    def _evidence_from(output: dict[str, Any]) -> list[str]:
        raw = output.get("evidence")
        if raw is None:
            raw = output.get("proof")
        if raw is None:
            return []
        if isinstance(raw, str):
            return [raw]
        if isinstance(raw, (list, tuple)):
            return [str(item) for item in raw]
        return [str(raw)]
