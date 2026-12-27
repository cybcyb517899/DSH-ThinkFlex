"""SQLite-backed cross-task memory for DSH-ThinkFlex.

The store keeps episodic, semantic, reasoning, method and preference records
in one small SQLite database.  Search is lexical but Chinese-aware (see
``tokenize.py``): CJK bigrams plus a curated concept lexicon, weighted field
scoring and an IDF factor, with a recall threshold.  It is still deterministic
and dependency-free -- not an embedding index -- but it no longer requires
exact keyword matches or whitespace-separated words.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from .interface import MemoryRecord
from .tokenize import (
    DEFAULT_RECALL_THRESHOLD,
    Term,
    concepts_in,
    terms,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    record_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    tags TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_memories_kind_created
    ON memories(kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_created
    ON memories(created_at DESC);
"""

_META_FIELDS = (
    "problem",
    "root_cause",
    "fix",
    "evidence",
    "outcome",
    "entities",
    "last_used_at",
    "use_count",
    "stale",
)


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
        self._ensure_meta_column()
        self._conn.commit()
        self._field_cache: dict[str, tuple[Any, ...]] = {}

    def _ensure_meta_column(self) -> None:
        """Migrate databases created before Memory v2 (no ``meta`` column)."""
        columns = {
            str(row["name"]) for row in self._conn.execute("PRAGMA table_info(memories)")
        }
        if "meta" not in columns:
            self._conn.execute(
                "ALTER TABLE memories ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'"
            )

    # ------------------------------------------------------------------ protocol
    def store(self, record: MemoryRecord) -> None:
        payload = _json_dump(record.payload)
        tags = _json_dump(list(record.tags))
        meta = _json_dump(
            {
                "problem": record.problem,
                "root_cause": record.root_cause,
                "fix": record.fix,
                "evidence": list(record.evidence),
                "outcome": record.outcome,
                "entities": list(record.entities),
                "last_used_at": record.last_used_at,
                "use_count": int(record.use_count),
                "stale": bool(record.stale),
            }
        )
        self._conn.execute(
            """
            INSERT INTO memories
                (record_id, task_id, kind, summary, payload, created_at, tags, meta)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                task_id=excluded.task_id,
                kind=excluded.kind,
                summary=excluded.summary,
                payload=excluded.payload,
                created_at=excluded.created_at,
                tags=excluded.tags,
                meta=excluded.meta
            """,
            (
                record.record_id,
                record.task_id,
                record.kind,
                record.summary,
                payload,
                record.created_at,
                tags,
                meta,
            ),
        )
        self._conn.commit()
        self._field_cache.pop(record.record_id, None)

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
    ) -> list[MemoryRecord]:
        scored = self.search_scored(
            query,
            limit=limit,
            kind=kind,
            tags=tags,
            min_score=DEFAULT_RECALL_THRESHOLD,
        )
        return [record for record, _score in scored]

    def search_scored(
        self,
        query: str,
        limit: int = 5,
        *,
        kind: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
        min_score: float = DEFAULT_RECALL_THRESHOLD,
        include_stale: bool = False,
    ) -> list[tuple[MemoryRecord, float]]:
        """Search and return ``(record, score)`` pairs.

        The score is in ``[0, 1]``: IDF-weighted matched weight divided by
        the weight of the query's *strong* terms (concept and Latin terms,
        weight >= 1).  Fallback CJK bigrams add matched weight but never
        dilute the denominator -- a paraphrase is mostly unmatched bigrams,
        and counting them made correct records score below any usable
        threshold.  A term counts fully when it hits summary, tags or
        entities, 0.9 when only a concept (synonym) matches, and 0.25 when
        it only appears in the payload.  Queries with no strong term (pure
        bigram paraphrases) use a saturating absolute score,
        ``matched / (matched + 2)``, for the same anti-dilution reason.
        """
        limit = max(1, int(limit))
        text = (query or "").strip()
        if not text:
            return [
                (record, 1.0)
                for record in self.recent(limit, kind=kind)
                if include_stale or not record.stale
            ]
        query_terms = terms(text)
        if not query_terms:
            return []

        wanted_tags = {
            str(tag).strip().lower() for tag in (tags or []) if str(tag).strip()
        }
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE kind = ? ORDER BY created_at DESC, record_id DESC"
            if kind
            else "SELECT * FROM memories ORDER BY created_at DESC, record_id DESC",
            (kind,) if kind else (),
        ).fetchall()

        candidates: list[tuple[MemoryRecord, tuple[Any, ...]]] = []
        for row in rows:
            record = self._row_to_record(row)
            if record.stale and not include_stale:
                continue
            if wanted_tags:
                record_tags = {str(tag).lower() for tag in record.tags}
                if not wanted_tags.issubset(record_tags):
                    continue
            candidates.append((record, self._fields(record)))
        if not candidates:
            return []

        document_count = len(candidates)
        idf: dict[str, float] = {}
        for term in query_terms:
            df = sum(1 for _record, fields in candidates if self._match_factor(term, fields) > 0)
            idf[term.text] = math.log(1.0 + document_count / (1.0 + df))

        scored: list[tuple[float, MemoryRecord]] = []
        for record, fields in candidates:
            total = 0.0
            strong_total = 0.0
            matched = 0.0
            for term in query_terms:
                weight = term.weight * idf[term.text]
                total += weight
                if term.weight >= 1.0:
                    strong_total += weight
                matched += weight * self._match_factor(term, fields)
            if strong_total > 0:
                score = min(1.0, matched / strong_total)
            elif total > 0:
                score = matched / (matched + 2.0)
                if len(query_terms) <= 3:
                    # Short keyword queries ("法国", "旧记录") carry too
                    # little absolute weight for the saturating score;
                    # their matched fraction is the honest signal.
                    score = max(score, matched / total)
            else:
                continue
            if score >= min_score:
                scored.append((score, record))

        scored.sort(key=lambda item: (item[0], item[1].created_at), reverse=True)
        return [(record, round(score, 6)) for score, record in scored[:limit]]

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
    def touch(self, record_id: str, *, at: Optional[str] = None) -> bool:
        """Record that a memory was used (``use_count`` / ``last_used_at``)."""
        record = self.get(record_id)
        if record is None:
            return False
        from datetime import datetime, timezone

        record.use_count = int(record.use_count) + 1
        record.last_used_at = at or datetime.now(timezone.utc).isoformat()
        self.store(record)
        return True

    def delete(self, record_id: str) -> bool:
        cursor = self._conn.execute(
            "DELETE FROM memories WHERE record_id = ?", (record_id,)
        )
        self._conn.commit()
        self._field_cache.pop(record_id, None)
        return cursor.rowcount > 0

    def clear(self) -> int:
        cursor = self._conn.execute("DELETE FROM memories")
        self._conn.commit()
        self._field_cache.clear()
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

    # ---------------------------------------------------------------- scoring
    def _fields(self, record: MemoryRecord) -> tuple[Any, ...]:
        cached = self._field_cache.get(record.record_id)
        if cached is not None:
            return cached
        head = " ".join(
            part
            for part in (
                record.summary,
                record.problem,
                record.root_cause,
                record.fix,
            )
            if part
        ).lower()
        tag_text = " ".join(record.tags).lower()
        entity_text = " ".join(record.entities).lower()
        payload_text = _json_dump(record.payload).lower()
        fields = (
            head,
            tag_text,
            entity_text,
            payload_text,
            concepts_in(head),
            concepts_in(tag_text),
            concepts_in(entity_text),
            concepts_in(payload_text),
        )
        self._field_cache[record.record_id] = fields
        return fields

    @staticmethod
    def _match_factor(term: Term, fields: tuple[Any, ...]) -> float:
        head, tag_text, entity_text, payload_text, head_c, tag_c, entity_c, payload_c = fields
        if term.text in head or term.text in tag_text or term.text in entity_text:
            return 1.0
        if term.text in payload_text:
            return 0.25
        if term.concept:
            if term.concept in head_c or term.concept in tag_c or term.concept in entity_c:
                return 0.9
            if term.concept in payload_c:
                return 0.25
        return 0.0

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
        payload = _json_load(row["payload"], {})
        tags = _json_load(row["tags"], [])
        meta_raw = row["meta"] if "meta" in row.keys() else "{}"
        meta = _json_load(meta_raw, {})
        if not isinstance(meta, dict):
            meta = {}
        evidence = meta.get("evidence", [])
        entities = meta.get("entities", [])
        return MemoryRecord(
            record_id=str(row["record_id"]),
            task_id=str(row["task_id"]),
            kind=str(row["kind"]),
            summary=str(row["summary"]),
            payload=payload if isinstance(payload, dict) else {"value": payload},
            created_at=str(row["created_at"]),
            tags=[str(tag) for tag in tags] if isinstance(tags, list) else [],
            problem=str(meta.get("problem", "") or ""),
            root_cause=str(meta.get("root_cause", "") or ""),
            fix=str(meta.get("fix", "") or ""),
            evidence=[str(item) for item in evidence] if isinstance(evidence, list) else [],
            outcome=str(meta.get("outcome", "") or ""),
            entities=[str(item) for item in entities] if isinstance(entities, list) else [],
            last_used_at=str(meta.get("last_used_at", "") or ""),
            use_count=int(meta.get("use_count", 0) or 0),
            stale=bool(meta.get("stale", False)),
        )


__all__ = ["SQLiteMemoryEngine"]
