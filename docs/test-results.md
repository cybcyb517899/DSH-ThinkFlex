# 测试结果摘要

- 日期：2026-12-20
- 环境：Windows，Python 3.15.2
- 命令（项目根目录 `work/dsh-neuron`）：

```powershell
python -m unittest discover -s tests -v
```

- 结果：**137 tests, OK**（0 failures, 0 errors；含 sidecar 协议 4 个测试）
- Phase 2 真实 DSH 验证：`neuron-test` profile 的 `request/header` 已包含 8 个 `neuron_*` 工具；插件集成测试通过；真实 headless 模型 smoke 返回 `OK`（session `session-e844287b-ac8b-42a3-aec7-df9b41c3104a`）。详见 `docs/phase2-adapter-report.md`。
- 完整输出：[../test-output.txt](../test-output.txt)

## 测试模块

| 模块 | 覆盖重点 |
|---|---|
| `test_complexity.py` | 公式、权重、阈值、归一化、NaN/越界、映射输入 |
| `test_classifier.py` | 8 类任务、复杂度特征、缺失信息、验证/错误成本、hints 覆盖、长度不是唯一依据 |
| `test_budget.py` | 级别策略、用户硬上限只降不升、消耗/耗尽、重试语义、admission |
| `test_repetition.py` | 相似度、摘要、新信息、有效复核、必要迭代、无效重复连续计数、不确定、不误杀 |
| `test_confidence.py` | 证据覆盖、验证状态、自评不改变客观置信度、冲突、外部信息、未解决假设 |
| `test_stop_controller.py` | 全部停止状态、预算耗尽、验证要求、用户确认、无进展、证据充分 |
| `test_governor.py` | 端到端分类→模式→预算→执行→决策、全局/局部暂停停止、审计、JSON 快照 |
| `test_evaluation.py` | 进度、答案质量、聚合指标 |
| `test_config.py` | MiniYAML 子集、JSON 覆盖、深度合并、默认配置 |
| `test_adapter.py` | 归一化 DSH adapter 契约、工具失败、确认/验证动作、用户输入请求 |
| `test_baseline.py` | A–H 场景离线对照实验与结果文件生成 |

## 实验文件

- [../experiments/results/baseline-vs-governor.md](../experiments/results/baseline-vs-governor.md)
- [../experiments/results/baseline-vs-governor.json](../experiments/results/baseline-vs-governor.json)

**声明**：对照实验为脚本化轨迹的离线仿真，不是实际 LLM 调用；真实模型对照属于 Phase 3。
