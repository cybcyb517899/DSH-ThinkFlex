"""Stop Controller: turns state/budget/evidence into a stop or continue action."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .models import (
    Action,
    CognitionState,
    ReasoningBudget,
    ReasoningMode,
    StopReason,
    VerificationStatus,
)


@dataclass
class StopContext:
    state: CognitionState
    budget: ReasoningBudget
    budget_exhausted: bool = False
    exhausted_dimensions: list[str] = field(default_factory=list)
    completed: bool = False
    required_verification: bool = False
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    confidence_estimate: float = 0.0
    evidence_coverage: float = 0.0
    invalid_repetition_streak: int = 0
    tool_failed: bool = False
    tool_failure_reason: str = ""
    safety_violation: bool = False
    safety_reason: str = ""
    paused: bool = False
    user_stop: bool = False
    needs_user_input: bool = False
    user_input_reason: str = ""
    requires_confirmation: bool = False
    completed_parts: list[str] = field(default_factory=list)
    unfinished_parts: list[str] = field(default_factory=list)
    progress_estimate: float = 0.0


@dataclass
class StopDecision:
    action: Action
    stop_reason: Optional[StopReason]
    reason: str
    requires_user_confirmation: bool = False
    next_mode: Optional[ReasoningMode] = None
    details: dict = field(default_factory=dict)


class StopController:
    def __init__(
        self,
        *,
        evidence_sufficiency_confidence: float = 0.85,
        evidence_sufficiency_coverage: float = 0.60,
        no_progress_threshold: int = 2,
        confirmation_error_cost_threshold: float = 0.70,
    ) -> None:
        self.evidence_sufficiency_confidence = float(evidence_sufficiency_confidence)
        self.evidence_sufficiency_coverage = float(evidence_sufficiency_coverage)
        self.no_progress_threshold = int(no_progress_threshold)
        self.confirmation_error_cost_threshold = float(confirmation_error_cost_threshold)

    def _details(self, ctx: StopContext, **extra: object) -> dict:
        details = {
            "exhausted_dimensions": list(ctx.exhausted_dimensions),
            "progress_estimate": ctx.progress_estimate,
            "invalid_repetition_streak": ctx.invalid_repetition_streak,
            "verification_status": ctx.verification_status.value,
            "confidence_estimate": ctx.confidence_estimate,
            "evidence_coverage": ctx.evidence_coverage,
            "completed_parts": list(ctx.completed_parts),
            "unfinished_parts": list(ctx.unfinished_parts),
        }
        details.update(extra)
        return details

    def decide(self, ctx: StopContext) -> StopDecision:
        # 1. Safety and failure conditions always dominate.
        if ctx.safety_violation:
            return StopDecision(
                action=Action.FAIL,
                stop_reason=StopReason.FAILED,
                reason=ctx.safety_reason or "操作违反安全约束，停止执行。",
                details=self._details(ctx, cause="safety_violation"),
            )
        if ctx.paused:
            return StopDecision(
                action=Action.PAUSE,
                stop_reason=StopReason.PAUSED,
                reason="已按用户或全局请求暂停。",
                details=self._details(ctx, cause="paused"),
            )
        if ctx.user_stop:
            return StopDecision(
                action=Action.STOP,
                stop_reason=StopReason.PAUSED,
                reason="已按用户或全局请求停止。",
                details=self._details(ctx, cause="user_stop"),
            )
        if ctx.tool_failed:
            return StopDecision(
                action=Action.FAIL,
                stop_reason=StopReason.FAILED,
                reason=ctx.tool_failure_reason or "工具调用失败，无法继续。",
                details=self._details(ctx, cause="tool_failure"),
            )
        if ctx.needs_user_input:
            return StopDecision(
                action=Action.ASK_USER,
                stop_reason=StopReason.NEEDS_USER_INPUT,
                reason=ctx.user_input_reason or "需要用户补充信息后才能继续。",
                details=self._details(ctx, cause="needs_user_input"),
            )

        # 2. Completion.  A completed task still needs confirmation or
        # verification when the policy requires them.
        if ctx.completed:
            if ctx.required_verification and ctx.verification_status is not VerificationStatus.VERIFIED:
                if ctx.budget_exhausted:
                    return self._budget_exhausted(ctx, extra_cause="completion_verification_unavailable")
                return StopDecision(
                    action=Action.VERIFY,
                    stop_reason=StopReason.NEEDS_VERIFICATION,
                    reason="任务已给出结果，但要求的验证尚未完成，进入验证步骤。",
                    next_mode=ReasoningMode.VERIFICATION,
                    details=self._details(ctx, cause="completion_needs_verification"),
                )
            if ctx.requires_confirmation:
                return StopDecision(
                    action=Action.ASK_USER,
                    stop_reason=StopReason.NEEDS_USER_INPUT,
                    reason="结果已生成，但该操作错误成本高，执行前需要用户确认。",
                    requires_user_confirmation=True,
                    details=self._details(ctx, cause="confirmation_required"),
                )
            return StopDecision(
                action=Action.STOP,
                stop_reason=StopReason.COMPLETED,
                reason="任务已完成。",
                details=self._details(ctx, cause="completed"),
            )

        # 3. Budget exhaustion is not task success.
        if ctx.budget_exhausted:
            return self._budget_exhausted(ctx, extra_cause="budget_exhausted")

        # 4. Repeated invalid reasoning triggers evaluation, but valid
        # rechecks are never stopped here.
        if ctx.invalid_repetition_streak >= self.no_progress_threshold:
            if ctx.required_verification and ctx.verification_status is not VerificationStatus.VERIFIED:
                return StopDecision(
                    action=Action.VERIFY,
                    stop_reason=StopReason.NEEDS_VERIFICATION,
                    reason=(
                        "连续多轮没有有效进展，但仍有待验证事项；先转入验证步骤，而不是继续重复推理。"
                    ),
                    next_mode=ReasoningMode.VERIFICATION,
                    details=self._details(ctx, cause="no_progress_needs_verification"),
                )
            return StopDecision(
                action=Action.STOP,
                stop_reason=StopReason.NO_PROGRESS,
                reason=(
                    f"连续 {ctx.invalid_repetition_streak} 轮没有有效进展（仅改写措辞、没有新事实/证据/约束），"
                    "停止重复推理。"
                ),
                details=self._details(ctx, cause="no_progress"),
            )

        # 5. Evidence sufficiency can close a task that the model did not
        # explicitly mark complete, but only with verified/high-quality evidence.
        verification_ok = (
            not ctx.required_verification
            or ctx.verification_status is VerificationStatus.VERIFIED
        )
        if (
            verification_ok
            and ctx.confidence_estimate >= self.evidence_sufficiency_confidence
            and ctx.evidence_coverage >= self.evidence_sufficiency_coverage
        ):
            return StopDecision(
                action=Action.STOP,
                stop_reason=StopReason.COMPLETED,
                reason="现有证据已足以支持答案，停止继续推理。",
                details=self._details(ctx, cause="evidence_sufficient"),
            )

        return StopDecision(
            action=Action.CONTINUE,
            stop_reason=None,
            reason="继续执行当前推理模式。",
            next_mode=None,
            details=self._details(ctx, cause="continue"),
        )

    def _budget_exhausted(self, ctx: StopContext, extra_cause: str) -> StopDecision:
        dims = "、".join(ctx.exhausted_dimensions) if ctx.exhausted_dimensions else "预算"
        parts: list[str] = [f"预算耗尽（{dims}）"]
        if ctx.completed:
            parts.append("任务结果已生成，但要求的验证/确认无法在剩余预算内完成")
        else:
            parts.append("任务可能尚未完成")
        if ctx.completed_parts:
            parts.append("已完成：" + "；".join(ctx.completed_parts))
        if ctx.unfinished_parts:
            parts.append("未完成：" + "；".join(ctx.unfinished_parts))
        parts.append(f"进度约 {ctx.progress_estimate:.0%}")
        return StopDecision(
            action=Action.STOP,
            stop_reason=StopReason.BUDGET_EXHAUSTED,
            reason="，".join(parts) + "。",
            requires_user_confirmation=False,
            details=self._details(
                ctx,
                cause=extra_cause,
                budget=ctx.budget.to_dict(),
            ),
        )
