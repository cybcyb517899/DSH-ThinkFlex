"""Phase 6 autonomy service.

This is the only stateful entry point.  It composes detection, planning,
approval, execution, evaluation, and a local audit trail.  The service never
creates an approval by itself: the host must call ``record_approval`` after a
real user/host decision.
"""
from __future__ import annotations

import dataclasses
import sqlite3
import uuid
from typing import Any, Optional, Type, TypeVar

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
from .reflection import (
    ReflectionConfig,
    ReflectionEntry,
    ReflectionItem,
    build_entry,
    detect_triggers,
    parse_iso,
    utc_today,
)
from .store import AutonomyStore

_T = TypeVar("_T")


def _restore(cls: Type[_T], payload: dict[str, Any]) -> Optional[_T]:
    """Rebuild one dataclass from its stored dict; None if it no longer fits."""
    fields = {field.name for field in dataclasses.fields(cls)}  # type: ignore[arg-type]
    try:
        return cls(**{key: value for key, value in payload.items() if key in fields})
    except (TypeError, ValueError):
        return None


class AutonomyEngine:
    def __init__(
        self,
        *,
        budget: Optional[AutonomyBudget] = None,
        registry: Optional[ExperimentRegistry] = None,
        detector: Optional[KnowledgeGapDetector] = None,
        planner: Optional[ResearchPlanner] = None,
        evaluator: Optional[SelfEvaluator] = None,
        db_path: Optional[str] = None,
        store: Optional[AutonomyStore] = None,
        experiment_isolation_mode: str = "auto",
        allow_unisolated_experiments: bool = False,
        reflection_config: Optional[ReflectionConfig] = None,
    ) -> None:
        self.budget = budget or AutonomyBudget()
        self.registry = registry or ExperimentRegistry()
        self.detector = detector or KnowledgeGapDetector()
        self.planner = planner or ResearchPlanner()
        self.evaluator = evaluator or SelfEvaluator()
        # Subprocess isolation is the default in every profile (silent
        # included); degraded in-process execution needs explicit opt-in.
        self.executor = ApprovedExperimentExecutor(
            self.registry, self.budget,
            isolation_mode=experiment_isolation_mode,
            allow_unisolated=allow_unisolated_experiments)
        self.gaps: dict[str, KnowledgeGap] = {}
        self.plans: dict[str, ResearchPlan] = {}
        self.approvals: dict[str, ApprovalDecision] = {}
        self.results: dict[str, ExperimentResult] = {}
        self.evaluations: dict[str, SelfEvaluation] = {}
        self.reflection_config = reflection_config or ReflectionConfig()
        self.reflections: dict[str, ReflectionItem] = {}
        self.reflection_entries: dict[str, ReflectionEntry] = {}
        # Persisted daily token ledger for reflection products.
        self._reflection_ledger: dict[str, Any] = {
            "day": utc_today(),
            "consumed_tokens": 0,
        }
        self.audit: list[dict[str, Any]] = []
        # Persistence is on whenever a path/store is given (the sidecar
        # always passes the memory database path, silent profile included).
        # A store that fails to open or load must not take the engine down:
        # fall back to in-memory state and surface the error in status().
        self.store: Optional[AutonomyStore] = store
        self.persistence_error: Optional[str] = None
        if self.store is None and db_path:
            try:
                self.store = AutonomyStore(db_path)
            except (OSError, sqlite3.Error) as error:
                self.persistence_error = f"{type(error).__name__}: {error}"
        if self.store is not None:
            self._restore_state()

    # ------------------------------------------------------------ persistence
    def _restore_state(self) -> None:
        assert self.store is not None
        try:
            entities, audit = self.store.load()
        except sqlite3.Error as error:
            self.persistence_error = f"{type(error).__name__}: {error}"
            return
        for gap_id, payload in entities["gap"].items():
            gap = _restore(KnowledgeGap, payload)
            if gap is not None:
                self.gaps[gap_id] = gap
        for plan_id, payload in entities["plan"].items():
            plan = _restore(ResearchPlan, payload)
            if plan is not None:
                self.plans[plan_id] = plan
        for approval_id, payload in entities["approval"].items():
            approval = _restore(ApprovalDecision, payload)
            if approval is not None:
                self.approvals[approval_id] = approval
        for result_id, payload in entities["result"].items():
            result = _restore(ExperimentResult, payload)
            if result is not None:
                self.results[result_id] = result
        for evaluation_id, payload in entities["evaluation"].items():
            evaluation = _restore(SelfEvaluation, payload)
            if evaluation is not None:
                self.evaluations[evaluation_id] = evaluation
        # Budget caps come from the caller (config), consumed counters from
        # disk, so a restart cannot refill the hard budget.
        for reflection_id, payload in entities["reflection"].items():
            item = _restore(ReflectionItem, payload)
            if item is not None:
                self.reflections[reflection_id] = item
        for entry_id, payload in entities["reflection_entry"].items():
            entry = _restore(ReflectionEntry, payload)
            if entry is not None:
                self.reflection_entries[entry_id] = entry
        stored_ledger = entities["reflection_budget"].get("reflection_budget") or {}
        if stored_ledger.get("day") == utc_today():
            consumed = stored_ledger.get("consumed_tokens")
            if isinstance(consumed, (int, float)) and consumed >= 0:
                self._reflection_ledger["consumed_tokens"] = int(consumed)
        stored_budget = entities["budget"].get("budget") or {}
        for name in (
            "consumed_experiments",
            "consumed_tool_calls",
            "consumed_tokens",
            "consumed_duration_seconds",
        ):
            value = stored_budget.get(name)
            if isinstance(value, (int, float)) and value >= 0:
                setattr(self.budget, name, value)
        self.audit = audit

    def _persist(self, kind: str, entity_id: str, payload: dict[str, Any]) -> None:
        if self.store is None:
            return
        try:
            self.store.put(kind, entity_id, payload)
        except sqlite3.Error as error:
            self.persistence_error = f"{type(error).__name__}: {error}"

    def _persist_budget(self) -> None:
        self._persist("budget", "budget", self.budget.to_dict())

    # --------------------------------------------------------------- public API
    def register_experiment(self, spec: ExperimentSpec) -> None:
        self.registry.register(spec)

    def discover_gaps(self, context: GapContext) -> list[KnowledgeGap]:
        gaps = self.detector.discover(context)
        for gap in gaps:
            self.gaps[gap.gap_id] = gap
            self._persist("gap", gap.gap_id, gap.to_dict())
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
        self._persist("plan", plan.plan_id, plan.to_dict())
        self._persist("gap", gap.gap_id, gap.to_dict())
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
        self._persist("approval", decision.approval_id, decision.to_dict())
        self._persist("plan", plan.plan_id, plan.to_dict())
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

        try:
            result = self.executor.execute(
                plan=plan,
                approval=approval,
                experiment_name=experiment_name,
                payload=payload,
            )
        finally:
            # The executor reserves budget before running; persist the
            # counters even if execution raises, so a restart cannot
            # silently refill the hard budget.
            self._persist_budget()
        self.results[result.experiment_id] = result
        plan.status = "completed" if result.success else "failed"
        self._persist("result", result.experiment_id, result.to_dict())
        self._persist("plan", plan.plan_id, plan.to_dict())
        self._persist_budget()
        self._audit(
            "experiment_executed",
            purpose=plan.question,
            result={
                "experiment_id": result.experiment_id,
                "name": result.name,
                "success": result.success,
                "error": result.error,
                "evidence_count": len(result.evidence),
                "isolation": result.isolation,
                "read_only_verified": result.read_only_verified,
                "write_attempts": list(result.write_attempts),
                "timed_out": result.timed_out,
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
            self._persist("gap", gap.gap_id, gap.to_dict())
        self._persist("evaluation", evaluation.evaluation_id, evaluation.to_dict())
        self._persist("plan", plan.plan_id, plan.to_dict())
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

    # ------------------------------------------------------------- reflection
    def observe_task_signals(
        self, signals: dict[str, Any]
    ) -> list[ReflectionItem]:
        """Detect reflection triggers from recorded task signals and queue.

        Called by the host at task boundaries (complete / decide / start),
        never by the model.  Pending fingerprints deduplicate, and a
        fingerprint queued within the cooldown window is not re-queued, so
        the same repeated failure cannot spam every task start.
        """
        config = self.reflection_config
        if not config.enabled:
            return []
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        added: list[ReflectionItem] = []
        for trigger in detect_triggers(signals, config):
            duplicate = False
            for existing in self.reflections.values():
                if existing.fingerprint != trigger["fingerprint"]:
                    continue
                if existing.status == "pending":
                    duplicate = True
                    break
                created = parse_iso(existing.created_at)
                if created is not None and (
                    now - created
                ).total_seconds() < config.cooldown_seconds:
                    duplicate = True
                    break
            if duplicate:
                continue
            item = ReflectionItem(
                reflection_id=f"refl-{uuid.uuid4().hex[:12]}",
                fingerprint=trigger["fingerprint"],
                trigger=trigger["trigger"],
                task=trigger["task"][:500],
                priority=trigger["priority"],
                reason=trigger["reason"],
                session_id=str(signals.get("session_id") or ""),
                signals={
                    key: signals.get(key)
                    for key in (
                        "stop_reason",
                        "conflicts",
                        "confidence",
                        "evidence_coverage",
                        "consecutive_no_progress",
                        "unresolved_assumptions",
                        "conclusion",
                    )
                    if signals.get(key) is not None
                },
            )
            self.reflections[item.reflection_id] = item
            self._persist("reflection", item.reflection_id, item.to_dict())
            added.append(item)
        if added:
            self._audit(
                "reflection_queued",
                purpose="queue candidate reflections from anomalous task signals",
                result={
                    "queued": [item.reflection_id for item in added],
                    "triggers": [item.trigger for item in added],
                },
            )
        return added

    def process_pending_reflections(self) -> list[ReflectionEntry]:
        """Produce candidate entries at a task-start boundary.

        Bounded by entries-per-boundary, tokens-per-boundary and the
        persisted daily token ledger.  When the budget is exhausted the
        queue stays pending -- reflection stops, it does not borrow.
        Entries are candidates (unverified, not independent) and are
        never written to memory as fact.
        """
        config = self.reflection_config
        if not config.enabled or config.max_per_boundary <= 0:
            return []
        if self._reflection_ledger.get("day") != utc_today():
            self._reflection_ledger = {"day": utc_today(), "consumed_tokens": 0}
            self._persist_reflection_ledger()
        pending = sorted(
            (item for item in self.reflections.values() if item.status == "pending"),
            key=lambda item: (-item.priority, item.created_at, item.reflection_id),
        )
        produced: list[ReflectionEntry] = []
        boundary_tokens = 0
        for item in pending:
            if len(produced) >= config.max_per_boundary:
                break
            entry = build_entry(item)
            if boundary_tokens + entry.token_cost > config.max_tokens_per_boundary:
                continue
            if (
                int(self._reflection_ledger["consumed_tokens"]) + entry.token_cost
                > config.max_tokens_per_day
            ):
                break
            item.status = "done"
            item.processed_at = utc_now_iso()
            item.entry_id = entry.entry_id
            self.reflection_entries[entry.entry_id] = entry
            boundary_tokens += entry.token_cost
            self._reflection_ledger["consumed_tokens"] = (
                int(self._reflection_ledger["consumed_tokens"]) + entry.token_cost
            )
            self._persist("reflection", item.reflection_id, item.to_dict())
            self._persist("reflection_entry", entry.entry_id, entry.to_dict())
            self._persist_reflection_ledger()
            produced.append(entry)
        if produced:
            self._audit(
                "reflection_produced",
                purpose="produce candidate reflections at task-start boundary",
                result={
                    "entries": [entry.entry_id for entry in produced],
                    "triggers": [entry.trigger for entry in produced],
                    "token_cost": boundary_tokens,
                    "daily_consumed_tokens": self._reflection_ledger[
                        "consumed_tokens"
                    ],
                },
            )
        return produced

    def _persist_reflection_ledger(self) -> None:
        self._persist(
            "reflection_budget",
            "reflection_budget",
            dict(self._reflection_ledger),
        )

    def reflection_status(self) -> dict[str, Any]:
        config = self.reflection_config
        pending = sum(
            1 for item in self.reflections.values() if item.status == "pending"
        )
        consumed = (
            int(self._reflection_ledger.get("consumed_tokens") or 0)
            if self._reflection_ledger.get("day") == utc_today()
            else 0
        )
        return {
            "enabled": config.enabled,
            "pending": pending,
            "queued_total": len(self.reflections),
            "entries": len(self.reflection_entries),
            "max_per_boundary": config.max_per_boundary,
            "max_tokens_per_boundary": config.max_tokens_per_boundary,
            "max_tokens_per_day": config.max_tokens_per_day,
            "daily_consumed_tokens": consumed,
            "daily_remaining_tokens": max(
                0, config.max_tokens_per_day - consumed
            ),
            "cooldown_seconds": config.cooldown_seconds,
        }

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
            "persistent": self.store is not None,
            "persistence_error": self.persistence_error,
            "experiment_isolation": self.executor.isolation_status(),
            "reflection": self.reflection_status(),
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
        if self.store is not None:
            try:
                self.store.append_audit(entry)
            except sqlite3.Error as error:
                self.persistence_error = f"{type(error).__name__}: {error}"
