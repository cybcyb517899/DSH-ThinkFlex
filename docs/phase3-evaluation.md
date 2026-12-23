# Phase 3 — 评估系统

- 日期：2026-12-20
- 源数据：`experiments/results/real-model-final/`
- 运行脚本：`experiments/real_model_eval.py`
- 指标管线：`experiments/phase3_metrics.py` → `dsh_neuron.evaluation.benchmark` → `dsh_neuron.evaluation.metrics`
- 模型路由：DSH `deepseek-official / deepseek-flash`
- Profile：`headless`（baseline）与 `neuron-test`（Governor）

## 1. 范围

任务书将 Phase 3 的目标定义为“完成基准测试、对照实验和运行日志”，并在
第 11 节列出指标。本报告覆盖首次基于真实 DSH 会话与真实提供商用量的完整 A–H 对照。
它是一次 pilot：每个场景/Profile 各运行一次，并存在下文所述的显式
协议不对称。

每次运行的原始记录、`results.json`、`phase3_metrics.json` 与 `phase3-metrics.md` 保存在
`experiments/results/real-model-final/` 下。

## 2. 指标定义与实现

| 任务书指标 | 实现 | 说明 |
|---|---|---|
| 答案质量 | 来自场景 rubric 的 `RunMetrics.quality_score` | 本 pilot 中为二值 0/1；D/G 的 rubric 措辞经人工复核 |
| 任务完成率 | `completed` = 非空最终回答 | F-governor 因预算停止且无最终回答 |
| Token 消耗 | 每次运行累加提供商的 `totalTokens` | 含输入、输出与缓存读取 token |
| 模型调用次数 | 带 usage 的成功 `assistant/message` 事件 | 传输失败/重试不计入成功调用 |
| 工具调用次数 | 会话日志中的 `tool/call` 事件 | 同时包含 DSH 与 `neuron_*` 工具 |
| 平均延迟 | 每次 DSH 运行的墙钟秒数 | 含模型时间、工具执行与进程启动 |
| 重复率 | 重复的 `(tool, arguments)` 调用 / 工具调用总数 | 刻意采用可观测的代理指标，而非语义推理重复 |
| 过早停止率 | 无最终回答的运行 / 运行总数 | 因预算停止的 F-governor 计为过早停止 |
| 验证成功率 | `verification.status == "verified"` / 尝试次数 | 尝试过但未验证的结果计为不成功 |
| 预算合规率 | `RunMetrics.budget_compliant` | Governor 的硬停止视为合规 |

从真实模型记录到 `RunMetrics` 的转换位于
`dsh_neuron/evaluation/benchmark.py`；聚合使用
`dsh_neuron/evaluation/metrics.py` 中现有的 `MetricsCollector`。该管线由 `tests/test_benchmark_metrics.py` 覆盖。

## 3. 汇总结果

| 指标 | Baseline | Governor |
|---|---:|---:|
| 答案质量 | 1.0000 | 1.0000 |
| 任务完成率 | 1.0000 | 0.8750 |
| 正确结果率 | 1.0000 | 1.0000 |
| Token 消耗（总计） | 1,877,031 | 274,880 |
| Token 消耗（均值） | 234,628.8750 | 34,360.0000 |
| 模型调用次数（总计） | 28 | 27 |
| 模型调用次数（均值） | 3.5000 | 3.3750 |
| 工具调用次数（总计） | 97 | 21 |
| 工具调用次数（均值） | 12.1250 | 2.6250 |
| 平均延迟（秒） | 27.5015 | 14.1872 |
| 重复率 | 0.0000 | 0.0000 |
| 过早停止率 | 0.0000 | 0.1250 |
| 验证成功率 | 0.0000 | 0.0000 |
| 预算合规率 | 1.0000 | 1.0000 |

## 4. 数字的含义

- **质量持平（两个 Profile 均为 8/8）。** `docs/evidence/real-model-eval.md` 中的人工复核
  记录了对 D 和 G 的 rubric 措辞修正。
- **汇总层面的 token 下降主要由场景 F 主导。** F-baseline 执行了 16 次模型调用、
  90 次工具调用，消耗 1,781,263 token 实际审查工作区；F-governor 在 Governor 限额处
  停止（4/4 次模型调用、3/3 次工具调用），消耗 52,682 token。除去 F，
  baseline 使用 95,768 token，governor 使用 222,198 token：Governor 在其余七个场景中
  **更贵**，因为多了 `neuron_start`/证据/验证调用。
- **F-governor 把任务完成率从 8/8 降到 7/8。** 预算检查生效，但 turn 在
  没有最终消息、也没有明确列出未完成部分的情况下中止。任务书
  要求预算耗尽时告知用户剩余工作；这种优雅收尾仍然缺失。
- **延迟改善同样由 F 主导。** 除去 F，baseline 平均约 11.9 秒，
  Governor 约 14.4 秒；F-baseline 耗时 136.7 秒，而 F-governor 在 13.0 秒停止。
- **验证只尝试过一次（E-governor）。** 快照正确地给出
  `status=unverified`，因为 AcmeDB 没有权威公开来源，所以成功率为
  0/1 次尝试。这是正确的结果，不是验证失败。
- **重复代理指标为 0/97 与 0/21。** 单次运行内没有工具名/参数对重复。这
  并不度量语义推理重复；基于文本/轮次的指标属于后续工作。

## 5. 局限

- 每个单元只运行一次；没有重复试验、置信区间或 N 次中位数。
- Governor 运行会收到协议前缀和额外的 `neuron_*` 调用，因此这是系统级
  比较，而非等 prompt 的 A/B 测试。
- F-baseline 是离群值且未设 token 上限；不应外推汇总总量。
- 答案质量是二值的确定性 rubric，不是连续评分或人工评分。
- 重复在工具调用层面度量，而非对推理摘要度量。
- 延迟包含本地进程启动与工具执行；网络与缓存状态
  未受控制。

## 6. Phase 3 后续工作

1. 每个场景运行 3–5 次，报告中位数/四分位值。
2. 为 baseline 增加 token/工具调用上限（或限定场景 F），以避免 1.78M token 的离群值。
3. 用连续 rubric 或独立的人工/LLM 评审替换二值质量 rubric。
4. 增加基于可见文本/`neuron_round` 的语义重复指标。
5. 让 Governor 在预算耗尽时给出优雅的最终消息，列出已完成和未完成的工作。
6. 在 Web Profile 中验证审批流程（`neuron_control confirm` → DSH `ask`）。

## 7. 复现

```powershell
# Rebuild Phase 3 metrics without calling the model again
python experiments/phase3_metrics.py experiments/results/real-model-final

# Tests
cd work\dsh-neuron
python -m unittest discover -s tests
```
