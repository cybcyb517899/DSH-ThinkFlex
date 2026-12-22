"""Heuristic source-credibility assessment for evidence items.

AP-001 evidence items carry a free-form ``reliability`` number and a ``kind``
(``model_claim`` / ``tool_result`` / ``independent_verification``).  This module
turns those provenance fields into an explicit, auditable credibility score so
the plugin can separate a model assertion from an independent local check or a
published paper.  It deliberately stays deterministic and dependency-free; it
is a triage aid, not a substitute for checking the source.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional
from urllib.parse import urlparse


@dataclass
class SourceCredibility:
    source: str
    kind: str
    independent: bool
    acquisition: str
    verification_status: str
    score: float
    label: str
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_BASE_BY_KIND = {
    "independent_verification": 0.92,
    "tool_result": 0.72,
    "model_claim": 0.38,
    "human": 0.60,
}
_BASE_BY_ACQUISITION = {
    "local_python_numpy": 0.88,
    "local_python": 0.82,
    "tool": 0.78,
    "web": 0.58,
    "unknown": 0.35,
}
_HIGH_CREDIBILITY_HOSTS = {
    "arxiv.org",
    "doi.org",
    "www.nature.com",
    "nature.com",
    "science.org",
    "www.science.org",
    "iopscience.iop.org",
    "journals.aps.org",
    "github.com",
}


def _host_score(source: str) -> tuple[float, str]:
    if not source:
        return 0.0, ""
    text = source.strip()
    if text.startswith(("results/", "scripts/", "local:")):
        return 0.06, "local artifact reference"
    try:
        host = urlparse(text).netloc.lower()
    except ValueError:
        return 0.0, ""
    if not host:
        return 0.0, ""
    if host in _HIGH_CREDIBILITY_HOSTS or host.endswith(".edu") or host.endswith(".gov"):
        return 0.08, f"recognized host {host}"
    return -0.04, f"unrecognized web host {host}"


def assess_source_credibility(
    *,
    source: str = "unknown",
    kind: str = "model_claim",
    independent: bool = True,
    acquisition: str = "unknown",
    verification_status: str = "unknown",
) -> SourceCredibility:
    """Return a deterministic 0..1 credibility score plus reasons."""
    score = _BASE_BY_KIND.get(kind, 0.35)
    reasons = [f"kind={kind} base={score:.2f}"]

    acquisition_score = _BASE_BY_ACQUISITION.get(acquisition, 0.35)
    score += 0.5 * (acquisition_score - 0.5)
    reasons.append(f"acquisition={acquisition} adjustment={0.5 * (acquisition_score - 0.5):+.2f}")

    host_adjustment, host_reason = _host_score(source)
    if host_adjustment:
        score += host_adjustment
        reasons.append(f"{host_reason} adjustment={host_adjustment:+.2f}")

    if not independent:
        score -= 0.18
        reasons.append("not independent adjustment=-0.18")

    if verification_status == "verified":
        score += 0.08
        reasons.append("verification_status=verified adjustment=+0.08")
    elif verification_status == "conflict":
        score -= 0.20
        reasons.append("verification_status=conflict adjustment=-0.20")
    elif verification_status in {"unverified", "unknown"}:
        score -= 0.05
        reasons.append(f"verification_status={verification_status} adjustment=-0.05")

    score = max(0.0, min(1.0, score))
    if score >= 0.80:
        label = "high"
    elif score >= 0.55:
        label = "medium"
    else:
        label = "low"
    return SourceCredibility(
        source=source,
        kind=kind,
        independent=bool(independent),
        acquisition=acquisition,
        verification_status=verification_status,
        score=round(score, 4),
        label=label,
        reasons=reasons,
    )


def assess_evidence_item(item: Any) -> SourceCredibility:
    """Convenience wrapper accepting an EvidenceItem or mapping."""
    if isinstance(item, dict):
        get = item.get
    else:
        get = lambda key, default=None: getattr(item, key, default)
    return assess_source_credibility(
        source=str(get("source", "unknown") or "unknown"),
        kind=str(get("kind", "model_claim") or "model_claim"),
        independent=bool(get("independent", True)),
        acquisition=str(get("acquisition", "unknown") or "unknown"),
        verification_status=str(get("verification_status", "unknown") or "unknown"),
    )
