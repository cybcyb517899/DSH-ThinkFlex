"""Reserved Memory Engine interface (Phase 4).

Phase 1 only defines the contract: episodic memory, semantic memory and
reasoning history.  No persistence backend is required for Phase 1.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Protocol, Sequence


@dataclass
class MemoryRecord:
    record_id: str
    task_id: str
    kind: str  # episode | semantic | reasoning | method | preference
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    tags: list[str] = field(default_factory=list)
    # --- Memory v2 fields (all optional so existing records keep working) ---
    problem: str = ""
    root_cause: str = ""
    fix: str = ""
    evidence: list[str] = field(default_factory=list)
    outcome: str = ""
    entities: list[str] = field(default_factory=list)
    last_used_at: str = ""
    use_count: int = 0
    stale: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


#: vNext name for the conclusion-first record shape.
MemoryRecordV2 = MemoryRecord


class MemoryEngine(Protocol):
    """Future memory backend (Episodic / Semantic / Reasoning History)."""

    def store(self, record: MemoryRecord) -> None: ...

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Sequence[str]] = None,
    ) -> Sequence[MemoryRecord]: ...

    def get(self, record_id: str) -> Optional[MemoryRecord]: ...

    def recent(self, limit: int = 10, *, kind: Optional[str] = None) -> Sequence[MemoryRecord]: ...


class NullMemoryEngine:
    """No-op implementation used until Phase 4 mounts a real backend."""

    def store(self, record: MemoryRecord) -> None:
        return None

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Sequence[str]] = None,
    ) -> list[MemoryRecord]:
        return []

    def get(self, record_id: str) -> Optional[MemoryRecord]:
        return None

    def recent(self, limit: int = 10, *, kind: Optional[str] = None) -> list[MemoryRecord]:
        return []

    def delete(self, record_id: str) -> bool:
        return False

    def clear(self) -> int:
        return 0


_CAUSE_PATTERN = re.compile(
    r"(?:根因|根本原因|原因|root cause|cause)\s*(?:是|为|:|：)?\s*([^。；;.\n]+)"
)
_ENTITY_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{2,}|[0-9]+(?:\.[0-9]+)+")
_STOP_REASONS = {"COMPLETED", "BUDGET_EXHAUSTED", "FAILED", "NO_PROGRESS", "USER_STOPPED"}


def _last_conclusion(snapshot: Mapping[str, Any]) -> str:
    final = str(snapshot.get("final_conclusion") or "").strip()
    if final:
        return final
    rounds = snapshot.get("rounds") or []
    for item in reversed(list(rounds)):
        if isinstance(item, Mapping):
            conclusion = str(item.get("conclusion") or "").strip()
            if conclusion:
                return conclusion
    final_reason = str(snapshot.get("final_reason") or "").strip()
    if final_reason and final_reason not in _STOP_REASONS:
        return final_reason
    return ""


def _extract_root_cause(*texts: str) -> str:
    for text in texts:
        if not text:
            continue
        match = _CAUSE_PATTERN.search(text)
        if match:
            cause = match.group(1).strip().rstrip("，,。；;")
            if cause:
                return cause
    return ""


def _extract_entities(*texts: str) -> list[str]:
    seen: set[str] = set()
    entities: list[str] = []
    for text in texts:
        for match in _ENTITY_PATTERN.finditer(text or ""):
            value = match.group(0)
            if value.lower() in seen:
                continue
            seen.add(value.lower())
            entities.append(value)
            if len(entities) >= 8:
                return entities
    return entities


def _outcome_from_snapshot(snapshot: Mapping[str, Any]) -> str:
    state = snapshot.get("state") or {}
    stop_reason = str(state.get("stop_reason") or "")
    if stop_reason == "FAILED":
        return "failed"
    if stop_reason in {"BUDGET_EXHAUSTED", "NO_PROGRESS", "USER_STOPPED"}:
        return "stopped"
    if snapshot.get("completed") or stop_reason == "COMPLETED":
        return "completed"
    return "stopped"


def _evidence_from_snapshot(snapshot: Mapping[str, Any]) -> list[str]:
    claims: list[str] = []
    for item in snapshot.get("evidence") or []:
        if isinstance(item, Mapping):
            claim = str(item.get("claim") or "").strip()
        else:
            claim = str(getattr(item, "claim", "") or "").strip()
        if claim and claim not in claims:
            claims.append(claim)
        if len(claims) >= 5:
            break
    return claims


def record_from_session(session_id: str, snapshot: Mapping[str, Any]) -> MemoryRecord:
    """Build a conclusion-first memory record from an audit snapshot.

    vNext changes the summary from "task — stop reason" to
    "问题 / 根因 / 结论", because the injected hint has to be directly usable.
    When no conclusion is available the summary falls back to the task text,
    which keeps the previous behaviour for empty sessions.
    """
    task = snapshot.get("task") or {}
    state = snapshot.get("state") or {}
    task_text = str(task.get("user_input") or "").strip()
    reason = str(snapshot.get("final_reason") or state.get("stop_reason") or "").strip()
    conclusion = _last_conclusion(snapshot)
    root_cause = _extract_root_cause(conclusion, task_text)
    outcome = _outcome_from_snapshot(snapshot)

    parts: list[str] = []
    if conclusion:
        if task_text:
            parts.append(f"问题：{task_text}")
        if root_cause and root_cause not in task_text:
            parts.append(f"根因：{root_cause}")
        parts.append(f"结论：{conclusion}")
    if parts:
        summary = "；".join(parts)
        labels = {"completed": "任务已完成", "stopped": "任务已停止", "failed": "任务失败"}
        if outcome in labels:
            summary = f"{summary}（{labels[outcome]}）"
    else:
        summary = task_text or reason or "session"
    if len(summary) > 500:
        summary = summary[:497] + "..."

    tags = [
        str(value)
        for value in (
            "episode",
            task.get("task_type"),
            task.get("reasoning_mode"),
            state.get("stop_reason"),
            outcome,
        )
        if value
    ]
    return MemoryRecord(
        record_id=session_id,
        task_id=str(task.get("task_id", session_id)),
        kind="episode",
        summary=summary,
        payload=dict(snapshot),
        tags=tags,
        problem=task_text,
        root_cause=root_cause,
        fix=conclusion,
        evidence=_evidence_from_snapshot(snapshot),
        outcome=outcome,
        entities=_extract_entities(task_text, conclusion),
    )
