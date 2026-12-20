# DSH 仓库结构与版本分析报告（Phase 1 前置调查）

调查时间：2026-12-20  
调查对象：DeepSeek Harness 0.2.1-rc.5（npm 安装产物 + 公开 GitHub 源码 tag）  
调查结论：**实际版本为 `0.2.1-rc.5`。调查初期只有 npm 安装产物；随后已从公开 GitHub 获取同一 tag 的源码，checkout 到 `work/deepseek-harness`（tag `dsh-v0.2.1-rc.5`，commit `b830ec950faba0a46dda564be3e2d854afed94f1`）。** 以下内容以实际源码/清单为准，未读取的部分不猜测。

> **重要更新**：源码 checkout 已获得并用于核验插件接口；monorepo 顶层包含 `apps/`、`packages/`、`docs/`，其中 `apps/cli` 是 CLI，`packages/core/{agent,agent-loop,session,tools}`、`packages/llm/llm` 是核心包。Phase 2 适配器已基于该源码实现并测试，详见 `docs/phase2-adapter-report.md`。

---

## 1. 调查范围与限制

### 1.1 实际检查的位置

| 项 | 实际值 |
|---|---|
| DSH 版本 | `0.2.1-rc.5`（`dsh --version` 与 `@deepseek-ai/dsh/package.json` 一致） |
| 仓库地址（package.json） | `git+https://github.com/deepseek-ai/deepseek-harness.git`，`directory: apps/cli` |
| 安装根目录 | `C:\Users\c'y'b\node_modules\@deepseek-ai\` |
| 宿主根 `package.json` | 仅依赖 `@deepseek-ai/dsh: ^0.2.1-rc.5` |
| DSH_HOME | `C:\Users\c'y'b\.dsh\` |
| 当前 Web profile | `C:\Users\c'y'b\.dsh\profiles\web\`（11 个 bundle，见 §4） |
| Node / pnpm | Node `v26.13.0`，pnpm `10.34.9` |
| 安装包数量 | `node_modules\@deepseek-ai\` 下 306 个包目录 |
| 源码 checkout | 后续已获取：`work/deepseek-harness`（tag `dsh-v0.2.1-rc.5`，commit `b830ec950faba0a46dda564be3e2d854afed94f1`） |
| 源码规模（sparse checkout） | `packages` 7911 文件、`apps` 1308 文件、`docs` 779 文件 |

### 1.2 已实际阅读的材料

- `@deepseek-ai/dsh/package.json`、`README.md`
- `@deepseek-ai/dsh-base/package.json`、`cordis.patch.yml`（529 行）
- `@deepseek-ai/dsh-tools/README.md`、`lib/types/types.d.ts`（文件头部）
- `@deepseek-ai/dsh-llm/README.md`
- `@deepseek-ai/dsh-agent/README.md`
- `@deepseek-ai/dsh-agent-loop/README.md`
- `@deepseek-ai/dsh-session/README.md`
- `@deepseek-ai/dsh-tool-todo/package.json`、`README.md`
- `@deepseek-ai/dsh-goal/package.json`、`README.md`（目录）
- `@deepseek-ai/dsh-experimental-ralph-bundle/package.json`、`cordis.patch.yml`
- `@deepseek-ai/dsh-plugin-manager/README.md`（接口与 profile 管理相关段落）
- profile `C:\Users\c'y'b\.dsh\profiles\web\package.json`、`cordis.patch.yml`
- 外部插件 `dsh-context`、`dsh-any-background`、`dsh-our-free-model` 的 `package.json` / 入口文件片段

### 1.3 尚未验证的内容（不得编造）

- 未获得 `deepseek-harness` Git 源码 checkout，因此**没有逐行核对** TypeScript 源码或测试。
- 具体钩子（如 `agent/pre-step`、`tools/result`）的完整 TypeScript 签名与 payload 字段，需要以对应包 `lib/types/*.d.ts` 或源码为准；本报告仅引用 README 中公开描述的行为。
- 未运行 DSH 自带的测试套件；本报告的“测试”均为本项目 `dsh-neuron` 自己的测试。

---

## 2. 安装结构

### 2.1 根与包布局

```text
C:\Users\c'y'b\
├─ package.json                  # 仅依赖 @deepseek-ai/dsh ^0.2.1-rc.5
├─ package-lock.json
├─ node_modules\@deepseek-ai\    # 306 个包（CLI、boot、agent、tools、llm、session、Web、实验包）
├─ .dsh\
│  ├─ profiles\web\              # 当前 Web profile
│  │  ├─ package.json            # dsh.profile.bundles 有序列表 + 外部插件依赖
│  │  ├─ cordis.patch.yml        # 用户自己的 patch 层
│  │  ├─ node_modules\           # 外部插件（dsh-context、dsh-our-free-model 等）
│  │  └─ pnpm-lock.yaml
│  ├─ sessions\                  # 持久化会话
│  ├─ storages\                  # 存储域
│  └─ .credentials.yaml
```

`@deepseek-ai/dsh` 包本身只有 `lib/`（15 个文件）、`README.md`、`package.json`，是 CLI 启动器与 profile 加载器，而不是完整业务代码；业务能力分布在 306 个子包中。

### 2.2 与启动/组合相关的核心包（从 base patch 与 README 确认）

| 组 | 代表包 | 作用 |
|---|---|---|
| 启动/profile | `dsh`、`dsh-app-boot`、`dsh-cmdline`、`dsh-hmr`、`dsh-plugin-manager` | CLI、profile 引导、配置层、热重载、插件管理 |
| 基础服务 | `dsh-base`、`dsh-session`、`dsh-session-persistence-jsonl`、`dsh-storage` | 会话事件日志、持久化、存储 |
| Agent | `dsh-agent`、`dsh-agent-loop`、`dsh-agent-default-model` | Agent 注册表、循环、模型路由 |
| 工具 | `dsh-tools`、`dsh-tool-*`（todo/goal/pwsh/fs/web/subagent/workflow 等） | 工具注册表与内置工具 |
| 模型 | `dsh-llm`、`dsh-llm-deepseek-api-key`、`dsh-llm-deepseek-account`、`dsh-llm-pi-ai`、`dsh-llm-retry` | 流式模型调用、适配器、重试 |
| 会话投影/查询 | `dsh-session-projection`、`dsh-session-query-sqlite`、`dsh-session-title` | 投影、搜索、标题 |
| 权限/沙箱 | `dsh-sandbox-local`、`dsh-sandbox-policy`、`dsh-user-approval`、`dsh-permission-presets` | 文件/命令边界与审批 |
| 上下文控制 | `dsh-token-meter`、`dsh-compaction-*`、`dsh-compaction-tool-result-pruner` | token 计量与压缩 |
| Web/客户端 | `dsh-web`、`dsh-web-app`、大量 `dsh-client-ui-*` | 当前 GUI |
| 实验/扩展 | `dsh-experimental-*`、`dsh-mcp-client`、`dsh-acp`、`dsh-sdk-*`、`dsh-ptc-runtime*` | 实验能力、MCP、ACP、SDK |

### 2.3 当前 Web profile 的组合

`C:\Users\c'y'b\.dsh\profiles\web\package.json` 的 `dsh.profile.bundles` 顺序为：

1. `@deepseek-ai/dsh-base`
2. `@deepseek-ai/dsh-web-app`
3. `@deepseek-ai/dsh-experimental-session-search`
4. `@deepseek-ai/dsh-experimental-plugin-market-bundle`
5. `@deepseek-ai/dsh-experimental-terminal-bundle`
6. `dsh-auto-collapse`
7. `dsh-bottom-info-bar`
8. `dsh-context`
9. `dsh-web-search-free`
10. `dsh-our-free-model`
11. `dsh-plugin-wallpaper-engine`

同时 `dependencies` 声明了这些外部插件（`dsh-any-background`、`dsh-auto-collapse`、`dsh-bottom-info-bar`、`dsh-context`、`dsh-our-free-model`、`dsh-plugin-wallpaper-engine`、`dsh-web-search-free`）。这说明当前实例已经在使用**第三方 out-of-tree 插件**，它们是 Phase 2 适配器的最佳真实样例。

---

## 3. 插件与组合机制

### 3.1 `dsh` CLI 入口模式（来自 `@deepseek-ai/dsh/README.md`）

- `dsh <name>` / `dsh --profile <name>`：启动 profile。
- `dsh --profile headless "job"`：一次性持久会话。
- `dsh --profile sdk`：JSON-RPC stdio 服务。
- `dsh --profile sdk-minimal`：最小 agent 树。
- `dsh web`：启动 Web profile。
- `dsh plugin --profile <name> <pnpm args>`：管理 profile 插件（转发 pnpm）。
- `--dump-default-config` / `--dump-config` / `--dump-config-schema`：不启动即可检查组合树。

profile 目录持有 `package.json`（含 `dsh.profile.bundles` 有序列表）与 `cordis.patch.yml`（用户 patch 层）；`dsh-hmr` 可监视 profile manifest 与 patch 文件并串行重载。

### 3.2 Bundle 与插件 manifest

示例 A：内置 bundle `@deepseek-ai/dsh-experimental-ralph-bundle`：

```json
{
  "name": "@deepseek-ai/dsh-experimental-ralph-bundle",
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
  "dependencies": {
    "@deepseek-ai/dsh-tool-ralph": "0.2.1-rc.5",
    "@deepseek-ai/dsh-workflow-ptc": "0.2.1-rc.5"
  },
  "peerDependencies": {
    "@deepseek-ai/cordis": "~4.0.5"
  }
}
```

其 `cordis.patch.yml` 是一个 patch 数组，以 `insert` 插入一个 group 及两个插件行：

```yaml
- insert:
    - id: optional-ralph
      name: cordis:group
      group: true
      isolate:
        workflowEngine: true
      config:
        - id: optional-ralph-workflow
          name: '@deepseek-ai/dsh-workflow-ptc'
          config:
            provider: spawn
        - id: tool-ralph
          name: '@deepseek-ai/dsh-tool-ralph'
          config:
            subagentProvider: spawn
            maxRounds: 64
```

示例 B：外部插件 `dsh-context`（profile 中已安装）：

- `package.json` 有 `engines.dsh`、`peerDependencies`（含 `@deepseek-ai/cordis`、`@deepseek-ai/dsh-session` 等）、`dsh.bundle.patch`。
- `cordis.patch.yml` 只有一行：

```yaml
- insert:
    - id: dsh-context
      name: dsh-context
```

- 其 `lib/index.js` 末尾导出 `{ Config, apply, inject, name, ... }`，是 Cordis 的 function/namespace 插件（`name`、`inject`、`apply`），**没有 default export**。`@deepseek-ai/dsh-tool-todo/README.md` 明确说明：多余的 `export default` 会让 Loader 的 `unwrapExports` 折叠模块并丢掉 `inject`。

### 3.3 插件入口形状

`@deepseek-ai/dsh-tool-todo` 的 README 给出插件入口约定：

- 导出 `name` / `inject` / `apply`，无 default export。
- `apply(ctx, config)` 中使用 `ctx` 获取服务并向其注册贡献。
- 依赖通过 `peerDependencies` 声明（运行兼容范围由 `engines.dsh` 或 DSH peer 范围检查）。
- 类型：`type: "module"`、`main`、`exports`、`types`。
- 可选 `dsh.client` 声明 Web 客户端 bundle；本次 Phase 1 不需要客户端。

### 3.4 组合与覆盖规则（来自 `dsh` README 与 `dsh-plugin-manager` README）

- 组合树从空根开始：按 `dsh.profile.bundles` 顺序应用每个 bundle 的 patch，再应用 profile 的 `cordis.patch.yml`，再应用 home 级 `$DSH_HOME/cordis.patch.yml`，最后是 `--patch` overlay。
- bundle 名称优先从 DSH 安装中解析，再从 profile 的 `node_modules` 解析。
- 插件行用 `id`/`name`/`config`/`disabled` 定位；patch 替换整行 `config` 而不是合并。
- `dsh-plugin-manager` 通过 pnpm 安装/移除外部 bundle；对 `engines.dsh` 与 DSH peer 范围做兼容性检查；可用 `compatibility.json` 做精确版本豁免。
- `dsh-hmr` 负责配置与模块重载；没有 HMR 时更改在重启后生效。

### 3.5 当前 base patch 中与 Governor 集成相关的行

`@deepseek-ai/dsh-base/cordis.patch.yml` 明确组合了：

- `llm`（`@deepseek-ai/dsh-llm`）
- `session`（`@deepseek-ai/dsh-session`）
- `agent`（`@deepseek-ai/dsh-agent`）
- `tools`（`@deepseek-ai/dsh-tools`）
- `agent-loop`（`@deepseek-ai/dsh-agent-loop`，`config.agents: []`）
- `sandbox` / `sandbox-policy`（默认 `workspace-write`，`workspaceRoot: process.cwd()`）
- `approval`（`policy: danger-full-access ? 'never' : 'ask'`）
- `permission`（`dsh-permission-presets`，预置 read-only / workspace-write / danger-full-access）
- `tool-todo`、`tool-goal`、`repeat-tool-reminder`、`token-meter`、`compaction-basic`、`subagent`、`workflow-ptc`、`tool-workflow` 等。

这些是 Phase 2 可以直接依赖的已组合服务；新增的 Governor 插件应作为 profile 的一个 bundle/行插入，而不是替换基础行。

---

## 4. 版本与兼容性

- 运行版本：`0.2.1-rc.5`（`dsh --version`）。
- 包内版本：大多数 `@deepseek-ai/dsh-*` 均为 `0.2.1-rc.5`；`@deepseek-ai/cordis` 要求 `~4.0.5`。
- 兼容性策略（README）：安装与 profile 启动都会检查 `engines.dsh` 或 DSH peer 范围；不兼容插件需要显式的精确版本豁免。
- 外部插件示例：`dsh-context` 声明 `engines.dsh: ">=0.2.0-rc.2 || >=0.2.1-rc.2 || >=0.2.2-rc.1"` 与多个 DSH peer；`dsh-any-background` 使用显式版本列表；`dsh-our-free-model` 声明 `engines.node` 与 DSH peer 范围。
- 当前 Node 版本 `v26.13.0` 满足 `engines.node` 要求。

---

## 5. 报告结论

1. **平台形态**：DSH 是 Node/TypeScript + Cordis 的插件化 Agent 运行时装；插件通过 profile 的有序 bundle patche 组合，以 `name/inject/apply` 形式加载。
2. **当前实例**：`0.2.1-rc.5` 的 npm 安装产物，当前 Web profile 已加载 11 个 bundle（含 6 个第三方插件），说明 out-of-tree 插件路径真实可用。
3. **对 Phase 1 的含义**：Cognitive Governor 作为“外层调度层”可以在 Phase 2 以 DSH 插件 bundle 形式接入；但 DSH 插件是 JS/TS 进程内模块，而本 Phase 1 核心是 Python 独立模块，因此需要 Node↔Python 桥接或 TS 移植（详见 `docs/integration-feasibility.md`）。
4. **证据边界**：本报告未假设任何未在 README/类型头部/清单中出现的 API 名称；Phase 2 编写适配器前应检查 `lib/types/*.d.ts` 与（如可获得）`deepseek-harness` 源码 checkout。
