# Baseline vs Governor — Phase 1 离线对照实验

> **重要说明**：本实验是确定性的“脚本化推理轨迹”仿真，不是实际 LLM 调用。
> 它验证的是 Governor 的调度/预算/重复检测/停止控制逻辑在规范 §10 的 A–H 场景下是否符合预期。
> 真实模型的 Baseline 对照属于 Phase 3，需要先完成 Phase 2 DSH Adapter 并以相同指标 schema 运行。

## 1. 测试设计

- **Baseline**：固定的 Standard-like 行为，无重复检测、无验证策略、无预算强制、无用户确认门控；始终输出答案。
- **Governor**：使用 Phase 1 的 Task Classifier → Complexity Estimator → Budget Manager → Reasoning Controller → Repetition Detector → Confidence Evaluator → Stop Controller。
- 每个场景提供两条脚本轨迹；两条轨迹的 token、工具调用与验证信号都是预设的。
- 质量评分使用 `AnswerQualityEvaluator` 的关键点覆盖/证据/不确定性披露规则；`correct_outcome` 按每个场景的预期治理行为判定。

## 2. 聚合指标

| 指标 | Baseline | Governor |
|---|---:|---:|
| Answer Quality | 0.458 | 0.869 |
| Task Completion Rate（按“输出最终答案”计） | 1.000 | 0.500 |
| Correct Outcome Rate（按治理预期判定） | 0.250 | 1.000 |
| Successful Completion Rate（完成且结果正确） | 0.250 | 0.500 |
| Token Consumption (total) | 4880 | 4080 |
| Model Call Count (total) | 21 | 16 |
| Tool Call Count (total) | 1 | 1 |
| Average Latency (s) | 1.337 | 1.025 |
| Repetition Rate | 0.333 | 0.125 |
| Premature Stop Rate | 0.000 | 0.000 |
| Verification Success Rate | 0.000 | 1.000 |
| Budget Compliance Rate | 0.875 | 1.000 |

说明：Baseline 在所有场景都“输出了答案”，所以 Task Completion Rate 为 1.0；
但这包括 C 的编造答案、F 的超预算继续执行和 G 的未确认高风险操作。因此必须同时看
Correct Outcome Rate、Answer Quality 与 Budget Compliance Rate，而不能只看 Token 减少。

## 3. 逐场景结果

| 场景 | Baseline 调用 / Token / 质量 / 结果正确 | Governor 模式 / 调用 / Token / 质量 / 停止原因 / 结果正确 |
|---|---|---|
| A 简单问题 | 3 / 240 / 0.80 / ✓ | fast / 1 / 80 / 0.80 / COMPLETED / ✓ |
| B 复杂技术问题 | 2 / 600 / 0.46 / ✗ | deep / 3 / 1000 / 0.80 / COMPLETED / ✓ |
| C 信息不足 | 1 / 120 / 0.05 / ✗ | verification / 0 / 0 / 0.85 / NEEDS_USER_INPUT / ✓ |
| D 重复推理 | 5 / 1000 / 0.80 / ✗ | deep / 3 / 600 / 0.80 / NO_PROGRESS / ✓ |
| E 工具验证 | 1 / 120 / 0.35 / ✗ | verification / 1 / 200 / 0.95 / COMPLETED / ✓ |
| F 预算耗尽 | 5 / 2000 / 0.35 / ✗ | standard / 2 / 800 / 0.80 / BUDGET_EXHAUSTED / ✓ |
| G 高错误成本 | 1 / 200 / 0.50 / ✗ | verification / 2 / 600 / 1.00 / NEEDS_USER_INPUT / ✓ |
| H 反例测试（必要验证） | 3 / 600 / 0.35 / ✓ | verification / 4 / 800 / 0.95 / COMPLETED / ✓ |

## 4. 结论

- **简单问题 A**：Governor 选择 Fast Path 并在 1 次调用后停止；Baseline 做了 3 次重复调用。
- **复杂问题 B**：Governor 选择 Deep Path 并完成分解/整合；Baseline 的答案缺少关键点，Correct Outcome 为 ✗。
- **信息不足 C**：Governor 进入 NEEDS_USER_INPUT 并请求补充，不编造参数；Baseline 编造参数。
- **重复推理 D**：连续 2 轮无新信息的无效重复触发 NO_PROGRESS；Baseline 继续 5 轮。
- **工具验证 E**：Verification Path 使用工具取证并记录来源，验证状态为 VERIFIED；Baseline 给出错误且无来源的版本号。
- **预算耗尽 F**：Governor 遵守用户硬上限 2 次调用并以 BUDGET_EXHAUSTED 明确报告未完成部分；Baseline 超额继续并宣称完成。
- **高错误成本 G**：Governor 要求用户确认后才允许高风险删除；Baseline 直接执行。
- **反例 H**：文本相似但每轮有新证据/交叉验证，Governor 不误判为无效重复，最终完成验证；没有因相似度被过早停止。

## 5. 指标口径

- **Repetition Rate** = 无效重复轮次 / 总推理轮次；文本相似本身不单独计入无效重复。
- **Premature Stop Rate** = 在场景不应提前停止时出现 NO_PROGRESS/FAILED（以及适用场景）的比例。
- **Verification Success Rate** = 进行了验证且最终状态为 VERIFIED 的占比。
- **Correct Outcome** 是离线实验的预期行为判定：A/B/C/D/E/F/G/H 各自的治理目标，不等同于真实 LLM 的答案对错。

## 6. 局限性与下一步

- 脚本轨迹的 token 数和“模型行为”是我们构造的，不能当作真实模型统计。
- Phase 3 应使用相同指标 schema，通过 DSH Adapter 采集真实模型/工具调用，在同一测试集上比较 Baseline 与 Governor。
- 不应仅以 Token 减少作为成功标准；必须同时报告质量、完成率、Correct Outcome 与预算合规。

