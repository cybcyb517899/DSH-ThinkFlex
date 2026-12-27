# vNext P2（部分）：爆炸神经元与风险神经元

> 日期：2026-12-27
> 对应设计：`docs/vnext-architecture.md` §4.1（信号与神经元）、§10（迁移路线 P2）

## 做了什么

| 文件 | 改动 |
|---|---|
| `dsh_neuron/neural/gate.py` | 神经元从 3 个扩到 5 个：新增 `explosion`（燃烧率）与 `risk`（高错误成本）；新增 `GateConfig.baseline_tokens_per_minute` / `baseline_tool_calls_per_minute`；新增 `explosion_current()`、`risk_current()`、`is_risky_tool()` |
| `dsh_neuron/sidecar.py` | 按会话累计 token / 工具调用速率（最小 60 秒统计窗口，基线优先取预算的 `max_output_tokens`/`max_tool_calls` ÷ `max_duration_seconds`，否则用默认基线）；`record` 处理工具调用时检测高风险操作，若当前没有验证证据则给风险神经元充电 |
| `tests/test_gate.py` | 新增 9 个用例：高风险模式识别、爆炸阈值、爆炸连续两次放电、风险需要「高风险且未验证」、sidecar 端到端（无验证删除触发、验证后不触发、安全工具不触发、超速消耗触发） |

## 信号口径

### 爆炸神经元

- 速率：`已消耗 token / 最小窗口（60 秒）` 与 `已消耗工具调用 / 最小窗口`，按分钟计。
- 基线：优先用预算推导（`max_output_tokens ÷ max_duration_seconds × 60`，工具调用同理）；预算缺字段时用 `GateConfig` 默认值（600 token/min、6 次工具调用/min）。
- 倍率 `burn_rate_multiplier = 3.0`：
  - `< 3×` 基线：不充电；
  - `3×` 基线：充 0.8（进入 WATCH，连续两次才放电）；
  - `≥ 6×` 基线（2 倍阈值）：充 1.0，立即放电；
  - 放电等级 `constraint`。
- 最小 60 秒窗口防止「开始时一次调用被除以接近零的间隔」而误判为几万次/分钟。

### 风险神经元

- `is_risky_tool(name, args)`：把工具名与参数 JSON 转小写后匹配：
  - 英文词边界命中：`delete`、`remove`、`drop`、`truncate`、`destroy`、`erase`、`rm -rf`、`rm -fr`、`reset --hard`、`force push`、`force-push`、`production`、`prod`、`deploy prod`、`alter table`；
  - 中文子串命中：`删除`、`清空`、`格式化`、`下线`、`生产库`、`生产环境`。
- 验证证据：会话 `verification.attempted` 为真，或 `state.verification_status` 不是 `unverified/unknown`。
- 高风险且没有验证证据：充 1.0，立即放电，等级 `constraint`；已有验证证据则不充电。

## 验证

- Python：`294 tests OK`（P1 的 22 个 gate 用例含在总数里）
- JS：`plugin integration tests passed`、`fail-closed integration test passed`；嵌入副本已同步
- 边界：这两个神经元目前只在 Python 门控与 sidecar 返回的 `gate` 字段里生效，JS 侧尚未把 `explosion` / `risk` 的 INTERVENE 转成 `agent.steer` 提示或刹车；无进展神经元、干预分级仍是后续项。

## 已知限制

- 风险识别是规则匹配，可能误报（例如参数里出现 `prod` 作为变量名）；误报可以通过后续阈值自适应与例外名单降低。
- 燃烧率基线依赖预算的时间维度；若用户不设 `max_duration_seconds`，改用固定默认基线，可能与实际任务节奏不匹配。
