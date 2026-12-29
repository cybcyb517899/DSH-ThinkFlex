"""Confidence evaluation that separates objective verification from self-report."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from .complexity import clamp01
from .credibility import derive_independence
from .models import VerificationStatus


@dataclass(frozen=True)
class EvidenceItem:
    source: str
    claim: str
    reliability: float = 0.5
    independent: bool = False
    declared_independent: Optional[bool] = None
    independence_basis: str = ""
    kind: Optional[str] = None
    source_id: str = ""
    acquisition: str = "unknown"
    observed_at: str = ""
    verification_status: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "reliability", clamp01(self.reliability))
        if self.kind is not None:
            object.__setattr__(self, "kind", str(self.kind).lower())
        if self.verification_status is not None:
            object.__setattr__(self, "verification_status", str(self.verification_status).lower())

    @property
    def provenance_declared(self) -> bool:
        return self.kind is not None or self.verification_status is not None

    def effective_reliability(self) -> float:
        """Return a conservative reliability after provenance and verification caps.

        Calling code that has not declared provenance yet keeps the legacy
        behavior.  The DSH plugin always supplies ``kind`` and
        ``verification_status``; those declarations are capped so a model cannot
        make an assertion, an unverified tool result or an unknown source
        reliable merely by filling in ``reliability``.
        """
        if not self.provenance_declared:
            value = self.reliability
            if not self.independent:
                value *= 0.30
            return clamp01(value)
        value = self.reliability
        kind = self.kind or "unknown"
        status = self.verification_status or "unknown"
        if kind == "model_claim":
            value = min(value, 0.35)
        elif kind == "tool_result":
            value = min(value, 0.75)
        elif kind != "independent_verification":
            value = min(value, 0.25)
        if status == "verified":
            value = min(value, 0.75) if kind != "independent_verification" else value
        elif status == "unverified":
            value = min(value, 0.50)
        elif status == "conflict":
            value = 0.0
        else:
            value = min(value, 0.25)
        if not self.independent:
            value *= 0.5
        return clamp01(value)


@dataclass
class ConfidenceAssessment:
    confidence_estimate: float
    evidence_coverage: float
    unresolved_questions: list[str]
    verification_status: VerificationStatus
    model_self_confidence: Optional[float] = None
    verified_fraction: float = 0.0
    conflicts: int = 0
    unresolved_assumptions: list[str] = field(default_factory=list)
    external_info_needed: bool = False
    required_verification: bool = False
    components: dict[str, float] = field(default_factory=dict)
    estimate_kind: str = "heuristic_estimate"
    calibrated: bool = False

    @property
    def verified(self) -> bool:
        return self.verification_status is VerificationStatus.VERIFIED


DEFAULT_CONFIDENCE_WEIGHTS = {
    "evidence_coverage": 0.45,
    "verified_fraction": 0.45,
    "conflict_avoidance": 0.10,
}


def _coerce_evidence(value: Any) -> EvidenceItem:
    if isinstance(value, EvidenceItem):
        return value
    if isinstance(value, Mapping):
        # Mapping input is untrusted (it may come straight from the model):
        # a declared ``independent`` is recorded, never trusted.  Host code
        # that has a real basis constructs EvidenceItem directly or passes
        # ``independence_basis`` from derive_independence.
        derived, basis = derive_independence(
            kind=str(value.get("kind") or "model_claim"),
            acquisition=str(value.get("acquisition", "unknown")),
            source=str(value.get("source", "unknown")),
            source_id=str(value.get("source_id", "")),
            host_tool_dispatch=bool(value.get("_host_tool_dispatch", False)),
            dispatched_tools=value.get("_dispatched_tools") or (),
        )
        return EvidenceItem(
            source=str(value.get("source", "unknown")),
            claim=str(value.get("claim", "")),
            reliability=float(value.get("reliability", 0.5)),
            independent=derived,
            declared_independent=(
                bool(value["independent"]) if value.get("independent") is not None else None
            ),
            independence_basis=basis,
            kind=value.get("kind"),
            source_id=str(value.get("source_id", "")),
            acquisition=str(value.get("acquisition", "unknown")),
            observed_at=str(value.get("observed_at", "")),
            verification_status=value.get("verification_status"),
        )
    raise TypeError(f"unsupported evidence item: {type(value)!r}")


class ConfidenceEvaluator:
    """Compute an objective confidence estimate and a verification status.

    The model's self-reported confidence is stored as advisory data only.  It
    never changes ``confidence_estimate`` and is never sufficient by itself to
    justify stopping (spec section 3.5).
    """

    def __init__(
        self,
        weights: Optional[Mapping[str, float]] = None,
        expected_evidence: int = 3,
        assumption_penalty: float = 0.15,
        external_info_penalty: float = 0.20,
    ) -> None:
        merged = dict(DEFAULT_CONFIDENCE_WEIGHTS)
        if weights:
            for key in merged:
                if key in weights:
                    merged[key] = float(weights[key])
        self.weights = merged
        self.expected_evidence = max(1, int(expected_evidence))
        self.assumption_penalty = float(assumption_penalty)
        self.external_info_penalty = float(external_info_penalty)

    def evaluate(
        self,
        evidence: Optional[Iterable[Any]] = None,
        *,
        total_key_steps: int = 0,
        verified_key_steps: int = 0,
        conflicts: int = 0,
        unresolved_assumptions: Sequence[str] = (),
        unresolved_questions: Sequence[str] = (),
        external_info_needed: bool = False,
        model_self_confidence: Optional[float] = None,
        required_verification: bool = False,
    ) -> ConfidenceAssessment:
        items = [_coerce_evidence(item) for item in (evidence or [])]

        # Independent corroboration: one source counts once, using its best
        # reliability; non-independent corroboration earns partial credit.
        per_source: dict[str, float] = {}
        for item in items:
            weight = item.effective_reliability()
            per_source[item.source] = max(per_source.get(item.source, 0.0), weight)
        evidence_coverage = clamp01(sum(per_source.values()) / self.expected_evidence)

        total = max(0, int(total_key_steps))
        verified = max(0, int(verified_key_steps))
        declared_verified_fraction = clamp01(verified / total) if total > 0 else 0.0
        # Independent verification must be independent in fact (host-derived
        # or host-constructed), not merely labelled so: kind/status alone are
        # model-declarable and no longer suffice.
        independent_verified = any(
            item.independent
            and (
                (item.kind == "independent_verification" and item.verification_status == "verified")
                # Host-constructed legacy items (no declared provenance) keep
                # their meaning; mapping input cannot reach this branch
                # because derivation requires a provenance kind.
                or (item.kind is None and item.verification_status in {None, "verified"})
            )
            for item in items
        )
        # A model may claim that key steps were verified.  Without an
        # independent verification record, that claim only earns partial
        # credit and is explicitly labelled uncalibrated.
        verified_fraction = (
            declared_verified_fraction
            if independent_verified
            else declared_verified_fraction * 0.5
        )

        evidence_conflicts = sum(1 for item in items if item.verification_status == "conflict")
        total_conflicts = max(0, int(conflicts)) + evidence_conflicts
        conflict_penalty = clamp01(total_conflicts * 0.25)
        assumptions = [str(item) for item in unresolved_assumptions if str(item).strip()]
        questions = [str(item) for item in unresolved_questions if str(item).strip()]

        weights = self.weights
        base = (
            weights["evidence_coverage"] * evidence_coverage
            + weights["verified_fraction"] * verified_fraction
            + weights["conflict_avoidance"] * (1.0 - conflict_penalty)
        )
        penalty = self.assumption_penalty * min(1.0, float(len(assumptions)))
        if external_info_needed:
            penalty += self.external_info_penalty
        objective = clamp01(base - penalty)

        if total_conflicts > 0:
            status = VerificationStatus.CONFLICTING
        elif external_info_needed:
            status = VerificationStatus.NEEDS_EXTERNAL_INFO
        elif (
            total > 0
            and verified >= total
            and (not required_verification or independent_verified)
            and (not required_verification or evidence_coverage >= 0.50)
        ):
            status = VerificationStatus.VERIFIED
        elif verified > 0 or evidence_coverage > 0.0:
            status = VerificationStatus.PARTIALLY_VERIFIED
        else:
            status = VerificationStatus.UNVERIFIED
        if required_verification and status is VerificationStatus.VERIFIED:
            # VERIFIED already required either complete verified steps with
            # coverage or (non-required) verified steps; this branch keeps the
            # requirement explicit for future changes.
            if total <= 0 or verified < total:
                status = VerificationStatus.PARTIALLY_VERIFIED

        self_confidence = None if model_self_confidence is None else clamp01(model_self_confidence)
        return ConfidenceAssessment(
            confidence_estimate=objective,
            evidence_coverage=evidence_coverage,
            unresolved_questions=questions,
            verification_status=status,
            model_self_confidence=self_confidence,
            verified_fraction=verified_fraction,
            conflicts=total_conflicts,
            unresolved_assumptions=assumptions,
            external_info_needed=bool(external_info_needed),
            required_verification=bool(required_verification),
            components={
                "evidence_coverage": evidence_coverage,
                "verified_fraction": verified_fraction,
                "declared_verified_fraction": declared_verified_fraction,
                "independent_verification_supported": 1.0 if independent_verified else 0.0,
                "conflict_penalty": conflict_penalty,
                "assumption_penalty": self.assumption_penalty * min(1.0, float(len(assumptions))),
                "external_info_penalty": self.external_info_penalty if external_info_needed else 0.0,
                "objective_confidence": objective,
                "model_self_confidence": -1.0 if self_confidence is None else self_confidence,
            },
            estimate_kind="heuristic_estimate",
            calibrated=False,
        )
