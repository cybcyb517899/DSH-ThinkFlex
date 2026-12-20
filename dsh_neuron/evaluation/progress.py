"""Progress estimation from sub-goals and information gains."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from ..complexity import clamp01


@dataclass
class ProgressAssessment:
    progress_estimate: float
    subgoals_completed: Optional[int] = None
    subgoals_total: Optional[int] = None
    new_information_count: int = 0
    note: str = ""


class ProgressEvaluator:
    """Estimate task progress from explicit sub-goals when available.

    When no sub-goal plan is supplied, progress increases by a bounded step for
    each new fact/evidence/constraint or changed conclusion.  The value is a
    heuristic for scheduling/visibility, not a claim of correctness.
    """

    def evaluate(
        self,
        previous_progress: float = 0.0,
        *,
        new_facts: Iterable[str] = (),
        new_evidence: Iterable[str] = (),
        new_constraints: Iterable[str] = (),
        conclusion_changed: bool = False,
        subgoals_completed: Optional[int] = None,
        subgoals_total: Optional[int] = None,
        progress_signal: bool = False,
    ) -> ProgressAssessment:
        if subgoals_completed is not None and subgoals_total is not None and subgoals_total > 0:
            ratio = clamp01(subgoals_completed / subgoals_total)
            return ProgressAssessment(
                progress_estimate=ratio,
                subgoals_completed=int(subgoals_completed),
                subgoals_total=int(subgoals_total),
                new_information_count=0,
                note="progress = completed_subgoals / total_subgoals",
            )
        signals = (
            len([item for item in new_facts if item])
            + len([item for item in new_evidence if item])
            + len([item for item in new_constraints if item])
        )
        delta = min(0.25, 0.08 * signals)
        if conclusion_changed:
            delta += 0.05
        if progress_signal:
            delta += 0.05
        return ProgressAssessment(
            progress_estimate=clamp01(previous_progress + delta),
            new_information_count=signals,
            note="progress += bounded information-gain step" if delta else "no progress signal",
        )
