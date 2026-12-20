"""Reserved Memory Engine interface (Phase 4).

Phase 1 only defines the contract: episodic memory, semantic memory and
reasoning history.  No persistence backend is required for Phase 1.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Protocol, Sequence


@dataclass
class MemoryRecord:
    record_id: str
    task_id: str
    kind: str  # episode | semantic | reasoning
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    tags: list[str] = field(default_factory=list)


class MemoryEngine(Protocol):
    """Future memory backend (Episodic / Semantic / Reasoning History)."""

    def store(self, record: MemoryRecord) -> None: ...

    def search(self, query: str, limit: int = 5) -> Sequence[MemoryRecord]: ...

    def get(self, record_id: str) -> Optional[MemoryRecord]: ...

    def recent(self, limit: int = 10) -> Sequence[MemoryRecord]: ...


class NullMemoryEngine:
    """No-op implementation used until Phase 4 mounts a real backend."""

    def store(self, record: MemoryRecord) -> None:
        return None

    def search(self, query: str, limit: int = 5) -> list[MemoryRecord]:
        return []

    def get(self, record_id: str) -> Optional[MemoryRecord]:
        return None

    def recent(self, limit: int = 10) -> list[MemoryRecord]:
        return []


def record_from_session(session_id: str, snapshot: Mapping[str, Any]) -> MemoryRecord:
    """Build a memory record from an audit snapshot (helper for Phase 4)."""
    task = snapshot.get("task") or {}
    state = snapshot.get("state") or {}
    return MemoryRecord(
        record_id=session_id,
        task_id=str(task.get("task_id", session_id)),
        kind="episode",
        summary=str(snapshot.get("final_reason", "")),
        payload=dict(snapshot),
        tags=[
            str(task.get("task_type", "")),
            str(task.get("reasoning_mode", "")),
            str(state.get("stop_reason", "")),
        ],
    )
