# vNext P2（JS 层）：门控接到插件层，压 token 开销

> 日期：2026-12-27
> 对应设计：`docs/vnext-architecture.md` §4（三态门控）、§6（开销控制）；承接 `docs/vnext-p1-gate.md` 的「JS 侧实际注入与刹车」待办

## 背景

P1 门控只在 Python sidecar 里控制 `memory_hints` 注入，JS 插件层未动。实测开销结构：
21 个 `neuron_*` 工具的 schema 每轮请求都要发给模型，共 13,246 字符 ≈ 3,312 token/请求；
工具结果还用 pretty-print JSON 返回。真实模型 A–H 对照里难任务多花 106%，
协议与工具面开销是主要来源之一。

## 做了什么（`dsh_plugin/lib/index.js`）

| 改动 | 说明 |
|---|---|
| `toolProfile: 'silent'`（新默认） | 只注册 6 个核心工具（start/status/memory/complete/decide/control），schema 降到 2,939 字符 ≈ 735 token/请求（**-78%**）。`'full'` 恢复全部 21 个高级工具（证据/假设/自主认知等） |
| 工具结果紧凑 JSON | `JSON.stringify(value)` 替代 pretty-print，去掉缩进开销 |
| 重复工具门控 | `tools/pre-execute` 本地跟踪连续相同 `(工具名, 参数)`；第 `duplicateToolLimit`（默认 3）次直接 deny 并给出短理由，换参数即重置。0 可关闭 |
| 预算收尾 steer | 工具预算占用 ≥95% 时只 steer 一次短收尾提示，替代每轮上报 |

记忆提示注入沿用 P1 的 sidecar 门控（INTERVENE 才注入、总长 ≤300 字符）。

## 爆炸/风险神经元接入（承接 `docs/vnext-p2-neurons.md`）

协议：`tools/pre-execute` 的 `record` 请求新增 `tool`（工具名）与 `args`（参数）字段，
sidecar 本就支持（`is_risky_tool(tool, args)`），返回的 `gate.last_intervention`
（`step` 与 `gate.step` 相同即本次新放电）决定 JS 动作。分级：

| 神经元 | JS 动作 | 冷却 |
|---|---|---|
| `explosion` | deny 当前工具调用，短理由提示收尾/换策略 | deny 后放行 5 次工具调用才可再 deny（JS 侧不应期，叠加 sidecar 门控自身 refractory） |
| `risk` | 只 steer 一次提醒核实目标与范围，**不 deny**（规则匹配误报成本高，如参数含 `prod` 变量名） | 同一会话只 steer 一次 |

边界：`enforceToolBudget=false` 时不发 `record`，爆炸/风险判定随之停用（沿用既有语义）；
被爆炸 deny 的调用已计入工具预算计数（record 先于判定，误差 1 次）。
failOpen/fail-closed 语义不变。

## 验证

- JS：`plugin integration tests passed`（含新增 silent profile 与重复门控用例）、`fail-closed integration test passed`
- Python：285 tests OK（未改 Python 逻辑）
- schema 实测：silent 6 工具 2,939 字符；full 21 工具 13,246 字符

## 边界

- 这是结构开销的削减，**不是**真实模型 token 对照结论；§9「正常难任务增幅 <5%」仍需在 DSH harness 里跑 A–H 复测（每配置多次取中位数）。
- silent 默认下高级工具对模型不可见；需要证据/假设/自主认知工具时设 `toolProfile: full`。
- 重复门控只看连续相同调用；交替重复（A-B-A-B）与无进展神经元仍是后续待办。
