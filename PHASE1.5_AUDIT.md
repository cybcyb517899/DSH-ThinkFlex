# Phase 1.5 Source-Level Audit & Hardening

This is an implementation report, not a claim that all requested work is
finished.  The P0 items are implemented and tested.  P1 and P2 are only
partially implemented; the remaining work is listed below.

## P0.1 — Hard token budget

Changed `dsh_plugin/lib/index.js`:

- A request is cancelled whenever `remaining_tokens <= 0`.  The old fallback
  of returning the unmodified `callConfig` is gone.
- Requests reserve their allowed output tokens before leaving the hook.  The
  reservation is bound to the streaming `attemptId` on `agent/assistant-stream`
  `start` and released on `end`, so two concurrent request hooks cannot spend
  the same remaining budget.
- The admission section is serialized per agent with a small slot queue.
- `maxTokens` is always clamped, never left unset.
- `BUDGET_EXHAUSTED` is still reported by the Governor, not `COMPLETED`;
  a zero-budget session returns `stop_reason=BUDGET_EXHAUSTED` and
  `completed=false`.
- A streaming attempt that ends as `abandoned` can be recorded through
  `record kind=stream_interrupted`; the session exposes `stream_interrupted`.

Tests added in `dsh_plugin/tests/plugin.test.mjs`:

- zero-budget request is cancelled;
- two concurrent request hooks: exactly one is cancelled;
- zero-budget decision is `BUDGET_EXHAUSTED` and not completed.

## P0.2 — Persistent cross-turn task sessions

Changed:

- `dsh_neuron/memory/task_store.py` — JSON-in-SQLite `task_sessions` store.
- `dsh_neuron/sidecar.py` — `start` persists the session and original start
  request; `record/evidence/verification/complete/control` update it; `resume`
  reconstructs the task session and returns `resumed=true`; `tasks` lists
  active tasks.
- `dsh_neuron/governor.py` — `to_persisted_state()` and
  `from_persisted_state()` restore task identity, budget consumption, state,
  evidence, verification, decisions, completion flags and interruption state.
- `dsh_plugin/lib/index.js` — `agent/pre-step` now treats user messages as
  messages, keeps the active task session for follow-ups, resumes a persisted
  task after a DSH restart, starts a new session only for explicit new-task or
  restart intents, and keeps explicit continue/retry on the existing task.

Tests added:

- `tests/test_task_store.py` — restart recovery preserves session id, consumed
  tokens and evidence; a new task replaces the active persisted task.
- Plugin integration test — follow-up keeps the same session id; explicit
  “新任务” and “重新开始” create new session ids.

## P0.3 — Evidence provenance and heuristic confidence (partial)

Changed:

- `dsh_neuron/confidence.py` — `EvidenceItem` now carries `kind`,
  `source_id`, `acquisition`, `observed_at` and `verification_status`.
  Model claims, tool results and independent verification have different
  reliability caps.  Unknown/unverified/conflicting status is capped; a
  conflict remains `CONFLICTING`.  The assessment is explicitly
  `estimate_kind="heuristic_estimate"`, `calibrated=false`.
- `dsh_neuron/models.py` and `governor.py` — the state exposes
  `confidence_estimate_kind` and `confidence_calibrated`.
- `dsh_neuron/sidecar.py` and the `neuron_evidence` tool schema accept the new
  provenance fields.

Legacy, untyped evidence keeps its previous behavior for compatibility.  The
DSH plugin path always supplies provenance fields.

Remaining limitation: tool results and verification steps are still declared by
the model through the tool call.  The Governor now treats them as claims and
reduces confidence, but it does not yet independently capture tool outputs or
recompute verified steps from the DSH transcript.

## P1.4 — Hook health monitor (partial)

Changed `dsh_plugin/lib/index.js`:

- Added `failOpen` (default `true`) and `healthCheckMs`.
- Added a ping-based health check, a `neuron_health` tool, and fail-closed
  cancellation of governed model requests when the sidecar is unavailable and
  `failOpen=false`.

Not yet complete:

- `tools/pre-execute` is not yet denied on a failed health check.
- `agent/turn-stopping` still logs and continues on sidecar failure.
- There is no background sidecar-exit monitor beyond request-time failure.

## P1.5 — Memory integration

Not implemented in this pass.  The existing `memory_search`, `memory_recent`,
`memory_persist` sidecar operations and SQLite engine remain available, but
new task starts do not yet inject `memory_hints`, and user-facing clear /
retention controls are not wired.

## P0.6 — Graceful budget exhaustion

The hard budget now cancels new requests, the Governor returns
`BUDGET_EXHAUSTED`, and the plugin no longer lets a zero-budget request through.
The dedicated user-facing “completed results + unfinished list + status” path
is implemented in the Python stop controller; the plugin has a regression test
for the status.  Streaming interruption is recorded by the sidecar.

## P2 — Real performance evaluation

Not run.  The repository still contains the offline synthetic baseline harness.
The requested 20-task, repeated, real-model baseline-vs-governor evaluation
has not been performed, so no new performance claim is made.

## Verification

- Python: `python -m unittest discover -s tests -q` → 204 tests passed.
- Plugin: `npm --prefix dsh_plugin test` → passed.
- Commit for this phase: `5a58f45` plus the follow-up health/evidence commit.
