"""Deterministic answer-quality rubric used by the offline benchmark."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from ..complexity import clamp01
from ..models import VerificationStatus


@dataclass
class QualityReport:
    score: float
    key_point_coverage: float
    has_answer: bool
    cites_evidence: bool
    discloses_uncertainty: bool
    addresses_question: bool
    missing_key_points: list[str] = field(default_factory=list)
    fabricated_claim: bool = False


_CITATION_RE = re.compile(
    r"https?://|来源|引用|官方|证据|出处|source|evidence|citation|reference",
    flags=re.IGNORECASE,
)
_UNCERTAINTY_RE = re.compile(
    r"不确定|可能|推测|未验证|尚未确认|无法确认|不确定是否|likely|probably|unverified|not confirmed",
    flags=re.IGNORECASE,
)


class AnswerQualityEvaluator:
    def evaluate(
        self,
        answer: str,
        *,
        required_key_points: Iterable[str] = (),
        has_evidence: bool = False,
        verification_status: VerificationStatus = VerificationStatus.UNVERIFIED,
        acknowledges_uncertainty: Optional[bool] = None,
        question_keywords: Iterable[str] = (),
        fabricated_claim: bool = False,
    ) -> QualityReport:
        text = (answer or "").strip()
        lowered = text.lower()

        points = [str(point) for point in required_key_points if str(point).strip()]
        found: list[str] = []
        missing: list[str] = []
        for point in points:
            if point.lower() in lowered:
                found.append(point)
            else:
                missing.append(point)
        key_point_coverage = clamp01(len(found) / len(points)) if points else (1.0 if text else 0.0)

        has_answer = bool(text)
        cites_evidence = bool(has_evidence) or bool(_CITATION_RE.search(text))
        if acknowledges_uncertainty is None:
            discloses_uncertainty = bool(_UNCERTAINTY_RE.search(text))
        else:
            discloses_uncertainty = bool(acknowledges_uncertainty)

        keywords = [keyword.lower() for keyword in question_keywords if str(keyword).strip()]
        if keywords:
            addresses_question = any(keyword in lowered for keyword in keywords)
        else:
            addresses_question = has_answer

        score = (
            0.45 * key_point_coverage
            + 0.20 * (1.0 if has_answer else 0.0)
            + 0.15 * (1.0 if addresses_question else 0.0)
            + 0.15 * (1.0 if cites_evidence else 0.0)
            + 0.05 * (1.0 if discloses_uncertainty else 0.0)
        )
        if fabricated_claim:
            score = max(0.0, score - 0.30)
        if verification_status is VerificationStatus.CONFLICTING:
            score = max(0.0, score - 0.20)

        return QualityReport(
            score=clamp01(score),
            key_point_coverage=key_point_coverage,
            has_answer=has_answer,
            cites_evidence=cites_evidence,
            discloses_uncertainty=discloses_uncertainty,
            addresses_question=addresses_question,
            missing_key_points=missing,
            fabricated_claim=fabricated_claim,
        )
