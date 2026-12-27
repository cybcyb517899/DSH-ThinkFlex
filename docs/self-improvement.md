# 自改进授权

**授权人：** 用户
**授权时间：** 2026-12-23
**状态：** 已启用

用户已授权 DSH-ThinkFlex 改进自己的仓库。授权记录在
[`config/self_improvement.json`](../config/self_improvement.json)，并由
`neuron_self_improve` 工具（sidecar 操作 `self_improvement`）上报。

**本仓库文本统一使用中文**（代码标识符、字段名、命令、技术术语和外部引用除外）。

## 含义

授权启用期间，受本插件约束的代理可以在本仓库内提出并实施对插件自身代码的修改。
该授权独立于 Phase 6 自治循环：Phase 6 实验保持只读；自改进修改是代理做的普通仓库
改动，不是注册实验。

## 范围

可编辑：

- `dsh_neuron/` — Python 核心
- `dsh_plugin/` — JS 插件、测试与脚本
- `tests/` — Python 测试
- `docs/` — 文档
- `config/` — 插件配置，但授权文件本身除外
- `README.md`

授权不可编辑：

- `config/self_improvement.json` — 只有用户能改授权
- `dsh_plugin/node_modules/` — 第三方依赖
- `dsh_plugin/python/` — `dsh_neuron/` 的生成副本；应改源目录后再运行
  `node dsh_plugin/scripts/sync-python.mjs`

仓库之外的任何路径一律拒绝。路径穿越与绝对路径一律拒绝。授权文件缺失、格式错误
或已停用时，按拒绝（fail closed）处理。

## 规则

1. 改 `dsh_neuron/` 后必须用 `node dsh_plugin/scripts/sync-python.mjs` 同步到
   `dsh_plugin/python/`。
2. 提交前跑 Python 测试（`python3 -m unittest discover -s tests -p 'test_*.py'`）
   和 JS 插件测试（`cd dsh_plugin && npm test`）。
3. 每次自改进都记在本文件“变更记录”下。
4. 不得扩大授权、修改授权文件或触碰范围外路径；需要更大权限时向用户申请新的授权。
5. 保持插件的安全姿态：不获取隐藏思维链、不绕过 DSH 沙箱/审批、sidecar 不发起外网请求。

## 待办（来自 2026-12-21 对 `dsh_plugin/lib/index.js` 的审计）

1. **已完成（2026-12-23）：** `neuron_start` 曾接受模型自报的 `budget_level` /
   `reasoning_depth`，模型可以自行抬高模式与预算。现在除非宿主在插件配置中打开
   `allowModelBudgetRequests`，否则这些偏好会被忽略，并以 `ignored_model_overrides`
   回报被拒字段。硬上限（`max_*`）仍可传入，因为 Python 端只会向下收紧
   （`min(auto, requested)`）。
2. **已完成（2026-12-23）：** `neuron_round`/`neuron_verify`/`neuron_complete` 曾把
   `...args` 展开进 sidecar 请求，多传的 `op`/`key` 能覆盖固定操作并绕过确认闸门。
   现在工具包装层在执行前统一去掉每个工具参数里的 `op` 和 `key`，调用层显式保留
   请求的 `op`/`key`。JS 集成测试已覆盖：带 `op: 'shutdown'` 和外部 `key` 的 round
   调用仍只记在调用方自己的会话上。
3. **已完成（2026-12-26）：** 插件异常路径是 fail open；sidecar 故障可能悄悄解除预算约束。
   现在 `failOpen=false` 时，除 `agent/request` 与 `agent/turn-stopping` 外，
   `agent/pre-step` 的异常路径也会取消该步骤，`tools/pre-execute` 的确认闸门与工具预算
   检查在 sidecar 出错时返回 `deny`，用量写入失败会把桥标记为不健康。JS 集成测试覆盖：
   sidecar 关闭后，新步骤被取消（reason 含 `failOpen=false`），普通工具被拒绝。
4. **已完成（2026-12-26）：** 插件边界上的资源上限（预算、重试、会话数）现在有硬顶：
   `hardMaxModelCalls`（默认 200）、`hardMaxOutputTokens`（2000000）、`hardMaxToolCalls`（2000）、
   `hardMaxDurationSeconds`（86400）、`hardMaxRetries`（20）在 `neuron_start` 处钳制模型传入的
   `max_*`，被钳制字段以 `clamped_model_limits` 回报；`maxControlledSessions`（默认 128）
   在超过时拒绝启动新的受治理会话。JS 集成测试覆盖两项。
5. **未完成（落地 1–2 时发现）：** JS 集成测试曾用固定 agent id（`agent-test-1`），
   同一台机器第二次运行会恢复 `~/.dsh-neuron/tasks.sqlite3` 里上次会话，导致任务
   分类不同。现在每次运行使用唯一 id。

## 变更记录

- 2026-12-27：**vNext P2（部分）：爆炸与风险神经元。** `dsh_neuron/neural/gate.py` 神经元扩到 5 个，新增 `explosion`（token/工具调用速率超过基线倍数）与 `risk`（高风险工具且无验证证据），并新增 `explosion_current()`、`risk_current()`、`is_risky_tool()` 与基线配置；`sidecar.py` 按会话累计速率（最小 60 秒窗口，基线优先取预算）并在 `record` 时检测高风险操作与验证状态。`tests/test_gate.py` 新增 9 个用例。基于用户提交 `a0e9a45`（P0 召回计分修订）继续。Python 测试 294 个通过。说明见 `docs/vnext-p2-neurons.md`。
- 2026-12-26：**vNext P1：三态门控骨架。** 新增 `dsh_neuron/neural/gate.py`（`GateConfig` / `GateState` / `NeuronGate`），复用 `LIFNeuron` 接入 duplicate、budget、memory 三个神经元，带不应期与放电后全局抑制；`sidecar.py` 每个会话维护一个门控，`start` 时用记忆相关度驱动门控且只有 INTERVENE 才返回 `memory_hints`，`record` 时喂入重复与预算信号，`status` 与新增 `gate` op 返回门控状态。新增 `tests/test_gate.py`（13 个用例）。Python 测试 284 个通过。说明见 `docs/vnext-p1-gate.md`。
- 2026-12-26：**vNext P0：Memory v2。** 新增 `dsh_neuron/memory/tokenize.py`（中文概念词表最长匹配 + CJK 二元组回退 + 拉丁词拆分 + 停用词）；`MemoryRecord` 增加 problem/root_cause/fix/evidence/outcome/entities/last_used_at/use_count/stale 字段，`record_from_session()` 改为结论优先摘要；`sqlite_store.py` 增加 `meta` 列自动迁移、加权计分 + IDF + 阈值、`search_scored()`、`touch()`、`stale` 过滤；`sidecar._memory_hints()` 只在分数 ≥ 0.55 时注入且总长 ≤ 300 字符。新增 `tests/test_memory_v2.py`（18 个用例）。Python 测试 271 个通过；两个 JS 集成测试通过；嵌入副本已同步。设计文档存为 `docs/vnext-architecture.md`，说明见 `docs/vnext-p0-memory.md`。
- 2026-12-26：**审计待办 3、4 完成。** `dsh_plugin/lib/index.js`：`agent/pre-step` 异常在
  `failOpen=false` 时取消步骤；`tools/pre-execute` 的确认闸门与工具预算检查在 sidecar 出错时
  返回 `deny`；用量写入失败标记桥不健康。新增硬上限配置（`hardMaxModelCalls` 等五项 +
  `maxControlledSessions`），`neuron_start` 钳制 `max_*` 并以 `clamped_model_limits` 回报，
  超过会话上限拒绝新会话。`plugin.test.mjs` 加硬顶与会话上限断言；`failclosed.test.mjs` 加
  异常路径取消断言。Python 测试 253 个通过；两个 JS 集成测试通过。
- 2026-12-23：**授权下的第一次自改进。** 按上面两条审计结论加固
  `dsh_plugin/lib/index.js`（`budget_level`/`reasoning_depth` 受
  `allowModelBudgetRequests` 控制；`sanitizeToolArgs` 去掉 `op`/`key`），JS 集成测试
  改为每次运行唯一 agent id，并给两处修复加了 JS 断言。Python 测试通过（249 个），
  JS 集成测试通过。
- 2026-12-23：**加入授权。** `dsh_neuron/self_improvement.py` 实现 fail closed 授权；
  `config/self_improvement.json` 记录用户授权；sidecar 操作 `self_improvement` 与工具
  `neuron_self_improve` 暴露该能力；`tests/test_self_improvement.py` 覆盖允许路径、
  拒绝路径、路径穿越与授权文件保护。
- 2026-12-23：新增仓库语言约定：仓库文本统一用中文。
