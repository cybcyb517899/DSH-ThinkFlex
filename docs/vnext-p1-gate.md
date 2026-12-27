# vNext P1：三态门控骨架（BYPASS / WATCH / INTERVENE）

> 日期：2026-12-26
> 对应设计：`docs/vnext-architecture.md` §4（三态状态机与神经元）、§6（开销控制）、§10（迁移路线 P1）

## 做了什么

| 文件 | 改动 |
|---|---|
| `dsh_neuron/neural/gate.py`（新） | `GateConfig`（默认参数来自 §7）、`GateState`、`NeuronGate`：复用 `LIFNeuron` 做重复 / 预算 / 记忆三个神经元，带不应期和放电后的全局抑制 |
| `dsh_neuron/sidecar.py` | 每个会话一个 `NeuronGate`；`start` 时把记忆相关度喂给记忆神经元，只有门控处于 INTERVENE 才返回 `memory_hints`；`record` 时喂重复与预算信号；`status` / 新 `gate` op 返回门控状态 |
| `tests/test_gate.py`（新） | 13 个用例：初始 BYPASS、重复调用升级、预算阈值、记忆双阈值、全局抑制、不应期、reset、sidecar 端到端 |

## 状态机

- **BYPASS**：无信号或电位低于 `theta_watch`（0.4）；插件不注入、不上报。
- **WATCH**：最大膜电位进入 `[theta_watch, theta_intervene)`；只本地累积，不注入。
- **INTERVENE**：某神经元过阈放电（`theta_intervene` = 1.0）；记录一次干预，进入 `refractory_steps`（5）不应期，并对其他神经元施加 `inhibition_factor`（0.5）。

## P1 接入的神经元

| 神经元 | 输入信号 | 电流 | 触发例子 |
|---|---|---|---|
| `duplicate` | 最近窗口内出现相同 `(工具名, 参数哈希)` | 0.6 | 连续 3 次相同工具调用 |
| `budget` | 各项预算占用的最大值：≥0.7 警告、≥0.95 刹车 | 0.3 / 0.8 | 消费 70%+ 后继续逼近上限 |
| `memory` | 记忆最高分：≥0.55 注入阈值、≥0.35 召回阈值 | 1.0 / 分数 | 换说法命中高相关历史结论 |

信号都在进程内计算，不调用模型、不写网络。

## 与插件的关系

- `memory_hints` 从「命中就注入」改为「门控 INTERVENE 才注入」；BYPASS / WATCH 返回空列表。
- 重复与预算干预目前只体现在 sidecar 返回的 `gate` / `last_intervention` 字段里（`neuron_start`、`record`、`neuron_status` 可见），尚未在 JS 侧转成 `agent.steer` 提示或刹车；这一步留给 P2 干预分级。
- 旧的 `neuron_*` 工具仍全部保留（手动查询用），本轮未删减工具。

## 验证

- Python：`284 tests OK`（P0 271 + P1 13）
- JS：`plugin integration tests passed`、`fail-closed integration test passed`；嵌入副本已同步

## 未完成 / 边界

- §9 的「正常难任务 token 增幅 < 5%」是真实模型对照实验，本轮只做了单元测试与结构验证，尚未跑 A–H 对照。
- 三态门控的阈值尚未用真实数据校准；自适应阈值（P3）尚未实现，`adaptive_theta` 仅保留配置位。
- P2 待办：无进展 / 爆炸 / 风险神经元，干预分级（提示 / 约束 / 收尾刹车），JS 侧对 duplicate / budget 的实际注入与刹车。
