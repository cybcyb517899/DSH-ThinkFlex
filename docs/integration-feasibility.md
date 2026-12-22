# DSH 集成可行性报告与 Phase 2 方案

## 1. 结论摘要

| 目标 | 可行性 | 说明 |
|---|---|---|
| Phase 1 核心独立运行与测试 | ✅ 已实现 | 纯 Python 标准库；137 个测试通过 |
| Phase 2 DSH 适配器 | ✅ 已实现首版并验证加载 | `dsh_plugin/`：8 个工具、真实钩子、sidecar；见 `docs/phase2-adapter-report.md` |
| 以**外层调度插件**接入 DSH | ✅ 可行 | DSH 有工具注册、Agent 生命周期事件、工具管线、会话日志、审批/沙箱 |
| 让 Governor 读取/强制模型隐藏推理深度 | ❌ 不可行 | DSH 请求在进入 adapter 前被冻结；README 未提供隐藏推理读取或逐轮强制接口 |
| 精确强制流式 token 上限 | ⚠️ 部分可行 | 可在调用前用 `maxTokens`/预检上限；运行中只能观察 usage、取消/steer；不能保证“不超一 token” |
| 用现有 API 做逐 token 预算闸门 | ⚠️ 不保证 | 需要 provider/适配器级支持；否则做到“上限声明 + 超限即停/转交用户” |
| 完整替代 DSH 权限系统 | ❌ 不允许 | 必须服从 approval/sandbox；Governor 只叠加确认要求 |
| Phase 1 的 Python 核心直接作为进程内插件加载 | ❌ 不可行 | DSH 插件是 Node/ESM 包；需要 sidecar 或 TS 移植 |
| Phase 2 使用真实插件 API 适配 | ⚠️ 待类型核对 | README 给出生命周期事件名；具体 payload 签名需检查 `lib/types/*.d.ts` 或源码 |

**推荐路线：先做外层调度插件（不伪造内部钩子），用 step/turn 边界 + 工具管线 + 显式验证工具实现可控、可审计的治理；在源码/类型确认后再决定 sidecar 还是 TS 移植。**

---

## 2. 为什么是“外层调度插件”

DSH 的模型调用不变量（`dsh-llm` README）：

- 请求由循环构建后 **deep-frozen**；
- Model-visible ⟺ logged；
- 插件可观察事件、可在 `agent/pre-step` 替换**进入 step 的消息**、在 `agent/turn-stopping` steer、在 `agent/request-error` 参与重试；
- 没有“每轮内部思考回调”或“改写隐藏推理”的公开接口。

因此 Governor 的正确落点是：

1. **任务开始前**：分类、复杂度、预算、模式选择，把模式指引加入上下文/系统提示或 steering 消息。
2. **Step/Turn 边界**：统计模型调用/工具调用/token、评价进度、重复检测、决定继续/验证/澄清/停止。
3. **工具调用**：在 `tools/pre-execute` / `tools/execute` / `tools/post-execute` 中计数、限制、记录、阻断高风险操作。
4. **验证**：通过显式验证工具（如搜索、读文件、运行测试）产生证据与来源，写入证据结构。
5. **审计**：记录决策、预算消耗、验证状态、停止原因；以会话日志或插件自有持久化存储为准。
6. **权限**：高风险确认映射到 DSH 的 approval，不绕过。

---

## 3. 建议架构

### 3.1 两种实现路线

**路线 A（推荐用于快速验证）：Node 插件 + Python sidecar**

```text
DSH Host (Node/Cordis)
  └─ dsh-neuron bundle (Cordis plugin)
       ├─ 注册治理工具（工具管线）
       ├─ 监听 agent/pre-step、agent/turn-stopping、tools/* 等
       ├─ 通过 JSON-lines/JSON-RPC 调用本地 Python 进程
       │     └─ dsh_neuron (Phase 1 core, 已实现)
       └─ 将 GovernorDecision 映射为 steer/inject/ask/cancel 等动作
```

- 优点：复用已验证的 Python 核心与 137 个测试；升级核心无需重写。
- 风险：sidecar 生命周期、异常/重启、打包（Node 与 Python 两个运行时）、延迟、部署环境要求。
- 必须明确：DSH 内进程只运行 Node 插件；Python 核心需由插件作为子进程启动或由外部服务提供。

**路线 B（推荐用于稳定发行）：TypeScript 移植**

- 将 Phase 1 的纯逻辑（Classifier / Complexity / Budget / Repetition / Confidence / StopController / Governor）移植为 TS 包。
- 优点：单运行时、类型安全、易与 DSH 事件类型集成。
- 风险：需双份维护；在本项目已有 Python 测试的情况下，要以同一测试向量做一致性校验（建议保留 Python 作为参考实现/黄金用例）。

**建议**：Phase 2 先用路线 A 做可运行的端到端验证，确认所有钩子语义后再决定是否移植；若需要长期发行，再评估路线 B。

### 3.2 插件包结构（建议，不是现有 API）

```text
dsh-neuron-plugin/
├─ package.json        # dsh.bundle.patch；peerDependencies 指向实际 DSH 版本
├─ cordis.patch.yml    # insert: id: dsh-thinkflex, name: <package>, config: ...
├─ lib/index.js        # 插件入口：name / inject / apply
├─ src/
│  ├─ bridge.ts        # 与 Python sidecar 或 TS 核心通信
│  ├─ hooks.ts         # agent/pre-step、agent/turn-stopping、tools/* 监听
│  └─ tools.ts         # 治理相关工具注册
└─ config/             # 预算、阈值
```

入口必须遵守：

```ts
export const name = 'dsh-neuron'
export const inject = [/* 真实服务名，按 dsh-tools / dsh-agent / dsh-session README 与类型确认 */]
export function apply(ctx, config) { ... }
```

**Phase 2 开始前必须核对**：`inject` 的准确服务名与访问方式（`ctx.tools`、`ctx.agents` 等）来自实际 `lib/types`，不能仅凭本文字符串假设。

### 3.3 建议的治理工具（模型可见）

工具名可设计为（Phase 2 再按需实现，不是现有 API）：

- `governor_start`：提交任务输入/提示/用户预算；返回任务类型、模式、初始决策、预算。
- `governor_status`：当前状态、已消耗预算、证据覆盖、验证状态、剩余预算。
- `governor_round`：报告本轮摘要/新事实/新证据/结论变化（或由插件自动从可见消息构造）。
- `governor_verify`：记录验证步骤与证据来源（或由验证工具结果自动更新）。
- `governor_stop`：用户主动暂停/停止。

注意：这些是 **dsh-neuron 自己注册的工具**，不是 DSH 内置 API；模型如何调用、是否允许调用由 profile/agent preset 设置。

### 3.4 自动观测（优先于让模型自报）

Phase 2 插件应尽量自动提取：

- **模型调用次数 / token**：从 agent step 与 usage 投影/事件读取（`dsh-token-meter` 或 session log 的 usage 记录；具体字段以类型为准）。
- **轮次摘要**：从 assistant 消息、工具调用/结果、turn 结束事件生成。
- **新增证据**：从工具结果（如 `web_fetch`/`read_file`/测试命令）产生，避免让模型“自评置信度”。
- **重复检测**：基于可见输出摘要 + 是否新增事实/证据/约束；不得读取隐藏 CoT。

### 3.5 停止/转向映射

- `CONTINUE`：保持当前模式；可在下一步注入模式指引或预算提醒。
- `VERIFY`：通过 `steer`/下一步上下文要求完成验证清单；切换模式为 Verification。
- `ASK_USER`：使用 DSH 的用户提问机制/交互（需按实际可用 API 实现），记录问题；不要绕过 approval。
- `STOP(COMPLETED / NO_PROGRESS / BUDGET_EXHAUSTED)`：通过 `agent/turn-stopping` 或 `handle.agent.cancel()` 结束，并把原因呈现给用户。
- `PAUSE`：停止推进，保留状态；恢复由用户触发。
- `FAIL`：报告错误，按 DSH 的取消/失败语义关闭。

---

## 4. 与 Phase 1 交付的对应关系

| 任务书要求 | 本 Phase 1 交付 | 状态 |
|---|---|---|
| 仓库结构分析报告 | `docs/repo-structure-analysis.md` | ✅ |
| DSH 版本及插件接口调查报告 | `docs/dsh-plugin-interface-investigation.md` | ✅（已对照公开源码 tag `dsh-v0.2.1-rc.5` 核验） |
| Phase 2 适配器实现与验证报告 | `docs/phase2-adapter-report.md` | ✅ |
| 可独立运行的 Cognitive Governor | `dsh_neuron/` | ✅ |
| 配置文件与默认预算策略 | `config/governor.yaml` | ✅ |
| 单元测试及测试结果 | `tests/` + `test-output.txt`（137 tests） | ✅ |
| Baseline 对照实验结果 | `experiments/results/baseline-vs-governor.md/.json`（离线脚本仿真） | ✅（明确标注非真实 LLM） |
| README | `README.md` | ✅ |
| Phase 2 DSH Adapter | `dsh_plugin/` 真实 Cordis bundle + Python sidecar | ✅ 已实现，见 `docs/phase2-adapter-report.md` |
| Phase 3 真实评估 | 指标 schema + 真实模型 A–H 对照 | ✅ 首轮，见 `docs/phase3-evaluation.md` |
| Phase 4 记忆 | `SQLiteMemoryEngine` + `MemoryService`，session/sidecar 接入 | ✅，见 `docs/phase4-memory.md` |
| Phase 5 仿生神经元 | `dsh_neuron/neural/` LIF/自适应阈值/抑制 + 合成调度实验 | ✅ 首轮，见 `docs/phase5-neural-experiment.md` |
| Phase 6 自主认知 | `dsh_neuron/autonomy/` 缺口发现/研究计划/审批门控/只读实验/自我评估 | ✅ 首版，见 `docs/phase6-autonomous-cognition.md` |

---

## 5. 风险、缺口与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 只有 npm 构建产物，没有源码/commit | 无法做源码级审查，钩子签名可能变化 | 获取 `deepseek-harness` checkout；先用 `.d.ts` 做原型并写契约测试 |
| 事件 payload 与 README 不一致 | 适配器字段错、运行时失败 | 在 Phase 2 以实际类型/源码为准，先写最小回环验证 |
| 模型隐藏推理不可见 | 重复/置信度检测信号不足 | 只用可见输出与工具证据；显式验证工具补足 |
| token 预算无法逐 token 硬闸 | 可能超出用户 token 上限 | 调用前用 maxTokens/预估；运行中监控并在超限时取消；如实说明精度限制 |
| 插件与 sidecar 生命周期/打包 | 部署复杂、异常恢复 | 采用健康检查/自动重启/超时；或路线 B 的 TS 移植 |
| DSH 版本升级 | 插件 peer 兼容性失败 | 声明 `peerDependencies`/`engines.dsh`；固定版本并写升级测试 |
| 审批/沙箱绕过风险 | 安全/合规问题 | Governor 不实现自己的 bypass；高风险操作走 DSH approval；工具 guard 单调拒绝 |
| 真实评估成本 | Phase 3 成本不可控 | 先用离线脚本确定指标；真实实验设置硬预算、小测试集、可复现配置 |
| 中文/英文关键词局限 | 分类器误判 | 配置化关键词与权重；用真实测试集校准；允许 hints 覆盖 |

---

## 6. Phase 2 建议步骤（待源码/类型确认后执行）

1. 获取 `deepseek-harness` 的 Git checkout（或完整的 `lib/types` 集合）；记录 commit hash。
2. 编写最小 Cordis bundle：
   - 能被 profile 加载（`dsh plugin --profile ... add file:...` 或等价方式）；
   - 能注册一个只回显的测试工具；
   - 能监听一个 `agent/*` 事件并写日志。
3. 验证 Python bridge（若走路线 A）：
   - 子进程启动/关闭/崩溃恢复；
   - JSON-lines 协议、超时、并发；
   - 与 `GovernorSession` 的 start/record/decide 映射。
4. 实现自动观测：
   - 从 session/agent 事件提取模型调用、工具调用、usage、轮次摘要；
   - 把证据与验证状态写入 Governor。
5. 实现动作执行：
   - `CONTINUE`/`VERIFY` 注入 guidance；
   - `ASK_USER` 调用真实提问/交互接口；
   - `STOP` 通过 turn-stopping/cancel 关闭；
   - 高风险 `requires_user_confirmation` 必须和 DSH approval 联动。
6. 编写集成测试（不调用真实模型也可用 mock adapter）：
   - 插件加载/卸载；
   - 工具预算截止；
   - 重复检测触发/不误杀；
   - 用户确认与沙箱拒绝；
   - 会话恢复后的日志/预算连续性。
7. 用离线脚本测试集先跑通治理逻辑，再进入 Phase 3 真实 LLM 对照。

---

## 7. Phase 3 真实对照实验设计（预告）

- 使用相同测试集（建议至少任务书 A–H 的 8 个场景 + 每个场景多条变体）。
- 两组：
  - **Baseline**：不启用 Governor 插件/工具（或只保留同一模型与工具面，无调度控制）。
  - **Governor**：启用治理插件与预算策略。
- 指标 schema 与 `dsh_neuron/evaluation/metrics.py` 保持一致：
  - Answer Quality、Task Completion Rate、Correct Outcome、Token Consumption、Model Call Count、Tool Call Count、Average Latency、Repetition Rate、Premature Stop Rate、Verification Success Rate、Budget Compliance。
- 必须同测试集、同模型路由、同工具权限；记录版本/配置。
- **不能只报告 token 下降**；若质量/完成率显著下降，优化失败（任务书 §11）。
- 真实实验前需用户提供：模型路由/凭证、预算上限、可接受的运行时间、测试集（或允许本项目构造）。

---

## 8. 需要用户确认/提供的项

1. `deepseek-harness` 源码 checkout 或至少完整类型声明（当前只有 npm 构建产物）。
2. Phase 2 希望走 **Python sidecar** 还是 **TypeScript 移植**。
3. 目标 profile（当前是 `web`）与是否允许新增 bundle/插件。
4. 真实 LLM 对照实验的模型、凭证、预算与测试集。
5. 对高风险操作确认与 DSH approval 的期望联动方式（Governor 只能叠加，不能替代）。
