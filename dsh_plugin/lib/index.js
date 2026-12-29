/**
 * DSH-ThinkFlex Cognitive Governor — real Cordis plugin for DSH 0.2.1-rc.5.
 *
 * Verified against the open-source deepseek-harness tag dsh-v0.2.1-rc.5
 * (commit b830ec950faba0a46dda564be3e2d854afed94f1).
 *
 * The plugin is a thin outer-layer scheduler:
 *  - registers model-facing governor tools on ctx.tools;
 *  - observes agent/pre-step and agent/request;
 *  - enforces tool/model budgets at DSH's own extension points;
 *  - optionally steers at agent/turn-stopping for a required verification.
 *
 * It does NOT read hidden chain-of-thought and does not bypass DSH's
 * sandbox/approval system.
 */
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { defineTool } from '@deepseek-ai/dsh-tools'
import Schema from '@deepseek-ai/schemastery'
import { GovernorBridge } from './bridge.js'

export const name = 'dsh-thinkflex'
export const inject = ['tools']

const HERE = path.dirname(fileURLToPath(import.meta.url))

export const Config = Schema.object({
  enabled: Schema.boolean().default(true),
  autostart: Schema.boolean().default(true),
  enforceModelBudget: Schema.boolean().default(true),
  enforceToolBudget: Schema.boolean().default(true),
  autoSteerVerification: Schema.boolean().default(false),
  autoSteerConfirmation: Schema.boolean().default(false),
  // false = fail-closed when the Python governance sidecar is unavailable.
  failOpen: Schema.boolean().default(true),
  healthCheckMs: Schema.number().default(30_000),
  pythonPath: Schema.string().default(process.env.DSH_NEURON_PYTHON || 'python'),
  corePath: Schema.string().default(''),
  defaultReasoningDepth: Schema.string().default(''),
  defaultBudgetLevel: Schema.string().default(''),
  // Self-improvement hardening: a model-facing tool must not be able to raise
  // its own reasoning mode or budget level.  Those stay host-controlled unless
  // the operator explicitly opts in here.  Hard limits (max_*) only ever
  // tighten the auto budget in the Python core, so they remain passable.
  allowModelBudgetRequests: Schema.boolean().default(false),
  timeoutMs: Schema.number().default(30_000),
  // Hard caps enforced at the plugin boundary (audit item 4).  Model-supplied
  // max_* values can only tighten these; they can never exceed them.
  hardMaxModelCalls: Schema.number().default(200),
  hardMaxOutputTokens: Schema.number().default(2_000_000),
  hardMaxToolCalls: Schema.number().default(2_000),
  hardMaxDurationSeconds: Schema.number().default(86_400),
  hardMaxRetries: Schema.number().default(20),
  // Maximum number of governed agent sessions tracked at once.  Beyond this the
  // plugin refuses to start a new governed session instead of growing its
  // in-memory maps without bound.
  maxControlledSessions: Schema.number().default(128),
  // Silent-neuron gate at the JS layer (vNext P2): every registered tool's
  // schema is sent to the model on every request, so the default 'silent'
  // profile exposes only the six core tools (~0.7k schema tokens instead of
  // ~3.3k for all twenty-one).  'full' restores the advanced evidence /
  // hypothesis / autonomy tools for operators who want them model-facing.
  toolProfile: Schema.string().default('silent'),
  // Consecutive identical non-neuron tool calls allowed before the gate
  // intervenes and denies the repeat.  0 disables duplicate intervention.
  duplicateToolLimit: Schema.number().default(3),
  // Close the memory feedback chain in silent profile: at turn-stopping,
  // persist the final assistant text as the task conclusion without
  // requiring the model to call neuron_complete.
  autoPersistMemory: Schema.boolean().default(true),
  // Automatic reflection triggers (audit P2): anomalous task outcomes
  // queue a candidate reflection in the sidecar; at the next task start
  // a bounded number are surfaced here as unverified candidates.  No
  // background process, no extra model call.
  autoReflection: Schema.boolean().default(true),
})

const CORE_TOOLS = new Set([
  'neuron_start',
  'neuron_status',
  'neuron_memory',
  'neuron_complete',
  'neuron_decide',
  'neuron_control',
])

const JSON_OUTPUT = {
  schema: { type: 'object', additionalProperties: true },
  // Compact JSON: pretty-printing tool results is pure token overhead.
  render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
}

const arrayOfString = {
  type: 'array',
  description: 'A JSON array of short strings.',
  items: { type: 'string' },
}

function extractUserText(messages) {
  const parts = []
  for (const message of messages ?? []) {
    if (message?.source?.kind !== 'user') continue
    for (const block of message.content ?? []) {
      if (block?.type === 'text' && typeof block.text === 'string' && block.text.trim()) {
        parts.push(block.text.trim())
      }
    }
  }
  return parts.join('\n\n')
}

function taskControlIntent(text) {
  const value = String(text ?? '')
  if (/(重新开始|从头开始|重新做|restart|start over|reset\s+(the\s+)?task)/i.test(value)) return 'restart'
  if (/(新任务|新的任务|换个任务|另一个任务|new\s+task|different\s+task)/i.test(value)) return 'new'
  if (/(重试|再试一次|retry|try\s+again)/i.test(value)) return 'retry'
  if (/(继续|接着|continue|resume)/i.test(value)) return 'continue'
  return 'none'
}

function agentKey(exec) {
  if (!exec?.agent) throw new Error('governor tools require an owning DSH agent session')
  return String(exec.agent.id)
}

function cleanJson(value) {
  if (Array.isArray(value)) return value.map(cleanJson)
  if (value && typeof value === 'object') {
    const out = {}
    for (const [key, item] of Object.entries(value)) {
      if (item === undefined) continue
      out[key] = typeof item === 'number' && !Number.isFinite(item) ? null : cleanJson(item)
    }
    return out
  }
  return value
}

// Drop envelope fields (`op`, `key`) that are not part of any public tool
// schema.  Without this a model could pass extra properties and let an
// object spread such as `{ op: 'round', ...args }` redirect the sidecar call.
function sanitizeToolArgs(args) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return {}
  const { op, key, ...rest } = args
  return rest
}

// Map a tool-visible max_* field to the host-configured hard cap.
const HARD_LIMIT_FIELDS = {
  max_model_calls: 'hardMaxModelCalls',
  max_output_tokens: 'hardMaxOutputTokens',
  max_tool_calls: 'hardMaxToolCalls',
  max_duration_seconds: 'hardMaxDurationSeconds',
  max_retries: 'hardMaxRetries',
}

// Clamp one model-supplied user limit to the plugin-boundary hard cap.
// Non-finite values are dropped so they cannot become null/NaN on the wire.
function clampHardLimit(value, cap) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return undefined
  if (typeof cap !== 'number' || !Number.isFinite(cap) || cap < 0) return value
  return Math.min(value, cap)
}

function compact(result) {
  if (!result) return null
  const s = result.session ?? {}
  const classification = s.classification ?? {}
  return cleanJson({
    key: result.key ?? null,
    session_id: s.session_id,
    task_type: classification.task_type,
    complexity_score: classification.complexity_score,
    complexity_level: classification.complexity_level,
    mode: s.mode ?? result.mode,
    budget_level: s.budget_level ?? result.budget_level,
    budget: s.budget,
    state: s.state,
    verification: s.verification,
    completion: {
      completed: s.completed,
      needs_user_input: s.needs_user_input,
      requires_confirmation: s.requires_confirmation,
      completed_parts: s.completed_parts,
      unfinished_parts: s.unfinished_parts,
    },
    initial_decision: s.initial_decision,
    last_decision: result.decision ?? s.last_decision,
    verdict: result.verdict,
    rounds_count: Array.isArray(s.rounds) ? s.rounds.length : 0,
    evidence_count: Array.isArray(s.evidence) ? s.evidence.length : 0,
  })
}

export function apply(ctx, rawConfig) {
  const config = rawConfig
  if (!config.enabled) return

  const corePath = config.corePath
    || process.env.DSH_NEURON_CORE
    || path.resolve(HERE, '..', 'python')
  const bridge = new GovernorBridge({
    pythonPath: config.pythonPath,
    corePath,
    timeoutMs: config.timeoutMs,
    logger: ctx.logger,
  })
  const activeControlledAgents = new Set()
  const pendingUsageWrites = new Map()
  const attemptUsage = new Map()
  // Output-token reservations for requests that have passed the budget check
  // but have not yet settled.  DSH may issue more than one request hook before
  // the first attempt finishes; without a reservation the same remaining
  // budget could be handed to both requests.
  const tokenReservations = new Map()
  const attemptReservations = new Map()
  const requestSlots = new Map()
  let bridgeHealthy = true
  let lastBridgeError = null
  let lastHealthCheck = 0

  const bridgeAlive = () => Boolean(bridge.proc && bridge.proc.exitCode === null && !bridge.proc.killed)

  const checkHealth = async (force = false) => {
    if (!force && Date.now() - lastHealthCheck < config.healthCheckMs) {
      return bridgeHealthy
    }
    lastHealthCheck = Date.now()
    try {
      await bridge.request({ op: 'ping' })
      bridgeHealthy = true
      lastBridgeError = null
    } catch (error) {
      bridgeHealthy = false
      lastBridgeError = error instanceof Error ? error.message : String(error)
    }
    return bridgeHealthy
  }

  // Serialize the budget-admission section of concurrent agent/request hooks
  // for one agent.  The actual model call remains concurrent; only reading the
  // remaining budget, reserving tokens, and returning the clamped config are
  // critical sections.
  const acquireRequestSlot = (key) => new Promise((resolve) => {
    const slot = requestSlots.get(key)
    if (!slot) {
      requestSlots.set(key, { waiters: [] })
      resolve()
      return
    }
    slot.waiters.push(resolve)
  })

  const releaseRequestSlot = (key) => {
    const slot = requestSlots.get(key)
    if (!slot) return
    const next = slot.waiters.shift()
    if (next) {
      next()
      return
    }
    requestSlots.delete(key)
  }

  const releaseReservation = (key, reservation) => {
    const list = tokenReservations.get(key)
    if (!list) return
    const index = list.indexOf(reservation)
    if (index >= 0) list.splice(index, 1)
    if (list.length === 0) tokenReservations.delete(key)
  }

  const releaseAttemptReservation = (attemptId) => {
    const entry = attemptReservations.get(attemptId)
    if (!entry) return
    attemptReservations.delete(attemptId)
    releaseReservation(entry.key, entry.reservation)
  }

  const trackUsageWrite = (key, promise) => {
    const writes = pendingUsageWrites.get(key) ?? new Set()
    pendingUsageWrites.set(key, writes)
    const tracked = promise
      .catch((error) => {
        const message = error instanceof Error ? error.message : String(error)
        // A failed usage write means the budget may under-count; surface the
        // bridge as unhealthy so the next governed request re-checks health.
        bridgeHealthy = false
        lastBridgeError = message
        ctx.logger?.warn?.(`dsh-thinkflex: token usage record failed: ${message}`)
      })
      .finally(() => {
        writes.delete(tracked)
        if (writes.size === 0) pendingUsageWrites.delete(key)
      })
    writes.add(tracked)
  }

  const flushUsageWrites = async (key) => {
    const writes = pendingUsageWrites.get(key)
    if (!writes || writes.size === 0) return
    await Promise.allSettled([...writes])
  }

  if (typeof ctx.effect === 'function') {
    ctx.effect(() => () => bridge.close())
  }

  const startDefaults = () => {
    const userPreferences = {}
    if (config.defaultReasoningDepth) userPreferences.reasoning_depth = config.defaultReasoningDepth
    if (config.defaultBudgetLevel) userPreferences.budget_level = config.defaultBudgetLevel
    return userPreferences
  }

  const maxControlledSessions = () => {
    const value = Number(config.maxControlledSessions)
    return Number.isFinite(value) && value >= 1 ? Math.floor(value) : 128
  }

  // Audit item 4: the plugin keeps one entry per governed agent in several
  // maps.  Refuse to admit a new governed session past the configured cap
  // instead of growing those maps without bound.
  const assertSessionCapacity = (key) => {
    if (activeControlledAgents.has(key)) return
    const cap = maxControlledSessions()
    if (activeControlledAgents.size >= cap) {
      throw new Error(
        `dsh-thinkflex: governed-session cap reached (${activeControlledAgents.size}/${cap}); `
        + 'refusing to start a new governed session.',
      )
    }
  }

  const startSession = async (key, task) => {
    assertSessionCapacity(key)
    const result = await bridge.start(key, task, {
      user_preferences: startDefaults(),
      reflection: config.autoReflection !== false,
    })
    activeControlledAgents.add(key)
    return result
  }

  const injectMemoryHints = (payload, result) => {
    const hints = Array.isArray(result?.memory_hints) ? result.memory_hints : []
    if (hints.length) {
      const lines = hints
        .map((hint) => `- [${hint.kind}] ${hint.summary}`)
        .join('\n')
      payload.agent.steer(createUserMessage({
        content: [{
          type: 'text',
          text: 'Relevant prior task memory (advisory, may be stale or wrong; verify before relying on it):\n'
            + lines,
        }],
        source: { kind: 'user' },
      }))
    }
    // Candidate reflections from earlier anomalous tasks (audit P2).
    // Unverified by construction: never treat as fact or evidence.
    if (config.autoReflection === false) return
    const reflections = Array.isArray(result?.reflection_hints)
      ? result.reflection_hints
      : []
    if (!reflections.length) return
    const lines = reflections
      .map((hint) => `- ${hint.summary}`)
      .join('\n')
    payload.agent.steer(createUserMessage({
      content: [{
        type: 'text',
        text: 'Candidate reflections from earlier tasks (unverified hypotheses, '
          + 'not facts or evidence; verify before relying on them):\n' + lines,
      }],
      source: { kind: 'user' },
    }))
  }

  const silentProfile = config.toolProfile !== 'full'
  const registerTool = (definition) => {
    if (silentProfile && !CORE_TOOLS.has(definition.name)) return
    ctx.tools.register(definition)
  }
  // Per-agent consecutive-duplicate tool tracking for gate intervention.
  const duplicateRuns = new Map()
  const budgetSteered = new Set()
  const attemptText = new Map()
  const lastAssistantText = new Map()
  const persistedText = new Map()
  // Explosion/risk gate (vNext P2): after an explosion deny, let this many
  // tool calls through before denying again (JS-side refractory, on top of
  // the sidecar gate's own refractory steps).  Risk steers once per session.
  const EXPLOSION_COOLDOWN_CALLS = 5
  const explosionCooldown = new Map()
  const riskSteered = new Set()

  const tool = (options) => defineTool({
    name: options.name,
    description: options.description,
    parameters: options.parameters,
    output: JSON_OUTPUT,
    async execute(args, exec) {
      const key = options.requiresAgent === false ? 'global' : agentKey(exec)
      await flushUsageWrites(key)
      return options.run(sanitizeToolArgs(args), key)
    },
  })

  registerTool(tool({
    name: 'neuron_start',
    description: 'Start or replace the Cognitive Governor session for this agent. '
      + 'Use for complex tasks when you want a reasoning budget, repetition control and evidence checks. '
      + 'The task string is classified; the returned mode and budgets are authoritative for this session.',
    parameters: {
      task: { type: 'string', required: true, description: 'The user task to govern.' },
      reasoning_depth: { type: 'string', enum: ['fast', 'standard', 'deep', 'verification'], description: 'Force a reasoning mode when appropriate.' },
      budget_level: { type: 'string', enum: ['low', 'medium', 'high', 'critical'], description: 'Request a budget level.' },
      max_model_calls: { type: 'integer', description: 'User hard cap on model calls.' },
      max_output_tokens: { type: 'integer', description: 'User hard cap on output tokens.' },
      max_tool_calls: { type: 'integer', description: 'User hard cap on tool calls.' },
      max_duration_seconds: { type: 'number', description: 'User hard cap on elapsed seconds.' },
      max_retries: { type: 'integer', description: 'User hard cap on retries.' },
    },
    async run(args, key) {
      const ignored = []
      const clamped = []
      const userLimits = {}
      for (const field of ['max_model_calls', 'max_output_tokens', 'max_tool_calls', 'max_duration_seconds', 'max_retries']) {
        if (args[field] === undefined) continue
        const raw = Number(args[field])
        const value = clampHardLimit(raw, config[HARD_LIMIT_FIELDS[field]])
        if (value === undefined) continue
        userLimits[field] = value
        if (value !== raw) clamped.push(field)
      }
      const userPreferences = {}
      for (const field of ['reasoning_depth', 'budget_level']) {
        if (args[field]) {
          if (config.allowModelBudgetRequests) userPreferences[field] = args[field]
          else ignored.push(field)
        }
      }
      assertSessionCapacity(key)
      const result = await bridge.start(key, args.task, {
        user_limits: userLimits,
        user_preferences: userPreferences,
      })
      activeControlledAgents.add(key)
      const out = compact(result)
      // Do not silently drop a request: surface that the host declined it.
      if (out && ignored.length) out.ignored_model_overrides = ignored
      if (out && clamped.length) out.clamped_model_limits = clamped
      return out
    },
  }))

  registerTool(tool({
    name: 'neuron_status',
    description: 'Return the Cognitive Governor status for this agent: task type, mode, budget, '
      + 'evidence, verification and the latest decision.',
    parameters: {},
    async run(_args, key) {
      return compact(await bridge.status(key))
    },
  }))

  registerTool(tool({
    name: 'neuron_memory',
    description: 'Search, list, or delete DSH-ThinkFlex cross-task memory. '
      + 'Use action=clear to delete all records; action=delete requires record_id.',
    parameters: {
      action: {
        type: 'string',
        required: true,
        enum: ['search', 'recent', 'delete', 'clear'],
        description: 'search, recent, delete or clear.',
      },
      query: { type: 'string' },
      record_id: { type: 'string' },
      limit: { type: 'integer' },
    },
    async run(args) {
      if (args.action === 'clear') {
        return cleanJson(await bridge.request({ op: 'memory_clear' }))
      }
      if (args.action === 'delete') {
        return cleanJson(await bridge.request({
          op: 'memory_delete',
          record_id: args.record_id,
        }))
      }
      if (args.action === 'search') {
        return cleanJson(await bridge.request({
          op: 'memory_search',
          query: args.query ?? '',
          limit: args.limit ?? 5,
        }))
      }
      return cleanJson(await bridge.request({
        op: 'memory_recent',
        limit: args.limit ?? 10,
      }))
    },
  }))

  registerTool(tool({
    name: 'neuron_health',
    description: 'Ping the Python governance sidecar and report whether it is healthy, '
      + 'the last error, and the failOpen/failClosed policy.',
    parameters: {},
    async run() {
      const healthy = await checkHealth(true)
      return {
        healthy,
        processAlive: bridgeAlive(),
        lastError: lastBridgeError,
        failOpen: config.failOpen,
        checkedAt: new Date().toISOString(),
      }
    },
  }))

  registerTool(tool({
    name: 'neuron_round',
    description: 'Report one visible reasoning round for repetition detection. '
      + 'Pass only facts/evidence/constraints you actually obtained. '
      + 'If nothing new was learned, leave the new_* fields empty and set report unchanged.',
    parameters: {
      text: { type: 'string', required: true, description: 'Brief summary of this round.' },
      new_facts: arrayOfString,
      new_evidence: arrayOfString,
      new_constraints: arrayOfString,
      conclusion: { type: 'string', description: 'Current conclusion.' },
      conclusion_changed: { type: 'boolean' },
      purpose: { type: 'string', enum: ['explore', 'recheck', 'cross_validate', 'revise'] },
      verification_added: { type: 'boolean', description: 'True when this round added real verification evidence.' },
      progress_signal: { type: 'boolean' },
      summary: { type: 'string' },
      model_self_confidence: { type: 'number', description: 'Self-reported confidence, advisory only.' },
    },
    async run(args, key) {
      return compact(await bridge.request({ op: 'round', key, ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_evidence',
    description: 'Set the evidence list used for heuristic confidence. '
      + 'Reliability is 0..1 and is only a claim; kind/source_id/acquisition/verification_status '
      + 'record provenance. Use kind="model_claim" for model assertions, "tool_result" for tool '
      + 'outputs. Independence is derived host-side from tool dispatch/provenance, '
      + 'never from a declared flag; an unverified "independent_verification" label is downgraded.',
    parameters: {
      items: {
        type: 'array',
        required: true,
        items: {
          type: 'object',
          additionalProperties: false,
          properties: {
            source: { type: 'string', required: true },
            claim: { type: 'string', required: true },
            reliability: { type: 'number' },
            kind: {
              type: 'string',
              enum: ['model_claim', 'tool_result', 'independent_verification'],
            },
            source_id: { type: 'string' },
            acquisition: { type: 'string' },
            observed_at: { type: 'string' },
            verification_status: {
              type: 'string',
              enum: ['unknown', 'unverified', 'verified', 'conflict'],
            },
          },
        },
      },
    },
    async run(args, key) {
      return compact(await bridge.request({ op: 'evidence', key, items: args.items }))
    },
  }))

  registerTool(tool({
    name: 'neuron_verify',
    description: 'Record verification progress. This feeds the objective confidence estimate '
      + 'and distinguishes required verification; model self-confidence is only advisory.',
    parameters: {
      total_key_steps: { type: 'integer', required: true },
      verified_key_steps: { type: 'integer', required: true },
      conflicts: { type: 'integer' },
      unresolved_assumptions: arrayOfString,
      unresolved_questions: arrayOfString,
      external_info_needed: { type: 'boolean' },
      model_self_confidence: { type: 'number' },
    },
    async run(args, key) {
      return compact(await bridge.request({ op: 'verification', key, ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_hypothesis',
    description: 'Track a structured hypothesis, its evidence and counterexamples. '
      + 'A counterexample only refutes when host-derived independence (external source '
      + 'provenance), direct and reproducible all hold; '
      + 'the tool then returns a revision suggestion. Use this for hypothesis conflict '
      + 'detection and revision tracking instead of free-text claims.',
    parameters: {
      action: {
        type: 'string',
        required: true,
        enum: ['add', 'evidence', 'counterexample', 'collect', 'list', 'get'],
      },
      hypothesis_id: { type: 'string', description: 'Stable id, e.g. C68.' },
      statement: { type: 'string', description: 'Hypothesis statement (action=add).' },
      claim: { type: 'string', description: 'Evidence claim (action=evidence).' },
      source: { type: 'string', description: 'Evidence/counterexample source.' },
      reliability: { type: 'number', description: 'Source reliability, 0..1.' },
      direction: { type: 'string', enum: ['support', 'against'] },
      direct: { type: 'boolean' },
      reproducible: { type: 'boolean' },
      alternative: { type: 'string', description: 'Alternative mechanism for a revision suggestion.' },
      status: { type: 'string', enum: ['active', 'refuted', 'revised'] },
      query: { type: 'string', description: 'Retrieval query for action=collect.' },
      candidates: {
        type: 'array',
        description: 'Candidate cases for action=collect.',
        items: {
          type: 'object',
          additionalProperties: true,
          properties: {
            title: { type: 'string' },
            summary: { type: 'string' },
            source: { type: 'string' },
            url: { type: 'string' },
            stance: { type: 'string', enum: ['support', 'against', 'unknown'] },
            kind: { type: 'string' },
            acquisition: { type: 'string' },
            verification_status: { type: 'string' },
          },
        },
      },
      apply: { type: 'boolean', description: 'For action=collect, record counter-evidence as against evidence.' },
      limit: { type: 'integer' },
    },
    async run(args) {
      const op = `hypothesis_${args.action}`
      return cleanJson(await bridge.request({ op, ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_credibility',
    description: 'Triage the credibility of one evidence source from its provenance '
      + '(kind, acquisition, verification status, local artifact or '
      + 'recognized host). Returns score, label and reasons; this is an audit aid, '
      + 'not a substitute for reading the source.',
    parameters: {
      source: { type: 'string', required: true, description: 'Source id, local artifact or URL.' },
      kind: {
        type: 'string',
        enum: ['model_claim', 'tool_result', 'independent_verification', 'human'],
      },
      acquisition: { type: 'string', description: 'e.g. local_python_numpy, tool, web.' },
      verification_status: {
        type: 'string',
        enum: ['unknown', 'unverified', 'verified', 'conflict'],
      },
    },
    async run(args) {
      return cleanJson(await bridge.request({ op: 'source_credibility', ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_case_rank',
    description: 'Retrieve and rank real-case evidence candidates for a hypothesis. '
      + 'Pass candidates gathered by the agent (e.g. from literature or the web); '
      + 'returns ranked relevance plus separate supporting and counter-evidence groups.',
    parameters: {
      query: { type: 'string', required: true, description: 'Hypothesis or question to retrieve for.' },
      candidates: {
        type: 'array',
        required: true,
        items: {
          type: 'object',
          additionalProperties: true,
          properties: {
            title: { type: 'string' },
            summary: { type: 'string' },
            source: { type: 'string' },
            url: { type: 'string' },
            stance: { type: 'string', enum: ['support', 'against', 'unknown'] },
            kind: { type: 'string' },
            acquisition: { type: 'string' },
            verification_status: { type: 'string' },
          },
        },
      },
      limit: { type: 'integer' },
    },
    async run(args) {
      return cleanJson(await bridge.request({ op: 'case_rank', ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_complete',
    description: 'Mark whether the task is complete and list completed/unfinished parts. '
      + 'The decision returned by the governor determines whether verification or user confirmation is still required.',
    parameters: {
      completed: { type: 'boolean', required: true },
      completed_parts: arrayOfString,
      unfinished_parts: arrayOfString,
    },
    async run(args, key) {
      return compact(await bridge.request({ op: 'complete', key, ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_decide',
    description: 'Ask the Cognitive Governor for a decision (continue/stop/verify/ask_user) '
      + 'based on current budget, evidence, verification and repetition state.',
    parameters: {},
    async run(_args, key) {
      return compact(await bridge.request({ op: 'decide', key }))
    },
  }))

  registerTool(tool({
    name: 'neuron_control',
    description: 'Pause, resume, stop, reset, or confirm Governor control for this agent or globally. '
      + 'Use action "confirm" after the Governor asks for user confirmation on a high-error-cost task.',
    parameters: {
      action: {
        type: 'string',
        required: true,
        enum: ['pause', 'resume', 'stop', 'reset', 'local_pause', 'local_resume', 'local_stop', 'confirm'],
      },
    },
    async run(args, key) {
      if (args.action === 'confirm') {
        return bridge.request({ op: 'confirmation', key, required: false })
      }
      return bridge.request({ op: 'control', action: args.action, key })
    },
  }))

  // --- Phase 6 autonomy tools ----------------------------------------------
  // Discovery and planning are read-only. Approving a plan or executing an
  // experiment is gated by DSH's own approval prompt in tools/pre-execute
  // below; the Python engine still has no self-approval path.
  registerTool(tool({
    name: 'neuron_autonomy_discover',
    description: 'Discover knowledge gaps from the current task state. Read-only: this does not '
      + 'approve a plan or execute an experiment.',
    parameters: {
      task: { type: 'string', required: true, description: 'Task or question to analyze.' },
      known_facts: arrayOfString,
      unresolved_questions: arrayOfString,
      unresolved_assumptions: arrayOfString,
      conflicts: arrayOfString,
      missing_verification: arrayOfString,
      confidence: { type: 'number', description: 'Current confidence in the task state, 0..1.' },
      evidence_coverage: { type: 'number', description: 'Evidence coverage, 0..1.' },
      consecutive_no_progress: { type: 'integer' },
      required_evidence: arrayOfString,
      metadata: { type: 'object', additionalProperties: true },
    },
    async run(args) {
      return cleanJson(await bridge.request({ op: 'autonomy_discover', ...args }))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_plan',
    description: 'Propose a research plan for a discovered knowledge gap. The plan requires '
      + 'approval before it can be executed.',
    parameters: {
      gap_id: { type: 'string', required: true, description: 'Gap id returned by neuron_autonomy_discover.' },
    },
    async run(args) {
      return cleanJson(await bridge.request({ op: 'autonomy_plan', gap_id: args.gap_id }))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_approve',
    description: 'Approve or reject a proposed research plan. Approving requires DSH user approval; '
      + 'set approved=false to reject without execution.',
    parameters: {
      plan_id: { type: 'string', required: true },
      approved: { type: 'boolean', description: 'True to approve; false to reject. Defaults to true.' },
      reason: { type: 'string', description: 'Short reason recorded in the audit trail.' },
    },
    async run(args) {
      const approved = args.approved !== false
      return cleanJson(await bridge.request({
        op: 'autonomy_approve',
        plan_id: args.plan_id,
        approved,
        approver: approved ? 'DSH user approval' : 'DSH caller rejection',
        reason: args.reason || (approved ? 'approved through DSH approval' : 'rejected through DSH request'),
      }))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_execute',
    description: 'Execute a registered read-only experiment for an approved research plan. '
      + 'Requires the approval_id returned by neuron_autonomy_approve and a DSH user approval.',
    parameters: {
      plan_id: { type: 'string', required: true },
      approval_id: { type: 'string', required: true },
      experiment: { type: 'string', required: true, description: 'Registered experiment name, e.g. phase5_neural_probe.' },
      payload: { type: 'object', additionalProperties: true },
    },
    async run(args) {
      return cleanJson(await bridge.request({
        op: 'autonomy_execute',
        plan_id: args.plan_id,
        approval_id: args.approval_id,
        experiment: args.experiment,
        payload: args.payload,
      }))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_evaluate',
    description: 'Self-evaluate a completed experiment result. Returns supported/refuted/inconclusive/failed '
      + 'plus confidence change, lessons and next action.',
    parameters: {
      result_id: { type: 'string', required: true, description: 'Experiment result id returned by neuron_autonomy_execute.' },
      confidence_before: { type: 'number' },
    },
    async run(args) {
      const request = { op: 'autonomy_evaluate', result_id: args.result_id }
      if (args.confidence_before !== undefined) request.confidence_before = args.confidence_before
      return cleanJson(await bridge.request(request))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_status',
    description: 'Return the Phase 6 autonomy status: gaps, plans, approvals, experiments, '
      + 'budget and audit entries.',
    parameters: {},
    async run() {
      return cleanJson(await bridge.request({ op: 'autonomy_status' }))
    },
  }))

  registerTool(tool({
    name: 'neuron_autonomy_experiments',
    description: 'List the experiments registered as read-only and available to the autonomy engine.',
    parameters: {},
    async run() {
      return cleanJson(await bridge.request({ op: 'autonomy_experiments' }))
    },
  }))

  registerTool(tool({
    name: 'neuron_self_improve',
    description: 'Report the user-authorized self-improvement grant for this plugin and, when paths '
      + 'are given, whether editing those repository paths is permitted. The grant lives in '
      + 'config/self_improvement.json; it fails closed and excludes its own file from the scope.',
    parameters: {
      paths: arrayOfString,
    },
    async run(args) {
      return cleanJson(await bridge.request({ op: 'self_improvement', paths: args.paths ?? [] }))
    },
  }))

  // --- Automatic observation and outer-layer enforcement -------------------
  ctx.on('agent/pre-step', async (payload, next) => {
    const decision = await next()
    if (!config.autostart) return decision
    const text = extractUserText(payload.messages)
    if (!text) return decision
    const key = String(payload.agent.id)
    const intent = taskControlIntent(text)
    try {
      const existing = activeControlledAgents.has(key)
      if (intent === 'restart' || intent === 'new') {
        const started = await startSession(key, text)
        injectMemoryHints(payload, started)
      } else if (!existing) {
        // DSH may have restarted since this agent's last task.  Recover the
        // persisted task before falling back to a brand-new session.
        try {
          const resumed = await bridge.request({ op: 'resume', key })
          const completed = Boolean(resumed?.session?.completed)
          if (completed && intent !== 'continue' && intent !== 'retry') {
            const started = await startSession(key, text)
            injectMemoryHints(payload, started)
          } else {
            activeControlledAgents.add(key)
          }
        } catch {
          const started = await startSession(key, text)
          injectMemoryHints(payload, started)
        }
      } else {
        // A follow-up message belongs to the active task unless the user
        // explicitly starts a new one.  A completed task is closed before a
        // new, unrelated message is admitted.
        const status = await bridge.status(key)
        const completed = Boolean(status?.session?.completed)
        if (completed && intent !== 'continue' && intent !== 'retry') {
          const started = await startSession(key, text)
          injectMemoryHints(payload, started)
        }
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      bridgeHealthy = false
      lastBridgeError = message
      if (!config.failOpen && typeof payload.agent?.cancel === 'function') {
        payload.agent.cancel({
          kind: 'hook',
          reason: `dsh-thinkflex: governance sidecar unavailable and failOpen=false; refusing to run an ungoverned step (${message}).`,
        })
      }
      ctx.logger?.warn?.(`dsh-thinkflex: failed to start/resume session: ${message}`)
    }
    return decision
  })

  ctx.on('agent/request', async (payload, next) => {
    const callConfig = await next()
    if (!config.enforceModelBudget) return callConfig
    const key = String(payload.agent.id)
    if (!activeControlledAgents.has(key)) return callConfig
    await acquireRequestSlot(key)
    try {
      // Make sure usage reported by the previous model call is visible to this
      // budget check; the stream end frame is asynchronous.
      await flushUsageWrites(key)
      const status = await bridge.status(key)
      const budget = status.session?.budget
      if (!budget) return callConfig
      const maxCalls = Number(budget.max_model_calls)
      const usedCalls = Number(budget.consumed_model_calls)
      if (maxCalls > 0 && usedCalls >= maxCalls) {
        payload.agent.cancel({ kind: 'hook', reason: `dsh-thinkflex: model-call budget exhausted (${usedCalls}/${maxCalls})` })
        return callConfig
      }
      const reservations = tokenReservations.get(key) ?? []
      if (!tokenReservations.has(key)) tokenReservations.set(key, reservations)
      const reserved = reservations.reduce((sum, entry) => sum + entry.amount, 0)
      const remaining = Math.max(
        0,
        Number(budget.max_output_tokens) - Number(budget.consumed_tokens) - reserved,
      )
      if (remaining <= 0) {
        payload.agent.cancel({
          kind: 'hook',
          reason: `dsh-thinkflex: output-token budget exhausted `
            + `(consumed=${budget.consumed_tokens}, reserved=${reserved}, limit=${budget.max_output_tokens})`,
        })
        return callConfig
      }
      const requested = typeof callConfig.maxTokens === 'number' ? callConfig.maxTokens : remaining
      const allowed = Math.floor(Math.min(requested, remaining))
      if (allowed <= 0) {
        payload.agent.cancel({
          kind: 'hook',
          reason: `dsh-thinkflex: output-token budget has no usable tokens left (limit=${budget.max_output_tokens})`,
        })
        return callConfig
      }
      reservations.push({ amount: allowed, attemptId: null })
      if (callConfig.maxTokens !== allowed) return { ...callConfig, maxTokens: allowed }
      return callConfig
    } catch (error) {
      bridgeHealthy = false
      lastBridgeError = error instanceof Error ? error.message : String(error)
      if (!config.failOpen) {
        payload.agent.cancel({
          kind: 'hook',
          reason: 'dsh-thinkflex: governance sidecar unavailable and failOpen=false; refusing governed model request.',
        })
      }
      ctx.logger?.warn?.(`dsh-thinkflex: request budget hook failed: ${lastBridgeError}`)
      return callConfig
    } finally {
      releaseRequestSlot(key)
    }
  })

  ctx.on('tools/pre-execute', async (exec, next) => {
    const preKey = String(exec.agent?.id ?? '')
    if (
      !config.failOpen
      && exec.agent
      && activeControlledAgents.has(preKey)
      && !String(exec.name).startsWith('neuron_')
    ) {
      const healthy = await checkHealth()
      if (!healthy) {
        return {
          kind: 'deny',
          reason: `dsh-thinkflex: governance sidecar unhealthy (${lastBridgeError ?? 'unknown'}) and failOpen=false; refusing tool execution.`,
        }
      }
    }
    const decision = await next()
    if (decision.kind !== 'allow') return decision
    if (exec.name === 'neuron_control' && exec.agent && exec.arguments?.action === 'confirm') {
      const key = String(exec.agent.id)
      if (activeControlledAgents.has(key)) {
        try {
          const status = await bridge.status(key)
          if (status.session?.requires_confirmation) {
            return {
              kind: 'ask',
              reason: 'dsh-thinkflex: high-error-cost task requires user confirmation before it can be finalized.',
              displayReason: {
                en: 'The Cognitive Governor requires your confirmation before this task can be finalized.',
              },
            }
          }
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error)
          bridgeHealthy = false
          lastBridgeError = message
          if (!config.failOpen) {
            return {
              kind: 'deny',
              reason: `dsh-thinkflex: cannot verify the confirmation requirement (sidecar error: ${message}) and failOpen=false; refusing to finalize.`,
            }
          }
          ctx.logger?.warn?.(`dsh-thinkflex: confirmation hook failed: ${message}`)
        }
      }
    }
    // Phase 6: approving a research plan and executing an approved read-only
    // experiment both go through DSH's own user approval prompt. The Python
    // engine never self-approves; rejecting a plan (approved=false) is free.
    if (exec.name === 'neuron_autonomy_approve' && exec.arguments?.approved !== false) {
      const planId = String(exec.arguments?.plan_id ?? 'unknown')
      return {
        kind: 'ask',
        reason: 'dsh-thinkflex: approving a research plan requires user authorization.',
        displayReason: {
          en: `Approve research plan ${planId} for a registered read-only experiment?`,
        },
      }
    }
    if (exec.name === 'neuron_autonomy_execute') {
      const planId = String(exec.arguments?.plan_id ?? 'unknown')
      const experiment = String(exec.arguments?.experiment ?? 'unknown')
      return {
        kind: 'ask',
        reason: 'dsh-thinkflex: executing a research experiment requires user authorization.',
        displayReason: {
          en: `Execute read-only experiment ${experiment} for plan ${planId}?`,
        },
      }
    }
    if (!exec.agent) return decision
    if (String(exec.name).startsWith('neuron_')) return decision
    const key = String(exec.agent.id)
    if (!activeControlledAgents.has(key)) return decision
    // Gate intervention (duplicate neuron): deny the Nth consecutive
    // identical tool call instead of letting it burn another round trip.
    const duplicateLimit = Number(config.duplicateToolLimit ?? 3)
    if (duplicateLimit > 0) {
      const signature = `${exec.name}:${JSON.stringify(exec.arguments ?? {})}`
      const run = duplicateRuns.get(key)
      const count = run?.signature === signature ? run.count + 1 : 1
      duplicateRuns.set(key, { signature, count })
      if (count >= duplicateLimit) {
        return {
          kind: 'deny',
          reason: `dsh-thinkflex gate: ${exec.name} called ${count} times in a row with identical arguments. `
            + 'Change approach or answer with the evidence already gathered.',
        }
      }
    }
    if (!config.enforceToolBudget) return decision
    try {
      const status = await bridge.status(key)
      const budget = status.session?.budget
      if (!budget) return decision
      const maxTools = Number(budget.max_tool_calls)
      const usedTools = Number(budget.consumed_tool_calls)
      if (maxTools > 0 && usedTools >= maxTools) {
        return {
          kind: 'deny',
          reason: `dsh-thinkflex: tool-call budget exhausted (${usedTools}/${maxTools}). `
            + 'Use the remaining evidence to answer, or ask the user for permission to continue.',
        }
      }
      // Gate intervention (budget neuron): one short wrap-up steer when the
      // tool budget is nearly exhausted, instead of per-round reporting.
      if (maxTools > 0 && usedTools / maxTools >= 0.95 && !budgetSteered.has(key)
        && typeof exec.agent.steer === 'function') {
        budgetSteered.add(key)
        exec.agent.steer(createUserMessage({
          content: [{
            type: 'text',
            text: `Tool budget nearly exhausted (${usedTools}/${maxTools}). Wrap up with the evidence already gathered.`,
          }],
          source: { kind: 'user' },
        }))
      }
      // Pass tool name/args so the sidecar risk neuron can judge this call;
      // the returned gate status carries any fresh intervention.
      const recorded = await bridge.request({
        op: 'record',
        key,
        kind: 'tool_call',
        count: 1,
        tool: String(exec.name),
        args: exec.arguments ?? {},
      })
      const gate = recorded?.gate
      const intervention = gate?.last_intervention
      const fresh = intervention && intervention.step === gate.step
      if (fresh && intervention.reason === 'explosion') {
        const cooldown = explosionCooldown.get(key) ?? 0
        if (cooldown <= 0) {
          explosionCooldown.set(key, EXPLOSION_COOLDOWN_CALLS)
          return {
            kind: 'deny',
            reason: 'dsh-thinkflex gate: tool/token burn rate far above baseline (explosion neuron). '
              + 'Stop and reassess: wrap up with gathered evidence or change strategy before more tool calls.',
          }
        }
        explosionCooldown.set(key, cooldown - 1)
      } else if ((explosionCooldown.get(key) ?? 0) > 0) {
        explosionCooldown.set(key, explosionCooldown.get(key) - 1)
      }
      if (fresh && intervention.reason === 'risk' && !riskSteered.has(key)
        && typeof exec.agent.steer === 'function') {
        // Risk is rule-matched and false positives are costly (e.g. a `prod`
        // variable name), so steer once instead of denying.
        riskSteered.add(key)
        exec.agent.steer(createUserMessage({
          content: [{
            type: 'text',
            text: 'High-risk operation detected without verification evidence. '
              + 'Verify the target and scope before proceeding; if this is a false alarm, continue.',
          }],
          source: { kind: 'user' },
        }))
      }
      return decision
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      bridgeHealthy = false
      lastBridgeError = message
      if (!config.failOpen) {
        return {
          kind: 'deny',
          reason: `dsh-thinkflex: tool-budget check failed (${message}) and failOpen=false; refusing tool execution.`,
        }
      }
      ctx.logger?.warn?.(`dsh-thinkflex: tool budget hook failed: ${message}`)
      return decision
    }
  })

  // Provider token usage is reported as a `usage` stream chunk and finalized
  // with an `end` frame. Count a model call only when a successful
  // `assistant/message` was committed; transport failures and retries must not
  // exhaust the successful-call budget. Record the final output-token count once
  // per successful attempt so it depletes the Governor budget.
  ctx.on('agent/assistant-stream', (payload) => {
    const agent = payload.agent
    const frame = payload.frame
    if (!agent || !frame) return
    const key = String(agent.id)
    const attemptId = String(frame.attemptId)
    if (frame.type === 'start') {
      // Bind a previously reserved request to this streaming attempt.  The
      // reservation stays in the per-agent list until the end frame, so a
      // concurrent request cannot reuse the same remaining output budget.
      const list = tokenReservations.get(key) ?? []
      const reservation = list.find(entry => entry.attemptId === null)
      if (reservation) {
        reservation.attemptId = attemptId
        attemptReservations.set(attemptId, { key, reservation })
      }
      return
    }
    if (frame.type === 'chunk') {
      if (frame.chunk?.type === 'usage') {
        attemptUsage.set(attemptId, frame.chunk.usage)
      }
      if (frame.chunk?.type === 'text-delta') {
        const delta = frame.chunk.text ?? frame.chunk.delta ?? frame.chunk.content ?? ''
        if (typeof delta === 'string' && delta) {
          const buf = (attemptText.get(attemptId) ?? '') + delta
          attemptText.set(attemptId, buf.slice(-4000))
        }
      }
      return
    }
    if (frame.type !== 'end') return
    releaseAttemptReservation(attemptId)
    const usage = attemptUsage.get(attemptId)
    attemptUsage.delete(attemptId)
    if (!activeControlledAgents.has(key)) return
    const outputTokens = Number(usage?.outputTokens ?? 0)
    const tokens = Number.isFinite(outputTokens) && outputTokens > 0 ? outputTokens : 0
    const succeeded = frame.outcome?.kind === 'committed'
      && frame.outcome?.eventType === 'assistant/message'
    if (succeeded && attemptText.get(attemptId)) {
      lastAssistantText.set(key, attemptText.get(attemptId))
    }
    attemptText.delete(attemptId)
    if (succeeded) {
      trackUsageWrite(key, bridge.request({
        op: 'record',
        key,
        kind: 'model_call',
        tokens,
      }))
    } else if (tokens > 0) {
      trackUsageWrite(key, bridge.request({
        op: 'record',
        key,
        kind: 'tokens',
        tokens,
      }))
    }
  })

  ctx.on('agent/turn-stopping', async (payload) => {
    const key = String(payload.agent.id)
    if (!activeControlledAgents.has(key)) return
    try {
      await flushUsageWrites(key)
      const result = await bridge.request({ op: 'decide', key })
      const decision = result.decision ?? result.session?.last_decision
      if (!decision) return
      ctx.logger?.info?.(`dsh-thinkflex turn ${payload.turn}: ${decision.action} (${decision.reason})`)
      if (config.autoSteerVerification && decision.action === 'verify') {
        payload.agent.steer(createUserMessage({
          content: [{
            type: 'text',
            text: 'The Cognitive Governor requires verification before completing this task. '
              + 'Collect concrete evidence (tool results or explicit checks) for the key claims, '
              + 'then record it with neuron_verify. Do not repeat the same unverified claim.',
          }],
          source: { kind: 'user' },
        }))
      }
      if (config.autoSteerConfirmation && decision.action === 'ask_user'
        && decision.requires_user_confirmation) {
        payload.agent.steer(createUserMessage({
          content: [{
            type: 'text',
            text: 'The Cognitive Governor is waiting for the user to confirm this high-error-cost result. '
              + 'Call neuron_control with action "confirm" now. That call will go through DSH approval; '
              + 'do not claim the task is finalized before the user approves it.',
          }],
          source: { kind: 'user' },
        }))
      }
      const steering = (config.autoSteerVerification && decision.action === 'verify')
        || (config.autoSteerConfirmation && decision.action === 'ask_user')
      const conclusion = (lastAssistantText.get(key) ?? '').trim()
      if (config.autoPersistMemory !== false && !steering && conclusion
        && persistedText.get(key) !== conclusion
        && !result.session?.completed) {
        persistedText.set(key, conclusion)
        await bridge.request({
          op: 'complete',
          key,
          completed: true,
          conclusion: conclusion.slice(-1000),
          completed_parts: [],
          unfinished_parts: [],
        })
      }
    } catch (error) {
      bridgeHealthy = false
      lastBridgeError = error instanceof Error ? error.message : String(error)
      if (!config.failOpen) {
        payload.agent.cancel({
          kind: 'hook',
          reason: 'dsh-thinkflex: governance sidecar unavailable and failOpen=false; refusing to finalize the turn.',
        })
      }
      ctx.logger?.warn?.(`dsh-thinkflex: turn-stopping hook failed: ${lastBridgeError}`)
    }
  })
}
