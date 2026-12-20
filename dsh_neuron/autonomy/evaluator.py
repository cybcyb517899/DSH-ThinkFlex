"""Evidence-based self-evaluation for approved experiments."""
from __future__ import annotations

import uuid
from typing import Any, Optional

from ..models import utc_now_iso
from .models import ExperimentResult, ResearchPlan, SelfEvaluation

VALID_VERDICTS = ("supported", "refuted", "inconclusive", "failed")


class SelfEvaluator:
    """Convert an experiment result into a bounded confidence update.

    The evaluator is deliberately conservative: without a directional verdict or
    evidence it reports ``inconclusive`` rather than inventing support.
    """

    def evaluate(
        self,
        plan: ResearchPlan,
        result: ExperimentResult,
        confidence_before: float,
        *,
        confidence_after: Optional[float] = None,
    ) -> SelfEvaluation:
        if not 0.0 <= confidence_before <= 1.0:
            raise ValueError("confidence_before must be in [0, 1]")

        outcome = self._outcome(result)
        delta = self._delta(result, outcome)
        if confidence_after is None:
            confidence_after = max(0.0, min(1.0, confidence_before + delta))
        elif not 0.0 <= confidence_after <= 1.0:
            raise ValueError("confidence_after must be in [0, 1]")

        lessons = self._lessons(result, outcome)
        next_action = self._next_action(result, outcome)
        rationale = self._rationale(result, outcome)

        return SelfEvaluation(
            evaluation_id=f"eval-{uuid.uuid4().hex[:12]}",
            plan_id=plan.plan_id,
            experiment_id=result.experiment_id,
            gap_id=plan.gap_id,
            outcome=outcome,
            success=result.success,
            confidence_before=confidence_before,
            confidence_after=confidence_after,
            evidence=list(result.evidence),
            lessons=lessons,
            next_action=next_action,
            rationale=rationale,
            created_at=utc_now_iso(),
        )

    @staticmethod
    def _outcome(result: ExperimentResult) -> str:
        if not result.success:
            return "failed"
        verdict = result.output.get("verdict")
        if isinstance(verdict, str) and verdict in VALID_VERDICTS:
            return verdict
        supported = result.output.get("supported")
        if isinstance(supported, bool):
            return "supported" if supported else "refuted"
        return "inconclusive"

    @staticmethod
    def _delta(result: ExperimentResult, outcome: str) -> float:
        explicit = result.output.get("confidence_delta")
        if isinstance(explicit, (int, float)):
            return float(explicit)
        return {
            "supported": 0.15,
            "refuted": -0.15,
            "inconclusive": 0.0,
            "failed": -0.05,
        }.get(outcome, 0.0)

    @staticmethod
    def _lessons(result: ExperimentResult, outcome: str) -> list[str]:
        if outcome == "supported":
            lessons = ["Evidence supports the hypothesis; update the belief and retain the source."]
        elif outcome == "refuted":
            lessons = ["Evidence contradicts the hypothesis; revise the hypothesis or plan."]
        elif outcome == "inconclusive":
            lessons = [
                "The experiment completed without a directional answer; refine the question or evidence."
            ]
        else:
            lessons = ["The experiment failed; inspect the error before retrying."]
        if result.error:
            lessons.append(f"Failure detail: {result.error}")
        return lessons

    @staticmethod
    def _next_action(result: ExperimentResult, outcome: str) -> str:
        if outcome == "supported":
            return "update_belief"
        if outcome == "refuted":
            return "revise_hypothesis"
        if outcome == "inconclusive":
            return "refine_plan"
        return "request_user_input" if result.error else "refine_plan"

    @staticmethod
    def _rationale(result: ExperimentResult, outcome: str) -> str:
        evidence_count = len(result.evidence)
        if result.error:
            return (
                f"Experiment {result.name!r} failed with {result.error!r}; "
                "no directional conclusion was drawn."
            )
        return (
            f"Experiment {result.name!r} returned verdict {outcome!r} "
            f"with {evidence_count} evidence item(s)."
        )
