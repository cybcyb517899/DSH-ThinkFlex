/**
 * Fail-closed harness test: after the sidecar is disposed, governed agents may
 * not start new model calls or non-governor tools.  The test uses the real
 * plugin and real sidecar, then closes the bridge to simulate a dead sidecar.
 */
import assert from 'node:assert/strict'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
// Hermetic state: autonomy budget/memory now persist across sidecar
// restarts, so tests must not share the real ~/.dsh-neuron store.
process.env.HOME = mkdtempSync(join(tmpdir(), 'thinkflex-test-home-'))
import { apply } from '../lib/index.js'

const tools = new Map()
const listeners = new Map()
const disposers = []
const logger = { info: () => {}, warn: () => {} }
const ctx = {
  logger,
  tools: {
    register(definition) {
      tools.set(definition.name, definition)
      return () => tools.delete(definition.name)
    },
  },
  on(name, handler) {
    if (!listeners.has(name)) listeners.set(name, [])
    listeners.get(name).push(handler)
  },
  effect(factory) {
    const dispose = factory()
    if (typeof dispose === 'function') disposers.push(dispose)
  },
}

apply(ctx, {
  enabled: true,
  autostart: true,
  enforceModelBudget: true,
  enforceToolBudget: true,
  autoSteerVerification: false,
  failOpen: false,
  healthCheckMs: 0,
  pythonPath: process.env.DSH_NEURON_PYTHON || 'python',
  corePath: '',
  defaultReasoningDepth: '',
  defaultBudgetLevel: '',
  timeoutMs: 30_000,
})

const preStep = listeners.get('agent/pre-step')[0]
const request = listeners.get('agent/request')[0]
const preExecute = listeners.get('tools/pre-execute')[0]
const cancels = []
const agent = {
  id: `failclosed-test-${Date.now()}`,
  cancel(cause) { cancels.push(cause) },
  steer() {},
}

await preStep({
  agent,
  messages: [{
    role: 'user',
    source: { kind: 'user' },
    content: [{ type: 'text', text: '做一次需要受控执行的检查。' }],
  }],
  turn: 1,
  step: 1,
  signal: new AbortController().signal,
}, async () => ({ kind: 'enter', messages: [] }))

// Simulate a dead sidecar by disconnecting the bridge after the session began.
for (const dispose of disposers) dispose()

await request({ agent, turn: 1, step: 2 }, async () => ({ maxTokens: 100 }))
assert.equal(cancels.length, 1, 'a dead sidecar cancels the governed model request')
assert.match(String(cancels[0].reason), /sidecar|governance/i)

const denied = await preExecute(
  { name: 'read_file', agent, arguments: { path: 'x' } },
  async () => ({ kind: 'allow' }),
)
assert.equal(denied.kind, 'deny', 'a dead sidecar denies normal tools in fail-closed mode')
assert.match(denied.reason, /unhealthy|sidecar|governance/i)

// A dead sidecar in fail-closed mode also cancels the governed step itself
// (audit item 3: exception paths must not silently fall back to fail open).
const stepCancels = cancels.length
const lateAgent = {
  id: `failclosed-late-${Date.now()}`,
  cancel(cause) { cancels.push(cause) },
  steer() {},
}
await preStep({
  agent: lateAgent,
  messages: [{
    role: 'user',
    source: { kind: 'user' },
    content: [{ type: 'text', text: '再启动一个受控步骤。' }],
  }],
  turn: 2,
  step: 1,
  signal: new AbortController().signal,
}, async () => ({ kind: 'enter', messages: [] }))
assert.equal(cancels.length, stepCancels + 1, 'a dead sidecar cancels a governed step in fail-closed mode')
assert.match(String(cancels.at(-1).reason), /failOpen=false/)

console.log('fail-closed integration test passed')
