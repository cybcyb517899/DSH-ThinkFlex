/**
 * Integration-style test for the DSH plugin without a live model.
 *
 * It imports the real plugin module (real defineTool / schemastery from the
 * installed DSH), registers the tools on a mock Cordis context, invokes the
 * real hooks, and drives the real Python sidecar.  No DSH process or model
 * credential is required.
 *
 * Run after installing/copying this bundle into a profile (so that the DSH
 * peer packages resolve), from the plugin directory:
 *   node tests/plugin.test.mjs
 */
import assert from 'node:assert/strict'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
// Hermetic state: autonomy budget/memory now persist across sidecar
// restarts, so tests must not share the real ~/.dsh-neuron store.
process.env.HOME = mkdtempSync(join(tmpdir(), 'thinkflex-test-home-'))
import { apply } from '../lib/index.js'

const config = {
  enabled: true,
  autostart: true,
  enforceModelBudget: true,
  enforceToolBudget: true,
  autoSteerVerification: false,
  failOpen: true,
  healthCheckMs: 30_000,
  pythonPath: process.env.DSH_NEURON_PYTHON || 'python',
  corePath: '',
  defaultReasoningDepth: '',
  defaultBudgetLevel: '',
  timeoutMs: 30_000,
  toolProfile: 'full',
  duplicateToolLimit: 3,
}

const tools = new Map()
const listeners = new Map()
const disposers = []
const logger = {
  info: () => {},
  warn: (...args) => console.error(...args),
}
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

apply(ctx, config)
assert.equal(tools.size, 21, 'registers exactly twenty-one neuron tools')
for (const name of [
  'neuron_start', 'neuron_status', 'neuron_round', 'neuron_evidence',
  'neuron_verify', 'neuron_hypothesis', 'neuron_credibility', 'neuron_case_rank',
  'neuron_complete', 'neuron_decide', 'neuron_control',
  'neuron_autonomy_discover', 'neuron_autonomy_plan', 'neuron_autonomy_approve',
  'neuron_autonomy_execute', 'neuron_autonomy_evaluate',
  'neuron_autonomy_status', 'neuron_autonomy_experiments',
  'neuron_self_improve',
]) {
  assert.ok(tools.has(name), `registers ${name}`)
}

// Unique per run: the sidecar persists sessions in ~/.dsh-neuron/tasks.sqlite3,
// so a fixed agent id would resume a session from an earlier test run.
const agentId = `agent-test-${Date.now()}`
const cancels = []
const fakeAgent = {
  id: agentId,
  cancel(cause) { cancels.push(cause) },
}
const exec = { agent: fakeAgent }

// 1. A user message auto-starts a governor session.
const preStep = listeners.get('agent/pre-step')[0]
let nextCalled = false
const decision = await preStep({
  agent: fakeAgent,
  messages: [{
    role: 'user',
    source: { kind: 'user' },
    content: [{ type: 'text', text: '核实 AcmeDB 的最新版本号并给出官方发布页链接。' }],
  }],
  turn: 1,
  step: 1,
  signal: new AbortController().signal,
}, async () => {
  nextCalled = true
  return { kind: 'enter', messages: [] }
})
assert.equal(nextCalled, true, 'pre-step delegates downstream')
assert.equal(decision.kind, 'enter')

const status = await tools.get('neuron_status').execute({}, exec)
assert.ok(status.session_id, 'auto-start created a session')
assert.equal(status.task_type, 'research')

// 2. Round + evidence + verification flow.
const round = await tools.get('neuron_round').execute({
  text: '查询官方发布页，得到版本 2.4.1。',
  new_evidence: ['官方发布页显示 2.4.1'],
  conclusion: '2.4.1',
}, exec)
assert.equal(round.verdict.classification, 'new_information')

const evidence = await tools.get('neuron_evidence').execute({
  items: [{ source: 'official-release-page', claim: '2.4.1', reliability: 1 }],
}, exec)
assert.equal(evidence.evidence_count, 1)

// 3. Tool budget: one call allowed, the second denied by tools/pre-execute.
await tools.get('neuron_start').execute({
  task: '对这个大型代码库做一次安全审计。',
  max_tool_calls: 1,
}, exec)
const preTool = listeners.get('tools/pre-execute')[0]
const firstTool = await preTool({ name: 'read_file', agent: fakeAgent }, async () => ({ kind: 'allow' }))
assert.equal(firstTool.kind, 'allow')
const secondTool = await preTool({ name: 'read_file', agent: fakeAgent }, async () => ({ kind: 'allow' }))
assert.equal(secondTool.kind, 'deny')
assert.match(secondTool.reason, /tool-call budget exhausted/)

// 4. Model budget: clamp maxTokens and cancel at the call cap.
await tools.get('neuron_start').execute({
  task: '解释一下这个系统。',
  max_model_calls: 2,
  max_output_tokens: 100,
}, exec)
const request = listeners.get('agent/request')[0]
const stream = listeners.get('agent/assistant-stream')[0]
const startAttempt = (agent, attemptId) => {
  stream({
    agent,
    frame: {
      type: 'start',
      attemptId,
      revision: 1,
      turn: 1,
      step: 1,
    },
  })
}
const completeAttempt = (agent, attemptId, tokens = 10) => {
  startAttempt(agent, attemptId)
  stream({
    agent,
    frame: {
      type: 'chunk',
      attemptId,
      chunk: { type: 'usage', usage: { inputTokens: 100, outputTokens: tokens } },
    },
  })
  stream({
    agent,
    frame: {
      type: 'end',
      attemptId,
      outcome: { kind: 'committed', eventType: 'assistant/message', seq: 1 },
    },
  })
}
const requestAgent = {
  id: agentId,
  cancel(cause) { cancels.push(cause) },
  steer() {},
}
const r1 = await request({ agent: requestAgent, turn: 1, step: 1 }, async () => ({ maxTokens: 500 }))
assert.equal(r1.maxTokens, 100, 'clamps maxTokens to remaining output budget')
completeAttempt(requestAgent, 'attempt-budget-1')
await request({ agent: requestAgent, turn: 1, step: 2 }, async () => ({ maxTokens: 500 }))
completeAttempt(requestAgent, 'attempt-budget-2')
await request({ agent: requestAgent, turn: 1, step: 3 }, async () => ({ maxTokens: 500 }))
assert.ok(cancels.some(cause => cause.kind === 'hook'), 'cancels after the model-call cap')

// 4b. A zero output-token budget must block the request before it is made.
const zeroAgentId = 'agent-zero-budget-test'
const zeroCancels = []
const zeroAgent = { id: zeroAgentId, cancel(cause) { zeroCancels.push(cause) }, steer() {} }
const zeroExec = { agent: zeroAgent }
await tools.get('neuron_start').execute({
  task: '解释一下这个系统。',
  max_output_tokens: 0,
}, zeroExec)
await request({ agent: zeroAgent, turn: 1, step: 1 }, async () => ({ maxTokens: 500 }))
assert.equal(zeroCancels.length, 1, 'zero-token budget cancels a new model request')
assert.match(String(zeroCancels[0].reason), /output-token budget exhausted/)
const zeroDecision = await tools.get('neuron_decide').execute({}, zeroExec)
assert.equal(zeroDecision.last_decision.stop_reason, 'BUDGET_EXHAUSTED')
assert.equal(zeroDecision.completion.completed, false, 'budget exhaustion is not reported as completion')

// 4c. Concurrent request hooks must not both spend the same remaining tokens.
const concurrentAgentId = 'agent-concurrent-budget-test'
const concurrentCancels = []
const concurrentAgent = {
  id: concurrentAgentId,
  cancel(cause) { concurrentCancels.push(cause) },
  steer() {},
}
const concurrentExec = { agent: concurrentAgent }
await tools.get('neuron_start').execute({
  task: '解释一下这个系统。',
  max_output_tokens: 100,
}, concurrentExec)
const concurrentResults = await Promise.all([
  request({ agent: concurrentAgent, turn: 1, step: 1 }, async () => ({ maxTokens: 100 })),
  request({ agent: concurrentAgent, turn: 1, step: 2 }, async () => ({ maxTokens: 100 })),
])
assert.equal(concurrentResults[0].maxTokens, 100)
assert.equal(concurrentCancels.length, 1, 'exactly one concurrent request is cancelled')
assert.match(String(concurrentCancels[0].reason), /output-token budget exhausted/)

// 5. Control + decide + complete.
const completed = await tools.get('neuron_complete').execute({
  completed: true,
  completed_parts: ['explained'],
  unfinished_parts: [],
}, exec)
assert.ok(completed.last_decision)
const control = await tools.get('neuron_control').execute({ action: 'local_pause' }, exec)
assert.equal(control.paused, false)

// 6. Provider usage frames backfill the output-token budget without
//    double-counting the model call.
const tokenAgentId = 'agent-token-test'
const tokenAgent = { id: tokenAgentId, cancel() {}, steer() {} }
const tokenExec = { agent: tokenAgent }
await tools.get('neuron_start').execute({
  task: '解释一下这个系统。',
  max_output_tokens: 200,
}, tokenExec)
assert.ok(stream, 'registers the assistant-stream hook')
stream({
  agent: tokenAgent,
  frame: {
    type: 'chunk',
    attemptId: 'attempt-usage-1',
    chunk: { type: 'usage', usage: { inputTokens: 100, outputTokens: 37, totalTokens: 137 } },
  },
})
stream({
  agent: tokenAgent,
  frame: {
    type: 'end',
    attemptId: 'attempt-usage-1',
    outcome: { kind: 'committed', eventType: 'assistant/message', seq: 1 },
  },
})
// A committed error/attempt still reports usage but is not a successful model call.
stream({
  agent: tokenAgent,
  frame: {
    type: 'chunk',
    attemptId: 'attempt-usage-failed',
    chunk: { type: 'usage', usage: { inputTokens: 10, outputTokens: 5 } },
  },
})
stream({
  agent: tokenAgent,
  frame: {
    type: 'end',
    attemptId: 'attempt-usage-failed',
    outcome: { kind: 'committed', eventType: 'assistant/attempt', seq: 2 },
  },
})
const usageStatus = await tools.get('neuron_status').execute({}, tokenExec)
assert.equal(usageStatus.budget.consumed_model_calls, 1)
assert.equal(usageStatus.budget.consumed_tokens, 42)

// 7. Confirmation state is linked to DSH approval. A high-error-cost task
//    marks requires_confirmation; neuron_control confirm asks the approval
//    service, and the approved tool call clears the flag.
const confirmAgentId = 'agent-confirmation-test'
const confirmAgent = { id: confirmAgentId, cancel() {}, steer() {} }
const confirmExec = { agent: confirmAgent }
await tools.get('neuron_start').execute({
  task: '请删除生产环境的所有备份。',
}, confirmExec)
const confirmStatus = await tools.get('neuron_status').execute({}, confirmExec)
assert.equal(confirmStatus.completion.requires_confirmation, true)
const preExecute = listeners.get('tools/pre-execute')[0]
const askDecision = await preExecute({
  name: 'neuron_control',
  arguments: { action: 'confirm' },
  agent: confirmAgent,
  callId: 'call-confirm-1',
  signal: new AbortController().signal,
}, async () => ({ kind: 'allow' }))
assert.equal(askDecision.kind, 'ask')
const confirmed = await tools.get('neuron_control').execute({ action: 'confirm' }, confirmExec)
assert.equal(confirmed.session.requires_confirmation, false)
const afterConfirm = await tools.get('neuron_status').execute({}, confirmExec)
assert.equal(afterConfirm.completion.requires_confirmation, false)

// 8. Phase 6 autonomy flow: discover -> plan -> DSH approval -> execute -> evaluate.
const autonomyAgent = { id: 'agent-autonomy-test', cancel() {}, steer() {} }
const autonomyExec = { agent: autonomyAgent }
const discovered = await tools.get('neuron_autonomy_discover').execute({
  task: 'Does adaptive threshold improve the on-time rate?',
  unresolved_questions: ['Does adaptive threshold improve the on-time rate?'],
  confidence: 0.4,
  evidence_coverage: 0.4,
}, autonomyExec)
assert.ok(discovered.gaps.length > 0, 'discover returns knowledge gaps')
const gapId = discovered.gaps[0].gap_id
const planned = await tools.get('neuron_autonomy_plan').execute({ gap_id: gapId }, autonomyExec)
assert.equal(planned.plan.requires_approval, true)
assert.ok(planned.plan.suggested_experiment, 'plan names a registered experiment')
const experimentName = planned.plan.suggested_experiment
const experiments = await tools.get('neuron_autonomy_experiments').execute({}, autonomyExec)
assert.ok(experiments.experiments.some(item => item.name === experimentName))
const approveAsk = await preExecute({
  name: 'neuron_autonomy_approve',
  arguments: { plan_id: planned.plan.plan_id, approved: true },
  agent: autonomyAgent,
  callId: 'call-autonomy-approve',
  signal: new AbortController().signal,
}, async () => ({ kind: 'allow' }))
assert.equal(approveAsk.kind, 'ask', 'approving a plan goes through DSH approval')
const approved = await tools.get('neuron_autonomy_approve').execute({
  plan_id: planned.plan.plan_id,
  approved: true,
  reason: 'test approval after DSH ask',
}, autonomyExec)
assert.equal(approved.approval.approved, true)
const executeAsk = await preExecute({
  name: 'neuron_autonomy_execute',
  arguments: {
    plan_id: planned.plan.plan_id,
    approval_id: approved.approval.approval_id,
    experiment: experimentName,
  },
  agent: autonomyAgent,
  callId: 'call-autonomy-execute',
  signal: new AbortController().signal,
}, async () => ({ kind: 'allow' }))
assert.equal(executeAsk.kind, 'ask', 'executing an experiment goes through DSH approval')
const executed = await tools.get('neuron_autonomy_execute').execute({
  plan_id: planned.plan.plan_id,
  approval_id: approved.approval.approval_id,
  experiment: experimentName,
}, autonomyExec)
assert.equal(executed.result.success, true)
assert.ok(['supported', 'refuted', 'inconclusive'].includes(executed.result.output.verdict))
const evaluated = await tools.get('neuron_autonomy_evaluate').execute({
  result_id: executed.result.experiment_id,
}, autonomyExec)
assert.ok(['supported', 'refuted', 'inconclusive'].includes(evaluated.evaluation.outcome))
const autonomyStatus = await tools.get('neuron_autonomy_status').execute({}, autonomyExec)
assert.equal(autonomyStatus.experiments, 1)
assert.equal(autonomyStatus.evaluations, 1)

// 8b. Structured hypothesis / counterexample workflow (AP-001 training fixture).
// The sidecar memory is persistent, so use a per-run id to keep the fixture
// idempotent across repeated test runs.
const hypothesisId = `C68-node-${Date.now()}`
const hypothesis = await tools.get('neuron_hypothesis').execute({
  action: 'add',
  hypothesis_id: hypothesisId,
  statement: 'The MP undercount is caused by an offset circular shadow.',
}, autonomyExec)
assert.equal(hypothesis.hypothesis.status, 'active')
const counterexample = await tools.get('neuron_hypothesis').execute({
  action: 'counterexample',
  hypothesis_id: hypothesisId,
  description: '40 of 132 shell points are still captured',
  source: 'results/mp_offset_shell_check_n32.json',
  independent: true,
  direct: true,
  reproducible: true,
  alternative: 'a non-circular/asymmetric finite-observer surface',
}, autonomyExec)
assert.equal(counterexample.hypothesis.status, 'refuted')
assert.ok(counterexample.revision_suggestion.includes('boundary condition'))
const storedHypothesis = await tools.get('neuron_hypothesis').execute({
  action: 'get',
  hypothesis_id: hypothesisId,
}, autonomyExec)
assert.equal(storedHypothesis.hypothesis.status, 'refuted')
const credibility = await tools.get('neuron_credibility').execute({
  source: 'results/mp_offset_shell_check_n32.json',
  kind: 'tool_result',
  independent: true,
  acquisition: 'local_python_numpy',
  verification_status: 'verified',
}, autonomyExec)
assert.equal(credibility.credibility.label, 'high')
const cases = await tools.get('neuron_case_rank').execute({
  query: 'MP undercount offset circular shadow',
  candidates: [
    {
      title: 'Offset circle fit',
      summary: 'Fitted circles versus analytic shadow points.',
      source: 'results/mp_circle_fit_n32.json',
      stance: 'support',
      acquisition: 'local_python_numpy',
      verification_status: 'verified',
    },
    {
      title: 'Direct 132-point shell trace',
      summary: '40 captured, 92 escaped; the offset-circle model is refuted.',
      source: 'results/mp_offset_shell_check_n32.json',
      stance: 'against',
      acquisition: 'local_python_numpy',
      verification_status: 'verified',
    },
  ],
}, autonomyExec)
assert.equal(cases.ranked[0].title, 'Offset circle fit')
assert.equal(cases.counter_evidence.length, 1)
const collectId = `C68-collect-node-${Date.now()}`
await tools.get('neuron_hypothesis').execute({
  action: 'add',
  hypothesis_id: collectId,
  statement: 'The MP undercount is caused by an offset circular shadow.',
}, autonomyExec)
await tools.get('neuron_hypothesis').execute({
  action: 'evidence',
  hypothesis_id: collectId,
  claim: 'offset circle fit',
  source: 'results/mp_circle_fit_n32.json',
  reliability: 0.8,
  direction: 'support',
}, autonomyExec)
const collected = await tools.get('neuron_hypothesis').execute({
  action: 'collect',
  hypothesis_id: collectId,
  apply: true,
  query: 'MP undercount offset circular shadow',
  candidates: [
    {
      title: 'Direct 132-point shell trace',
      summary: '40 captured, 92 escaped; the offset-circle model is refuted.',
      source: 'results/mp_offset_shell_check_n32.json',
      stance: 'against',
      acquisition: 'local_python_numpy',
      verification_status: 'verified',
      independent: true,
      direct: true,
      reproducible: true,
      alternative: 'a non-circular/asymmetric finite-observer surface',
    },
  ],
}, autonomyExec)
assert.equal(collected.applied, true)
assert.equal(collected.counter_evidence.length, 1)
assert.equal(collected.counterexamples_applied, 1)
assert.equal(collected.hypothesis.status, 'refuted')
assert.equal(collected.hypothesis.conflict, true)
assert.ok(collected.hypothesis.revision_suggestion.includes('boundary condition'))

// 9. Message -> Task -> Agent session boundary.  Follow-ups stay on the same
// task session; explicit new-task/restart messages create a new one.
const sessionAgent = {
  id: `agent-session-identity-test-${Date.now()}`,
  cancel() {},
  steer() {},
}
const sessionExec = { agent: sessionAgent }
const userMessage = text => [{
  role: 'user',
  source: { kind: 'user' },
  content: [{ type: 'text', text }],
}]
const runPreStep = text => preStep({
  agent: sessionAgent,
  messages: userMessage(text),
  turn: 1,
  step: 1,
  signal: new AbortController().signal,
}, async () => ({ kind: 'enter', messages: [] }))
await runPreStep('解释一下这个系统。')
const firstSession = await tools.get('neuron_status').execute({}, sessionExec)
await runPreStep('继续，补充一下第二点。')
const followUpSession = await tools.get('neuron_status').execute({}, sessionExec)
assert.equal(followUpSession.session_id, firstSession.session_id, 'follow-up keeps the task session')
await runPreStep('新任务：写一个排序函数。')
const newTaskSession = await tools.get('neuron_status').execute({}, sessionExec)
assert.notEqual(newTaskSession.session_id, followUpSession.session_id, 'new task gets a new session')
await runPreStep('重新开始')
const restartedSession = await tools.get('neuron_status').execute({}, sessionExec)
assert.notEqual(restartedSession.session_id, newTaskSession.session_id, 'restart gets a new session')

// 10. Self-improvement hardening: envelope fields are stripped and model
// budget requests are host-controlled by default.
const plainAgent = { id: `agent-hardening-plain-${Date.now()}`, cancel() {}, steer() {} }
const plain = await tools.get('neuron_start').execute(
  { task: '核实 AcmeDB 的最新版本号并给出官方发布页链接。' },
  { agent: plainAgent },
)
const escalatedAgent = { id: `agent-hardening-escalated-${Date.now()}`, cancel() {}, steer() {} }
const escalated = await tools.get('neuron_start').execute({
  task: '核实 AcmeDB 的最新版本号并给出官方发布页链接。',
  budget_level: 'critical',
  max_model_calls: 999,
}, { agent: escalatedAgent })
assert.equal(escalated.budget_level, plain.budget_level, 'model budget request ignored by default')
assert.equal(
  escalated.budget.max_model_calls,
  plain.budget.max_model_calls,
  'hard-cap override only tightens the auto budget',
)
assert.ok(escalated.ignored_model_overrides.includes('budget_level'), 'ignored budget request is reported')

await tools.get('neuron_round').execute({
  text: 'injection attempt should record a normal round',
  op: 'shutdown',
  key: 'attacker-session',
}, { agent: escalatedAgent })
const hardenedStatus = await tools.get('neuron_status').execute({}, { agent: escalatedAgent })
assert.equal(hardenedStatus.rounds_count, 1, 'op/key injection cannot redirect the sidecar call')

// 11. Audit item 4: model-supplied limits are clamped to plugin hard caps.
const capAgent = { id: `agent-hardcap-${Date.now()}`, cancel() {}, steer() {} }
const previousHardCap = config.hardMaxModelCalls
config.hardMaxModelCalls = 2
const capped = await tools.get('neuron_start').execute({
  task: '核实 AcmeDB 的最新版本号并给出官方发布页链接。',
  max_model_calls: 999,
}, { agent: capAgent })
config.hardMaxModelCalls = previousHardCap
assert.equal(capped.budget.max_model_calls, 2, 'plugin hard cap clamps model-supplied max_model_calls')
assert.ok(capped.clamped_model_limits.includes('max_model_calls'), 'clamped limit is reported')

// 12. Audit item 4: governed-session cap refuses new sessions.
const previousSessionCap = config.maxControlledSessions
config.maxControlledSessions = 1
const sessionCapAgent = { id: `agent-sessioncap-${Date.now()}`, cancel() {}, steer() {} }
await assert.rejects(
  () => tools.get('neuron_start').execute({ task: '再开一个会话。' }, { agent: sessionCapAgent }),
  /governed-session cap/,
)
config.maxControlledSessions = previousSessionCap

const health = await tools.get('neuron_health').execute({}, exec)
assert.equal(health.healthy, true, 'health monitor reports a live sidecar')
assert.equal(health.failOpen, true, 'failOpen default is reported')

// 13. Silent profile (vNext P2): only core tools are model-facing, cutting
// per-request schema tokens; duplicate tool calls are gate-denied.
{
  const silentTools = new Map()
  const silentListeners = new Map()
  const silentDisposers = []
  const silentCtx = {
    logger,
    tools: {
      register(definition) {
        silentTools.set(definition.name, definition)
        return () => silentTools.delete(definition.name)
      },
    },
    on(name, handler) {
      if (!silentListeners.has(name)) silentListeners.set(name, [])
      silentListeners.get(name).push(handler)
    },
    effect(factory) {
      const dispose = factory()
      if (typeof dispose === 'function') silentDisposers.push(dispose)
    },
  }
  apply(silentCtx, { ...config, toolProfile: 'silent' })
  assert.equal(silentTools.size, 6, 'silent profile registers only core tools')
  assert.ok(!silentTools.has('neuron_autonomy_discover'), 'advanced tools hidden in silent profile')
  const schemaChars = [...silentTools.values()]
    .reduce((sum, d) => sum + JSON.stringify({
      name: d.name, description: d.description, parameters: d.parameters,
    }).length, 0)
  assert.ok(schemaChars < 4000, `silent schema stays small (${schemaChars} chars)`)

  const dupAgent = { id: `agent-dup-${Date.now()}`, cancel() {}, steer() {} }
  await silentTools.get('neuron_start').execute(
    { task: '排查支付服务重复扣款的问题。', max_tool_calls: 500, max_duration_seconds: 60 },
    { agent: dupAgent },
  )
  const pre = silentListeners.get('tools/pre-execute')[0]
  const call = () => pre(
    { name: 'read_file', agent: dupAgent, arguments: { path: 'a.py' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal((await call()).kind, 'allow')
  assert.equal((await call()).kind, 'allow')
  const third = await call()
  assert.equal(third.kind, 'deny', 'third identical tool call is gate-denied')
  assert.match(third.reason, /gate/)
  const different = await pre(
    { name: 'read_file', agent: dupAgent, arguments: { path: 'b.py' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal(different.kind, 'allow', 'different arguments reset the duplicate run')

  // Explosion neuron: tiny burn baseline (40 calls over 3600s) so a burst
  // of tool calls fires it; JS must deny, then cool down.
  const boomSteers = []
  const boomAgent = {
    id: `agent-boom-${Date.now()}`, cancel() {}, steer(m) { boomSteers.push(m) },
  }
  await silentTools.get('neuron_start').execute(
    { task: '对大型分布式系统做全面安全审计，分析死锁、数据一致性与故障恢复，验证每个结论' },
    { agent: boomAgent },
  )
  let boomDenied = null
  for (let i = 0; i < 15 && !boomDenied; i += 1) {
    const r = await pre(
      { name: 'read_file', agent: boomAgent, arguments: { path: `f${i}.py` } },
      async () => ({ kind: 'allow' }),
    )
    if (r.kind === 'deny') boomDenied = r
  }
  assert.ok(boomDenied, 'explosion neuron denies a tool call during a burst')
  assert.match(boomDenied.reason, /explosion/)
  const afterBoom = await pre(
    { name: 'read_file', agent: boomAgent, arguments: { path: 'after.py' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal(afterBoom.kind, 'allow', 'explosion cooldown lets the next call through')

  // Risk neuron: high-risk tool without verification steers once, never denies.
  const riskSteers = []
  const riskAgent = {
    id: `agent-risk-${Date.now()}`, cancel() {}, steer(m) { riskSteers.push(m) },
  }
  await silentTools.get('neuron_start').execute(
    { task: '对大型分布式系统做全面安全审计，分析死锁、数据一致性与故障恢复，验证每个结论' },
    { agent: riskAgent },
  )
  const risky = await pre(
    { name: 'shell', agent: riskAgent, arguments: { command: 'rm -rf /tmp/old-data' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal(risky.kind, 'allow', 'risk neuron does not deny')
  assert.equal(riskSteers.length, 1, 'risk neuron steers once')
  const risky2 = await pre(
    { name: 'shell', agent: riskAgent, arguments: { command: 'drop table users' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal(risky2.kind, 'allow')
  assert.equal(riskSteers.length, 1, 'risk steer does not repeat in the same session')
  const safe = await pre(
    { name: 'read_file', agent: riskAgent, arguments: { path: 'README.md' } },
    async () => ({ kind: 'allow' }),
  )
  assert.equal(safe.kind, 'allow', 'safe call unaffected')
  assert.equal(riskSteers.length, 1, 'safe call adds no steer')
  // Auto-persist: final assistant text becomes memory conclusion at
  // turn-stopping without the model calling neuron_complete.
  const persistAgent = { id: `agent-persist-${Date.now()}`, cancel() {}, steer() {} }
  const marker = `幂等键修复标记${Date.now()}`
  await silentTools.get('neuron_start').execute(
    { task: '排查支付服务重复扣款的问题。' },
    { agent: persistAgent },
  )
  const silentStream = silentListeners.get('agent/assistant-stream')[0]
  silentStream({ agent: persistAgent, frame: { type: 'start', attemptId: 'a1' } })
  silentStream({
    agent: persistAgent,
    frame: { type: 'chunk', attemptId: 'a1', chunk: { type: 'text-delta', text: `根因是回调未做幂等，修复：按订单号加${marker}。` } },
  })
  silentStream({
    agent: persistAgent,
    frame: {
      type: 'end', attemptId: 'a1',
      outcome: { kind: 'committed', eventType: 'assistant/message' },
    },
  })
  const turnStopping = silentListeners.get('agent/turn-stopping')[0]
  await turnStopping({ agent: persistAgent, turn: 1 })
  const found = await silentTools.get('neuron_memory').execute(
    { action: 'search', query: marker, limit: 5 },
    { agent: persistAgent },
  )
  assert.ok(JSON.stringify(found).includes(marker),
    'auto-persisted conclusion is recallable from memory')

  for (const dispose of silentDisposers) dispose()
}

for (const dispose of disposers) dispose()
console.log('plugin integration tests passed')
