# 阶段 1.5 源码级审计与加固

本报告记录实现与证据。工作是源码级的：下面每一条主张都对应一条代码路径或一次测试运行。真实模型基准是
针对在线 DeepSeek API 的策略层基准，不是关于完整 DSH Web 会话的主张；这一局限在基准章节中说明。

## 改动文件

- `dsh_plugin/lib/index.js` — 硬性预算准入、持久化任务会话钩子、记忆提示注入、健康监控、
  fail-open/fail-closed 路径、`neuron_health` 与 `neuron_memory` 工具。
- `dsh_plugin/tests/plugin.test.mjs` — 预算、会话身份、健康与工具计数覆盖。
- `dsh_plugin/tests/failclosed.test.mjs` — 新的 fail-closed 集成测试。
- `dsh_neuron/sidecar.py` — 任务存储生命周期、`resume`/`tasks`、记忆提示、记忆持久化、
  记忆删除/清空、`main()` 中默认的 SQLite 记忆存储。
- `dsh_neuron/governor.py` — 持久化状态的序列化/恢复、流式中断、置信度估计标志、会话记忆辅助函数。
- `dsh_neuron/confidence.py` — 证据来源字段、按类别/状态的可靠度上限、冲突处理、启发式/未校准估计标志。
- `dsh_neuron/models.py` — 置信度估计元数据。
- `dsh_neuron/memory/interface.py` — 记忆记录摘要现在同时包含任务与结果，使检索可跨任务使用。
- `dsh_neuron/memory/sqlite_store.py` — `clear()`。
- `dsh_neuron/memory/task_store.py` — 新的 SQLite 任务会话存储。
- `dsh_neuron/memory/privacy.py` — 密钥脱敏辅助函数。
- `tests/test_task_store.py` — 重启恢复与新任务替换。
- `tests/test_memory_integration.py` — 新的记忆检索、脱敏与删除/清空测试。
- `experiments/real_model_eval.py` — 新的真实 DeepSeek API 基准。
- `experiments/results/real-model-final-20261220/` — 原始 JSON 与 Markdown 基准产物。
- `PHASE1.5_CHANGES.diff` — 相对阶段 1.5 之前提交的源码差异。

## P0.1 — 硬性 token 预算

改动 `dsh_plugin/lib/index.js`：

- 只要 `remaining_tokens <= 0` 就取消请求；旧的“原样返回 `callConfig`”回退已删除。
- 请求在离开钩子前先预留允许的输出 token。预留绑定到 `agent/assistant-stream`
  `start` 上的流式 `attemptId`，并在 `end` 时释放，因此两个并发请求钩子无法花掉同一份预算。
- 准入按 agent 用槽位队列串行化。
- `maxTokens` 始终被钳制，绝不保持未设置。
- `BUDGET_EXHAUSTED` 由 Governor 报告；零预算会话返回 `stop_reason=BUDGET_EXHAUSTED` 与 `completed=false`。
- 以 `abandoned` 结束的流式尝试可通过 `record kind=stream_interrupted` 记录；会话暴露 `stream_interrupted`。

`dsh_plugin/tests/plugin.test.mjs` 中的测试：

- 零预算请求被取消；
- 两个并发请求钩子：恰好一个被取消；
- 零预算判定为 `BUDGET_EXHAUSTED` 且未完成。

## P0.2 — 跨轮持久化任务会话

改动：

- `dsh_neuron/memory/task_store.py` — JSON-in-SQLite 形式的 `task_sessions` 存储。
- `dsh_neuron/sidecar.py` — `start` 持久化会话与原始启动请求；`record/evidence/verification/complete/control`
  更新它；`resume` 重建任务会话并返回 `resumed=true`；`tasks` 列出活跃任务。
- `dsh_neuron/governor.py` — `to_persisted_state()` 与 `from_persisted_state()` 恢复任务身份、
  预算消耗、状态、证据、验证、决策、完成标志与中断状态。
- `dsh_plugin/lib/index.js` — `agent/pre-step` 把用户消息视为消息，为追问保留活跃任务会话，
  在 DSH 重启后恢复持久化任务，仅在显式的新任务/重启意图下开启新会话，并把显式的继续/重试保持在现有任务上。

测试：

- `tests/test_task_store.py` — 重启恢复保留会话 ID、已消耗 token 与证据；新任务替换活跃持久化任务。
- 插件集成测试 — 追问保持同一会话 ID；显式的“新任务”与“重新开始”创建新会话 ID。

## P0.3 — 证据来源与启发式置信度

改动：

- `dsh_neuron/confidence.py` — `EvidenceItem` 携带 `kind`、`source_id`、
  `acquisition`、`observed_at` 与 `verification_status`。模型主张、工具结果与独立验证有不同的可靠度上限。
  未知/未验证/冲突状态会被封顶；冲突仍保持 `CONFLICTING`。评估显式标注为
  `estimate_kind="heuristic_estimate"`、`calibrated=false`。
- `dsh_neuron/models.py` 与 `governor.py` — 状态暴露 `confidence_estimate_kind` 与 `confidence_calibrated`。
- `dsh_neuron/sidecar.py` 与 `neuron_evidence` 工具 schema 接受新的来源字段。

旧式、无类型的证据保持原有行为以兼容。DSH 插件路径提供来源字段。

剩余局限：工具结果与验证步骤仍由模型通过工具调用声明。Governor 把模型主张视为较低置信度的主张，
但它不会独立捕获工具输出或从 DSH 会话转录中重新计算已验证步骤。

## P1.4 — 钩子健康监控

改动 `dsh_plugin/lib/index.js`：

- `failOpen` 默认 `true`；`healthCheckMs` 默认 30 秒。
- 监控对 sidecar 做 ping 并缓存结果；`bridgeAlive()` 还检查子进程退出状态。`lastBridgeError` 记录最后一次失败。
- fail-open 模式下记录日志并继续。fail-closed 模式下取消受治理的 `agent/request` 调用，
  在 `tools/pre-execute` 中拒绝非 `neuron_*` 工具，并在 sidecar 不可用时取消 `agent/turn-stopping`。
- `neuron_health` 报告 `healthy`、`processAlive`、`lastError`、`failOpen` 与 `checkedAt`。

测试：

- `plugin.test.mjs` 对运行中的 sidecar 调用 `neuron_health`。
- `failclosed.test.mjs` 启动受治理会话，关闭 sidecar 桥接，然后验证：模型请求被取消，
  普通工具因 sidecar/不健康原因被拒绝。

## P1.5 — 记忆集成

改动：

- `dsh_neuron/sidecar.py` — `main()` 现在默认在 `DSH_NEURON_STATE_DIR` / `~/.dsh-neuron/memory.sqlite3`
  下打开 SQLite 记忆数据库；`DSH_NEURON_MEMORY_DB` 可覆盖。新任务启动返回相关 `memory_hints`；
  已完成任务每个会话持久化一条 episode 记录；提供 `memory_delete` 与 `memory_clear`。
- `dsh_neuron/memory/sqlite_store.py`、`interface.py`、`privacy.py` — 记忆摘要包含任务文本，
  密钥在存储/提示前脱敏，并存在清空/删除操作。
- `dsh_plugin/lib/index.js` — 每个新任务分支调用 `injectMemoryHints`，用明确标记的提示性记忆消息引导 agent；
  `neuron_memory` 工具提供 search/recent/delete/clear。

`tests/test_memory_integration.py` 中的测试：

- 新任务收到来自此前已完成任务的提示；
- 完成态恰好持久化一次；
- 密钥被脱敏，删除/清空会移除记录。

## P0.6 — 优雅的预算耗尽

硬预算取消新请求，Governor 返回 `BUDGET_EXHAUSTED`，插件不再放行零预算请求。Python 停止控制器暴露
已完成结果、未完成部分与状态；插件对该状态有回归测试。流式中断由 sidecar 记录。

## P2 — 真实性能评估

运行：

```bash
DEEPSEEK_API_KEY=... python experiments/real_model_eval.py \
  --tasks 20 --repeats 3 --workers 4 \
  --out experiments/results/real-model-final-20261220
```

产物：

- `experiments/results/real-model-final-20261220/baseline-vs-governor.json`
- `experiments/results/real-model-final-20261220/baseline-vs-governor.md`

设置：20 个任务（10 个简单、10 个复杂），3 次重复，两种条件；模型 `deepseek-chat`；
相同任务文本、工具 schema 与最大轮数。Governor 条件额外要求已验证的 `lookup` 证据并强制预算。
总运行次数：120（60 基线，60 Governor）。

| 条件 | 复杂度 | 运行数 | 正确 | 完成 | 错误停止 | token 中位数（方差） | 延迟 s 中位数（方差） | 工具调用中位数（方差） |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 基线 | 简单 | 30 | 1.000 | 1.000 | 0.000 | 758.5 (3.84) | 0.902 (0.461) | 1.00 (0.00) |
| 基线 | 复杂 | 30 | 1.000 | 1.000 | 0.000 | 897.0 (15.40) | 1.515 (0.709) | 2.00 (0.00) |
| 基线 | 全部 | 60 | 1.000 | 1.000 | 0.000 | 829.5 (4867.71) | 1.001 (0.691) | 1.50 (0.25) |
| Governor | 简单 | 30 | 1.000 | 1.000 | 0.000 | 846.5 (3.84) | 0.907 (0.486) | 1.00 (0.00) |
| Governor | 复杂 | 30 | 1.000 | 1.000 | 0.000 | 985.0 (15.40) | 1.516 (0.455) | 2.00 (0.00) |
| Governor | 全部 | 60 | 1.000 | 1.000 | 0.000 | 917.5 (4867.71) | 1.213 (0.503) | 1.50 (0.25) |

解读：

- 任务被特意设计成可用 lookup 验证；基线也选择调用 `lookup` 工具，因此该基准在这类任务上显示
  Governor **没有正确率提升**。
- Governor 增加了一条可见的系统策略提示并强制执行；token 中位数从 829.5 升至 917.5（约 10.6%），
  延迟中位数从 1.001 s 升至 1.213 s。工具调用、正确率、完成率与错误停止率相同。
- 方差是每个简单/复杂单元 30 次运行的总体方差。逐任务的中位数与方差见 JSON 的 `per_task` 部分。
- 仅当运行结束时没有正确最终答案时 `false_stop` 才为 1；两种条件下这里都是 0。

说明：

- 这是使用真实 DeepSeek API 的 Python Governor 策略循环基准。它不是完整的 DSH Web 托管运行，
  也没有端到端地走 DSH 插件钩子。
- 这批任务比阶段的原始场景更简单；带误导性记忆或不可验证主张的更难基准留待后续。

## 验证

- Python：`python -m unittest discover -s tests -q` → **208 tests passed**。
- 插件：`npm --prefix dsh_plugin test` → **plugin integration tests passed**。
- Fail-closed：`node tests/failclosed.test.mjs` → **fail-closed integration test passed**。
- 真实模型评估：**120/120 runs completed**，退出码 0。

## 未解决问题

1. 工具结果与验证步骤由模型声明；Governor 尚未独立捕获工具输出或从 DSH 转录中重新计算已验证步骤。
2. 真实模型基准是策略循环基准，不是完整 DSH Web 会话。它在 lookup 任务族上没有发现正确率优势。
3. 记忆在 sidecar 进程中默认启用，但插件尚未暴露保留期限或面向用户的记忆数据库位置设置页。
4. 健康监控能检测失败的 ping/进程退出；在没有钩子调用时没有实现后台周期性看门狗。
