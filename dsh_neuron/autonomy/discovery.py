"""Deterministic knowledge-gap discovery for Phase 6.

The detector never invents research questions when the task has explicit
unresolved items or concrete verification gaps.  Generic low-confidence gaps are
only produced when no more specific signal exists.
"""
from __future__ import annotations

import hashlib
from typing import Any

from .models import GapContext, KnowledgeGap


def stable_id(prefix: str, *parts: str) -> str:
    payload = "|".join(part.strip().casefold() for part in parts)
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


class KnowledgeGapDetector:
    """Turn confidence/verification/repetition signals into prioritized gaps."""

    def __init__(self, confidence_threshold: float = 0.55, coverage_threshold: float = 0.5) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be in [0, 1]")
        if not 0.0 <= coverage_threshold <= 1.0:
            raise ValueError("coverage_threshold must be in [0, 1]")
        self.confidence_threshold = confidence_threshold
        self.coverage_threshold = coverage_threshold

    def discover(self, context: GapContext) -> list[KnowledgeGap]:
        gaps: list[KnowledgeGap] = []
        seen: set[str] = set()

        def add(
            kind: str,
            question: str,
            reason: str,
            priority: float,
            evidence_needed: list[str],
        ) -> None:
            normalized = question.strip().casefold()
            if not normalized or normalized in seen:
                return
            seen.add(normalized)
            gaps.append(
                KnowledgeGap(
                    gap_id=stable_id("gap", context.task, kind, question),
                    task=context.task,
                    kind=kind,
                    question=question.strip(),
                    reason=reason,
                    priority=max(0.0, min(1.0, priority)),
                    confidence=context.confidence,
                    evidence_coverage=context.evidence_coverage,
                    evidence_needed=evidence_needed,
                    context={
                        "task": context.task,
                        "known_facts": list(context.known_facts),
                        "metadata": dict(context.metadata),
                    },
                )
            )

        shared_evidence = list(context.required_evidence)
        for conflict in context.conflicts:
            add(
                "conflicting_evidence",
                f"Which claim is supportable: {conflict}",
                "Two or more pieces of evidence or claims conflict.",
                0.95,
                shared_evidence or ["an independent source that addresses both claims"],
            )
        for missing in context.missing_verification:
            add(
                "missing_verification",
                f"How can this unverified claim be checked: {missing}",
                "A key step or claim has no recorded verification.",
                0.85,
                shared_evidence or ["raw output of the key verification step"],
            )
        for question in context.unresolved_questions:
            add(
                "unresolved_question",
                question,
                "The task still lists this question as unresolved.",
                0.75,
                shared_evidence or ["a targeted check or independent evidence item"],
            )
        for assumption in context.unresolved_assumptions:
            add(
                "unverified_assumption",
                f"What would falsify the assumption: {assumption}",
                "An assumption is load-bearing but has not been tested.",
                0.65,
                shared_evidence or ["a minimal counterexample or targeted check"],
            )

        if not gaps:
            if context.confidence < self.confidence_threshold:
                add(
                    "low_confidence",
                    "What evidence would most increase confidence in the current conclusion?",
                    "The current confidence estimate is below the configured threshold.",
                    0.6 + (1.0 - context.confidence) * 0.3,
                    shared_evidence or ["one independent evidence item"],
                )
            if context.evidence_coverage < self.coverage_threshold:
                add(
                    "evidence_gap",
                    "Which required evidence is missing from the current conclusion?",
                    "Evidence coverage is below the configured threshold.",
                    0.55 + (1.0 - context.evidence_coverage) * 0.3,
                    shared_evidence or ["the missing required evidence"],
                )

        if context.consecutive_no_progress >= 2:
            add(
                "stalled_progress",
                "What different method or narrower question would produce new information?",
                "Consecutive reasoning rounds have produced no effective progress.",
                0.7,
                shared_evidence or ["new evidence or a changed method"],
            )

        gaps.sort(key=lambda gap: (-gap.priority, gap.gap_id))
        return gaps
