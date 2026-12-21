# Phase 1.5 Source-Level Audit & Hardening

This report records the implementation and evidence.  The work is source-level:
every claim below maps to a code path or a test run.  The real-model benchmark is
a policy-layer benchmark against the live DeepSeek API, not a claim about a full
DSH Web session; that limitation is stated in the benchmark section.

## Changed files

- `dsh_plugin/lib/index.js` — hard budget admission, persistent task-session
  hooks, memory-hint injection, health monitoring, fail-open/fail-closed paths,
  `neuron_health` and `neuron_memory` tools.
- `dsh_plugin/tests/plugin.test.mjs` — budget, session identity, health and
  tool-count coverage.
- `dsh_plugin/tests/failclosed.test.mjs` — new fail-closed integration test.
- `dsh_neuron/sidecar.py` — task-store lifecycle, `resume`/`tasks`,
  memory hints, memory persistence, memory delete/clear, default SQLite memory
  store in `main()`.
- `dsh_neuron/governor.py` — persisted-state serialization/restoration,
  streaming interruption, confidence-estimate flags, session memory helpers.
- `dsh_neuron/confidence.py` — evidence provenance fields, capped reliability
  by kind/status, conflict handling, heuristic/non-calibrated estimate flags.
- `dsh_neuron/models.py` — confidence estimate metadata.
- `dsh_neuron/memory/interface.py` — memory record summary now includes both
  the task and the outcome, so retrieval is useful across tasks.
- `dsh_neuron/memory/sqlite_store.py` — `clear()`.
- `dsh_neuron/memory/task_store.py` — new SQLite task-session store.
- `dsh_neuron/memory/privacy.py` — secret redaction helpers.
- `tests/test_task_store.py` — restart recovery and new-task replacement.
- `tests/test_memory_integration.py` — new memory retrieval, redaction and
  delete/clear tests.
- `experiments/real_model_eval.py` — new real DeepSeek API benchmark.
- `experiments/results/real-model-final-20261220/` — raw JSON and Markdown
  benchmark artifacts.
- `PHASE1.5_CHANGES.diff` — source diff from the pre-Phase-1.5 commit.

## P0.1 — Hard token budget

Changed `dsh_plugin/lib/index.js`:

- A request is cancelled whenever `remaining_tokens <= 0`; the old fallback of
  returning the unmodified `callConfig` is gone.
- Requests reserve their allowed output tokens before leaving the hook.  The
  reservation is bound to the streaming `attemptId` on `agent/assistant-stream`
  `start` and released on `end`, so two concurrent request hooks cannot spend
  the same budget.
- Admission is serialized per agent with a slot queue.
- `maxTokens` is always clamped, never left unset.
- `BUDGET_EXHAUSTED` is reported by the Governor; a zero-budget session returns
  `stop_reason=BUDGET_EXHAUSTED` and `completed=false`.
- A streaming attempt ending as `abandoned` can be recorded through
  `record kind=stream_interrupted`; the session exposes `stream_interrupted`.

Tests in `dsh_plugin/tests/plugin.test.mjs`:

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
- `dsh_plugin/lib/index.js` — `agent/pre-step` treats user messages as messages,
  keeps the active task session for follow-ups, resumes a persisted task after a
  DSH restart, starts a new session only for explicit new-task/restart intents,
  and keeps explicit continue/retry on the existing task.

Tests:

- `tests/test_task_store.py` — restart recovery preserves session id, consumed
  tokens and evidence; a new task replaces the active persisted task.
- Plugin integration test — follow-up keeps the same session id; explicit
  “新任务” and “重新开始” create new session ids.

## P0.3 — Evidence provenance and heuristic confidence

Changed:

- `dsh_neuron/confidence.py` — `EvidenceItem` carries `kind`, `source_id`,
  `acquisition`, `observed_at` and `verification_status`.  Model claims, tool
  results and independent verification have different reliability caps.
  Unknown/unverified/conflicting status is capped; a conflict remains
  `CONFLICTING`.  The assessment is explicitly
  `estimate_kind="heuristic_estimate"`, `calibrated=false`.
- `dsh_neuron/models.py` and `governor.py` — state exposes
  `confidence_estimate_kind` and `confidence_calibrated`.
- `dsh_neuron/sidecar.py` and the `neuron_evidence` tool schema accept the new
  provenance fields.

Legacy, untyped evidence keeps its previous behavior for compatibility.  The
DSH plugin path supplies provenance fields.

Remaining limitation: tool results and verification steps are still declared by
the model through the tool call.  The Governor treats a model claim as a
lower-confidence claim, but it does not independently capture tool outputs or
recompute verified steps from the DSH transcript.

## P1.4 — Hook health monitor

Changed `dsh_plugin/lib/index.js`:

- `failOpen` defaults to `true`; `healthCheckMs` defaults to 30 s.
- The monitor pings the sidecar and caches the result; `bridgeAlive()` also
  checks the child process exit state.  `lastBridgeError` records the last
  failure.
- Fail-open mode logs and continues.  Fail-closed mode cancels governed
  `agent/request` calls, denies non-`neuron_*` tools in
  `tools/pre-execute`, and cancels `agent/turn-stopping` when the sidecar is
  unavailable.
- `neuron_health` reports `healthy`, `processAlive`, `lastError`, `failOpen`
  and `checkedAt`.

Tests:

- `plugin.test.mjs` calls `neuron_health` against a live sidecar.
- `failclosed.test.mjs` starts a governed session, closes the sidecar bridge,
  then verifies that a model request is cancelled and a normal tool is denied
  with a sidecar/unhealthy reason.

## P1.5 — Memory integration

Changed:

- `dsh_neuron/sidecar.py` — `main()` now opens a SQLite memory database by
  default under `DSH_NEURON_STATE_DIR` / `~/.dsh-neuron/memory.sqlite3`;
  `DSH_NEURON_MEMORY_DB` can override it.  New task starts return relevant
  `memory_hints`; completed tasks persist one episode record per session;
  `memory_delete` and `memory_clear` are available.
- `dsh_neuron/memory/sqlite_store.py`, `interface.py`, `privacy.py` — memory
  summaries include the task text, secrets are redacted before storage/hints,
  and clear/delete operations exist.
- `dsh_plugin/lib/index.js` — every new-task branch calls `injectMemoryHints`,
  which steers the agent with a clearly marked advisory memory message; the
  `neuron_memory` tool exposes search/recent/delete/clear.

Tests in `tests/test_memory_integration.py`:

- a new task receives a hint from a previously completed task;
- completion persists exactly once;
- secrets are redacted and delete/clear remove records.

## P0.6 — Graceful budget exhaustion

The hard budget cancels new requests, the Governor returns `BUDGET_EXHAUSTED`,
and the plugin no longer lets a zero-budget request through.  The Python stop
controller exposes completed results, unfinished parts and status; the plugin
has a regression test for the status.  Streaming interruption is recorded by the
sidecar.

## P2 — Real performance evaluation

Run:

```bash
DEEPSEEK_API_KEY=... python experiments/real_model_eval.py \
  --tasks 20 --repeats 3 --workers 4 \
  --out experiments/results/real-model-final-20261220
```

Artifacts:

- `experiments/results/real-model-final-20261220/baseline-vs-governor.json`
- `experiments/results/real-model-final-20261220/baseline-vs-governor.md`

Setup: 20 tasks (10 simple, 10 complex), 3 repeats, both conditions; model
`deepseek-chat`; same task text, tool schema and maximum turns.  The Governor
condition additionally requires verified `lookup` evidence and enforces the
budget.  Total runs: 120 (60 Baseline, 60 Governor).

| Condition | Complexity | Runs | Correct | Completed | False stop | Tokens median (variance) | Latency s median (variance) | Tool calls median (variance) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | simple | 30 | 1.000 | 1.000 | 0.000 | 758.5 (3.84) | 0.902 (0.461) | 1.00 (0.00) |
| baseline | complex | 30 | 1.000 | 1.000 | 0.000 | 897.0 (15.40) | 1.515 (0.709) | 2.00 (0.00) |
| baseline | all | 60 | 1.000 | 1.000 | 0.000 | 829.5 (4867.71) | 1.001 (0.691) | 1.50 (0.25) |
| governor | simple | 30 | 1.000 | 1.000 | 0.000 | 846.5 (3.84) | 0.907 (0.486) | 1.00 (0.00) |
| governor | complex | 30 | 1.000 | 1.000 | 0.000 | 985.0 (15.40) | 1.516 (0.455) | 2.00 (0.00) |
| governor | all | 60 | 1.000 | 1.000 | 0.000 | 917.5 (4867.71) | 1.213 (0.503) | 1.50 (0.25) |

Interpretation:

- The tasks are deliberately lookup-verifiable; Baseline also chose to call the
  `lookup` tool, so this benchmark shows **no correctness gain** from the
  Governor on this task family.
- The Governor adds a visible system-policy prompt and enforcement; median
  tokens rise from 829.5 to 917.5 (about 10.6%) and median latency from 1.001 s
  to 1.213 s.  Tool calls, correctness, completion and false-stop rate are the
  same.
- Variance is population variance across the 30 runs in each simple/complex
  cell.  Per-task medians and variances are in the JSON `per_task` section.
- `false_stop` is 1 only when a run ended without a correct final answer; it is
  0 here for both conditions.

Caveats:

- This is a Python Governor policy-loop benchmark using the real DeepSeek API.
  It is not a full DSH Web-hosted run and does not exercise the DSH plugin hooks
  end to end.
- The task family is easier than the original Phase 1 scenarios; a harder
  benchmark with misleading memory or unverifiable claims remains future work.

## Verification

- Python: `python -m unittest discover -s tests -q` → **208 tests passed**.
- Plugin: `npm --prefix dsh_plugin test` → **plugin integration tests passed**.
- Fail-closed: `node tests/failclosed.test.mjs` → **fail-closed integration test
  passed**.
- Real-model evaluation: **120/120 runs completed**, exit code 0.

## Unresolved issues

1. Tool results and verification steps are model-declared; the Governor does
   not yet independently capture tool output or recompute verified steps from
   the DSH transcript.
2. The real-model benchmark is a policy-loop benchmark, not a full DSH Web
   session.  It found no correctness advantage on its lookup task family.
3. Memory is enabled by default in the sidecar process, but the plugin does not
   yet expose retention limits or a user-facing settings page for the memory
   database location.
4. The health monitor detects a failed ping/process exit; it does not implement
   a background periodic watchdog when no hook is called.
