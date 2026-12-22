# dsh-thinkflex-governor — DSH Phase 2 Adapter

Real Cordis plugin for **DeepSeek Harness 0.2.1-rc.5**, built against the open-source
`deepseek-harness` tag `dsh-v0.2.1-rc.5` (commit
`b830ec950faba0a46dda564be3e2d854afed94f1`).

## What it does

- Registers model-facing governor tools (`neuron_*`) on the real `ctx.tools` service.
- Starts a Governor session automatically on each new user message (`agent/pre-step`).
- Counts model calls and clamps per-request `maxTokens` at `agent/request`.
- Counts tool calls and denies over-budget calls at `tools/pre-execute`.
- Calls `decide` at `agent/turn-stopping`; optionally steers a verification step.
- Runs the Python core as a JSON-lines sidecar (`python/dsh_neuron/sidecar.py`).
- The sidecar also exposes `autonomy_*` operations for Phase 6.
- Registers Phase 6 autonomy tools (`neuron_autonomy_*`). Approving a research
  plan and executing an experiment go through DSH's own user approval prompt;
  the Python engine itself has no self-approval path.

It does **not** read hidden chain-of-thought, mutate frozen requests, bypass DSH
approval/sandbox, or alter DSH internals.

## Install into a profile (does not touch the current `web` profile)

```powershell
# 1. create a custom profile based on the shipped headless template
dsh --profile neuron-test --from-default-profile headless --dump-config | Out-Null

# 2. install the local bundle as a profile dependency
dsh plugin --profile neuron-test add "file:E:\新建文件夹\PROJECT-BACKUP-20261105-0407\work\dsh-neuron\dsh_plugin"

# 3. add it to dsh.profile.bundles (profile package.json)
#    or use the plugin manager's enable action. Example:
#    "dsh-thinkflex-governor" after "@deepseek-ai/dsh-base"

# 4. inspect the composed tree
dsh --profile neuron-test --dump-config
```

The plugin copy under `python/` is self-contained. If you prefer the external core,
set `corePath` in the row config to `work/dsh-neuron`.

## Tools

| Tool | Purpose |
|---|---|
| `neuron_start` | Start/replace a governed task with optional mode/budget preferences. |
| `neuron_status` | Current task/mode/budget/evidence/decision. |
| `neuron_round` | Report one visible reasoning round; returns repetition verdict. |
| `neuron_evidence` | Set evidence items with reliability and independence. |
| `neuron_verify` | Record verification progress, conflicts and remaining questions. |
| `neuron_complete` | Mark completion plus finished/unfinished parts. |
| `neuron_decide` | Request `continue`/`stop`/`verify`/`ask_user`. |
| `neuron_control` | Pause/resume/stop/reset globally or for this agent. |
| `neuron_autonomy_discover` | Find knowledge gaps from current task state (read-only). |
| `neuron_autonomy_plan` | Propose a research plan for a gap; requires approval before execution. |
| `neuron_autonomy_approve` | Approve or reject a plan; approval requires DSH user approval. |
| `neuron_autonomy_execute` | Execute a registered read-only experiment; requires approval id and DSH approval. |
| `neuron_autonomy_evaluate` | Self-evaluate an experiment result. |
| `neuron_autonomy_status` | Autonomy status: gaps, plans, approvals, experiments, budget, audit. |
| `neuron_autonomy_experiments` | List registered read-only experiments. |

## Configuration

```yaml
- id: dsh-thinkflex
  config:
    enabled: true
    autostart: true
    enforceModelBudget: true
    enforceToolBudget: true
    autoSteerVerification: false
    pythonPath: python
    corePath: ''            # empty -> ./python/dsh_neuron beside the plugin
    defaultReasoningDepth: ''
    defaultBudgetLevel: ''
    timeoutMs: 30000
```

## Verified API surface

From the 0.2.1-rc.5 source:

- `ctx.tools.register(defineTool({...}))` — `packages/core/tools/src/index.ts`
- `tools/pre-execute` waterfall — same file
- `agent/pre-step`, `agent/request`, `agent/turn-stopping` — `packages/core/agent/src/runtime-types.ts`
- `Agent.cancel(cause)` and `Agent.steer(UserMessage)` — same file
- `createUserMessage` — `packages/llm/llm/src/message.ts`
- `ctx.on(...)` event listener style — `packages/guard/repeat-tool-reminder/src/index.ts`

## Limitations in this Phase 2 cut

- Token usage is not yet fed back from provider usage, so the output-token budget is
  only enforced via the per-request `maxTokens` clamp; `consumed_tokens` stays at 0
  unless the model calls `neuron_round`/`neuron_*` with explicit data. Wiring usage
  from `agent/assistant-stream` and `dsh-token-meter` is the next step.
- Tool denial is a real `{kind:'deny'}` at the pre-execute stage, but a denial is
  not retried automatically.
- `autoSteerVerification` is off by default because steering a user-role message
  changes conversation flow; enable only after evaluating with your preset.
- This bundle has no Web client half; it is host-side only.
