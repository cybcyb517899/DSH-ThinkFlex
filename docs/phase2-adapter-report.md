# Phase 2 DSH Adapter Report

日期：2026-12-20

## 1. 源码来源

- 开源仓库：`https://github.com/deepseek-ai/deepseek-harness.git`
- Tag：`dsh-v0.2.1-rc.5`
- Commit：`b830ec950faba0a46dda564be3e2d854afed94f1`
- 本地 checkout：`work/deepseek-harness`（WSL git shallow clone + sparse checkout `packages apps docs`）
- DSH 运行版本：`0.2.1-rc.5`（与 tag 一致）

此前 Phase 1 报告中的“仅有 npm 安装产物、无源码”结论已不再适用；本报告及更新后的两份调查报告均以该源码为准。

## 2. 源码核验到的真实接口

| 能力 | 源码位置 | 结论 |
|---|---|---|
| 插件入口 | `@deepseek-ai/cordis` service/plugin；built-in `packages/todo/tool-todo/src/index.ts` | `name` / `inject` / `apply`，不得写 default export |
| 工具定义 | `packages/core/tools/src/schema.ts:554` `defineTool` | 真实签名可用 |
| 工具注册 | `packages/core/tools/src/index.ts:1071` `register()` | 真实注册接口 |
| 工具管线 | `packages/core/tools/src/index.ts:154-199` | `tools/pre-execute`、`tools/execute`、`tools/post-execute`、`tools/result` |
| `ctx.tools` 服务 | `packages/core/tools/src/index.ts` 的 `declare module '@deepseek-ai/cordis'` | 真实服务名 `tools` |
| `ctx.agents` 服务 | `packages/core/agent/src/index.ts:28-29`、`AgentRegistry` at 245 | 真实服务名 `agents` |
| `agent/pre-step` | `packages/core/agent/src/runtime-types.ts` | payload `{agent, messages, ...}`；`PreStepDecision` 为 `reject` / `enter`，可替换进入消息 |
| `agent/turn-stopping` | `packages/core/agent/src/runtime-types.ts:381` | payload `{agent, turn, signal}`；可调用 `agent.steer` |
| `agent/request` | `packages/core/agent/src/runtime-types.ts` | 可读/替换呼叫配置；请求随后冻结 |
| `Agent.steer` / `Agent.cancel` | `packages/core/agent/src/runtime-types.ts` | `steer(UserMessage)`；`cancel(cause, options?)`，cause 支持 `{kind:'hook', reason}` |
| `createUserMessage` | `packages/llm/llm/src/message.ts:246` | 用于构造注入消息 |
| 层级/插件组合 | `apps/cli/src/profile-boot.ts`、`packages/boot/plugin-manager/src/index.ts` | `dsh.profile.bundles` 有序列表 + `cordis.patch.yml`；插件包需 `dsh.bundle.patch` |

同时确认：

- `agent/pre-step` 的 `messages` 中 `source.kind === 'user'` 可识别真正的用户任务；用户消息中 `role: 'user'`。
- 执行工具时 `exec.agent` 提供 owning agent；非 agent 调用没有该对象。
- 模型请求在构造后被深度冻结，插件不能修改隐藏推理，只能观察可见 stream / 会话事件。
- 基座不提供读取/强制隐藏 CoT 的公开接口；不存在“每轮内部思考”回调。

## 3. 已实现的适配器

位置：`dsh_plugin/`（可独立安装的 Cordis bundle）。

```text
dsh_plugin/
├─ package.json             # dsh.bundle.patch; name dsh-neuron-governor
├─ cordis.patch.yml         # insert id dsh-neuron
├─ lib/index.js             # Cordis plugin: tools + hooks
├─ lib/bridge.js            # Node ↔ Python JSON-lines bridge
├─ python/dsh_neuron/       # self-contained copy of Phase 1 core
├─ tests/plugin.test.mjs    # integration test with real DSH packages
└─ scripts/sync-python.mjs
```

### 3.1 工具

注册了 8 个模型可见工具：

- `neuron_start`
- `neuron_status`
- `neuron_round`
- `neuron_evidence`
- `neuron_verify`
- `neuron_complete`
- `neuron_decide`
- `neuron_control`

所有工具通过真实 `ctx.tools.register(defineTool(...))` 注册，工具 output 有真实 JSON render。

### 3.2 自动钩子

| 钩子 | 行为 |
|---|---|
| `agent/pre-step` | 检测用户消息；自动启动（或替换）Governor session；不修改模型消息，不伪造 step |
| `agent/request` | 检查模型调用预算；递增调用计数；把 `maxTokens` clamp 到剩余输出预算；超过调用上限时 `agent.cancel({kind:'hook',...})` |
| `tools/pre-execute` | 对非 `neuron_*` 工具计数；超过 `max_tool_calls` 返回真实 `{kind:'deny', reason}` |
| `agent/turn-stopping` | 调用 `decide` 并记录；可选（`autoSteerVerification`）steer 一个真实验证步骤 |

没有绕过 DSH 的 sandbox/approval；没有伪造内部 API；没有读取隐藏 reasoning。

### 3.3 Python sidecar

- Node 插件通过 `child_process.spawn(python, ['-u','-m','dsh_neuron.sidecar'])` 启动独立 Python 进程。
- 协议：stdin/stdout JSON lines；每个请求有 `id`；每行响应 `{id, ok, result|error}`。
- phase 1 core 仍是唯一实现；sidecar 是薄适配层（`dsh_neuron/sidecar.py`）。
- Python 包被复制到插件 `python/dsh_neuron/`，插件自包含；也可通过 `corePath` 使用外部核心。

## 4. 验证证据

1. **Python 单元测试**：`137 tests, OK`（含新增 `tests/test_sidecar.py` 4 个测试）。
2. **插件集成测试**（真实 DSH 0.2.1-rc.5 的 `defineTool`/schemastery + mock Cordis context + 真实 Python sidecar）：
   ```
   plugin integration tests passed
   ```
   覆盖：8 个工具注册、pre-step 自动启动、round/evidence/verify 流程、工具预算 denial、模型调用上限 cancel 与 `maxTokens` clamp、control 操作。
3. **真实 DSH 加载**：创建自定义 profile `neuron-test` 并加载 `dsh-neuron-governor` bundle 后，实际 session 的 `request/header` 中可见：
   ```
   tool_count 33
   neuron_tools neuron_complete, neuron_control, neuron_decide, neuron_evidence,
                neuron_round, neuron_start, neuron_status, neuron_verify
   ```
   证据 session：`session-76f049a4-5378-4617-9f0a-3ca2637732fb`（profile 日志 `request/header`）。
4. **真实 headless 端到端**：在配置本机 DSH 已保存的 `DEEPSEEK_API_KEY` 后，运行：
   ```
   dsh --profile neuron-test --json "Reply with the single word OK."
   ```
   返回 `OK`，exit 0；`usage` 为 `inputTokens=12767, outputTokens=2, totalTokens=12769`。模型列表接口 `api.deepseek.com/models` 当时不可达，DSH 回退到 bundled catalog，不影响本次调用。
   证据：`docs/evidence/phase2-live-smoke.jsonl`、`docs/evidence/phase2-live-smoke.stderr.txt`；session `session-e844287b-ac8b-42a3-aec7-df9b41c3104a`。
   这说明插件、profile 与真实模型链路已打通；但该 smoke 只验证“简单任务能跑”，尚未做复杂任务的任务级评测。

## 5. 当前限制与下一步

- 实际 token 用量尚未从 provider `usage`/token-meter 回填；目前只做 `maxTokens` clamp 与调用计数，`consumed_tokens` 仍为 0。
- `autoSteerVerification` 默认关闭；开启会在 turn-stopping 注入一个 user-role 验证消息，可能改变对话流。
- 插件未注册 Web 客户端半部（只有 host 侧）。
- 工具预算在 `tools/pre-execute` 中以真实 deny 实现；模型收到拒绝后需要自行调整策略，没有自动恢复流程。
- 尚未将 `requires_user_confirmation` 与 DSH approval 完整联动；当前仅作为 Governor 状态字段与工具结果暴露。
- 尚未测试 TS 移植；当前采用 Python sidecar 方案，已验证可运行。

## 6. 复现方式

```powershell
# Python
cd work\dsh-neuron
python -m unittest discover -s tests -v

# 插件集成测试（先安装到 profile，使 DSH peer dependencies 可解析）
cd dsh_plugin
node tests\plugin.test.mjs

# 真实 profile 运行 / 观察工具列表
dsh --profile neuron-test --dump-config
dsh --profile neuron-test --json "Reply with the single word OK."
```

> 真实模型测试需要先配置 `DEEPSEEK_API_KEY`（或通过 Web Models 页面写入）。本次实验未读取/暴露任何凭证。
