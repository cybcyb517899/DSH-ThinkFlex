# DSH 插件接口调查报告（基于 0.2.1-rc.5 安装产物）

本报告回答任务书 §8 的五个前置问题：

1. DeepSeek Harness 的实际版本、仓库与分支；
2. 插件 manifest 格式与加载机制；
3. 工具注册方式与模型调用接口；
4. 上下文、记忆接口及生命周期钩子；
5. 权限机制、沙箱机制和运行环境。

调查依据是当前机器上实际安装的 `@deepseek-ai/*` 包（`0.2.1-rc.5`）的 `package.json`、README、已发布类型声明和 profile 配置。**调查初期没有源码 checkout；随后已获取公开 GitHub tag `dsh-v0.2.1-rc.5`（commit `b830ec950faba0a46dda564be3e2d854afed94f1`）到 `work/deepseek-harness`，并用源码核验了本文提到的插件入口与钩子。** 早期未读源码时的结论不虚构 API；Phase 2 实现以源码和实际加载为准，详见 `docs/phase2-adapter-report.md`。

---

## 1. 实际版本、仓库与分支

| 项 | 结果 | 依据 |
|---|---|---|
| 运行版本 | `0.2.1-rc.5` | `dsh --version` |
| 包版本 | `@deepseek-ai/dsh@0.2.1-rc.5` | `node_modules/@deepseek-ai/dsh/package.json` |
| 上游仓库 | `https://github.com/deepseek-ai/deepseek-harness.git` | 同上 `repository.url` |
| monorepo 目录 | `apps/cli`（CLI 包）、各 `packages/...`（从各包 `repository.directory` 可见） | 各包 `package.json` |
| 本地源码 checkout | 后续已获取 | `work/deepseek-harness`（tag `dsh-v0.2.1-rc.5`，commit `b830ec950faba0a46dda564be3e2d854afed94f1`） |
| 本地分支/commit | **无法确认**（没有 `.git`） | — |
| 运行环境 | Windows；Node `v26.13.0`；pnpm `10.34.9` | 命令行实测 |
| DSH_HOME | `C:\Users\c'y'b\.dsh` | profile 路径 |
| 当前 profile | `web`，11 个 bundle | `profiles/web/package.json` |

**需要用户/环境提供的内容（若要求源码级审查或改 DSH 自身）**：

- `deepseek-harness` 的完整 Git checkout 与 commit hash（当前只能看到 npm 构建产物）。
- 若 Phase 2 要确认钩子的精确签名，需允许读取对应包的 `lib/types/*.d.ts`（已随 npm 包提供）或源码 checkout。
- 目标 profile 名称与允许安装插件的位置。
- 若要做真实 LLM 对照实验：可用模型路由/凭证与可接受的成本预算。

---

## 2. 插件 manifest 与加载机制

### 2.1 profile 级组合

- profile 目录：`$DSH_HOME/profiles/<name>/`
- `package.json`：
  - `dependencies`：外部插件包（由 pnpm 管理）；
  - `dsh.profile.bundles`：有序 bundle 名称列表；
  - `dsh.profile` 是 profile 清单。
- `cordis.patch.yml`：该 profile 的用户 patch 层，放在所有 bundle patch 之后。
- 组合顺序（`dsh` README）：
  1. 按 `dsh.profile.bundles` 顺序应用每个 bundle 的 patch；
  2. 应用 profile 的 `cordis.patch.yml`；
  3. 应用 `$DSH_HOME/cordis.patch.yml`；
  4. 应用 `--patch` overlay。
- bundle 名称优先从 DSH 安装中解析（`@deepseek-ai/dsh-base`、`@deepseek-ai/dsh-web-app` 等），其次从 profile 的 `node_modules` 解析。
- 启动时检查 `engines.dsh` 或 DSH peer 范围；不兼容需要有显式豁免。

### 2.2 bundle manifest

bundle 是一个 npm 包，通常包含：

```json
{
  "name": "my-bundle",
  "type": "module",
  "main": "lib/index.js",
  "exports": {
    ".": { "types": "./lib/types/index.d.ts", "default": "./lib/index.js" },
    "./cordis.patch.yml": "./cordis.patch.yml",
    "./package.json": "./package.json"
  },
  "dsh": {
    "bundle": { "patch": "./cordis.patch.yml" }
  },
  "peerDependencies": {
    "@deepseek-ai/cordis": "~4.0.5",
    "@deepseek-ai/dsh-...": "0.2.1-rc.5"
  }
}
```

`@deepseek-ai/dsh-experimental-ralph-bundle` 是实际存在的内置 bundle 示例。

### 2.3 插件补丁（patch）格式

patch 文件是 YAML 顶层数组。核心写操作包括按 `id` 覆盖、disable、以及 `insert`：

```yaml
- insert:
    - id: my-governor
      name: my-governor-package
      config:
        foo: bar
```

`@deepseek-ai/dsh-base/cordis.patch.yml` 展示了完整形式：

- 行字段：`id`、`name`、`config`、`disabled`；
- 支持 `!!js` 表达式（例如 `disabled: !!js "!ctx.get('profileContext')"`）；
- `config` 会被整行替换，不自动合并；
- 另有 `cordis:group`、`group: true`、`isolate` 等分组形式（见 ralph bundle）。

### 2.4 插件入口形状

Phase 1 检查到的插件（`dsh-tool-todo`、`dsh-context` 等）使用 Cordis 的 function/namespace 插件形式：

```ts
export const name = 'my-plugin'
export const inject = ['tools', 'sessions']   // 服务依赖，按真实包声明填写
export function apply(ctx, config) {
  // 注册工具、监听事件、添加 prompt section 等
}
```

要点：

- **不要写 `export default`**：`dsh-tool-todo` README 明确指出，Loader 的 `unwrapExports` 会把模块折叠并丢失 `inject`。
- `inject` 声明插件依赖的服务；未满足时插件不会启动。
- 具体服务的访问方式为 `ctx.<service>`（如 `ctx.tools`、`ctx.llm`、`ctx.sessions`、`ctx.agents`）。
- `dsh-context` 的入口文件末尾导出 `{ Config, apply, inject, name, ... }`，可作为外部插件的真实样例。

### 2.5 安装与管理

- 当前 CLI 支持 `dsh plugin --profile <name> <pnpm args>` 将包管理操作转发给 pnpm。
- `dsh-plugin-manager` 在 profile 上安装/移除 bundle、启用/禁用 bundle、读取插件表格、检查版本兼容性；Web 侧边栏有 Plugins 页面。
- `HMR`（`dsh-hmr`）在 YAML 中启用时，会监视 profile manifest、profile patch 与 home patch，并串行重排/重载。
- 没有 HMR 时更改需要重启。
- 插件安装/启用的结果可能是 `restart-required`；通过 `plugin_manager` 工具或 Web 页面管理需要权限（在低沙箱模式下要 approval）。

---

## 3. 工具注册接口

来自 `@deepseek-ai/dsh-tools/README.md`：

```ts
import { defineTool } from '@deepseek-ai/dsh-tools'

ctx.tools.register(defineTool({
  name: 'read_file',
  description: 'Read a file from disk.',
  parameters: {
    path: { type: 'string', required: true, description: 'Absolute file path' },
    offset: { type: 'number' },
    limit: { type: 'number' },
  },
  output: {
    schema: { type: 'string' },
    render: (_args, value) => [{ type: 'text', text: value }],
  },
  async execute(args, exec) {
    return readFile(args.path, { encoding: 'utf8', signal: exec.signal })
  },
}))
```

关键事实：

- 工具通过 `ctx.tools.register(defineTool({...}))` 注册；schema 支持 `string/number/integer/boolean/null/array/object/json/oneOf`。
- `execute` 返回声明的 JSON 值；模型参数在执行前校验，非法输入变成正常错误结果。
- 工具执行管线：
  1. `tools/pre-execute`（可扩展的 allow/deny/ask）；
  2. 已注册的单调 guard（`ctx.tools.guard`）；
  3. `tools/execute`（环绕 dispatch，可用于超时/重试/度量）；
  4. `tools/post-execute`（检查/替换结果、附加上下文）；
  5. 工具自己的 `finalizeContent`；
  6. 只观察的 `tools/result`。
- `ctx.tools.restrict(filter)` 限制一个 agent 的工具面；`ctx.tools.get(name, scope)`、`ctx.tools.schemas(scope)` 可查询。
- 呈现模式：`native`（模型看到每个 schema）或 `ptc`（只看到 `run_code` + 生成的 SDK）。模式由 `dsh-tools` config 或 agent presentation 选择。
- 工具取消是协作式的：`execute` 收到 `exec.signal`，必须观察它。

**对 Governor 的意义**：在 Phase 2 可以把“开始受治理任务”“报告半可信推理回合”“请求验证”“请求预算状态”等做成模型可调用的工具；但不能仅靠工具强制模型内部步数，仍需监听 agent/turn 生命周期并在边界处干预。

---

## 4. 模型调用接口

来自 `@deepseek-ai/dsh-llm/README.md`：

### 4.1 流式调用

```ts
for await (const chunk of ctx.llm.stream({
  provider: 'deepseek-official',
  model: 'deepseek-v4-flash',
  messages: [{ role: 'user', content: [{ type: 'text', text: 'Hello' }] }],
})) {
  // block-start, text-delta, ..., usage, finish
}
```

- 每个流都以一个终止 `finish` chunk 结束；失败时为 `{kind:'error', failure}`，取消时为 `{kind:'aborted', failure}`。
- `ctx.llm.listProviders()` 返回已注册路由。
- `ctx.llm.prepareCall(config, signal, configure?)` 接受具体 `LlmCallConfig`，返回冻结配置；`ConfigureCall` 可选择 `reasoningEffort`、`maxTokens` 等控制项。
- 失败码如 `NO_ADAPTER`、`MISSING_CREDENTIAL`、`AUTH`、`RATE_LIMIT`、`CONTEXT_WINDOW_EXCEEDED`、`QUOTA`；消费者按 code 路由。
- `dsh-llm` 自身不重试；重试属于 `dsh-llm-retry`（在 agent 的 failed-step 扩展点）。

### 4.2 不变量与限制

- **Model-visible ⟺ logged**：调用方必须能由 session log 重建每次 provider 请求的模型可见输入。
- 请求由循环构建后 **deep-frozen**；listener/adapter 只能读，不能重写。
- `prepareCall` 绑定当前 adapter generation；准备后的调用只能 dispatch 一次。
- 未在 README 中看到“插件可在每个模型步中任意改写隐藏推理”的机制。

**对 Governor 的意义**：

- 可以在外层观察流式消息/usage，从而统计模型调用次数和 token，并在步与步之间 steer/cancel。
- 可以在调用前用 `prepareCall`/`ConfigureCall` 选择 `reasoningEffort` 与 `maxTokens`（需在 Phase 2 用真实类型确认插件可参与的时点与字段）。
- **不能**假设可以读取或控制模型内部隐藏的 chain-of-thought；本项目的重复检测/置信度必须基于可见消息、工具结果和显式验证信号。

---

## 5. 会话、上下文与记忆接口

来自 `@deepseek-ai/dsh-session/README.md`：

- `ctx.sessions.create()` 创建内存会话；`get(id)`、`list()`、`fork()`。
- `session.append(type, data, opts?)`：提交一个类型化事件（快照、冻结、校验无损 JSON、通知观察者）。
- `session.deriveMessages()`：将事件日志投影为 `Message[]`（模型可见历史），带缓存。
- 事件日志可被持久化插件订阅（`session/event`）。
- 内容改变事件需要 `@messageProjection` 声明，并通过 `ctx.sessions.registerMessageProjection()` 注册纯函数。
- `appendPluginRecord` 仅用于 `packages/experimental/` 下的包；**仓库外的插件也不应调用它**。插件不应假设可以任意写未知事件类型。
- `session.flush()` 提供持久化屏障。
- 会话支持 fork，并复制前缀、修复开放 step/turn。

上下文/记忆相关现状：

- 运行时有 `ctx.sessionProjections`（投影注册表）、`ctx.sessionQuery`/`session-persistence`（历史查询/持久化）、`dsh-token-meter`（token 计量）、compaction 插件（上下文压缩）。
- **没有从已检查包中看到一个专用的 Episodic/Semantic Memory 服务接口**。当前 profile 里的 `dsh-context` 是“上下文洞察/管理”插件，不是长期记忆引擎。
- 任务书中的 Memory Engine（Episodic / Semantic / Reasoning History）在 Phase 1 仅定义接口；Phase 4 可基于 DSH 的 session log / storage domain / MCP 资源实现，但需要另行设计。

**对 Governor 的意义**：

- 会话日志是决策与预算审计的天然落点；可把 Governor 决策作为可投影的数据源（但不得滥用实验性 record 写入）。
- 跨任务记忆不要假定现有 API；Phase 1 的 `MemoryEngine` Protocol 是待实现接口。

---

## 6. Agent 生命周期与可拦截钩子

来自 `@deepseek-ai/dsh-agent/README.md`：

### 6.1 创建与驱动

```text
const handle = await ctx.agents.create({
  sessionId,
  agentOptions: { provider: 'deepseek', model: 'deepseek-chat' },
})
// handle.agent.followup({ content, source })
// handle.agent.steer({ content, source })
// handle.agent.inject({ content, source })
// handle.agent.cancel(cause)
// await handle.agent.whenIdle()
```

- `ctx.agents.create()` / `resume()` 返回 `AgentHandle`。
- `agentOptions` 支持 `provider`、`model`、`reasoningEffort`（适配器支持时）、`maxTokens`。
- `setup(agentCtx, agent)` 可在消息发布前组合 agent 的 scoped 世界（工具、prompt section、listener）。
- `Agent.ctx` 是该 agent 的作用域上下文，注册随其销毁而解绑。
- `handle.agent.cancel(cause)` 中止当前活动并（默认）清空待处理工作；`whenIdle()` 等待整个 agent 静止。

### 6.2 事件

README 明确列出：

| 事件 | 作用（README 描述） |
|---|---|
| `agent/pre-step` | 在提案 step 进入前拒绝它或替换进入的消息；`PreStepDecision` 为 `{kind:'reject'}` 或 `{kind:'enter', messages, startsRequestSeries?}` |
| `agent/request-error` | 在模型请求失败时允许 listener 返回 `{kind:'retry'}`；不调用 `next()` 表示已处理 |
| `agent/turn-stopping` | 在原本完成的 turn 关闭前运行，可 steer 以保持 turn 打开 |
| `agent/assistant-stream` | 进程内单次 assistant attempt 的 start/chunk/end 帧，供实时观察/UI |
| `agent/status`、`agent/created`、`agent/disposed` | 驱动 UI 与协调状态 |
| `agent/inbox/*` | 收件箱投影通知 |

`dsh-agent-loop/README.md` 进一步说明：

- 每一步发送由 session 推导出的历史与可见工具 schema；模型的 tool calls 经带 guard 的管线执行，结果先追加到 session log。
- `turn/end`、`step/start`、`request/header`、`request/context` 等也写入 session log。
- `agent/pre-step` 的替换消息会进入下一步；`turn-stopping` 可 steer 保持 turn；`request-error` 可 retry。
- 失败/取消时有结构化恢复（未回答的工具调用补错误结果）。

**对 Governor 的意义**：

- **可以**：在 `agent/pre-step` 中注入/替换提示词和上下文；在 `agent/turn-stopping` 中决定继续/要求验证/要求用户输入；在 `agent/assistant-stream` 中观察实时输出与 token；在 `agent/request-error` 参与重试策略（注意不要与现有 `dsh-llm-retry` 冲突）。
- **不能**：把 `agent/pre-step` 当成“每一轮隐藏推理”；一个 step 可能包含一次模型请求和多个工具调用。重复检测应基于 step 级可见摘要与工具证据。
- **注意**：`agent/assistant-stream` 是进程内实时事件，不是会话重放源；持久化事实以 session log 的 `assistant/message`/`assistant/attempt` 为准。

---

## 7. 权限、沙箱与运行环境

来自 `@deepseek-ai/dsh-base/cordis.patch.yml`、`dsh-tools` README：

### 7.1 沙箱

- `sandbox` = `@deepseek-ai/dsh-sandbox-local`
- `sandbox-policy` = `@deepseek-ai/dsh-sandbox-policy`
  - `mode`: `DSH_PERMISSION_MODE` 或 `workspace-write`
  - `workspaceRoot`: `process.cwd()`
- 平台 shell 工具：
  - `bash-sandbox` 在 Windows 禁用；
  - `pwsh-sandbox` 在 Windows 启用。

### 7.2 审批与权限预置

- `approval` = `@deepseek-ai/dsh-user-approval`
  - `policy`: 若 `DSH_PERMISSION_MODE === 'danger-full-access'` 则为 `never`，否则 `ask`。
- `permission` = `@deepseek-ai/dsh-permission-presets`
  - `read-only`: sandbox=read-only, approval=ask
  - `workspace-write`: sandbox=workspace-write, approval=ask
  - `danger-full-access`: sandbox=danger-full-access, approval=never

### 7.3 工具层策略

- `ctx.tools.guard(guard)`：单调同步 guard，返回 reason 则拒绝，后续 listener 不能反转为允许。
- `tools/pre-execute`：可扩展 allow/deny/ask。
- `tools/execute`：可包装超时/重试/度量。
- `tools/post-execute`：可替换内容/值、附加上下文。
- 外部写入、删除、发布等操作必须遵守 DSH 的 approval/sandbox 机制；Governor 的 `requires_user_confirmation` 只能作为额外提示，不能替代或绕过 DSH 的权限系统。

### 7.4 运行环境

- Node ESM；当前 Node `v26.13.0`。
- 插件是进程内加载的 JS/TS 包；外部插件由 profile 的 pnpm 安装。
- 依赖/版本检查在安装与 profile 启动时进行。
- 当前工作目录与 profile 分离：`workspaceRoot` 默认取启动进程的 cwd；当前会话 cwd 为 `E:\新建文件夹\PROJECT-BACKUP-20261105-0407`。

---

## 8. 与本项目 Phase 1 的映射

| Governor 概念 | 可用 DSH 表面 | 可行性/限制 |
|---|---|---|
| 任务分类 | `agent/pre-step` 的消息、session log 用户消息、工具调用参数 | 可直接在 step 边界分类；没有隐藏推理可见 |
| 推理模式选择 | prompt section + `agent/pre-step` 注入；`agent/turn-stopping` steer；`prepareCall` 的 reasoningEffort/maxTokens | 可引导，不能强制模型内部推理；具体控制项需按类型确认 |
| 预算（模型调用/工具/时间） | agent step 计数、tools 管线计数、`token-meter` usage、定时器 | 工具/调用次数/时间可精确限制；流式 token 只能预检+事后统计+必要时取消 |
| 重复检测 | session log 的 assistant 消息/attempt、工具历史、step 摘要 | 不能读取隐藏 CoT；基于可用输出，存在漏检风险 |
| 置信度/证据 | 工具结果、`tools/post-execute`、专门的验证工具 | 需要设计证据 schema；不能把模型自评当客观验证 |
| 停止/转向 | `agent/turn-stopping`、`handle.agent.steer/inject/cancel` | 可在边界停止/转向；turn-stopping 只对将关闭的 turn 生效 |
| 高风险确认 | DSH approval/sandbox + `tools/pre-execute` guard | Governor 必须服从 DSH 权限，不得自建旁路 |
| 决策/预算日志 | session log（受限事件类型）、外部存储、Governor audit log | 不应调用实验性 `appendPluginRecord`；可用自己的存储或兼容事件 |
| 记忆 | 暂无专用接口；session log / storage / MCP | Phase 4 另行设计 |

---

## 9. 结论与待确认事项

1. 插件机制明确：**Cordis function/namespace 插件 + bundle patch + profile 组合**；当前实例已运行多个第三方插件。
2. 工具注册接口和 LLM 流式接口明确；Agent 生命周期提供 step/turn 级拦截点。
3. **不支持（至少 README 未承诺）**：干预模型隐藏推理、逐 token 强制预算、任意改写冻结请求、绕过沙箱。
4. 因此 Phase 1 先独立实现并测试“外层调度逻辑”是正确的；Phase 2 应实现外层插件，使用：
   - 工具（显式认知操作/验证工具）；
   - `agent/pre-step`（注入受治理上下文/预算提示）；
   - `agent/turn-stopping`（停止/验证/澄清）；
   - `tools/*` 管线（工具预算与高风险 guard）；
   - session log（审计）。
5. 在写接入代码前，仍需：
   - 获得 `deepseek-harness` 源码 checkout 或至少完整 `lib/types/*.d.ts`；
   - 确认插件是否允许以子进程/JSON-RPC 方式调用 Python 核心（或决定用 TS 重写核心）；
   - 确认当前 profile 的权限策略与目标测试环境。
