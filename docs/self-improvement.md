# Self-improvement grant

**Authorized by:** user
**Authorized at:** 2026-12-23
**Status:** enabled

The user authorized DSH-ThinkFlex to improve its own repository.  The grant is
recorded in [`config/self_improvement.json`](../config/self_improvement.json)
and is reported by the `neuron_self_improve` tool (sidecar op
`self_improvement`).

## Meaning

While the grant is enabled, an agent governed by this plugin may propose and
implement changes to the plugin's own code inside this repository.  The grant
is separate from the Phase 6 autonomy loop, whose experiments stay read-only:
self-improvement edits are ordinary repository changes made by the agent, not
registered experiments.

## Scope

Editable:

- `dsh_neuron/` — Python core
- `dsh_plugin/` — JS plugin, tests and scripts
- `tests/` — Python test suite
- `docs/` — documentation
- `config/` — plugin configuration, except the grant file itself
- `README.md`

Not editable through the grant:

- `config/self_improvement.json` — only the user may change the grant
- `dsh_plugin/node_modules/` — third-party dependencies
- `dsh_plugin/python/` — generated copy of `dsh_neuron/`; edit the source and
  run `node dsh_plugin/scripts/sync-python.mjs` instead

Anything outside the repository is denied.  Path traversal and absolute paths
are denied.  A missing, malformed, or disabled grant file fails closed.

## Rules

1. Edits to `dsh_neuron/` must be synced to `dsh_plugin/python/` with
   `node dsh_plugin/scripts/sync-python.mjs`.
2. Run the Python test suite (`python3 -m unittest discover -s tests -p 'test_*.py'`)
   and the JS plugin test suite (`cd dsh_plugin && npm test`) before committing.
3. Record each self-improvement change in this file under "Change log".
4. Do not widen the grant, change the grant file, or touch paths outside the
   scope.  Ask the user for a new grant instead.
5. Keep the plugin's safety posture: no hidden chain-of-thought access, no
   bypassing DSH sandbox/approval, no outbound network calls from the sidecar.

## Backlog (from the 2026-12-21 audit of `dsh_plugin/lib/index.js`)

These are the first candidates the plugin may take on under this grant:

1. `neuron_start` lets the model request `budget_level`, `reasoning_depth`,
   `max_*` — the model can raise its own budget.  Move the budget decision to
   the host/human side, or clamp model requests to host limits.
2. `neuron_round`/`neuron_verify`/`neuron_complete` spread `...args` into the
   sidecar request, so extra `op`/`key` keys can override the fixed operation
   and bypass the confirmation gate.  Use explicit field allowlists and
   `additionalProperties: false`.
3. Exception paths in the plugin fail open; a sidecar outage can silently
   remove budget enforcement.  Add explicit fail-closed modes.
4. Resource limits (budget, retries, session count) have no hard cap at the
   plugin boundary.

## Change log

- 2026-12-23: **Grant added.**  `dsh_neuron/self_improvement.py` implements the
  fail-closed grant; `config/self_improvement.json` records the user
  authorization; sidecar op `self_improvement` and tool `neuron_self_improve`
  expose it; `tests/test_self_improvement.py` covers allowed paths, denied
  paths, traversal, and the grant-file exclusion.
