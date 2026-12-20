# Phase 4 — Memory System

- Date: 2026-12-20
- Backend: `dsh_neuron.memory.SQLiteMemoryEngine`
- Store: one SQLite database (`memories` table + indexes)
- Scope: episodic, semantic and reasoning records with cross-task retrieval

## 1. Goal

The task book’s Phase 4 asks for “跨任务经验记录与检索”. This implementation adds a
persistent, dependency-free memory backend with three record kinds:

| Kind | Producer | Contents |
|---|---|---|
| `episode` | `MemoryService.remember_snapshot`, `GovernorSession.persist_memory` | task, budget, state, decisions, verification, final reason |
| `semantic` | `MemoryService.remember_semantic` | an explicit fact/claim or reference payload |
| `reasoning` | `reasoning_record_from_snapshot` | compact rounds, decisions, state and verification history |

The store is intentionally simple and deterministic. It does not use embeddings, a
vector database, or a language model for retrieval.

## 2. Schema

```sql
CREATE TABLE memories (
    record_id  TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    summary    TEXT NOT NULL,
    payload    TEXT NOT NULL,   -- JSON
    created_at TEXT NOT NULL,   -- ISO-8601
    tags       TEXT NOT NULL    -- JSON list
);
```

Indexes: `(kind, created_at DESC)` and `(created_at DESC)`.

`store()` is an upsert by `record_id`. Payloads and tags are serialized with
`ensure_ascii=False`, so Chinese text remains readable in the database.

## 3. Public API

```python
from dsh_neuron.memory import SQLiteMemoryEngine, MemoryService

engine = SQLiteMemoryEngine(r"C:\Users\you\.dsh\neuron-memory.sqlite3")
service = MemoryService(engine)

service.remember_semantic(
    "fact-1",
    "task-1",
    "AcmeDB 2.4.1 is the latest release",
    payload={"version": "2.4.1"},
    tags=["database"],
)

hits = engine.search("acmedb 2.4.1", limit=5, kind="semantic", tags=["database"])
recent = engine.recent(limit=10, kind="episode")
record = engine.get("fact-1")
engine.close()
```

### Search semantics

- Queries are split on whitespace and matched case-insensitively.
- **All** query tokens must appear in the summary, tags or payload.
- Hits are scored by where tokens occur: summary (3), tags (2), payload (1), then
  sorted by score and recency.
- `kind` and `tags` are optional filters; all requested tags must be present.
- An empty query delegates to `recent()`.

These rules are deterministic and cheap. They are a lexical baseline, not semantic
search; see “Limitations” below.

## 4. Governor and DSH integration

### Python / GovernorSession

`GovernorSession` now exposes:

```python
records = session.persist_memory()          # episode + reasoning by default
hits = session.recall("AcmeDB 2.4.1")       # cross-task search
```

`persist_memory(include_reasoning=False)` stores only the episode. With the default
`NullMemoryEngine` the calls are safe no-ops, so existing callers do not need to change.

### Sidecar JSON-lines operations

`dsh_neuron.sidecar` accepts three new operations:

```json
{"id": 1, "op": "memory_persist", "key": "agent-1"}
{"id": 2, "op": "memory_search", "query": "AcmeDB 2.4.1", "limit": 5, "kind": "episode", "tags": ["database"]}
{"id": 3, "op": "memory_recent", "limit": 10, "kind": "reasoning"}
```

To enable persistence in a sidecar process, set `DSH_NEURON_MEMORY_DB` to a SQLite
path before starting it:

```powershell
$env:DSH_NEURON_MEMORY_DB = "$env:USERPROFILE\.dsh\neuron-memory.sqlite3"
python -m dsh_neuron.sidecar
```

Without the environment variable the sidecar keeps the previous no-op behaviour.

The current DSH plugin does not yet expose a dedicated `neuron_memory*` tool; the
sidecar operations are ready for a later plugin/UI wiring pass.

## 5. Verification

`tests/test_memory.py` covers:

- store/get/count and upsert;
- token search, kind and tag filtering;
- recency ordering and deletion;
- file-backed persistence across reopen;
- episode + reasoning creation through `MemoryService`;
- semantic records;
- `GovernorSession.persist_memory()` and `recall()`;
- a sidecar `start → memory_persist → memory_search/recent` round trip;
- safe behaviour when the memory engine is `NullMemoryEngine`.

The full Python suite ran with `Ran 160 tests ... OK` during this phase.

## 6. Limitations and next steps

- Retrieval is lexical; synonyms and paraphrase require a future embedding/reranker layer.
- There is no retention policy, size cap, encryption-at-rest or redaction pass yet. Do
  not store secrets, credentials or private data in memory without adding those controls.
- Records are not automatically retrieved into a task prompt; `session.recall()` must be
  called explicitly or wired into `start_task` in a future integration.
- Sidecar memory is opt-in via an environment variable. A plugin tool and a per-profile
  database path are still to be added.
- SQLite is single-process friendly; concurrent writers from multiple processes rely on
  SQLite locking and may need a dedicated service or queue at larger scale.
