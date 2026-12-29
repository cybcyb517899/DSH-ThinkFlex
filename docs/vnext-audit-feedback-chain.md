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
3. **autonomy 持久化闭合（2026-12-29）**：gaps/plans/approvals/results/evaluations/预算已消耗计数/audit 入记忆同库新表 `autonomy_state`/`autonomy_audit`，状态变更即写穿，sidecar 默认接线（silent 同样生效，不靠模型调工具），启动恢复未完成 plan；损坏行跳过、库打不开回退内存并在 status 暴露 `persistence_error`。预算上限取配置、已消耗取盘上，重启不能回满硬预算。304 Python（新增 7 个持久化测试：跨实例/跨进程恢复、损坏不崩、并发写不丢、sidecar 默认接线）+ JS 集成 + fail-closed 全过。
4. **证据独立性宿主派生（2026-12-29）**：模型面工具 schema 移除 `independent`/`independence` 字段；sidecar 对 evidence/credibility/hypothesis/counterexample/case 候选一律用 `derive_independence` 派生——依据只有宿主记录的真实工具派发（证据点名该工具最强）、本地产物 provenance、外部 web 来源；`model_claim` 永不独立。模型自报只记为 `declared_independent`（未验证声明）；无依据的 `independent_verification` 标签降级为 tool_result/model_claim，`verified` 状态降级为 unverified；confidence 的 independent_verified 要求 independent 为真，不再只看 kind/status。内部 Python API 仍是宿主可信面（宿主构造可显式 independent=True），但所有默认值翻为 False，旧快照/旧调用不崩。边界：provenance 派生是启发式，挡裸自证，不证明产物真实存在；direct/reproducible 仍为声明字段。317 Python（新增 13 个独立性测试）+ JS 集成（顺带修复测试隔离：autonomy 预算持久化后 JS 测试改用临时 HOME）+ fail-closed 全过。

5. **实验子进程隔离（2026-12-29）**：新增 `autonomy/isolation.py`——command 规格走 `Popen`（payload JSON stdin / 结果 JSON stdout），callable 走 fork 子进程（闭包兼容），内置 probe 改 command 优先、callable 兜底。子进程隔离临时工作目录（兼 HOME/TMPDIR）、环境变量白名单清理（不带密钥）、CPU/文件大小/fd rlimit、硬超时杀进程组、输出双端大小上限；`sys.addaudithook` 写守卫拦截沙箱外写/删/改名、子进程派生与网络连接（规格显式 `allow_network` 除外），拦截尝试记录进结果 `write_attempts` 与 audit。`read_only` 降为宿主声明，`read_only_verified` 由宿主按实际隔离派生（子进程+写守卫生效才为真）；子进程不可用（无 fork/无法 spawn/宿主禁用）默认 fail-safe 记录失败不执行，宿主显式 opt-in 才降级同进程且标记 `isolation="none"`、未验证，status 暴露 `experiment_isolation`。边界明说：这是进程隔离+audit hook，不是 OS 沙箱——原生代码可绕 hook、沙箱外读不拦、无内存 rlimit。旧规格（位置 runner）与旧结果记录兼容。331 Python（新增 14 个隔离测试：超时终止、崩溃不拖主进程、写隔离外被拦且记录、输出截断、env 清理、fail-safe 与 opt-in 标记、旧格式）+ JS 集成 + fail-closed 全过。

6. **自动反思触发（2026-12-29）**：新增 `autonomy/reflection.py`——触发只读已有信号（stop_reason 失败/预算中止/无进展、tool_failed、安全违规、证据冲突、低置信且高投入、风险/爆炸放电、重复调用/重试、未验证即完成、记忆召回近邻接近/差一点注入），不发明新信号，干净便宜任务零触发。异常在 complete/decide/tool_failed 边界入队，队列与候选条目、日 token 账本落 autonomy 同库新 kind（`reflection`/`reflection_entry`/`reflection_budget`），跨重启恢复；下个任务 start 边界处理（§17 规矩：无后台进程、WATCH 零常驻），silent 默认生效、不靠模型调工具，JS 以「未验证候选」标注注入（`autoReflection` 可关，关时 sidecar 不消费队列）。预算三重上限：每边界至多 2 条、每边界 300 估算 token、每日 1200 估算 token（账本持久化，重启不回满，耗尽队列留待处理不借支）；同指纹 pending 去重、处理后 24h 冷却。反思产物是候选意见（错误归因+方法修正候选，`verified=False`/`independent=False`），不写记忆为事实、不计独立证据。边界明说：反思是确定性模板归因、无模型调用，质量上限在此；token 为字符估算非真实计费。344 Python（新增 13 个反思测试：触发命中/不命中、跨重启、预算耗尽停、去重冷却、旧库兼容、损坏行、sidecar 全链）+ JS 集成 + fail-closed 全过。

**审计清单至此全清**（P0×2、P1×2、P2 全部落地；真实 DSH harness 验证与真实模型 A–H 复测仍是独立未清项，不在本清单内）。

## 建议顺序

1. turn-stopping 自动 complete+persist（记忆链闭合）✅
2. 验证状态自动派生（风险/decide 链闭合）✅
3. autonomy SQLite 持久化 ✅
4. independent 宿主派生 ✅
5. 实验子进程隔离 ✅
6. 反思触发器 ✅
