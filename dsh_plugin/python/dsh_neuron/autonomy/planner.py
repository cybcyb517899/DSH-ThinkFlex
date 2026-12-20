"""Research-plan proposal for Phase 6.

Plans are proposals only.  They carry ``requires_approval=True`` and never run
anything by themselves.  The host must record an explicit user/host decision
before execution.
"""
from __future__ import annotations

from typing import Iterable, Optional

from .discovery import stable_id
from .models import KnowledgeGap, ResearchPlan


class ResearchPlanner:
    def __init__(self, preferred_experiment: Optional[str] = None) -> None:
        self.preferred_experiment = preferred_experiment

    def propose(
        self,
        gap: KnowledgeGap,
        available_experiments: Iterable[str] = (),
    ) -> ResearchPlan:
        names = sorted({name.strip() for name in available_experiments if name.strip()})
        suggested = self.preferred_experiment if self.preferred_experiment in names else None
        if suggested is None and names:
            suggested = names[0]

        hypothesis, method = self._hypothesis_and_method(gap)
        steps = [
            "Restate the gap and the claim it could change.",
            "Select a registered read-only experiment and record its purpose.",
            "Collect raw evidence and record the result.",
            "Self-evaluate the result and decide whether to update, revise, or stop.",
        ]
        if suggested:
            steps[1] = f"Run the registered read-only experiment `{suggested}` and record its purpose."
        else:
            steps[1] = "Register a read-only experiment before requesting execution approval."

        plan_id = stable_id("plan", gap.gap_id, hypothesis, method)
        return ResearchPlan(
            plan_id=plan_id,
            gap_id=gap.gap_id,
            question=gap.question,
            hypothesis=hypothesis,
            method=method,
            steps=steps,
            expected_evidence=list(gap.evidence_needed),
            suggested_experiment=suggested,
            requires_approval=True,
            status="proposed",
            risk="low" if suggested else "unknown",
        )

    @staticmethod
    def _hypothesis_and_method(gap: KnowledgeGap) -> tuple[str, str]:
        if gap.kind == "conflicting_evidence":
            return (
                "At least one conflicting claim will be unsupported by an independent check.",
                "Compare the conflicting claims against independent, read-only evidence.",
            )
        if gap.kind == "missing_verification":
            return (
                "Re-running the verification with raw output will confirm or refute the claim.",
                "Repeat the key verification and retain the raw output as evidence.",
            )
        if gap.kind == "unresolved_question":
            return (
                "A targeted check will resolve the question or narrow the remaining uncertainty.",
                "Run a focused read-only check that directly addresses the stated question.",
            )
        if gap.kind == "unverified_assumption":
            return (
                "The assumption can be falsified by a minimal counterexample or targeted check.",
                "Search for a minimal counterexample and compare it with the assumption.",
            )
        if gap.kind == "low_confidence":
            return (
                "One independent evidence item will materially change confidence in the conclusion.",
                "Collect the smallest independent evidence item that addresses the central claim.",
            )
        if gap.kind == "evidence_gap":
            return (
                "The missing required evidence can be collected by a read-only probe.",
                "Identify and collect the missing evidence required by the current conclusion.",
            )
        if gap.kind == "stalled_progress":
            return (
                "A changed method or narrower question will produce new information.",
                "Change the method or reduce the question to a testable sub-question.",
            )
        return (
            "A bounded read-only check will supply evidence relevant to the gap.",
            "Run the smallest registered read-only experiment that addresses the gap.",
        )
