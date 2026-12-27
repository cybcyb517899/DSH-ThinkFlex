# dsh-thinkflex-governor — DSH 阶段 2 适配器

真正的 Cordis 插件，面向 **DeepSeek Harness 0.2.1-rc.5**，基于开源
`deepseek-harness` 的 tag `dsh-v0.2.1-rc.5`（commit
`b830ec950faba0a46dda564be3e2d854afed94f1`）构建。

## 功能

- 在真实的 `ctx.tools` 服务上注册面向模型的 Governor 工具（`neuron_*`）。
- 每条新用户消息都会自动启动一个 Governor 会话（`agent/pre-step`）。
- 在 `agent/request` 处统计模型调用，并限制每次请求的 `maxTokens`。
- 统计工具调用，并在 `tools/pre-execute` 处拒绝超出预算的调用。
- 在 `agent/turn-stopping` 处调用 `decide`；可选地引导一个验证步骤。
- 以 JSON-lines sidecar 方式运行 Python 核心（`python/dsh_neuron/sidecar.py`）。
- 该 sidecar 还会暴露用于阶段 6 的 `autonomy_*` 操作。
- 注册阶段 6 的自主认知工具（`neuron_autonomy_*`）。批准研究
  计划和执行实验都会经过 DSH 自带的用户审批提示；
  Python 引擎本身没有自行批准路径。

它**不会**读取隐藏的思维链，不会修改已冻结的请求，不会绕过 DSH
审批/沙箱，也不会改动 DSH 内部实现。

## 安装到 profile（不会改动当前的 `web` profile）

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

`python/` 下的插件副本是自包含的。如果你更希望使用外部核心，
只需在行配置中把 `corePath` 设为 `work/dsh-neuron`。

## 工具

| 工具 | 用途 |
|---|---|
| `neuron_start` | 启动或替换受 Governor 管理的任务，可指定模式和预算偏好。 |
| `neuron_status` | 当前任务/模式/预算/证据/决策。 |
| `neuron_round` | 上报一轮可见推理；返回重复判定结果。 |
| `neuron_evidence` | 设置证据项及其可靠性和独立性。 |
| `neuron_verify` | 记录验证进度、冲突和剩余问题。 |
| `neuron_complete` | 标记完成状态以及已完成/未完成部分。 |
| `neuron_decide` | 请求 `continue`/`stop`/`verify`/`ask_user`。 |
| `neuron_control` | 全局或针对当前 Agent 暂停/恢复/停止/重置。 |
| `neuron_autonomy_discover` | 从当前任务状态中发现知识缺口（只读）。 |
| `neuron_autonomy_plan` | 针对缺口提出研究计划；执行前需要审批。 |
| `neuron_autonomy_approve` | 批准或拒绝计划；批准需要 DSH 用户审批。 |
| `neuron_autonomy_execute` | 执行已注册的只读实验；需要审批 ID 和 DSH 审批。 |
| `neuron_autonomy_evaluate` | 自我评估实验结果。 |
| `neuron_autonomy_status` | 自主认知状态：缺口、计划、审批、实验、预算、审计。 |
| `neuron_autonomy_experiments` | 列出已注册的只读实验。 |

## 配置

```yaml
- id: dsh-thinkflex
  config:
    enabled: true
    autostart: true
    enforceModelBudget: true
    enforceToolBudget: true
    autoSteerVerification: false
    failOpen: true          # false = fail-closed when the sidecar is unavailable
    allowModelBudgetRequests: false
    pythonPath: python
    corePath: ''            # empty -> ./python/dsh_neuron beside the plugin
    defaultReasoningDepth: ''
    defaultBudgetLevel: ''
    timeoutMs: 30000
    # Hard caps at the plugin boundary (model-supplied max_* can only tighten):
    hardMaxModelCalls: 200
    hardMaxOutputTokens: 2000000
    hardMaxToolCalls: 2000
    hardMaxDurationSeconds: 86400
    hardMaxRetries: 20
    maxControlledSessions: 128
    toolProfile: silent     # silent = only 6 core tools model-facing (~0.7k schema tokens/req); full = all 21 (~3.3k)
    duplicateToolLimit: 3   # deny the Nth consecutive identical tool call; 0 disables
    autoPersistMemory: true # persist final answer as memory conclusion at turn-stopping
```

## 已核实的 API 接口

依据 0.2.1-rc.5 源码：

- `ctx.tools.register(defineTool({...}))` — `packages/core/tools/src/index.ts`
- `tools/pre-execute` waterfall — 同一文件
- `agent/pre-step`、`agent/request`、`agent/turn-stopping` — `packages/core/agent/src/runtime-types.ts`
- `Agent.cancel(cause)` 和 `Agent.steer(UserMessage)` — 同一文件
- `createUserMessage` — `packages/llm/llm/src/message.ts`
- `ctx.on(...)` 事件监听器写法 — `packages/guard/repeat-tool-reminder/src/index.ts`

## 当前阶段 2 版本的限制

目前尚未根据服务商返回的用量回填 Token 用量，因此输出 Token 预算
只能通过单次请求的 `maxTokens` 限制来强制执行；`consumed_tokens` 会一直为 0，
除非模型调用 `neuron_round`/`neuron_*` 时显式传入数据。从
`agent/assistant-stream` 和 `dsh-token-meter` 接入用量上报是下一步工作。
- 工具拒绝在 pre-execute 阶段确实会返回 `{kind:'deny'}`，但拒绝后
  不会自动重试。
- `autoSteerVerification` 默认关闭，因为以 user 角色消息进行引导
  会改变对话流程；请先用自己的预设评估后再启用。
- 该插件包不包含 Web 客户端部分，仅运行在主机端。
