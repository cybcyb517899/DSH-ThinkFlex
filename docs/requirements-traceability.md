# 任务书要求与实现对照（Traceability）

| 任务书章节 | 要求 | 实现位置 | 验证 |
|---|---|---|---|
| §1 项目目标 | 简单任务快、复杂任务多推理；不确定时验证；检测重复但不误杀；预算可由用户设置；记录决策/预算/验证/停止 | `dsh_neuron/governor.py`、`task_classifier.py`、`budget.py`、`repetition.py`、`confidence.py`、`stop_controller.py` | `tests/test_governor.py`、`test_repetition.py`、`test_budget.py`、`experiments/baseline.py` |
| §2 系统架构 | Cognitive Governor、Reasoning Controller、Evaluation Engine；Memory；Neural Engine | `core` 对应模块；`reasoning/`；`evaluation/`；`memory/`（Phase 4）；`neural/`（Phase 5）；`autonomy/`（Phase 6 首版） | `tests/test_memory.py`、`test_neural.py`、`test_autonomy.py` |
| §3.1 Task Classifier | 8 种任务类型；`task_type`、`estimated_complexity`、`uncertainty`、`required_verification`、`recommended_reasoning_mode`；不得只看长度 | `task_classifier.py`（规则/结构特征，非长度单一信号） | `tests/test_classifier.py` |
| §3.2 Complexity Estimator | 5 指标；归一化；`0.25×logical_depth + 0.20×uncertainty + 0.20×dependency_count + 0.20×error_cost + 0.15×verification_need`；可配置 | `complexity.py`；权重在 `config/governor.yaml` | `tests/test_complexity.py` |
| §3.3 Budget Manager | 最大模型调用/Token/工具调用/时间/重试；用户硬上限；Low/Medium/High/Critical；不得模型自扩预算 | `budget.py`；`start_task(user_limits=...)` | `tests/test_budget.py`、`test_governor.py` |
| §3.4 Repetition Detector | 摘要 + 相似度 + 新事实/证据/约束/结论变化；有效重复/无效重复/必要迭代；连续无进展触发评估；不得仅凭相似停止 | `repetition.py`；`governor.observe_round` | `tests/test_repetition.py`、`test_governor.py`、场景 D/H |
| §3.5 Confidence Evaluator | 可靠证据、冲突、关键步骤验证、未解决假设、外部信息；输出 4 字段；区分自评与客观验证 | `confidence.py`；`GovernorSession.assess_confidence` | `tests/test_confidence.py`、`test_governor.py` |
| §3.6 Stop Controller | 7 个停止状态；预算耗尽/未完成说明；停止/转向条件 | `stop_controller.py` | `tests/test_stop_controller.py`、`test_governor.py` |
| §4 推理模式 | Fast / Standard / Deep / Verification 的适用场景 | `reasoning/fast.py`、`standard.py`、`deep.py`、`verification.py` | `tests/test_governor.py`、场景 A/B/E/H |
| §5 认知控制循环 | INPUT → CLASSIFY → ESTIMATE → ALLOCATE → SELECT → EXECUTE → EVALUATE → CHECK REPETITION/EVIDENCE → STOP/VERIFY/CONTINUE/ASK | `Governor.start_task` + `GovernorSession.observe_round` + `decide` | 端到端测试与场景 |
| §6 数据结构 | TaskContext / ReasoningBudget / CognitionState / GovernorDecision 指定字段 | `models.py`（含必要的扩展字段） | `tests/test_governor.py`、JSON 序列化测试 |
| §7 建议目录 | core/reasoning/evaluation/memory/adapters/config/tests/README | 本仓库按 Python package 组织，见 README 映射；adapter 仅契约 | — |
| §8 DSH 集成前置调查 | 版本/仓库/插件 manifest/工具/模型/上下文/记忆/生命周期/权限 | `docs/repo-structure-analysis.md`、`docs/dsh-plugin-interface-investigation.md`、`docs/integration-feasibility.md`；已拉取 DSH 0.2.1-rc.5 源码并核验 | 见 Phase 2 报告 |
| §9 安全与自主权 | 不自主改源码/权限；有限循环；不绕过权限；外部写需授权；全局暂停/停止/日志 | 硬预算、不可扩预算、`pause/stop/resume`、`AuditLog`；核心无文件/网络工具；Phase 6 只执行注册只读实验；插件审批/执行经 DSH 用户审批提示；高风险确认标志 | `tests/test_governor.py`、`test_stop_controller.py`、`test_autonomy.py`、`dsh_plugin/tests/plugin.test.mjs` |
| §10 测试方案 | A–H 八个场景 | `experiments/baseline.py`（离线脚本轨迹）；`tests/test_governor.py`（逻辑级） | `tests/test_baseline.py`、`experiments/results/` |
| §11 评估指标 | 质量、完成率、Token、模型调用、工具调用、延迟、重复率、过早停止率、验证成功率；需同集对比 Baseline/Governor | `evaluation/metrics.py`；`experiments/baseline.py`；`experiments/phase3_metrics.py` | `tests/test_evaluation.py`、`test_benchmark_metrics.py`、Phase 3 报告 |
| §12 阶段 | Phase 1 核心调度器；Phase 2 Adapter；3 评估；4 记忆；5 仿生；6 自主 | Phase 1–4 已实现；Phase 5 已建立 LIF/自适应阈值/抑制的首轮合成实验；Phase 6 已实现首版（缺口发现、研究计划、审批门控、只读注册实验、自我评估） | `docs/phase2-adapter-report.md`、`phase3-evaluation.md`、`phase4-memory.md`、`phase5-neural-experiment.md`、`phase6-autonomous-cognition.md` |

## 明确未交付（截至 Phase 6）

- 生产级 LIF 门控：当前只有合成调度实验，尚未用真实模型/工具成本标定，默认 Governor 未接入。
- 开放式自主研究：Phase 6 是确定性启发式 + 人工审批 + 注册只读实验，不支持自主注册实验、修改源码/权限、执行外部工具或长期无人值守研究循环。
- DSH 插件专用的 `neuron_memory*` 工具，以及检索结果自动注入任务提示。
