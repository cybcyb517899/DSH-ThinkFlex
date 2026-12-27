"""Cognitive Governor orchestration: the cognitive control loop."""
from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from .budget import BudgetManager
from .complexity import ComplexityEstimator, clamp01
from .confidence import ConfidenceAssessment, ConfidenceEvaluator, EvidenceItem
from .config import load_config
from .evaluation.progress import ProgressEvaluator
from .memory import MemoryEngine, MemoryRecord, NullMemoryEngine, record_from_session
from .memory.service import reasoning_record_from_snapshot
from .models import (
    Action,
    BudgetLevel,
    CognitionState,
    GovernorDecision,
    ReasoningBudget,
    ReasoningMode,
    StopReason,
    TaskContext,
    TaskType,
    VerificationStatus,
    jsonable,
    utc_now_iso,
)
from .reasoning import ReasoningController, ReasoningRegistry
from .repetition import ReasoningRound, RepetitionDetector, RepetitionVerdict
from .stop_controller import StopContext, StopController
from .task_classifier import ClassificationResult, TaskClassifier


_MODE_MIN_LEVEL = {
    ReasoningMode.FAST: BudgetLevel.LOW,
    ReasoningMode.STANDARD: BudgetLevel.MEDIUM,
    ReasoningMode.DEEP: BudgetLevel.HIGH,
    ReasoningMode.VERIFICATION: BudgetLevel.HIGH,
}


class AuditLog:
    """Append-only run log for every scheduling decision and budget event."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(self, event: str, **data: Any) -> None:
        self.events.append(
            {
                "seq": len(self.events) + 1,
                "time": utc_now_iso(),
                "event": event,
                "data": jsonable(data),
            }
        )

    def to_dict(self) -> list[dict[str, Any]]:
        return list(self.events)

    def __len__(self) -> int:
        return len(self.events)


@dataclass
class _VerificationData:
    total_key_steps: int = 0
    verified_key_steps: int = 0
    conflicts: int = 0
    unresolved_assumptions: list[str] = field(default_factory=list)
    external_info_needed: bool = False
    attempted: bool = False


class GovernorSession:
    """One governed task.  Created by :meth:`Governor.start_task`."""

    def __init__(
        self,
        governor: "Governor",
        task: TaskContext,
        classification: ClassificationResult,
        budget: ReasoningBudget,
        budget_level: BudgetLevel,
        session_id: Optional[str] = None,
    ) -> None:
        self.governor = governor
        self.session_id = session_id or f"gov-{uuid.uuid4().hex[:12]}"
        self.task = task
        self.classification = classification
        self.budget = budget
        self.budget_level = budget_level
        self.mode: ReasoningMode = task.reasoning_mode
        self.controller: ReasoningController = governor.reasoning.get(self.mode)
        self.state = CognitionState(current_stage=self.controller.initial_stage())
        self.initial_decision: Optional[GovernorDecision] = None
        self.last_decision: Optional[GovernorDecision] = None
        self.decisions: list[GovernorDecision] = []
        self.rounds: list[dict[str, Any]] = []

        self.repetition = RepetitionDetector(
            similarity_threshold=governor.config["repetition"]["similarity_threshold"],
            no_progress_threshold=governor.config["repetition"]["no_progress_threshold"],
            summary_max_chars=governor.config["repetition"]["summary_max_chars"],
        )
        self.progress_evaluator: ProgressEvaluator = governor.progress_evaluator
        self.confidence_evaluator: ConfidenceEvaluator = governor.confidence_evaluator

        self.evidence: list[Any] = []
        self.verification = _VerificationData()
        self.model_self_confidence: Optional[float] = None
        self.last_confidence: Optional[ConfidenceAssessment] = None
        self.stream_interrupted = False

        self.completed = False
        self.needs_user_input = False
        self.user_input_reason = ""
        self.tool_failed = False
        self.tool_failure_reason = ""
        self.safety_violation = False
        self.safety_reason = ""
        self.requires_confirmation = (
            task.error_cost >= governor.config["stop"]["confirmation_error_cost_threshold"]
        )
        self.paused = False
        self.user_stop = False
        self.completed_parts: list[str] = []
        self.unfinished_parts: list[str] = []
        self.final_conclusion: str = ""

        if classification.missing_information:
            self.needs_user_input = True
            self.user_input_reason = (
                classification.clarification_question
                or "当前问题缺少必要信息，请补充后再继续。"
            )
            self.state.current_stage = "clarification"

    # ---------------------------------------------------------------- logging
    def _log(self, event: str, **data: Any) -> None:
        self.governor.log.record(event, session_id=self.session_id, **data)

    # -------------------------------------------------------------- accounting
    def remaining_budget(self) -> dict[str, float]:
        return self.governor.budget_manager.remaining(self.budget)

    def record_model_call(self, tokens_used: int = 0) -> dict[str, float]:
        self.governor.budget_manager.record_model_call(self.budget, tokens_used)
        remaining = self.remaining_budget()
        self._log(
            "budget.model_call",
            tokens_used=int(tokens_used),
            consumed_model_calls=self.budget.consumed_model_calls,
            consumed_tokens=self.budget.consumed_tokens,
            remaining=remaining,
        )
        return remaining

    def record_tokens(self, tokens_used: int) -> dict[str, float]:
        """Record provider-reported output tokens for an already-counted model call."""
        self.governor.budget_manager.record_tokens(self.budget, tokens_used)
        remaining = self.remaining_budget()
        self._log(
            "budget.tokens",
            tokens_used=int(tokens_used),
            consumed_tokens=self.budget.consumed_tokens,
            remaining=remaining,
        )
        return remaining

    def record_tool_call(self, count: int = 1) -> dict[str, float]:
        self.governor.budget_manager.record_tool_call(self.budget, count)
        remaining = self.remaining_budget()
        self._log(
            "budget.tool_call",
            count=int(count),
            consumed_tool_calls=self.budget.consumed_tool_calls,
            remaining=remaining,
        )
        return remaining

    def record_elapsed(self, seconds: float) -> None:
        self.governor.budget_manager.record_elapsed(self.budget, seconds)
        self._log("budget.elapsed", seconds=float(seconds), remaining=self.remaining_budget())

    def record_retry(self) -> None:
        self.governor.budget_manager.record_retry(self.budget)
        self._log("budget.retry", consumed_retries=self.budget.consumed_retries)

    # -------------------------------------------------------- evidence / checks
    def set_evidence(self, evidence: Iterable[Any]) -> None:
        self.evidence = list(evidence)
        self._log("evidence.updated", count=len(self.evidence))

    def record_verification(
        self,
        *,
        total_key_steps: int,
        verified_key_steps: int,
        conflicts: int = 0,
        unresolved_assumptions: Sequence[str] = (),
        unresolved_questions: Sequence[str] = (),
        external_info_needed: bool = False,
        model_self_confidence: Optional[float] = None,
    ) -> None:
        self.verification.total_key_steps = max(0, int(total_key_steps))
        self.verification.verified_key_steps = max(0, int(verified_key_steps))
        self.verification.conflicts = max(0, int(conflicts))
        self.verification.unresolved_assumptions = [
            str(item) for item in unresolved_assumptions if str(item).strip()
        ]
        self.verification.external_info_needed = bool(external_info_needed)
        self.verification.attempted = True
        self.state.unresolved_questions = [
            str(item) for item in unresolved_questions if str(item).strip()
        ]
        if model_self_confidence is not None:
            self.model_self_confidence = clamp01(model_self_confidence)
            self.state.model_self_confidence = self.model_self_confidence
        self._log(
            "verification.recorded",
            total_key_steps=self.verification.total_key_steps,
            verified_key_steps=self.verification.verified_key_steps,
            conflicts=self.verification.conflicts,
            unresolved_assumptions=list(self.verification.unresolved_assumptions),
            unresolved_questions=list(self.state.unresolved_questions),
            external_info_needed=self.verification.external_info_needed,
            model_self_confidence=self.model_self_confidence,
        )

    # ------------------------------------------------------------ reasoning
    def observe_round(
        self,
        text: str,
        *,
        new_facts: Sequence[str] = (),
        new_evidence: Sequence[str] = (),
        new_constraints: Sequence[str] = (),
        conclusion: Optional[str] = None,
        conclusion_changed: bool = False,
        purpose: str = "explore",
        verification_added: bool = False,
        progress_signal: bool = False,
        subgoals_completed: Optional[int] = None,
        subgoals_total: Optional[int] = None,
        model_self_confidence: Optional[float] = None,
        summary: Optional[str] = None,
    ) -> RepetitionVerdict:
        round_data = ReasoningRound(
            text=text,
            summary=summary or "",
            new_facts=[str(item) for item in new_facts if str(item).strip()],
            new_evidence=[str(item) for item in new_evidence if str(item).strip()],
            new_constraints=[str(item) for item in new_constraints if str(item).strip()],
            conclusion=conclusion or "",
            conclusion_changed=bool(conclusion_changed),
            purpose=purpose,
            verification_added=bool(verification_added),
        )
        verdict = self.repetition.observe_round(round_data)

        previous_progress = self.state.progress_estimate
        assessment = self.progress_evaluator.evaluate(
            previous_progress,
            new_facts=round_data.new_facts,
            new_evidence=round_data.new_evidence,
            new_constraints=round_data.new_constraints,
            conclusion_changed=round_data.conclusion_changed,
            subgoals_completed=subgoals_completed,
            subgoals_total=subgoals_total,
            progress_signal=progress_signal,
        )
        self.state.progress_estimate = assessment.progress_estimate
        self.state.repetition_score = verdict.similarity_to_previous
        self.state.consecutive_invalid_repetitions = verdict.consecutive_no_progress
        if model_self_confidence is not None:
            self.model_self_confidence = clamp01(model_self_confidence)
            self.state.model_self_confidence = self.model_self_confidence

        record = {
            "round_index": verdict.round_index,
            "text": text,
            "summary": verdict.summary,
            "conclusion": round_data.conclusion,
            "purpose": round_data.purpose,
            "classification": verdict.classification.value,
            "similarity_to_previous": verdict.similarity_to_previous,
            "max_similarity": verdict.max_similarity,
            "has_new_information": verdict.has_new_information,
            "effective_progress": verdict.effective_progress,
            "consecutive_no_progress": verdict.consecutive_no_progress,
            "reason": verdict.reason,
            "progress_estimate": self.state.progress_estimate,
        }
        self.rounds.append(record)
        self._log("round.observed", **record)
        return verdict

    # --------------------------------------------------------- state setters
    def mark_completed(
        self,
        completed: bool = True,
        *,
        completed_parts: Optional[Sequence[str]] = None,
        unfinished_parts: Optional[Sequence[str]] = None,
        conclusion: str = "",
    ) -> None:
        self.completed = bool(completed)
        if conclusion:
            self.final_conclusion = str(conclusion)[:2000]
        if completed_parts is not None:
            self.completed_parts = [str(item) for item in completed_parts]
        if unfinished_parts is not None:
            self.unfinished_parts = [str(item) for item in unfinished_parts]
        self._log("task.completion", completed=self.completed,
                  completed_parts=self.completed_parts, unfinished_parts=self.unfinished_parts)

    def mark_needs_user_input(self, reason: str = "") -> None:
        self.needs_user_input = True
        self.user_input_reason = reason or self.user_input_reason
        self._log("task.needs_user_input", reason=self.user_input_reason)

    def mark_tool_failed(self, reason: str = "") -> None:
        self.tool_failed = True
        self.tool_failure_reason = reason or "工具调用失败。"
        self._log("task.tool_failed", reason=self.tool_failure_reason)

    def mark_safety_violation(self, reason: str = "") -> None:
        self.safety_violation = True
        self.safety_reason = reason or "违反安全与授权约束。"
        self._log("task.safety_violation", reason=self.safety_reason)

    def mark_requires_confirmation(self, required: bool = True) -> None:
        self.requires_confirmation = bool(required)
        self._log("task.requires_confirmation", required=self.requires_confirmation)

    def local_pause(self) -> None:
        self.paused = True
        self._log("task.paused")

    def local_resume(self) -> None:
        self.paused = False
        self._log("task.resumed")

    def local_stop(self) -> None:
        self.user_stop = True
        self._log("task.stop_requested")

    def set_stage(self, stage: str) -> None:
        self.state.current_stage = stage

    # ------------------------------------------------------------ confidence
    def assess_confidence(self) -> ConfidenceAssessment:
        assessment = self.confidence_evaluator.evaluate(
            self.evidence,
            total_key_steps=self.verification.total_key_steps,
            verified_key_steps=self.verification.verified_key_steps,
            conflicts=self.verification.conflicts,
            unresolved_assumptions=self.verification.unresolved_assumptions,
            unresolved_questions=self.state.unresolved_questions,
            external_info_needed=self.verification.external_info_needed,
            model_self_confidence=self.model_self_confidence,
            required_verification=self.task.required_verification,
        )
        self.last_confidence = assessment
        self.state.evidence_coverage = assessment.evidence_coverage
        self.state.confidence_estimate = assessment.confidence_estimate
        self.state.confidence_estimate_kind = assessment.estimate_kind
        self.state.confidence_calibrated = assessment.calibrated
        self.state.verification_status = assessment.verification_status
        return assessment

    # --------------------------------------------------------------- decide
    def decide(self) -> GovernorDecision:
        assessment = self.assess_confidence()
        budget_manager = self.governor.budget_manager
        exhausted_dimensions = budget_manager.exhausted_dimensions(self.budget)
        budget_exhausted = bool(exhausted_dimensions)
        paused = self.paused or self.governor.paused
        user_stop = self.user_stop or self.governor.stopped

        stop_decision = self.governor.stop_controller.decide(
            StopContext(
                state=self.state,
                budget=self.budget,
                budget_exhausted=budget_exhausted,
                exhausted_dimensions=exhausted_dimensions,
                completed=self.completed,
                required_verification=self.task.required_verification,
                verification_status=assessment.verification_status,
                confidence_estimate=assessment.confidence_estimate,
                evidence_coverage=assessment.evidence_coverage,
                invalid_repetition_streak=self.repetition.consecutive_invalid_repetitions,
                tool_failed=self.tool_failed,
                tool_failure_reason=self.tool_failure_reason,
                safety_violation=self.safety_violation,
                safety_reason=self.safety_reason,
                paused=paused,
                user_stop=user_stop,
                needs_user_input=self.needs_user_input,
                user_input_reason=self.user_input_reason,
                requires_confirmation=self.requires_confirmation,
                completed_parts=list(self.completed_parts),
                unfinished_parts=list(self.unfinished_parts),
                progress_estimate=self.state.progress_estimate,
            )
        )

        action = stop_decision.action
        if action is Action.VERIFY:
            self.mode = ReasoningMode.VERIFICATION
            self.controller = self.governor.reasoning.get(self.mode)
            self.task.reasoning_mode = self.mode
            self.state.current_stage = self.controller.initial_stage()
            next_mode: Optional[ReasoningMode] = ReasoningMode.VERIFICATION
        elif action is Action.CONTINUE:
            next_mode = self.mode
        elif action is Action.STOP and stop_decision.stop_reason is StopReason.COMPLETED:
            self.state.current_stage = "completed"
            next_mode = None
        elif action is Action.ASK_USER:
            self.state.current_stage = "clarification"
            next_mode = None
        elif action is Action.PAUSE:
            self.state.current_stage = "paused"
            next_mode = None
        elif action is Action.FAIL:
            self.state.current_stage = "failed"
            next_mode = None
        else:
            next_mode = None

        if stop_decision.stop_reason is not None:
            self.state.stop_reason = stop_decision.stop_reason

        # The high-error-cost flag stays visible on continue decisions so an
        # outer executor knows to gate any external write.
        requires_confirmation = stop_decision.requires_user_confirmation or (
            action is Action.CONTINUE and self.requires_confirmation
        )
        budget_remaining = self.remaining_budget()
        decision = GovernorDecision(
            action=action,
            reason=stop_decision.reason,
            next_mode=next_mode,
            remaining_budget=budget_remaining,
            requires_user_confirmation=requires_confirmation,
            stop_reason=stop_decision.stop_reason,
            details={
                **stop_decision.details,
                "mode": self.mode.value,
                "stage": self.state.current_stage,
                "budget_level": self.budget_level.value,
                "required_verification": self.task.required_verification,
                "verification_attempted": self.verification.attempted,
            },
        )
        self.decisions.append(decision)
        self.last_decision = decision
        self._log("decision", decision=decision)
        return decision

    # --------------------------------------------------------------- snapshot
    def classification_to_dict(self) -> dict[str, Any]:
        classification = self.classification
        return jsonable(
            {
                "task_type": classification.task_type,
                "metrics": classification.metrics,
                "estimated_complexity": classification.estimated_complexity,
                "complexity_score": classification.complexity.score,
                "complexity_level": classification.complexity.level,
                "weights": classification.complexity.weights,
                "uncertainty": classification.uncertainty,
                "error_cost": classification.error_cost,
                "required_verification": classification.required_verification,
                "recommended_reasoning_mode": classification.recommended_reasoning_mode,
                "missing_information": classification.missing_information,
                "clarification_question": classification.clarification_question,
                "classification_confidence": classification.classification_confidence,
                "matched_signals": classification.matched_signals,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return jsonable(
            {
                "session_id": self.session_id,
                "task": self.task,
                "classification": self.classification_to_dict(),
                "budget": self.budget,
                "budget_level": self.budget_level,
                "mode": self.mode,
                "state": self.state,
                "verification": {
                    "total_key_steps": self.verification.total_key_steps,
                    "verified_key_steps": self.verification.verified_key_steps,
                    "conflicts": self.verification.conflicts,
                    "unresolved_assumptions": list(self.verification.unresolved_assumptions),
                    "external_info_needed": self.verification.external_info_needed,
                    "attempted": self.verification.attempted,
                    "status": self.state.verification_status,
                },
                "evidence": self.evidence,
                "rounds": self.rounds,
                "decisions": [decision.to_dict() for decision in self.decisions],
                "initial_decision": self.initial_decision,
                "last_decision": self.last_decision,
                "completed": self.completed,
                "final_conclusion": self.final_conclusion,
                "stream_interrupted": self.stream_interrupted,
                "needs_user_input": self.needs_user_input,
                "requires_confirmation": self.requires_confirmation,
                "completed_parts": list(self.completed_parts),
                "unfinished_parts": list(self.unfinished_parts),
                "final_reason": self.last_decision.reason if self.last_decision else None,
            }
        )

    # ------------------------------------------------------- persistence
    def to_persisted_state(self) -> dict[str, Any]:
        """Serialize the mutable task state needed for restart recovery.

        The DSH plugin keeps the message transcript; this snapshot keeps the
        governor's task identity, remaining budget, evidence, verification and
        stop state.  It is intentionally explicit rather than a pickle so the
        SQLite task store remains inspectable and cross-platform.
        """
        return {
            "session_id": self.session_id,
            "task": self.task.to_dict(),
            "budget": self.budget.to_dict(),
            "budget_level": self.budget_level.value,
            "mode": self.mode.value,
            "state": self.state.to_dict(),
            "verification": jsonable(self.verification),
            "evidence": jsonable(self.evidence),
            "rounds": copy.deepcopy(self.rounds),
            "decisions": [decision.to_dict() for decision in self.decisions],
            "initial_decision": self.initial_decision.to_dict() if self.initial_decision else None,
            "last_decision": self.last_decision.to_dict() if self.last_decision else None,
            "completed": self.completed,
            "needs_user_input": self.needs_user_input,
            "user_input_reason": self.user_input_reason,
            "tool_failed": self.tool_failed,
            "tool_failure_reason": self.tool_failure_reason,
            "safety_violation": self.safety_violation,
            "safety_reason": self.safety_reason,
            "requires_confirmation": self.requires_confirmation,
            "paused": self.paused,
            "user_stop": self.user_stop,
            "completed_parts": list(self.completed_parts),
            "unfinished_parts": list(self.unfinished_parts),
            "model_self_confidence": self.model_self_confidence,
            "stream_interrupted": bool(getattr(self, "stream_interrupted", False)),
        }

    @staticmethod
    def _decision_from_dict(data: Optional[Mapping[str, Any]]) -> Optional[GovernorDecision]:
        if not data:
            return None
        return GovernorDecision(
            action=Action(data["action"]),
            reason=str(data.get("reason", "")),
            next_mode=ReasoningMode(data["next_mode"]) if data.get("next_mode") else None,
            remaining_budget=dict(data.get("remaining_budget") or {}),
            requires_user_confirmation=bool(data.get("requires_user_confirmation", False)),
            stop_reason=StopReason(data["stop_reason"]) if data.get("stop_reason") else None,
            details=dict(data.get("details") or {}),
        )

    @classmethod
    def from_persisted_state(
        cls,
        governor: "Governor",
        start_request: Mapping[str, Any],
        snapshot: Mapping[str, Any],
    ) -> "GovernorSession":
        """Rebuild a task session from a persisted snapshot.

        Classification is recomputed from the original task text; all mutable
        task state that affects future decisions is then restored from the
        snapshot.  This keeps a DSH restart from silently losing budget usage,
        evidence, verification or completion state.
        """
        session = governor.start_task(
            str(start_request.get("task") or ""),
            hints=start_request.get("hints") or {},
            user_limits=start_request.get("user_limits") or {},
            user_preferences=start_request.get("user_preferences") or {},
        )
        session_id = snapshot.get("session_id")
        if session_id:
            session.session_id = str(session_id)

        task_data = snapshot.get("task")
        if isinstance(task_data, Mapping):
            session.task = TaskContext(
                task_id=str(task_data.get("task_id") or session.task.task_id),
                user_input=str(task_data.get("user_input") or session.task.user_input),
                task_type=TaskType(str(task_data.get("task_type") or session.task.task_type.value)),
                complexity=float(task_data.get("complexity", session.task.complexity)),
                uncertainty=float(task_data.get("uncertainty", session.task.uncertainty)),
                error_cost=float(task_data.get("error_cost", session.task.error_cost)),
                reasoning_mode=ReasoningMode(
                    str(task_data.get("reasoning_mode") or session.task.reasoning_mode.value)
                ),
                created_at=str(task_data.get("created_at") or session.task.created_at),
                complexity_metrics=dict(task_data.get("complexity_metrics") or {}),
                required_verification=bool(task_data.get("required_verification", False)),
                budget_level=BudgetLevel(
                    str(task_data.get("budget_level") or session.task.budget_level.value)
                ),
                missing_information=bool(task_data.get("missing_information", False)),
            )

        if isinstance(snapshot.get("budget"), Mapping):
            session.budget = ReasoningBudget(**dict(snapshot["budget"]))
        if snapshot.get("budget_level"):
            session.budget_level = BudgetLevel(str(snapshot["budget_level"]))
        if snapshot.get("mode"):
            session.mode = ReasoningMode(str(snapshot["mode"]))
            session.controller = governor.reasoning.get(session.mode)

        state_data = snapshot.get("state")
        if isinstance(state_data, Mapping):
            session.state = CognitionState(
                current_stage=str(state_data.get("current_stage", "input")),
                progress_estimate=float(state_data.get("progress_estimate", 0.0)),
                evidence_coverage=float(state_data.get("evidence_coverage", 0.0)),
                confidence_estimate=float(state_data.get("confidence_estimate", 0.0)),
                repetition_score=float(state_data.get("repetition_score", 0.0)),
                unresolved_questions=[str(item) for item in state_data.get("unresolved_questions", [])],
                stop_reason=(
                    StopReason(str(state_data["stop_reason"]))
                    if state_data.get("stop_reason")
                    else None
                ),
                consecutive_invalid_repetitions=int(
                    state_data.get("consecutive_invalid_repetitions", 0)
                ),
                verification_status=VerificationStatus(
                    str(state_data.get("verification_status", VerificationStatus.UNVERIFIED.value))
                ),
                model_self_confidence=state_data.get("model_self_confidence"),
            )

        verification_data = snapshot.get("verification")
        if isinstance(verification_data, Mapping):
            session.verification = _VerificationData(
                total_key_steps=int(verification_data.get("total_key_steps", 0)),
                verified_key_steps=int(verification_data.get("verified_key_steps", 0)),
                conflicts=int(verification_data.get("conflicts", 0)),
                unresolved_assumptions=[
                    str(item) for item in verification_data.get("unresolved_assumptions", [])
                ],
                external_info_needed=bool(verification_data.get("external_info_needed", False)),
                attempted=bool(verification_data.get("attempted", False)),
            )

        session.evidence = [
            EvidenceItem(**dict(item))
            for item in snapshot.get("evidence", [])
            if isinstance(item, Mapping)
        ]
        session.rounds = copy.deepcopy(list(snapshot.get("rounds") or []))
        session.decisions = [
            decision
            for item in snapshot.get("decisions", [])
            if (decision := cls._decision_from_dict(item)) is not None
        ]
        session.initial_decision = cls._decision_from_dict(snapshot.get("initial_decision"))
        session.last_decision = cls._decision_from_dict(snapshot.get("last_decision"))

        for field_name in (
            "completed",
            "needs_user_input",
            "user_input_reason",
            "tool_failed",
            "tool_failure_reason",
            "safety_violation",
            "safety_reason",
            "requires_confirmation",
            "paused",
            "user_stop",
            "completed_parts",
            "unfinished_parts",
            "model_self_confidence",
            "stream_interrupted",
            "final_conclusion",
        ):
            if field_name in snapshot:
                setattr(session, field_name, snapshot[field_name])
        session.completed = bool(session.completed)
        session.needs_user_input = bool(session.needs_user_input)
        session.requires_confirmation = bool(session.requires_confirmation)
        session.paused = bool(session.paused)
        session.user_stop = bool(session.user_stop)
        session.completed_parts = [str(item) for item in session.completed_parts]
        session.unfinished_parts = [str(item) for item in session.unfinished_parts]
        return session

    # --------------------------------------------------------------- memory
    def persist_memory(self, *, include_reasoning: bool = True) -> list[MemoryRecord]:
        """Store this session as episodic and (optionally) reasoning memory.

        The default NullMemoryEngine silently drops the records, so this is
        safe for callers that have not configured a backend yet.
        """
        snapshot = self.to_dict()
        records = [record_from_session(self.session_id, snapshot)]
        if include_reasoning:
            records.append(reasoning_record_from_snapshot(self.session_id, snapshot))
        for record in records:
            self.governor.memory.store(record)
        self._log(
            "memory.persisted",
            records=[record.record_id for record in records],
            kinds=[record.kind for record in records],
        )
        return records

    def recall(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
    ) -> list[MemoryRecord]:
        """Search cross-task memories using the configured engine."""
        return list(self.governor.memory.search(query, limit=limit, kind=kind))


class Governor:
    """Top-level facade for classification, budgeting, reasoning and stopping."""

    def __init__(
        self,
        config: Optional[Mapping[str, Any]] = None,
        *,
        config_path: Optional[str] = None,
        memory: Optional[MemoryEngine] = None,
    ) -> None:
        if config is not None:
            self.config = copy.deepcopy(dict(config))
            # Merge over defaults so partial programmatic configs are usable.
            from .config import deep_merge, DEFAULT_CONFIG

            self.config = deep_merge(DEFAULT_CONFIG, self.config)
        else:
            self.config = load_config(config_path)
        self.memory: MemoryEngine = memory or NullMemoryEngine()
        self.log = AuditLog()
        self.reasoning = ReasoningRegistry()

        complexity_config = self.config["complexity"]
        self.complexity_estimator = ComplexityEstimator(
            weights=complexity_config["weights"],
            low_max=complexity_config["levels"]["low_max"],
            medium_max=complexity_config["levels"]["medium_max"],
            high_max=complexity_config["levels"]["high_max"],
        )
        self.classifier = TaskClassifier(
            self.complexity_estimator, self.config["mode_selection"]
        )
        self.budget_manager = BudgetManager.from_config(self.config)
        self.confidence_evaluator = ConfidenceEvaluator(
            weights=self.config["confidence"]["weights"],
            expected_evidence=self.config["confidence"]["expected_evidence"],
            assumption_penalty=self.config["confidence"]["assumption_penalty"],
            external_info_penalty=self.config["confidence"]["external_info_penalty"],
        )
        self.stop_controller = StopController(
            evidence_sufficiency_confidence=self.config["stop"]["evidence_sufficiency_confidence"],
            evidence_sufficiency_coverage=self.config["stop"]["evidence_sufficiency_coverage"],
            no_progress_threshold=self.config["repetition"]["no_progress_threshold"],
            confirmation_error_cost_threshold=self.config["stop"]["confirmation_error_cost_threshold"],
        )
        self.progress_evaluator = ProgressEvaluator()
        self._paused = False
        self._stopped = False

    # ------------------------------------------------------------- controls
    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def stopped(self) -> bool:
        return self._stopped

    def pause(self) -> None:
        self._paused = True
        self.log.record("global.pause")

    def resume(self) -> None:
        self._paused = False
        self.log.record("global.resume")

    def stop(self) -> None:
        self._stopped = True
        self.log.record("global.stop")

    def reset_controls(self) -> None:
        self._paused = False
        self._stopped = False
        self.log.record("global.reset_controls")

    # ------------------------------------------------------------- task start
    def _derive_budget_level(
        self, classification: ClassificationResult, mode: ReasoningMode
    ) -> BudgetLevel:
        level = classification.complexity.level
        mode_level = _MODE_MIN_LEVEL[mode]
        if mode is ReasoningMode.VERIFICATION and classification.error_cost >= 0.85:
            mode_level = BudgetLevel.CRITICAL
        return level if level.rank >= mode_level.rank else mode_level

    def start_task(
        self,
        user_input: str,
        *,
        task_id: Optional[str] = None,
        hints: Optional[Mapping[str, Any]] = None,
        user_limits: Optional[Mapping[str, Any]] = None,
        user_preferences: Optional[Mapping[str, Any]] = None,
    ) -> GovernorSession:
        classification = self.classifier.classify(user_input, hints)
        preferences = dict(user_preferences or {})

        mode = classification.recommended_reasoning_mode
        requested_mode = preferences.get("reasoning_depth") or preferences.get("reasoning_mode") or preferences.get("mode")
        if requested_mode is not None:
            try:
                mode = ReasoningMode(str(requested_mode).lower())
            except ValueError as error:
                raise ValueError(f"invalid reasoning depth/mode: {requested_mode!r}") from error

        budget_level = self._derive_budget_level(classification, mode)
        if preferences.get("budget_level") is not None:
            try:
                budget_level = BudgetLevel(str(preferences["budget_level"]).lower())
            except ValueError as error:
                raise ValueError(f"invalid budget level: {preferences['budget_level']!r}") from error

        task = TaskContext(
            task_id=task_id or f"task-{uuid.uuid4().hex[:12]}",
            user_input=user_input,
            task_type=classification.task_type,
            complexity=classification.estimated_complexity,
            uncertainty=classification.uncertainty,
            error_cost=classification.error_cost,
            reasoning_mode=mode,
            complexity_metrics=classification.metrics.to_dict(),
            required_verification=classification.required_verification,
            budget_level=budget_level,
            missing_information=classification.missing_information,
        )
        budget = self.budget_manager.allocate(budget_level, user_limits)
        session = GovernorSession(
            self, task, classification, budget, budget_level
        )
        self.log.record(
            "task.started",
            session_id=session.session_id,
            task=task,
            classification=session.classification_to_dict(),
            budget=budget,
            controller_plan=session.controller.plan().to_dict(),
        )
        session.initial_decision = session.decide()
        return session
