"""Phase 6 autonomy service.

This is the only stateful entry point.  It composes detection, planning,
approval, execution, evaluation, and a local audit trail.  The service never
creates an approval by itself: the host must call ``record_approval`` after a
real user/host decision.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from ..models import utc_now_iso
from .discovery import KnowledgeGapDetector
from .evaluator import SelfEvaluator
from .executor import ApprovedExperimentExecutor, ExperimentRegistry
from .models import (
    ApprovalDecision,
    ApprovalRequired,
    AutonomyBudget,
    AutonomyError,
    ExperimentResult,
    ExperimentSpec,
    GapContext,
    KnowledgeGap,
    ResearchPlan,
    SelfEvaluation,
)
from .planner import ResearchPlanner


class AutonomyEngine:
    def __init__(
        self,
        *,
        budget: Optional[AutonomyBudget] = None,
        registry: Optional[ExperimentRegistry] = None,
        detector: Optional[KnowledgeGapDetector] = None,
        planner: Optional[ResearchPlanner] = None,
        evaluator: Optional[SelfEvaluator] = None,
    ) -> None:
        self.budget = budget or AutonomyBudget()
        self.registry = registry or ExperimentRegistry()
        self.detector = detector or KnowledgeGapDetector()
        self.planner = planner or ResearchPlanner()
        self.evaluator = evaluator or SelfEvaluator()
        self.executor = ApprovedExperimentExecutor(self.registry, self.budget)
        self.gaps: dict[str, KnowledgeGap] = {}
        self.plans: dict[str, ResearchPlan] = {}
        self.approvals: dict[str, ApprovalDecision] = {}
        self.results: dict[str, ExperimentResult] = {}
        self.evaluations: dict[str, SelfEvaluation] = {}
        self.audit: list[dict[str, Any]] = []

    # --------------------------------------------------------------- public API
    def register_experiment(self, spec: ExperimentSpec) -> None:
        self.registry.register(spec)

    def discover_gaps(self, context: GapContext) -> list[KnowledgeGap]:
        gaps = self.detector.discover(context)
        for gap in gaps:
            self.gaps[gap.gap_id] = gap
        self._audit(
            "gap_discovery",
            purpose="find knowledge gaps that could change the current conclusion",
            result={
                "gap_count": len(gaps),
                "gap_ids": [gap.gap_id for gap in gaps],
                "kinds": [gap.kind for gap in gaps],
            },
        )
        return gaps

    def propose_plan(self, gap_id: str) -> ResearchPlan:
        gap = self._get_gap(gap_id)
        plan = self.planner.propose(gap, self.registry.names())
        self.plans[plan.plan_id] = plan
        gap.status = "planned"
        self._audit(
            "plan_proposed",
            purpose=f"propose a research plan for {gap.gap_id}",
            result={
                "plan_id": plan.plan_id,
                "experiment": plan.suggested_experiment,
                "requires_approval": plan.requires_approval,
            },
        )
        return plan

    def record_approval(
        self,
        plan_id: str,
        *,
        approved: bool,
        approver: str,
        reason: str = "",
    ) -> ApprovalDecision:
        plan = self._get_plan(plan_id)
        if plan.status not in ("proposed",):
            raise AutonomyError(
                f"plan {plan.plan_id} already has a decision or completed state: {plan.status}"
            )
        decision = ApprovalDecision(
            approval_id=f"appr-{uuid.uuid4().hex[:12]}",
            plan_id=plan.plan_id,
            approved=bool(approved),
            approver=approver,
            reason=reason,
        )
        self.approvals[decision.approval_id] = decision
        plan.status = "approved" if decision.approved else "rejected"
        self._audit(
            "approval_recorded",
            purpose="record an explicit user/host decision about a research plan",
            result={
                "plan_id": plan.plan_id,
                "approved": decision.approved,
                "approver": decision.approver,
            },
        )
        return decision

    def execute(
        self,
        plan_id: str,
        experiment_name: str,
        *,
        approval_id: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> ExperimentResult:
        plan = self._get_plan(plan_id)
        approval = self.approvals.get(approval_id)
        if approval is None:
            raise ApprovalRequired("no recorded approval matches approval_id")
        if approval.plan_id != plan.plan_id:
            raise ApprovalRequired("approval was recorded for a different plan")
        if not approval.approved:
            raise ApprovalRequired("the recorded decision rejected this plan")
        if plan.status != "approved":
            raise ApprovalRequired("research plan is not in the approved state")

        result = self.executor.execute(
            plan=plan,
            approval=approval,
            experiment_name=experiment_name,
            payload=payload,
        )
        self.results[result.experiment_id] = result
        plan.status = "completed" if result.success else "failed"
        self._audit(
            "experiment_executed",
            purpose=plan.question,
            result={
                "experiment_id": result.experiment_id,
                "name": result.name,
                "success": result.success,
                "error": result.error,
                "evidence_count": len(result.evidence),
            },
            extra={
                "consumed": {
                    "experiments": 1,
                    "tool_calls": result.consumed_tool_calls,
                    "tokens": result.consumed_tokens,
                    "duration_seconds": result.consumed_duration_seconds,
                }
            },
        )
        return result

    def evaluate(self, result_id: str, *, confidence_before: Optional[float] = None) -> SelfEvaluation:
        result = self._get_result(result_id)
        plan = self._get_plan(result.plan_id)
        if confidence_before is None:
            gap = self.gaps.get(plan.gap_id)
            confidence_before = gap.confidence if gap is not None else 0.5
        evaluation = self.evaluator.evaluate(plan, result, confidence_before)
        self.evaluations[evaluation.evaluation_id] = evaluation
        plan.status = "evaluated"
        gap = self.gaps.get(plan.gap_id)
        if gap is not None:
            gap.status = "resolved" if evaluation.outcome in ("supported", "refuted") else "open"
        self._audit(
            "self_evaluation",
            purpose="self-evaluate the experiment against its hypothesis",
            result={
                "evaluation_id": evaluation.evaluation_id,
                "outcome": evaluation.outcome,
                "next_action": evaluation.next_action,
                "confidence_before": evaluation.confidence_before,
                "confidence_after": evaluation.confidence_after,
            },
        )
        return evaluation

    def status(self) -> dict[str, Any]:
        awaiting = sum(1 for plan in self.plans.values() if plan.status == "proposed")
        approved = sum(1 for plan in self.plans.values() if plan.status == "approved")
        return {
            "gaps": len(self.gaps),
            "plans": len(self.plans),
            "awaiting_approval": awaiting,
            "approved_plans": approved,
            "experiments": len(self.results),
            "evaluations": len(self.evaluations),
            "available_experiments": self.registry.names(),
            "budget": self.budget.to_dict(),
            "audit_entries": len(self.audit),
            "audit": list(self.audit),
        }

    # --------------------------------------------------------------- internals
    def _get_gap(self, gap_id: str) -> KnowledgeGap:
        gap = self.gaps.get(gap_id)
        if gap is None:
            raise AutonomyError(f"unknown gap_id: {gap_id!r}")
        return gap

    def _get_plan(self, plan_id: str) -> ResearchPlan:
        plan = self.plans.get(plan_id)
        if plan is None:
            raise AutonomyError(f"unknown plan_id: {plan_id!r}")
        return plan

    def _get_result(self, result_id: str) -> ExperimentResult:
        result = self.results.get(result_id)
        if result is None:
            raise AutonomyError(f"unknown result_id: {result_id!r}")
        return result

    def _audit(
        self,
        event: str,
        *,
        purpose: str,
        result: dict[str, Any],
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        entry: dict[str, Any] = {
            "event": event,
            "purpose": purpose,
            "result": result,
            "budget": self.budget.to_dict(),
            "at": utc_now_iso(),
        }
        if extra:
            entry.update(extra)
        self.audit.append(entry)
