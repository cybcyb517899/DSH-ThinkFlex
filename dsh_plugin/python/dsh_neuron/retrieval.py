"""Retrieve and rank real-case evidence for a hypothesis.

The plugin cannot browse by itself.  Instead it accepts candidate cases (for
example the results of a web/literature search made by the agent) and ranks
them against the hypothesis, separating supporting from opposing evidence.  The
rank combines token overlap with the source-credibility triage so a relevant
but low-quality claim does not outrank an independent local result.

AP-001 is the training fixture: an offset-circle explanation (support) versus
the direct 132-point shell trace and the uniform-shrink model (both against).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Iterable

from .credibility import assess_source_credibility, derive_independence


_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "of", "on", "or", "that", "the", "this", "to", "was", "were",
    "with", "we", "our", "can", "may", "not", "but", "if", "then", "than",
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in _TOKEN_RE.findall((text or "").lower())
        if token not in _STOPWORDS
    }


@dataclass
class RankedCase:
    title: str
    summary: str
    source: str
    stance: str
    kind: str
    acquisition: str
    independent: bool
    direct: bool
    reproducible: bool
    alternative: str
    verification_status: str
    relevance: float
    credibility: float
    credibility_label: str
    score: float
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def rank_cases(
    query: str,
    candidates: Iterable[dict[str, Any]],
    *,
    limit: int = 10,
) -> dict[str, Any]:
    """Rank candidate cases and split them into evidence groups."""
    query_tokens = _tokens(query)
    ranked: list[RankedCase] = []
    for candidate in candidates or []:
        if not isinstance(candidate, dict):
            continue
        title = str(candidate.get("title") or "")
        summary = str(candidate.get("summary") or "")
        source = str(
            candidate.get("source")
            or candidate.get("url")
            or candidate.get("source_id")
            or "unknown"
        )
        stance = str(
            candidate.get("stance") or candidate.get("direction") or "unknown"
        ).lower()
        if stance not in {"support", "against", "unknown"}:
            stance = "unknown"

        title_tokens = _tokens(title)
        summary_tokens = _tokens(summary)
        source_tokens = _tokens(source)
        weighted = 0.0
        for token in query_tokens:
            if token in title_tokens:
                weighted += 2.0
            if token in summary_tokens:
                weighted += 1.0
            if token in source_tokens:
                weighted += 0.5
        relevance = (
            min(1.0, weighted / (2.0 * len(query_tokens))) if query_tokens else 0.0
        )

        # Candidates are model-supplied: declared independence is recorded
        # in reasons, the scored value is host-derived from provenance.
        derived_independent, independence_basis = derive_independence(
            kind=str(candidate.get("kind") or "tool_result"),
            acquisition=str(candidate.get("acquisition") or "unknown"),
            source=source,
            source_id=str(candidate.get("source_id") or ""),
        )
        cred = assess_source_credibility(
            source=source,
            kind=str(candidate.get("kind") or "tool_result"),
            independent=derived_independent,
            acquisition=str(candidate.get("acquisition") or "unknown"),
            verification_status=str(
                candidate.get("verification_status") or "unknown"
            ),
        )
        score = round(0.65 * relevance + 0.35 * cred.score, 4)
        reasons = [
            f"relevance={relevance:.2f}",
            f"credibility={cred.score:.2f} ({cred.label})",
            f"independence={independence_basis}",
        ]
        if stance != "unknown":
            reasons.append(f"stance={stance}")
        ranked.append(
            RankedCase(
                title=title,
                summary=summary,
                source=source,
                stance=stance,
                kind=str(candidate.get("kind") or "tool_result"),
                acquisition=str(candidate.get("acquisition") or "unknown"),
                independent=derived_independent,
                direct=bool(candidate.get("direct", False)),
                reproducible=bool(candidate.get("reproducible", False)),
                alternative=str(candidate.get("alternative") or ""),
                verification_status=str(
                    candidate.get("verification_status") or "unknown"
                ),
                relevance=round(relevance, 4),
                credibility=cred.score,
                credibility_label=cred.label,
                score=score,
                reasons=reasons,
            )
        )

    ranked.sort(key=lambda item: (item.score, item.credibility), reverse=True)
    ranked = ranked[: max(1, int(limit or 10))]
    return {
        "query": query,
        "ranked": [item.to_dict() for item in ranked],
        "supporting_evidence": [item.to_dict() for item in ranked if item.stance == "support"],
        "counter_evidence": [item.to_dict() for item in ranked if item.stance == "against"],
        "unknown_stance": [item.to_dict() for item in ranked if item.stance == "unknown"],
    }
