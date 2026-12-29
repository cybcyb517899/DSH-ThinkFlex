"""Structured hypothesis / counterexample ledger for DSH-ThinkFlex.

The AP-001 run exposed a gap: claims and counterexamples were stored as free
text inside round/evidence entries, so a later counterexample did not
automatically invalidate the hypothesis, and the revision suggestion was
written by hand in a separate script.  This module makes that workflow part of
the plugin itself.

The ledger is intentionally small and deterministic.  It persists each
hypothesis as a ``MemoryRecord`` of kind ``hypothesis`` (upsert by record_id),
so it reuses the existing SQLite memory store without a schema migration.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from .memory.interface import MemoryRecord


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Hypothesis:
    hypothesis_id: str
    statement: str
    status: str = "active"  # active | refuted | revised
    evidence: list[dict[str, Any]] = field(default_factory=list)
    counterexamples: list[dict[str, Any]] = field(default_factory=list)
    revision_suggestion: str = ""
    conflict: bool = False
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def add_evidence(
        self,
        *,
        claim: str,
        source: str,
        reliability: float = 0.5,
        direction: str = "support",
        independent: bool = False,
        declared_independent: bool | None = None,
        independence_basis: str = "",
    ) -> dict[str, Any]:
        direction = direction if direction in {"support", "against"} else "support"
        item = {
            "claim": claim,
            "source": source,
            "reliability": max(0.0, min(1.0, float(reliability))),
            "direction": direction,
            "independent": bool(independent),
            "declared_independent": declared_independent,
            "independence_basis": independence_basis,
        }
        self.evidence.append(item)
        directions = {entry.get("direction") for entry in self.evidence}
        self.conflict = {"support", "against"}.issubset(directions)
        self.updated_at = _now()
        return item

    def add_counterexample(
        self,
        *,
        description: str,
        source: str,
        independent: bool,
        direct: bool,
        reproducible: bool,
        alternative: str = "",
        declared_independent: bool | None = None,
        independence_basis: str = "",
    ) -> dict[str, Any]:
        item = {
            "description": description,
            "source": source,
            "independent": bool(independent),
            "declared_independent": declared_independent,
            "independence_basis": independence_basis,
            "direct": bool(direct),
            "reproducible": bool(reproducible),
            "alternative": alternative,
        }
        self.counterexamples.append(item)
        validation = self.validate_counterexample(item)
        if validation["valid"] and any(
            entry.get("direction") == "support" for entry in self.evidence
        ):
            self.conflict = True
        if validation["valid"] and validation["sufficient_to_refute"]:
            self.status = "refuted"
            self.revision_suggestion = self.suggest_revision(item)
        self.updated_at = _now()
        return {"counterexample": item, "validation": validation}

    @staticmethod
    def validate_counterexample(item: dict[str, Any]) -> dict[str, Any]:
        """Return a structured verdict on a counterexample.

        A counterexample is *valid* when it is an independent, direct test of
        the hypothesis.  It is *sufficient_to_refute* only when it is also
        reproducible: an unreproduced observation lowers confidence but should
        not silently turn into a refutation.
        """
        independent = bool(item.get("independent", False))
        direct = bool(item.get("direct", False))
        reproducible = bool(item.get("reproducible", False))
        reasons = []
        if not independent:
            reasons.append("not_independent")
        if not direct:
            reasons.append("not_direct")
        if not reproducible:
            reasons.append("not_reproducible")
        valid = independent and direct
        return {
            "valid": valid,
            "sufficient_to_refute": valid and reproducible,
            "independent": independent,
            "declared_independent": item.get("declared_independent"),
            "independence_basis": item.get("independence_basis", ""),
            "direct": direct,
            "reproducible": reproducible,
            "reasons": reasons,
            "status": "refuted" if valid and reproducible else "needs_reproduction" if valid else "rejected",
        }

    def suggest_revision(self, item: dict[str, Any]) -> str:
        parts = [
            "Narrow the hypothesis to the tested regime instead of treating it as a complete explanation.",
            f"Add the counterexample as a boundary condition: {item.get('description', '').strip()}",
        ]
        alternative = str(item.get("alternative") or "").strip()
        if alternative:
            parts.append(f"Replace the mechanism with: {alternative}")
        else:
            parts.append("Test an alternative mechanism against the same counterexample.")
        return " ".join(parts)


class HypothesisLedger:
    """In-memory ledger with optional persistence through the memory engine."""

    def __init__(self, memory: Optional[Any] = None) -> None:
        self.memory = memory
        self._items: dict[str, Hypothesis] = {}
        if memory is not None:
            self._load()

    # ------------------------------------------------------------------ loading
    def _load(self) -> None:
        try:
            records = self.memory.recent(limit=1000, kind="hypothesis")
        except Exception:
            records = []
        for record in records:
            payload = record.payload or {}
            try:
                item = Hypothesis(**payload)
            except TypeError:
                continue
            self._items[item.hypothesis_id] = item

    def _persist(self, item: Hypothesis) -> None:
        if self.memory is None:
            return
        self.memory.store(
            MemoryRecord(
                record_id=f"hypothesis:{item.hypothesis_id}",
                task_id=str(item.hypothesis_id),
                kind="hypothesis",
                summary=item.statement,
                payload=item.to_dict(),
                tags=["hypothesis", item.status],
            )
        )

    # ------------------------------------------------------------------ writes
    def add(self, hypothesis_id: str, statement: str) -> Hypothesis:
        item = self._items.get(hypothesis_id)
        if item is None:
            item = Hypothesis(hypothesis_id=hypothesis_id, statement=statement)
            self._items[hypothesis_id] = item
        elif statement and statement != item.statement:
            item.statement = statement
            item.updated_at = _now()
        self._persist(item)
        return item

    def add_evidence(self, hypothesis_id: str, **kwargs: Any) -> dict[str, Any]:
        item = self._require(hypothesis_id)
        evidence = item.add_evidence(**kwargs)
        self._persist(item)
        return {
            "hypothesis": item.to_dict(),
            "evidence": evidence,
            "conflict": item.conflict,
        }

    def add_counterexample(self, hypothesis_id: str, **kwargs: Any) -> dict[str, Any]:
        item = self._require(hypothesis_id)
        result = item.add_counterexample(**kwargs)
        self._persist(item)
        result["hypothesis"] = item.to_dict()
        result["revision_suggestion"] = item.revision_suggestion
        return result

    # ------------------------------------------------------------------ reads
    def get(self, hypothesis_id: str) -> Optional[Hypothesis]:
        return self._items.get(hypothesis_id)

    def list(self, status: Optional[str] = None) -> list[Hypothesis]:
        items = list(self._items.values())
        if status:
            items = [item for item in items if item.status == status]
        return sorted(items, key=lambda item: item.updated_at, reverse=True)

    def _require(self, hypothesis_id: str) -> Hypothesis:
        item = self._items.get(hypothesis_id)
        if item is None:
            raise KeyError(f"unknown hypothesis: {hypothesis_id!r}")
        return item
