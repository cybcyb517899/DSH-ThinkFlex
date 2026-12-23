# DSH-ThinkFlex — Cognitive Governor

**AI 认知调度与过度思考控制系统 · Phase 1–6**

本仓库实现了任务书规定的 Phase 1 可独立运行核心：根据任务难度、证据充分程度、错误成本和预算，选择推理模式、分配资源、检测重复推理、评估置信度，并决定停止、验证、澄清或继续。后续阶段已继续完成 Phase 2 DSH 适配器、Phase 3 评估、Phase 4 记忆、Phase 5 仿生神经元首轮实验和 Phase 6 自主认知首版。

> **边界**：本仓库**不替换底层语言模型**，不接入 FPGA/神经元硬件，也不伪造 DSH 内部钩子。核心只依赖 Python 标准库，可脱离 DSH 运行与测试。**Phase 2 的真实 DSH 适配器已实现**：见 [`dsh_plugin/`](dsh_plugin/README.md)；源码核验与验证证据见 [`docs/phase2-adapter-report.md`](docs/phase2-adapter-report.md)。Phase 3 见 [`docs/phase3-evaluation.md`](docs/phase3-evaluation.md)，Phase 4 见 [`docs/phase4-memory.md`](docs/phase4-memory.md)，Phase 5 见 [`docs/phase5-neural-experiment.md`](docs/phase5-neural-experiment.md)，Phase 6 见 [`docs/phase6-autonomous-cognition.md`](docs/phase6-autonomous-cognition.md)。

> **命名说明**：项目现名 **DSH-ThinkFlex**。为兼容现有安装与调用，Python 包名 `dsh_neuron`、工具前缀 `neuron_*` 以及本地目录 `work/dsh-neuron` 暂时保留；插件包名与插件 ID 已更新为 `dsh-thinkflex-governor` / `dsh-thinkflex`。GitHub 仓库已重命名为 `DSH-ThinkFlex`。

---

## 云端构建

- GitHub 仓库（公开）：<https://github.com/cybcyb517899/DSH-ThinkFlex>
- GitHub Actions：`.github/workflows/ci.yml`
  - `python` job：Python 3.13，运行全部 202 个 unittest
  - `plugin` job：Node 24，安装 `@deepseek-ai/*` 0.2.1-rc.5 测试依赖，校验内嵌 Python 副本一致，运行真实插件集成测试
- 本地等效命令：
  ```powershell
  # Python
  $env:PYTHONPATH = (Get-Location)
  python -m unittest discover -s tests -v

  # Node plugin
  Set-Location dsh_plugin
  npm install --no-audit --no-fund
  $env:DSH_NEURON_PYTHON = "python"
  node tests\plugin.test.mjs
  ```

---

## 1. 交付物与证据

| 任务书要求 | 文件 |
|---|---|
| 仓库结构分析报告 | [docs/repo-structure-analysis.md](docs/repo-structure-analysis.md) |
| DSH 版本与插件接口调查报告 | [docs/dsh-plugin-interface-investigation.md](docs/dsh-plugin-interface-investigation.md) |
| 集成可行性报告 | [docs/integration-feasibility.md](docs/integration-feasibility.md) |
| 需求对照表 | [docs/requirements-traceability.md](docs/requirements-traceability.md) |
| 可独立运行的 Cognitive Governor | [dsh_neuron/](dsh_neuron/) |
| 配置与默认预算策略 | [config/governor.yaml](config/governor.yaml) |
| 单元测试 | [tests/](tests/) |
| 测试结果 | [docs/test-results.md](docs/test-results.md)、[test-output.txt](test-output.txt)（202 tests，OK） |
| Baseline 对照实验结果 | [experiments/results/baseline-vs-governor.md](experiments/results/baseline-vs-governor.md)、[baseline-vs-governor.json](experiments/results/baseline-vs-governor.json) |
| 安装/运行/配置/限制/排障 | 本 README |

**调查结论摘要**：DSH 实际版本为 `0.2.1-rc.5`。本仓库已从公开 GitHub 获取同一 tag 的源码（`dsh-v0.2.1-rc.5`，commit `b830ec950faba0a46dda564be3e2d854afed94f1`，位于 `work/deepseek-harness`），并对照源码确认了插件机制：Cordis 的 `name`/`inject`/`apply` 插件 + profile bundle patch；工具通过 `ctx.tools.register(defineTool(...))` 注册；模型通过 `ctx.llm.stream(...)` 调用；Agent 提供 `agent/pre-step`、`agent/request`、`agent/turn-stopping` 等真实钩子。DSH 未提供读取/强制隐藏推理的公开接口，因此 Governor 走“外层调度 + step/turn 边界 + 工具管线”的路线。Phase 2 插件已用该源码编译验证。

---

## 2. 快速开始

### 2.1 环境

- Python ≥ 3.10（测试环境：Python 3.15.2 on Windows）
- 无第三方依赖（不需要 PyYAML、pytest；配置加载器在缺少 PyYAML 时使用内置 YAML 子集解析器）

### 2.2 运行测试

在项目根目录 `work/dsh-neuron` 下：

```powershell
python -m unittest discover -s tests -v
```

若从仓库工作根目录运行：

```powershell
$env:PYTHONPATH = "work\dsh-neuron"
python -m unittest discover -s work\dsh-neuron\tests -v
```

当前结果：**202 个测试全部通过**，日志见 [test-output.txt](test-output.txt)。

### 2.3 运行 CLI

```powershell
python -m dsh_neuron classify "法国的首都是哪里？"
python -m dsh_neuron demo
python -m dsh_neuron info
```

`classify` 输出任务类型、复杂度、模式、预算与初始决策；`demo` 展示几个典型任务；`info` 打印版本与生效配置。

### 2.4 复现 Baseline 对照实验

```powershell
python experiments\baseline.py --out-dir experiments\results
```

---

## 3. 架构与认知控制循环

```text
INPUT
  → CLASSIFY（TaskClassifier）
  → ESTIMATE COMPLEXITY（ComplexityEstimator）
  → ALLOCATE BUDGET（BudgetManager）
  → SELECT MODE（ReasoningRegistry）
  → EXECUTE（Host / 模型 / 工具）
  → EVALUATE PROGRESS（ProgressEvaluator）
  → CHECK REPETITION（RepetitionDetector）
  → CHECK EVIDENCE（ConfidenceEvaluator）
  → STOP / VERIFY / CONTINUE / ASK USER（StopController）
```

实现入口是 `Governor` 与 `GovernorSession`（[dsh_neuron/governor.py](dsh_neuron/governor.py)）：

- `Governor.start_task(text, hints=..., user_limits=..., user_preferences=...)`：
  分类 → 复杂度 → 预算 → 模式 → 初始决策；返回 `GovernorSession`。
- `GovernorSession.record_model_call(tokens)`、`record_tool_call()`、`record_elapsed()`：
  记录资源消耗。
- `GovernorSession.observe_round(text, new_facts=..., new_evidence=..., new_constraints=..., conclusion=..., conclusion_changed=..., purpose=..., verification_added=...)`：
  对每轮推理做摘要、相似度与信息增量检测，更新重复/进度。
- `GovernorSession.set_evidence(...)`、`record_verification(...)`：
  更新证据覆盖、验证状态、冲突与未解决假设。
- `GovernorSession.decide()`：
  返回 `GovernorDecision`（continue/stop/verify/ask_user/pause/fail，含 stop_reason、剩余预算、确认要求、details）。
- `Governor.pause()/resume()/stop()/reset_controls()`：
  全局暂停/停止/恢复；session 也有 `local_pause()/local_stop()`。
- `Governor.log`：
  追加式审计日志，记录分类、预算消耗、轮次、决策、停止原因。

### 3.1 推理模式

| 模式 | 阶段 | 适用 |
|---|---|---|
| Fast Path | answer → finalize | 简单问答、基础解释、直接计算 |
| Standard Path | plan → execute → self_check → finalize | 普通分析、常规编程 |
| Deep Path | decompose → solve_subtasks → integrate → consistency_check → finalize | 复杂技术问题、多步骤研究 |
| Verification Path | list_verification_items → gather_evidence → cross_check → report_verification → finalize | 高不确定性、高错误成本、需要外部证据 |

实现见 [dsh_neuron/reasoning/](dsh_neuron/reasoning/)。

### 3.2 模式/预算选择

- 默认由分类结果选择 `recommended_reasoning_mode`。
- 高 `verification_need`、高 `error_cost`、高 `uncertainty` 会要求验证并倾向 Verification Path。
- 复杂度/模式映射到预算级别：Fast→low，Standard→medium，Deep→high，Verification→high（error_cost ≥ 0.85 时 critical）；复杂度级别更高时取较高者。
- 用户可用 `user_preferences={"reasoning_depth": "...", "budget_level": "..."}` 覆盖；用 `user_limits={...}` 设置**硬上限**。
- **预算只能被用户硬上限降低，模型不能自行扩大。**

---

## 4. 目录结构

```text
work/dsh-neuron/
├─ config/governor.yaml          # 默认策略与预算
├─ dsh_neuron/
│  ├─ models.py                  # TaskContext / ReasoningBudget / CognitionState / GovernorDecision
│  ├─ task_classifier.py         # 任务分类与特征提取
│  ├─ complexity.py              # 复杂度评分公式
│  ├─ budget.py                  # 预算策略与消耗计数
│  ├─ repetition.py              # 推断轮摘要/相似度/重复分类
│  ├─ confidence.py              # 客观置信度与验证状态
│  ├─ stop_controller.py         # 停止/转向控制器
│  ├─ governor.py                # 编排、session、审计日志
│  ├─ config.py                  # JSON/YAML 配置与内置 YAML 子集解析
│  ├─ cli.py / __main__.py       # 命令行
│  ├─ reasoning/                 # Fast/Standard/Deep/Verification
│  ├─ evaluation/                # progress/quality/metrics
│  ├─ memory/                    # SQLite 持久化 + service（episode/semantic/reasoning）
│  ├─ neural/                    # LIF、自适应阈值、抑制与事件驱动调度实验
│  ├─ autonomy/                  # 知识缺口、研究计划、审批门控、只读实验与自我评估
│  └─ adapters/dsh_adapter.py    # 归一化宿主事件与 HostBridge 契约（非真实 DSH API）
├─ tests/                        # 202 个 unittest
├─ experiments/baseline.py       # A–H 离线对照实验
├─ experiments/results/          # baseline-vs-governor.md / .json
├─ docs/                         # 调研报告、可行性、traceability
├─ test-output.txt               # 最近一次测试输出
├─ pyproject.toml
└─ README.md
```

任务书建议的 `core/`、`reasoning/`、`evaluation/`、`memory/`、`adapters/` 划分已保留为 Python 包 `dsh_neuron/` 下的同名模块/子包；没有强制创建顶层 `core/` 目录，因为 `dsh_neuron` 作为独立可安装包更符合 Python 项目约定。

---

## 5. 配置说明（`config/governor.yaml`）

所有字段都可选；缺失字段回退到内置默认值。

| 区块 | 字段 | 说明 |
|---|---|---|
| `complexity.weights` | `logical_depth`、`information_uncertainty`、`dependency_count`、`error_cost`、`verification_need` | 初始权重：0.25 / 0.20 / 0.20 / 0.20 / 0.15 |
| `complexity.levels` | `low_max`、`medium_max`、`high_max` | 复杂度分数 → 预算级别阈值 |
| `mode_selection` | 各验证/复杂度阈值 | 模式选择触发条件 |
| `budgets.<level>` | 5 个 `max_*` 字段 | Low/Medium/High/Critical 的硬上限 |
| `repetition` | `similarity_threshold`、`no_progress_threshold`、`summary_max_chars` | 相似度与连续无效重复阈值 |
| `confidence` | `expected_evidence`、`weights`、`assumption_penalty`、`external_info_penalty` | 客观置信度公式参数 |
| `stop` | `evidence_sufficiency_confidence`、`evidence_sufficiency_coverage`、`confirmation_error_cost_threshold` | 证据充分停止阈值与高风险确认阈值 |

### 5.1 用户预算设置示例

```python
from dsh_neuron import Governor

gov = Governor()
session = gov.start_task(
    "对这个大型代码库做全面安全审计。",
    user_limits={"max_model_calls": 2, "max_output_tokens": 800, "max_tool_calls": 1},
    user_preferences={"budget_level": "medium", "reasoning_depth": "standard"},
)
```

预算耗尽时 `GovernorDecision.stop_reason == BUDGET_EXHAUSTED`，`reason` 会说明已完成/未完成部分与进度；**预算耗尽不等于任务完成**。

### 5.2 配置文件格式

- 支持 `.yaml`/`.yml`/`.json`。
- 若安装了 PyYAML 会使用它；否则使用内置的 `MiniYAML`（支持嵌套映射、标量、行内列表、列表、注释、引号）。对于复杂 YAML（锚点、多文档等）请使用 JSON 或安装 PyYAML。
- 配置会被深度合并到默认值上；不允许把根配置写成非映射（会抛 `ValueError`）。

---

## 6. API 快速示例

```python
from dsh_neuron import EvidenceItem, Governor

gov = Governor()  # 默认加载 config/governor.yaml
session = gov.start_task(
    "核实 AcmeDB 的最新版本号并给出官方发布页链接。",
    user_limits={"max_model_calls": 4, "max_output_tokens": 3000},
)

print(session.task.task_type, session.task.reasoning_mode)
print(session.budget.to_dict())

session.record_model_call(200)
session.record_tool_call(1)
session.observe_round(
    "查询官方发布页。",
    new_evidence=["官方发布页显示最新稳定版 2.4.1"],
    conclusion="AcmeDB 最新稳定版是 2.4.1。",
)
session.set_evidence([
    EvidenceItem("official-release-page", "版本 2.4.1", 1.0),
    EvidenceItem("github-release", "v2.4.1", 0.95),
])
session.record_verification(total_key_steps=1, verified_key_steps=1)
session.mark_completed(True)

decision = session.decide()
print(decision.action, decision.stop_reason, decision.reason)
```

`GovernorDecision` 包含：`action`、`reason`、`next_mode`、`remaining_budget`、`requires_user_confirmation`、`stop_reason`、`details`。  
`stop_reason` 取值：`COMPLETED`、`NEEDS_VERIFICATION`、`NEEDS_USER_INPUT`、`BUDGET_EXHAUSTED`、`NO_PROGRESS`、`PAUSED`、`FAILED`（继续时为空）。

---

## 7. 测试与结果

- 测试套件：`tests/test_complexity.py`、`test_classifier.py`、`test_budget.py`、`test_repetition.py`、`test_confidence.py`、`test_stop_controller.py`、`test_governor.py`、`test_evaluation.py`、`test_config.py`、`test_adapter.py`、`test_baseline.py`、`test_memory.py`、`test_neural.py`、`test_autonomy.py`。
- 最近一次运行：**202 tests, OK**（Python 3.15.2, 2026-12-20）。完整输出：[test-output.txt](test-output.txt)。
- 覆盖重点：
  - 复杂度公式与阈值；
  - 分类器不用“长度”作为唯一依据（长文本简单问题仍为 Fast，短文本复杂问题不落入 Fast）；
  - 预算硬上限、消耗、耗尽与重试语义；
  - 重复分类（新信息/有效复核/必要迭代/无效重复/不确定）及“不因相似度自动停止”；
  - 置信度与模型自评分离；
  - 停止控制所有状态与部分完成报告；
  - 全局/局部暂停停止、审计日志、配置解析、adapter；
  - A–H 场景离线实验。

### 7.1 Baseline vs Governor 离线实验结果（摘要）

| 指标 | Baseline | Governor |
|---|---:|---:|
| Correct Outcome Rate | 0.250 | **1.000** |
| Answer Quality | 0.458 | **0.869** |
| Successful Completion Rate（完成且正确） | 0.250 | **0.500** |
| Task Completion Rate（仅看是否输出答案） | 1.000 | 0.500 |
| Token Consumption（total） | 4880 | 4080 |
| Model Call Count（total） | 21 | 16 |
| Repetition Rate | 0.333 | 0.125 |
| Premature Stop Rate | 0.000 | 0.000 |
| Verification Success Rate | 0.000 | 1.000 |
| Budget Compliance Rate | 0.875 | **1.000** |

**如何解读**：Baseline 在每个场景都“输出了答案”，所以 Task Completion Rate 为 1.0；但这包括 C 的编造答案、F 的超预算继续执行和 G 的未确认高风险操作。Governor 的 Task Completion Rate 较低，是因为它在 C/G 需要用户输入、在 F 预算耗尽、在 D 停止无效重复——这些都是**预期行为**。因此必须同时看 Correct Outcome、Answer Quality、Successful Completion、Budget Compliance，而不能只看 Token 或“是否输出答案”。

**重要声明**：该实验是**确定性的脚本化推理轨迹仿真**，不是实际 LLM 调用；脚本的 token 数与模型行为是构造的。真实模型 Baseline 对比属于 Phase 3，需要 Phase 2 Adapter 与真实模型/工具调用。完整方法、逐场景结果与指标口径见 [experiments/results/baseline-vs-governor.md](experiments/results/baseline-vs-governor.md)。

---

## 8. 关键设计决策与扩展说明

1. **复杂度公式**是初始启发式，权重可配置；本实现不把它当通用科学定律。
2. **重复检测**：
   - 中文按字符集合、英文按词做 Jaccard 相似度；
   - 只有“文本相似 + 无新事实/证据/约束 + 非有效复核”才计为无效重复；
   - 相似度低于阈值又无信号时标为 `inconclusive`，不会据此停止；
   - 有效复核（`purpose=recheck/cross_validate` 且 `verification_added=True`）不会计入无效重复；
   - 连续无效重复达到阈值才触发 Stop Controller 评估。
3. **置信度**：`confidence_estimate` 是**客观**估计（证据覆盖、已核实步骤比例、冲突）；`model_self_confidence` 单独保存，仅作参考，**不能单独触发停止**。
4. **证据来源去重**：同一来源只计一次最佳可靠性；非独立来源按 0.3 折扣；这是启发式，Phase 3 可用真实标注校准。
5. **高风险确认**：`error_cost ≥ 0.7` 时设置 `requires_confirmation`；任务完成（且验证通过）后停在 `NEEDS_USER_INPUT` 并要求确认，而不是自动执行外部高风险操作。
6. **验证要求**：高 `verification_need`、高 `error_cost` 或高 `uncertainty` 会设置 `required_verification`；任务完成但未验证时返回 `NEEDS_VERIFICATION`，验证通过后才能 `COMPLETED`。
7. **审计日志**：`Governor.log` 为追加式事件列表，包含 seq/time/event/data；`GovernorSession.to_dict()` 可序列化为 JSON（已测试）。
8. **全局控制**：`Governor.pause()/stop()` 作用于所有 session；`reset_controls()` 清除全局状态。
9. **Memory**：Phase 4 已提供 `SQLiteMemoryEngine`（episode / semantic / reasoning），支持 `store/search/get/recent`、`GovernorSession.persist_memory()/recall()` 和 sidecar 的 `memory_persist` / `memory_search` / `memory_recent` 操作；默认仍为 `NullMemoryEngine`，需显式配置或设置 `DSH_NEURON_MEMORY_DB`。详见 [docs/phase4-memory.md](docs/phase4-memory.md)。
10. **扩展字段**：`TaskContext` 增加 `complexity_metrics`、`required_verification`、`budget_level`、`missing_information`；`ReasoningBudget` 增加 `consumed_retries`；这些是为可审计性补充的扩展，任务书指定字段均保留。

---

## 9. 已知限制与下一阶段

### 9.1 当前限制

- **分类器/复杂度/置信度均为启发式**：关键词与结构特征，未在真实大规模任务集上校准；中英文覆盖有限。
- **离线 Baseline 与真实模型对照是两套数据**：`experiments/baseline.py` 是确定性调度模拟；`experiments/real_model_eval.py` 是真实模型 A–H 对照（`headless` baseline profile vs `neuron-test` governor profile），结果目录 `experiments/results/real-model-final/`。Phase 3 指标由 `experiments/phase3_metrics.py` 汇总，口径与结果见 [docs/phase3-evaluation.md](docs/phase3-evaluation.md)；首轮只有单次运行且 F 基线是 token 离群点。
- **预算依赖宿主准确上报**：`record_model_call(tokens)` 等需要调用方诚实上报；本库不拦截模型/工具；时间不会自动计时。
- **无法在调用前精确知道 token**：可在 `admit_model_call` 做粗略预检，但实际消耗要等调用后记录。
- **Phase 2 适配器已完善**：`dsh_plugin/` 是真实 Cordis bundle，已在 DSH 0.2.1-rc.5 中加载并注册 8 个 `neuron_*` 工具；已回填真实 token 用量、联动确认审批，并用真实模型完成 A–H 对照评测。`adapters/dsh_adapter.py` 仍是 Phase 1 的归一化契约/测试用内存实现。
- **记忆为显式 opt-in**：`SQLiteMemoryEngine` 已实现持久化与检索，但默认仍为 `NullMemoryEngine`；sidecar 需设置 `DSH_NEURON_MEMORY_DB` 才启用，DSH 插件尚未暴露专用 `neuron_memory*` 工具。
- **仿生神经元为实验模块**：Phase 5 的 LIF、自适应阈值、抑制机制和事件驱动调度已实现并完成首轮合成实验；默认 Governor 未启用。Phase 6 自主认知首版已实现，但仍是确定性启发式 + 人工审批 + 只读注册实验，不是开放式自主研究。
- **隐藏推理不可见**：DSH 源码确认模型请求在进入 adapter 前被冻结，隐藏 reasoning 不暴露；Governor 只能基于可见消息/工具结果和显式验证信号进行重复/置信度判断。
- **Token 用量已接入**：插件从 `agent/assistant-stream` 的 `usage` chunk 回填 `consumed_tokens`，并只对成功的 `assistant/message` 计入 `model_call`（传输失败/重试不耗尽成功调用预算）；真实 smoke 中 `neuron_status` 返回 `consumed_tokens=166`。

### 9.2 下一步（按任务书阶段）

- **Phase 2 — DSH Adapter（已实现，剩余细节）**：`dsh_plugin/` 已提供 Cordis bundle（8 个工具 + `agent/pre-step` / `agent/request` / `agent/turn-stopping` / `tools/pre-execute` 钩子 + Python sidecar）。已完成：token 回填、真实模型 A–H 对照、确认动作与 DSH approval 联动。剩余：Web profile 下实测审批 UI、评估 TS 移植。
- **Phase 3 — Evaluation（已建立首轮真实模型指标）**：同测试集、同模型路由、真实工具调用；`experiments/phase3_metrics.py` 把真实模型运行记录转换为 `RunMetrics`，输出 token、模型/工具调用、延迟、重复、提前停止、验证成功率等指标。首轮结果与口径见 [docs/phase3-evaluation.md](docs/phase3-evaluation.md)、[experiments/results/real-model-final/phase3-metrics.md](experiments/results/real-model-final/phase3-metrics.md)。剩余：多轮重复实验、基线 token 上限、语义重复度、F 场景优雅收尾。
- **Phase 4 — Memory（已实现首版持久化）**：`SQLiteMemoryEngine` 保存 episodic / semantic / reasoning 记录，支持 `store/search/get/recent`；`GovernorSession.persist_memory()/recall()` 与 sidecar 的 `memory_persist` / `memory_search` / `memory_recent` 已接入。说明与限制见 [docs/phase4-memory.md](docs/phase4-memory.md)。剩余：自动把检索结果注入任务提示、DSH 插件专用 `neuron_memory*` 工具、保留/脱敏策略、向量检索。
- **Phase 5 — Neural Engine（已建立首轮实验）**：`dsh_neuron/neural/` 提供 `LIFNeuron`、`LIFConfig`、`NeuralScheduler`，覆盖 LIF、自适应阈值、抑制机制和事件驱动调度；`experiments/phase5_neural.py` 在随机/突发负载和两种 admission-cost 条件下对比 baseline、fixed、adaptive、inhibitory 四种模式。结果见 [docs/phase5-neural-experiment.md](docs/phase5-neural-experiment.md)。当前结论：没有稳定收益，模块保持 opt-in、未接入默认 Governor。剩余：真实模型/工具成本标定、参数调优、生产级门控。
- **Phase 6 — Autonomous Cognition（首版）**：`dsh_neuron/autonomy/` 提供 `KnowledgeGapDetector`、`ResearchPlanner`、`ApprovedExperimentExecutor`、`SelfEvaluator` 和 `AutonomyEngine`。流程为“知识缺口发现 → 研究计划 → 显式审批 → 注册只读实验 → 自我评估”；硬预算、审计和审批门控是强制的。`experiments/phase6_autonomy.py` 用真实 Phase 5 probe 跑通流程并明确阻止未审批执行。DSH 插件新增 `neuron_autonomy_*` 工具；其中审批与执行工具会触发 DSH 原生用户审批提示，Python 引擎本身仍不能自行批准。结果见 [docs/phase6-autonomous-cognition.md](docs/phase6-autonomous-cognition.md)。当前限制：确定性启发式、只读注册实验，不是开放式自主研究。
- **Self-improvement（用户授权）**：`config/self_improvement.json` 记录用户于 2026-12-23 的授权，允许插件在仓库范围内改进自身。`dsh_neuron/self_improvement.py` 实现 fail-closed 的授权与路径范围检查（越界、绝对路径、`..`、生成副本、授权文件本身均拒绝）；sidecar op `self_improvement` 与插件工具 `neuron_self_improve` 暴露授权状态与路径检查。规则与待办（2026-12-21 审计发现）见 [docs/self-improvement.md](docs/self-improvement.md)。

---

## 10. 故障排查

| 现象 | 处理 |
|---|---|
| `ModuleNotFoundError: No module named 'dsh_neuron'` | 在 `work/dsh-neuron` 下运行，或设置 `PYTHONPATH=work\dsh-neuron` |
| 配置加载失败/复杂 YAML 解析错误 | 当前环境没有 PyYAML；内置解析器只支持子集。改用 JSON 配置或安装 PyYAML；配置必须是顶层映射 |
| 控制台中文乱码 | 设置 `$env:PYTHONUTF8="1"`；CLI 已尝试重新配置 stdout 为 UTF-8 |
| `ValueError: invalid reasoning depth/mode` | `user_preferences.reasoning_depth` 只能是 `fast`/`standard`/`deep`/`verification` |
| `ValueError: invalid budget level` | `user_preferences.budget_level` 只能是 `low`/`medium`/`high`/`critical` |
| `ValueError: hard cap ... must be non-negative` | 用户硬上限不能为负 |
| 测试里 `experiments` 导入失败 | 从项目根目录运行并把 `work\dsh-neuron` 加入 `PYTHONPATH` |
| 想让 Governor 不停止而是继续 | 检查 `state.stop_reason`、`repetition` 连续无效计数、预算维度与 `required_verification`；不要单看文本相似度 |

---

## 11. 版本与许可证

- 版本：`0.1.0`（Phase 1）
- Python：≥ 3.10；测试于 3.15.2
- 许可证：MIT
- 任务书原文：由用户提供的《DSH_Neuron_Cognitive_Governor_工程实施任务书(1).docx》，已复制到工作区 `work/DSH_Neuron_Cognitive_Governor_工程实施任务书.docx` 供参考。
