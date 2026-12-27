# 审计：默认配置下反馈链是否闭合（2026-12-27）

> 范围：`4f6e69a` 静态追踪 + 已有集成测试证据；未在真实 DSH harness 启动验证。
> 核心判断成立：瓶颈不是神经元算法复杂度，而是神经元、记忆、证据、自主研究在默认配置（silent）下没有连成持续反馈链。

## 神经元信号 → 模型调度：哪些真生效，哪些只是评分

真生效（改变模型行为）：
- 重复调用 deny、爆炸放电 deny（5 次冷却）、风险 steer 一次、预算耗尽 deny/cancel、maxTokens 钳制、记忆提示注入（INTERVENE 才注入）。

只评分/只记录（默认不影响模型）：
- `decide` 的 verify/ask_user：`autoSteerVerification/autoSteerConfirmation` 默认 false，turn-stopping 只写日志。
- WATCH 状态：本地累积，无任何模型可见动作（设计如此）。
- 模式分类（fast/standard/deep）：只经预算上限间接生效，不改变提示或工具面。
- 重复推理检测依赖 `neuron_round` 上报，silent 模式下该工具被隐藏，链路断开。

## P0-1 silent 模式核心状态上报：三处断链

1. **记忆写入靠模型自觉**：`persist_memory` 只在 `complete` op 触发；silent 下没有协议要求模型调用 `neuron_complete`，模型不调则任务结论永不进记忆。turn-stopping 不自动收尾。
2. **验证状态永假**：`neuron_evidence/neuron_verify` 在 silent 下隐藏，`verification.attempted` 恒假 → 风险神经元永远按「未验证」判定，decide 的 verify 分支也无从满足。
3. **证据/假设/自主工具全隐藏**：silent 省了 schema token，但认知引擎在默认配置下拿不到证据输入。

修法方向：turn-stopping 自动捕获最终答复并 complete+persist（结论入记忆）；验证状态由真实工具结果自动派生（如成功工具调用计为已验证活动），而不是靠模型上报；或把 `neuron_verify` 放回核心工具集（+~180 token/请求）。

## P0-2 自主认知状态持久化：确实为零

`dsh_neuron/autonomy/` 无任何 sqlite/json 落盘，gaps/plans/approvals/results 全在内存，sidecar 重启即丢。且 silent 下自主工具不可见，默认配置根本不会产生研究过程。修法：autonomy 状态入现有 SQLite（与 memory/task 同库新表），启动时恢复未完成 plan。

## P1-1 证据独立性：模型可自证

`independent` 在 credibility/confidence/hypotheses 中默认 `True`，且由调用方（模型）传入——模型把自己断言标成 independent_verification 即可抬高置信度。修法：模型面工具不接受 independent/kind 自报，独立性由宿主根据来源派生（工具结果/外部检索=独立，模型文本=不独立），默认 False。

## P1-2 实验隔离：只读是自报标签

`ExperimentSpec.read_only` 默认 True，`runner` 是同进程任意 callable，无沙箱、无文件系统只读约束、无超时强制（duration 只是预算记账）。「只读」目前不可验证。修法：子进程执行 + 只读挂载/工作目录隔离 + 硬超时，runner 改为命令规格而非 callable。

## P2 自动反思触发

当前无触发器：autonomy discover 只能手动调用且 silent 下不可见。建议触发点：任务 complete 后（低频、带 token 预算上限）、记忆冲突检出时、风险/爆炸放电后。先做 P0 闭链再谈反思，否则反思没有真实状态可读。

## P0 修复状态（2026-12-27 已落地，未推送）

1. **记忆链闭合**：JS 捕获 `text-delta` 最终答复，turn-stopping 自动 `complete(conclusion=...)` 落盘（`autoPersistMemory` 默认开，steer 续跑时不落）；`final_conclusion` 进快照与结论优先记忆记录。集成测试验证结论可被 `neuron_memory search` 召回。
2. **验证链闭合**：sidecar 在真实工具派发后派生 `verification.attempted=True`（当前调用按先前状态判定，后续调用受益）；风险神经元不再恒按未验证判定。295 Python + JS 集成 + fail-closed 全过。

## 建议顺序

1. turn-stopping 自动 complete+persist（记忆链闭合）
2. 验证状态自动派生（风险/decide 链闭合）
3. autonomy SQLite 持久化
4. independent 宿主派生
5. 实验子进程隔离
6. 反思触发器
