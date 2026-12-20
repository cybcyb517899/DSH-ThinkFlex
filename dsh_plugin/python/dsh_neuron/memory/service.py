"""High-level helpers that turn Governor snapshots into memory records."""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence

from .interface import MemoryEngine, MemoryRecord, record_from_session


def reasoning_record_from_snapshot(session_id: str, snapshot: Mapping[str, Any]) -> MemoryRecord:
    """Build a compact reasoning-history record from a session snapshot."""
    task = snapshot.get("task") or {}
    state = snapshot.get("state") or {}
    rounds = snapshot.get("rounds") or []
    decisions = snapshot.get("decisions") or []
    verification = snapshot.get("verification") or {}
    summary = (
        f"mode={task.get('reasoning_mode')} "
        f"stop={state.get('stop_reason')} "
        f"rounds={len(rounds)} "
        f"progress={state.get('progress_estimate')}"
    )
    tags = [
        str(value)
        for value in (
            task.get("task_type"),
            task.get("reasoning_mode"),
            state.get("stop_reason"),
            "reasoning",
        )
        if value
    ]
    return MemoryRecord(
        record_id=f"{session_id}:reasoning",
        task_id=str(task.get("task_id", session_id)),
        kind="reasoning",
        summary=summary,
        payload={
            "source_session_id": session_id,
            "state": dict(state),
            "rounds": list(rounds),
            "decisions": list(decisions),
            "verification": dict(verification),
        },
        tags=tags,
    )


class MemoryService:
    """Application-facing wrapper around a MemoryEngine."""

    def __init__(self, engine: MemoryEngine) -> None:
        self.engine = engine

    def remember_snapshot(
        self,
        session_id: str,
        snapshot: Mapping[str, Any],
        *,
        include_reasoning: bool = True,
    ) -> list[MemoryRecord]:
        episode = record_from_session(session_id, snapshot)
        records = [episode]
        self.engine.store(episode)
        if include_reasoning:
            reasoning = reasoning_record_from_snapshot(session_id, snapshot)
            self.engine.store(reasoning)
            records.append(reasoning)
        return records

    def remember_semantic(
        self,
        record_id: str,
        task_id: str,
        summary: str,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        tags: Iterable[str] = (),
    ) -> MemoryRecord:
        record = MemoryRecord(
            record_id=record_id,
            task_id=task_id,
            kind="semantic",
            summary=summary,
            payload=dict(payload or {}),
            tags=[str(tag) for tag in tags if str(tag).strip()],
        )
        self.engine.store(record)
        return record

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
    ) -> Sequence[MemoryRecord]:
        return self.engine.search(query, limit=limit, kind=kind, tags=tags)

    def recent(self, limit: int = 10, *, kind: Optional[str] = None) -> Sequence[MemoryRecord]:
        return self.engine.recent(limit, kind=kind)

    def get(self, record_id: str) -> Optional[MemoryRecord]:
        return self.engine.get(record_id)


__all__ = ["MemoryService", "reasoning_record_from_snapshot"]
