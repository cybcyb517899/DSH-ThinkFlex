"""Approval-gated, budgeted, subprocess-isolated experiment execution."""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional

from ..models import utc_now_iso
from .isolation import (
    IsolationOutcome,
    fork_available,
    run_callable_isolated,
    run_command_isolated,
)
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
    """Run only registered, explicitly approved experiments, isolated.

    ``isolation_mode="auto"`` (default) runs every experiment in a child
    process.  If no subprocess mechanism is available the run fails safe
    (recorded failure, nothing executed) unless the host explicitly sets
    ``allow_unisolated=True`` -- in which case the result is marked
    ``isolation="none"`` / ``read_only_verified=False`` rather than
    pretending the declared label was verified.  ``isolation_mode="none"``
    forces that degraded path (restricted environments, tests).
    """

    def __init__(
        self,
        registry: ExperimentRegistry,
        budget: AutonomyBudget,
        *,
        isolation_mode: str = "auto",
        allow_unisolated: bool = False,
    ) -> None:
        if isolation_mode not in ("auto", "none"):
            raise ValueError("isolation_mode must be 'auto' or 'none'")
        self.registry = registry
        self.budget = budget
        self.isolation_mode = isolation_mode
        self.allow_unisolated = allow_unisolated
        self.last_isolation: Optional[str] = None

    def isolation_status(self) -> dict[str, Any]:
        return {
            "mode": self.isolation_mode,
            "fork_available": fork_available(),
            "allow_unisolated": self.allow_unisolated,
            "last_isolation": self.last_isolation,
        }

    def _run_isolated(self, spec: ExperimentSpec,
                      payload: dict[str, Any]) -> IsolationOutcome:
        if self.isolation_mode != "none":
            outcome: Optional[IsolationOutcome] = None
            if spec.command:
                outcome = run_command_isolated(
                    list(spec.command), payload,
                    timeout=spec.timeout_seconds,
                    max_output_bytes=spec.max_output_bytes,
                    allow_network=spec.allow_network)
                if outcome.isolation != "unavailable":
                    return outcome
            if spec.runner is not None:
                outcome = run_callable_isolated(
                    spec.runner, payload,
                    timeout=spec.timeout_seconds,
                    max_output_bytes=spec.max_output_bytes,
                    allow_network=spec.allow_network)
                if outcome.isolation != "unavailable":
                    return outcome
            if outcome is not None and not self.allow_unisolated:
                return outcome  # fail safe: recorded, nothing ran
        elif not self.allow_unisolated:
            return IsolationOutcome(
                success=False, isolation="unavailable",
                error="isolation unavailable: disabled by host configuration "
                      "and unisolated execution not allowed")
        # Explicit host opt-in degraded path: run in-process, say so.
        if spec.runner is None:
            return IsolationOutcome(
                success=False, isolation="unavailable",
                error="isolation unavailable: command experiment cannot run "
                      "unisolated")
        try:
            raw = spec.runner(dict(payload))
            output = raw if isinstance(raw, dict) else {"value": raw}
            return IsolationOutcome(success=True, output=output,
                                    isolation="none",
                                    read_only_verified=False)
        except Exception as exc:
            return IsolationOutcome(
                success=False, isolation="none", read_only_verified=False,
                error=f"{type(exc).__name__}: {exc}")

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
        # The engine must record failures, not crash: isolation layer
        # converts timeouts/crashes/unavailability into outcomes.
        outcome = self._run_isolated(spec, dict(payload or {}))
        self.last_isolation = outcome.isolation
        evidence = self._evidence_from(outcome.output)
        finished = utc_now_iso()
        return ExperimentResult(
            experiment_id=f"exp-{uuid.uuid4().hex[:12]}",
            plan_id=plan.plan_id,
            gap_id=plan.gap_id,
            name=spec.name,
            purpose=plan.question,
            success=outcome.success,
            output=outcome.output,
            evidence=evidence,
            error=outcome.error,
            consumed_tool_calls=spec.tool_calls,
            consumed_tokens=spec.tokens,
            consumed_duration_seconds=spec.duration_seconds,
            created_at=started,
            finished_at=finished,
            isolation=outcome.isolation,
            read_only_verified=outcome.read_only_verified,
            write_attempts=list(outcome.write_attempts),
            output_truncated=outcome.output_truncated,
            timed_out=outcome.timed_out,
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
