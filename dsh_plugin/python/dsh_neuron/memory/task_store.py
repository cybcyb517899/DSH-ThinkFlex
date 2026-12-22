"""SQLite persistence for active task sessions.

The DSH message transcript belongs to the host.  This store only persists the
governor-side task identity, original start request and mutable state needed
to recover an unfinished task after a DSH or sidecar restart.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any, Mapping, Optional


class TaskSessionStore:
    """Small JSON-in-SQLite store for one active task per agent key."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        if db_path is None:
            state_dir = os.environ.get("DSH_NEURON_STATE_DIR")
            if not state_dir:
                state_dir = os.path.join(os.path.expanduser("~"), ".dsh-neuron")
            os.makedirs(state_dir, exist_ok=True)
            db_path = os.path.join(state_dir, "tasks.sqlite3")
        self.db_path = db_path
        self.connection = sqlite3.connect(db_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_sessions (
                agent_key TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                task_text TEXT NOT NULL,
                status TEXT NOT NULL,
                start_request TEXT NOT NULL,
                snapshot TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        self.connection.commit()

    def save(
        self,
        agent_key: str,
        *,
        session_id: str,
        start_request: Mapping[str, Any],
        snapshot: Mapping[str, Any],
        status: str = "active",
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO task_sessions
                (agent_key, session_id, task_text, status, start_request, snapshot, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_key) DO UPDATE SET
                session_id = excluded.session_id,
                task_text = excluded.task_text,
                status = excluded.status,
                start_request = excluded.start_request,
                snapshot = excluded.snapshot,
                updated_at = excluded.updated_at
            """,
            (
                str(agent_key),
                str(session_id),
                str(start_request.get("task") or ""),
                str(status),
                json.dumps(dict(start_request), ensure_ascii=False),
                json.dumps(dict(snapshot), ensure_ascii=False),
                time.time(),
            ),
        )
        self.connection.commit()

    def load(self, agent_key: str) -> Optional[dict[str, Any]]:
        row = self.connection.execute(
            "SELECT * FROM task_sessions WHERE agent_key = ?", (str(agent_key),)
        ).fetchone()
        if row is None:
            return None
        return {
            "agent_key": row["agent_key"],
            "session_id": row["session_id"],
            "task_text": row["task_text"],
            "status": row["status"],
            "start_request": json.loads(row["start_request"]),
            "snapshot": json.loads(row["snapshot"]),
            "updated_at": row["updated_at"],
        }

    def mark(self, agent_key: str, status: str) -> None:
        self.connection.execute(
            "UPDATE task_sessions SET status = ?, updated_at = ? WHERE agent_key = ?",
            (str(status), time.time(), str(agent_key)),
        )
        self.connection.commit()

    def delete(self, agent_key: str) -> None:
        self.connection.execute(
            "DELETE FROM task_sessions WHERE agent_key = ?", (str(agent_key),)
        )
        self.connection.commit()

    def list_active(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM task_sessions WHERE status = 'active' ORDER BY updated_at"
        ).fetchall()
        return [
            {
                "agent_key": row["agent_key"],
                "session_id": row["session_id"],
                "task_text": row["task_text"],
                "status": row["status"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def close(self) -> None:
        self.connection.close()
