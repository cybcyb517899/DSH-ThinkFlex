# Phase 6 — 自主认知

- 生成时间：`2026-12-20T11:22:52.332827+00:00`
- 任务：带准入开销时，自适应阈值 LIF 门控能否改善资源调度？
- 置信度：`0.45`；证据覆盖：`0.55`
- 审批标志：`True`

## 循环

`knowledge gap -> research plan -> explicit approval -> registered read-only experiment -> self-evaluation`

## 发现的知识缺口

| 类型 | 问题 | 优先级 | 所需证据 |
|---|---|---:|---|
| conflicting_evidence | 哪一主张有依据：Phase 5 的准时率差值在不同工作负载与种子下符号不同。 | 0.95 | baseline 与自适应的准时率；baseline 与自适应的平均流时间 |
| missing_verification | 如何检查这一未验证主张：尚未针对自适应与 baseline 的对比用自我评估重新运行一次聚焦探测。 | 0.85 | baseline 与自适应的准时率；baseline 与自适应的平均流时间 |
| unresolved_question | 带准入开销时，自适应阈值 LIF 准入能否提高准时率？ | 0.75 | baseline 与自适应的准时率；baseline 与自适应的平均流时间 |
| stalled_progress | 什么不同的方法或更窄的问题能产生新信息？ | 0.70 | baseline 与自适应的准时率；baseline 与自适应的平均流时间 |
| unverified_assumption | 什么能证伪该假设：合成工作负载能代表 DSH 调度。 | 0.65 | baseline 与自适应的准时率；baseline 与自适应的平均流时间 |

## 拟议的研究计划

- 计划：`plan-9ad1c299e47b`
- 问题：哪一主张有依据：Phase 5 的准时率差值在不同工作负载与种子下符号不同。
- 假设：至少有一个冲突主张会被独立检查判定为无依据。
- 方法：将冲突主张与独立的只读证据进行比对。
- 建议实验：`phase5_neural_probe`
- 状态：`evaluated`；需要审批：`True`

步骤：

1. 重述缺口以及它可能改变的主张。
2. 运行已注册的只读实验 `phase5_neural_probe` 并记录其目的。
3. 收集原始证据并记录结果。
4. 对结果做自我评估，并决定是更新、修订还是停止。

## 审批门控

- 未获审批的执行尝试：`no recorded approval matches approval_id`
- 审批：`appr-04b74327d5d7`
- 已批准：`True`，批准者 `CLI user (--approve)`
- 原因：为离线演示显式给出的 CLI 审批

## 实验与自我评估

- 实验：`phase5_neural_probe`
- 成功：`True`
- 判定：`supported`
- 目的：哪一主张有依据：Phase 5 的准时率差值在不同工作负载与种子下符号不同。

证据：

- baseline 平均准时率：0.403
- 自适应平均准时率：0.431
- 自适应 - baseline 准时率差值：+0.028
- baseline 平均流时间：22.014
- 自适应平均流时间：30.025
- baseline 完成率：1.000
- 自适应完成率：1.000

- 置信度（前）：`0.45`
- 置信度（后）：`0.6`
- 结果：`supported`
- 下一步动作：`update_belief`
- 理由：实验 'phase5_neural_probe' 返回判定 'supported'，含 7 条证据。

经验：

- 证据支持该假设；更新信念并保留来源。

## 预算与审计

- 预算：`{"max_experiments": 1, "max_tool_calls": 1, "max_tokens": 2000, "max_duration_seconds": 15.0, "consumed_experiments": 1, "consumed_tool_calls": 1, "consumed_tokens": 0, "consumed_duration_seconds": 1.0, "remaining": {"experiments": 0, "tool_calls": 0, "tokens": 2000, "duration_seconds": 14.0}}`
- 审计条目：`5`

| 事件 | 目的 | 结果 |
|---|---|---|
| gap_discovery | 找出可能改变当前结论的知识缺口 | `{"gap_count": 5, "gap_ids": ["gap-29254817e76d", "gap-efbabf0a6e47", "gap-61bc45ebf5c0", "gap-6475fe44b5af", "gap-dd28ab3db7a5"], "kinds": ["conflicting_evidence", "missing_verification", "unresolved_question", "stalled_progress", "unverified_assumption"]}` |
| plan_proposed | 为 gap-29254817e76d 提出研究计划 | `{"plan_id": "plan-9ad1c299e47b", "experiment": "phase5_neural_probe", "requires_approval": true}` |
| approval_recorded | 记录用户/宿主对研究计划的显式决定 | `{"plan_id": "plan-9ad1c299e47b", "approved": true, "approver": "CLI user (--approve)"}` |
| experiment_executed | 哪一主张有依据：Phase 5 的准时率差值在不同工作负载与种子下符号不同。 | `{"experiment_id": "exp-869d739561ce", "name": "phase5_neural_probe", "success": true, "error": null, "evidence_count": 7}` |
| self_evaluation | 按假设对实验进行自我评估 | `{"evaluation_id": "eval-16a9fb63698b", "outcome": "supported", "next_action": "update_belief", "confidence_before": 0.45, "confidence_after": 0.6}` |

## 发现

- 缺口发现、计划提议、审批门控与自我评估都通过
  测试所使用的同一个公共服务 API 运行。
- 不加 `--approve` 时，即使计划指向已注册实验，执行仍会被
  `ApprovalRequired` 阻断。
- 聚焦探测重新运行了 Phase 5 的自适应阈值对比。准时率
  结果与流时间分开报告，以免把小的准时率提升
  误认为整体调度改善。
- 聚焦探测：准时率 0.403 -> 0.431（差值 +0.028）；平均流时间 22.014 -> 30.025。
- 这只对准时率提供了窄幅支持；流时间变差，因此该结果不足以支持生产集成。
- 审批标志是离线演示的手动 CLI 输入；生产使用必须
  从 DSH/用户审批界面取得决定。

## Sidecar 操作

`dsh_neuron.sidecar` 暴露 `autonomy_discover`、`autonomy_plan`、
`autonomy_approve`、`autonomy_execute`、`autonomy_evaluate`、`autonomy_status`
与 `autonomy_experiments`。`autonomy_execute` 需要 `autonomy_approve`
返回的 `approval_id`。DSH 插件注册 `neuron_autonomy_*`
工具；`neuron_autonomy_approve`（审批时）与
`neuron_autonomy_execute` 都走 DSH 原生的用户审批提示。
Python 引擎本身仍没有自我审批路径。

## 安全边界

- 不自主修改源码、权限或配置。
- 注册表只包含显式声明为只读的实验。
- 每次执行都消耗硬预算，且需要已记录的审批。
- 每个自主步骤都在审计轨迹中记录目的、结果与预算状态。
- 审批不由自主引擎自身生成。

## 局限

- 缺口检测与规划是确定性启发式，不是开放式研究。
- 自我评估只使用实验声明的判定与证据。
- 内置探测是小规模合成调度基准，不是真实 DSH 工作负载。
- 宿主必须注册实验；未注册或非只读的实验会被拒绝。

## 复现

```powershell
python experiments\phase6_autonomy.py
python experiments\phase6_autonomy.py --approve
```
