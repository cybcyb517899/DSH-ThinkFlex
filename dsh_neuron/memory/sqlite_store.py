"""SQLite-backed cross-task memory for DSH-ThinkFlex.

The store keeps episodic, semantic and reasoning records in one small SQLite
database.  Search is deliberately simple and deterministic (token matching over
summary, tags and payload); it is not an embedding or vector index.
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Iterable, Optional, Sequence

from .interface import MemoryRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    record_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    tags TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_kind_created
    ON memories(kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_created
    ON memories(created_at DESC);
"""


def _json_dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _json_load(text: str, fallback: object) -> object:
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return fallback


class SQLiteMemoryEngine:
    """Persistent implementation of the MemoryEngine protocol.

    ``path`` may be a filesystem path or ``":memory:"``.  For files the parent
    directory is created automatically.  The class is intentionally small and
    uses only the Python standard library.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ------------------------------------------------------------------ protocol
    def store(self, record: MemoryRecord) -> None:
        payload = _json_dump(record.payload)
        tags = _json_dump(list(record.tags))
        self._conn.execute(
            """
            INSERT INTO memories
                (record_id, task_id, kind, summary, payload, created_at, tags)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                task_id=excluded.task_id,
                kind=excluded.kind,
                summary=excluded.summary,
                payload=excluded.payload,
                created_at=excluded.created_at,
                tags=excluded.tags
            """,
            (
                record.record_id,
                record.task_id,
                record.kind,
                record.summary,
                payload,
                record.created_at,
                tags,
            ),
        )
        self._conn.commit()

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
    ) -> list[MemoryRecord]:
        limit = max(1, int(limit))
        text = (query or "").strip().lower()
        if not text:
            return self.recent(limit, kind=kind)

        tokens = [token for token in re.split(r"\s+", text) if token]
        wanted_tags = {str(tag).strip().lower() for tag in (tags or []) if str(tag).strip()}
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE kind = ? ORDER BY created_at DESC, record_id DESC"
            if kind
            else "SELECT * FROM memories ORDER BY created_at DESC, record_id DESC",
            (kind,) if kind else (),
        ).fetchall()

        scored: list[tuple[int, MemoryRecord]] = []
        for row in rows:
            record = self._row_to_record(row)
            record_tags = {str(tag).lower() for tag in record.tags}
            if wanted_tags and not wanted_tags.issubset(record_tags):
                continue
            summary = record.summary.lower()
            tag_text = " ".join(record.tags).lower()
            payload_text = _json_dump(record.payload).lower()
            combined = f"{summary} {tag_text} {payload_text}"
            if not all(token in combined for token in tokens):
                continue
            score = 0
            for token in tokens:
                if token in summary:
                    score += 3
                if token in tag_text:
                    score += 2
                if token in payload_text:
                    score += 1
            scored.append((score, record))

        scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
        return [record for _, record in scored[:limit]]

    def get(self, record_id: str) -> Optional[MemoryRecord]:
        row = self._conn.execute(
            "SELECT * FROM memories WHERE record_id = ?", (record_id,)
        ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def recent(self, limit: int = 10, *, kind: Optional[str] = None) -> list[MemoryRecord]:
        limit = max(1, int(limit))
        if kind:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE kind = ? "
                "ORDER BY created_at DESC, record_id DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memories ORDER BY created_at DESC, record_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    # ------------------------------------------------------------- extra helpers
    def delete(self, record_id: str) -> bool:
        cursor = self._conn.execute(
            "DELETE FROM memories WHERE record_id = ?", (record_id,)
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def clear(self) -> int:
        cursor = self._conn.execute("DELETE FROM memories")
        self._conn.commit()
        return max(0, int(cursor.rowcount))

    def count(self, *, kind: Optional[str] = None) -> int:
        if kind:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM memories WHERE kind = ?", (kind,)
            ).fetchone()
        else:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()
        return int(row["n"])

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SQLiteMemoryEngine":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        payload = _json_load(row["payload"], {})
        tags = _json_load(row["tags"], [])
        return MemoryRecord(
            record_id=str(row["record_id"]),
            task_id=str(row["task_id"]),
            kind=str(row["kind"]),
            summary=str(row["summary"]),
            payload=payload if isinstance(payload, dict) else {"value": payload},
            created_at=str(row["created_at"]),
            tags=[str(tag) for tag in tags] if isinstance(tags, list) else [],
        )


__all__ = ["SQLiteMemoryEngine"]
