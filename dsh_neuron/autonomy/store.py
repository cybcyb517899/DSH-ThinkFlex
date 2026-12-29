"""SQLite persistence for autonomy state.

Autonomy state (knowledge gaps, research plans, approvals, experiment
results, self-evaluations, budget counters and the audit trail) lives in the
same SQLite file as cross-task memory, in its own tables.  Every state
change is written through immediately, so a sidecar restart -- including in
the default silent profile, where no autonomy tool is ever called by the
model -- restores unfinished plans instead of dropping them.

Persistence is fail-safe: a corrupt row is skipped, and a store that cannot
be opened or written leaves the engine running on in-memory state with the
error surfaced in ``status()`` rather than crashing the sidecar.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

from ..models import utc_now_iso

_SCHEMA = """
CREATE TABLE IF NOT EXISTS autonomy_state (
    kind TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, entity_id)
);
CREATE TABLE IF NOT EXISTS autonomy_audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

# Entity kinds stored in autonomy_state.  "budget" is a singleton row whose
# entity_id is also "budget"; persisting the consumed counters stops a
# restart from silently refilling the hard autonomy budget.
ENTITY_KINDS = (
    "gap",
    "plan",
    "approval",
    "result",
    "evaluation",
    "budget",
    # Reflection queue / candidate entries / daily token ledger (audit P2).
    # "reflection_budget" is a singleton like "budget"; persisting the
    # consumed tokens stops a restart from refilling the daily cap.
    "reflection",
    "reflection_entry",
    "reflection_budget",
)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


class AutonomyStore:
    """Write-through SQLite store for one autonomy engine's state."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------------ write
    def put(self, kind: str, entity_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO autonomy_state (kind, entity_id, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(kind, entity_id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (kind, entity_id, _dump(payload), utc_now_iso()),
            )
            self._conn.commit()

    def append_audit(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO autonomy_audit (payload, created_at) VALUES (?, ?)",
                (_dump(entry), utc_now_iso()),
            )
            self._conn.commit()

    # ------------------------------------------------------------------- read
    def load(self) -> tuple[dict[str, dict[str, dict[str, Any]]], list[dict[str, Any]]]:
        """Return ({kind: {entity_id: payload}}, audit entries).

        Rows whose payload is not a JSON object are skipped, so one corrupt
        row cannot take down the whole restore.
        """
        entities: dict[str, dict[str, dict[str, Any]]] = {
            kind: {} for kind in ENTITY_KINDS
        }
        with self._lock:
            rows = self._conn.execute(
                "SELECT kind, entity_id, payload FROM autonomy_state"
            ).fetchall()
            audit_rows = self._conn.execute(
                "SELECT payload FROM autonomy_audit ORDER BY seq"
            ).fetchall()
        for row in rows:
            kind = str(row["kind"])
            if kind not in entities:
                continue
            payload = _load_object(row["payload"])
            if payload is not None:
                entities[kind][str(row["entity_id"])] = payload
        audit = [
            entry
            for entry in (_load_object(row["payload"]) for row in audit_rows)
            if entry is not None
        ]
        return entities, audit

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _load_object(text: Any) -> Optional[dict[str, Any]]:
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None
