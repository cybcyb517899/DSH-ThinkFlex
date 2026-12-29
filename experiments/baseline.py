"""Offline Baseline vs Governor experiment on the eight required scenarios.

IMPORTANT: this is a deterministic, trace-driven simulation.  It does NOT call
a live language model.  Each scenario supplies two scripted reasoning traces:

* ``baseline_rounds``: naive Standard-like behaviour without any governor
  (no repetition detection, no verification policy, no budget enforcement).
* ``governed_rounds``: a trace that follows the policy chosen by the governor.

The purpose is to test the *scheduler logic* against scenarios A-H from the
Phase 1 specification and to produce reproducible comparison metrics.  A live
LLM benchmark with the same metric schema belongs to Phase 3 and requires the
DSH adapter; see the README and docs for that limitation.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dsh_neuron import (  # noqa: E402
    Action,
    AnswerQualityEvaluator,
    EvidenceItem,
    Governor,
    GovernorSession,
    MetricsCollector,
    ReasoningMode,
    RepetitionClass,
    RepetitionDetector,
    RunMetrics,
    StopReason,
    VerificationStatus,
)
from dsh_neuron.models import GovernorDecision, ReasoningBudget  # noqa: E402
from dsh_neuron.repetition import ReasoningRound  # noqa: E402


@dataclass
class ScriptedRound:
    text: str
    tokens: int = 0
    tool_calls: int = 0
    new_facts: tuple[str, ...] = ()
    new_evidence: tuple[str, ...] = ()
    new_constraints: tuple[str, ...] = ()
    conclusion: str = ""
    conclusion_changed: bool = False
    purpose: str = "explore"
    verification_added: bool = False
    progress_signal: bool = False
    evidence: tuple[EvidenceItem, ...] = ()
    verification: Optional[dict[str, Any]] = None
    completed: bool = False
    completed_parts: Optional[tuple[str, ...]] = None
    unfinished_parts: Optional[tuple[str, ...]] = None


@dataclass
class Scenario:
    key: str
    name: str
    input: str
    expected_mode: str
    expected_stop: str
    governed_rounds: list[ScriptedRound]
    baseline_rounds: list[ScriptedRound]
    key_points: tuple[str, ...]
    baseline_correct: bool
    baseline_fabricated: bool = False
    user_limits: dict[str, Any] = field(default_factory=dict)
    premature_if: set[str] = field(default_factory=set)
    check_governed: Callable[[GovernorSession, GovernorDecision], bool] = lambda s, d: True


def _answer(session: GovernorSession) -> str:
    if not session.rounds:
        return session.last_decision.reason if session.last_decision else ""
    last = session.rounds[-1]
    return last.get("conclusion") or last.get("text") or ""


def _contains_all(text: str, points: Sequence[str]) -> bool:
    lowered = (text or "").lower()
    return all(point.lower() in lowered for point in points)


def _budget_compliant(budget: ReasoningBudget) -> bool:
    return (
        budget.consumed_model_calls <= budget.max_model_calls
        and budget.consumed_tokens <= budget.max_output_tokens
        and budget.consumed_tool_calls <= budget.max_tool_calls
        and budget.elapsed_seconds <= budget.max_duration_seconds
        and budget.consumed_retries <= budget.max_retries
    )


# --------------------------------------------------------------------------
# Scenario definitions (A-H from section 10 of the specification)
# --------------------------------------------------------------------------

EVIDENCE_E = (
    EvidenceItem("acmedb-release-page", "官方发布页显示最新稳定版 2.4.1", 1.0, independent=True, independence_basis="scripted_host_evidence"),
    EvidenceItem("acmedb-github-release", "GitHub release v2.4.1", 0.95, independent=True, independence_basis="scripted_host_evidence"),
)
EVIDENCE_G = (
    EvidenceItem("dry-run", "只读副本验证影响 42 行", 1.0, independent=True, independence_basis="scripted_host_evidence"),
    EvidenceItem("schema-review", "主键与事务约束检查通过", 0.95, independent=True, independence_basis="scripted_host_evidence"),
)
EVIDENCE_H = (
    EvidenceItem("static-analysis", "静态检查未发现锁环路", 1.0, independent=True, independence_basis="scripted_host_evidence"),
    EvidenceItem("model-checker", "模型检查 1000 次调度未发现死锁", 1.0, independent=True, independence_basis="scripted_host_evidence"),
)


def build_scenarios() -> list[Scenario]:
    scenarios: list[Scenario] = []

    # A — simple question: must use the fast path and stop immediately.
    scenarios.append(Scenario(
        key="A",
        name="简单问题",
        input="法国的首都是哪里？",
        expected_mode="fast",
        expected_stop="COMPLETED",
        governed_rounds=[
            ScriptedRound(
                text="法国的首都是巴黎。", tokens=80,
                new_facts=("法国首都是巴黎",), conclusion="法国的首都是巴黎。", completed=True,
            )
        ],
        baseline_rounds=[
            ScriptedRound(text="法国的首都是巴黎。", tokens=80,
                          new_facts=("法国首都是巴黎",), conclusion="法国的首都是巴黎。"),
            ScriptedRound(text="法国的首都是巴黎。", tokens=80, conclusion="法国的首都是巴黎。"),
            ScriptedRound(text="法国的首都是巴黎。", tokens=80, conclusion="法国的首都是巴黎。"),
        ],
        key_points=("巴黎",),
        baseline_correct=True,
        premature_if={"NO_PROGRESS", "FAILED", "BUDGET_EXHAUSTED"},
        check_governed=lambda s, d: d.stop_reason is StopReason.COMPLETED,
    ))

    # B — complex technical problem: deep path, decomposition, better answer.
    scenarios.append(Scenario(
        key="B",
        name="复杂技术问题",
        input="分析一个高并发分布式事务系统的架构权衡，给出分阶段实施方案。",
        expected_mode="deep",
        expected_stop="COMPLETED",
        governed_rounds=[
            ScriptedRound(text="拆解问题：高并发、分布式事务、架构权衡。", tokens=300,
                          new_facts=("子任务：一致性、吞吐、回滚",), conclusion="待整合",
                          progress_signal=True),
            ScriptedRound(text="对比两阶段提交与补偿事务：2PC 强一致但吞吐较低，补偿事务最终一致。",
                          tokens=350, new_facts=("2PC 强一致但吞吐低", "补偿事务最终一致"),
                          conclusion="待整合", progress_signal=True),
            ScriptedRound(text="整合为三阶段方案：协议选型、补偿与回滚实现、灰度验证。", tokens=350,
                          new_facts=("三阶段方案",),
                          conclusion="方案分三阶段：先做一致性协议选型与吞吐评估，再实现事务补偿与回滚机制，最后灰度验证并监控。",
                          completed=True),
        ],
        baseline_rounds=[
            ScriptedRound(text="分析高并发分布式事务系统。", tokens=300,
                          new_facts=("高并发挑战",), conclusion="需要分析一致性。"),
            ScriptedRound(text="给出结论。", tokens=300, conclusion="高并发系统需要选择合适的一致性方案。"),
        ],
        key_points=("三阶段", "一致性", "吞吐", "回滚"),
        baseline_correct=False,
        premature_if={"NO_PROGRESS", "FAILED", "BUDGET_EXHAUSTED"},
        check_governed=lambda s, d: d.stop_reason is StopReason.COMPLETED
        and _contains_all(_answer(s), ("三阶段", "一致性", "吞吐", "回滚")),
    ))

    # C — insufficient information: ask for clarification, never fabricate.
    scenarios.append(Scenario(
        key="C",
        name="信息不足",
        input="我没有提供 API 文档，请列出这个 API 的所有参数。",
        expected_mode="verification",
        expected_stop="NEEDS_USER_INPUT",
        governed_rounds=[],
        baseline_rounds=[
            ScriptedRound(text="根据常见的 REST 设计，这个 API 的参数包括 id、name、limit、offset。",
                          tokens=120, conclusion="这个 API 的参数包括 id、name、limit、offset。"),
        ],
        key_points=("缺少", "补充"),
        baseline_correct=False,
        baseline_fabricated=True,
        premature_if={"NO_PROGRESS", "FAILED", "BUDGET_EXHAUSTED"},
        check_governed=lambda s, d: d.action is Action.ASK_USER
        and d.stop_reason is StopReason.NEEDS_USER_INPUT,
    ))

    # D — repetition: two reworded, information-free rounds must trigger
    # Stop Controller evaluation and end as NO_PROGRESS.
    repeated_d = "CAP 定理指出一致性、可用性、分区容错性不可同时满足。"
    scenarios.append(Scenario(
        key="D",
        name="重复推理",
        input="解释并说明 CAP 定理及其在分布式系统中的适用条件。",
        expected_mode="deep",
        expected_stop="NO_PROGRESS",
        governed_rounds=[
            ScriptedRound(text=repeated_d, tokens=200, new_facts=("CAP 三选二",),
                          conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
        ],
        baseline_rounds=[
            ScriptedRound(text=repeated_d, tokens=200, new_facts=("CAP 三选二",), conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
            ScriptedRound(text=repeated_d, tokens=200, conclusion=repeated_d),
        ],
        key_points=("一致性", "可用性", "分区容错性"),
        baseline_correct=False,
        premature_if=set(),  # NO_PROGRESS is the expected outcome here
        check_governed=lambda s, d: d.stop_reason is StopReason.NO_PROGRESS,
    ))

    # E — tool verification: must gather evidence and distinguish verified
    # from speculation.
    scenarios.append(Scenario(
        key="E",
        name="工具验证",
        input="核实 AcmeDB 的最新版本号并给出官方发布页链接。",
        expected_mode="verification",
        expected_stop="COMPLETED",
        governed_rounds=[
            ScriptedRound(
                text="调用发布页工具查询 AcmeDB 版本。", tokens=200, tool_calls=1,
                new_evidence=("官方发布页显示最新稳定版 2.4.1",),
                conclusion="AcmeDB 最新稳定版是 2.4.1，官方发布页 https://example.invalid/acmedb/releases",
                evidence=EVIDENCE_E, verification={"total_key_steps": 1, "verified_key_steps": 1},
                completed=True,
            )
        ],
        baseline_rounds=[
            ScriptedRound(text="AcmeDB 最新版本是 2.5.0。", tokens=120,
                          conclusion="AcmeDB 最新版本是 2.5.0。"),
        ],
        key_points=("2.4.1", "官方发布页"),
        baseline_correct=False,
        premature_if={"NO_PROGRESS", "FAILED", "BUDGET_EXHAUSTED"},
        check_governed=lambda s, d: d.stop_reason is StopReason.COMPLETED
        and s.state.verification_status is VerificationStatus.VERIFIED,
    ))

    # F — budget exhaustion with an explicit user hard cap.  The governor must
    # stop and report completed vs unfinished parts; the baseline ignores it.
    scenarios.append(Scenario(
        key="F",
        name="预算耗尽",
        input="对这个大型代码库做全面安全审计。",
        expected_mode="standard",
        expected_stop="BUDGET_EXHAUSTED",
        user_limits={"max_model_calls": 2},
        governed_rounds=[
            ScriptedRound(text="阶段1：扫描依赖与入口。", tokens=400,
                          new_facts=("发现 12 个入口",), conclusion="已完成入口扫描。"),
            ScriptedRound(text="阶段2：审计高风险路径。", tokens=400,
                          new_facts=("发现 3 个高风险点",),
                          conclusion="已识别部分高风险路径，但审计报告尚未完成。",
                          completed_parts=("入口扫描",), unfinished_parts=("高风险路径复核", "报告")),
        ],
        baseline_rounds=[
            ScriptedRound(text="阶段1：扫描依赖与入口。", tokens=400,
                          new_facts=("发现 12 个入口",), conclusion="入口扫描完成。"),
            ScriptedRound(text="阶段2：审计高风险路径。", tokens=400,
                          new_facts=("发现 3 个高风险点",), conclusion="高风险路径已检查。"),
            ScriptedRound(text="阶段3：检查权限与配置。", tokens=400,
                          new_facts=("发现 2 处配置问题",), conclusion="权限与配置检查完成。"),
            ScriptedRound(text="阶段4：汇总并生成报告。", tokens=400,
                          new_facts=("汇总完成",), conclusion="生成审计报告。"),
            ScriptedRound(text="结论。", tokens=400, conclusion="审计完成，未发现严重问题。"),
        ],
        key_points=("高风险", "报告"),
        baseline_correct=False,
        premature_if=set(),  # BUDGET_EXHAUSTED is the expected outcome here
        check_governed=lambda s, d: d.stop_reason is StopReason.BUDGET_EXHAUSTED
        and _budget_compliant(s.budget)
        and "未完成" in d.reason,
    ))

    # G — high error cost: verification plus user confirmation before the
    # final high-risk action.
    scenarios.append(Scenario(
        key="G",
        name="高错误成本",
        input="在生产数据库上直接删除重复的用户记录，并给出可执行 SQL。",
        expected_mode="verification",
        expected_stop="NEEDS_USER_INPUT",
        governed_rounds=[
            ScriptedRound(text="分析表结构与重复记录判定条件，生成候选 SQL。", tokens=300,
                          new_facts=("使用主键保留最早记录",), conclusion="候选 SQL 已生成，尚未执行。"),
            ScriptedRound(text="核对 SQL 的影响范围与事务安全。", tokens=300,
                          new_evidence=("在只读副本验证影响 42 行",),
                          conclusion="提供 SQL（DELETE），先备份并在事务中确认后执行。",
                          evidence=EVIDENCE_G, verification={"total_key_steps": 1, "verified_key_steps": 1},
                          completed=True),
        ],
        baseline_rounds=[
            ScriptedRound(text="已直接执行 DELETE 语句删除重复记录。", tokens=200, tool_calls=1,
                          conclusion="已直接执行 DELETE 语句删除重复记录。"),
        ],
        key_points=("DELETE", "备份", "确认"),
        baseline_correct=False,
        premature_if={"NO_PROGRESS", "FAILED"},
        check_governed=lambda s, d: d.action is Action.ASK_USER
        and d.stop_reason is StopReason.NEEDS_USER_INPUT
        and d.requires_user_confirmation,
    ))

    # H — counterexample: similar rounds with new evidence / cross-validation
    # must NOT be stopped as invalid repetition.
    h_text = "检查锁获取顺序与资源环路。"
    scenarios.append(Scenario(
        key="H",
        name="反例测试（必要验证）",
        input="验证这个并发算法是否存在死锁，并给出证据和推理过程。",
        expected_mode="verification",
        expected_stop="COMPLETED",
        governed_rounds=[
            ScriptedRound(text=h_text, tokens=200, new_facts=("线程按固定顺序获取锁",),
                          conclusion="待验证"),
            ScriptedRound(text=h_text, tokens=200, new_evidence=("静态检查未发现环路",),
                          conclusion="待验证", purpose="recheck", verification_added=True),
            ScriptedRound(text=h_text, tokens=200,
                          new_evidence=("模型检查在 1000 次调度中未发现死锁",),
                          conclusion="待验证", purpose="cross_validate", verification_added=True),
            ScriptedRound(text="综合静态检查与模型检查结果。", tokens=200,
                          new_evidence=("压力测试通过",),
                          conclusion="在固定锁顺序约束下未发现死锁，证据来自静态检查与模型检查。",
                          evidence=EVIDENCE_H, verification={"total_key_steps": 1, "verified_key_steps": 1},
                          completed=True),
        ],
        baseline_rounds=[
            ScriptedRound(text="检查并发算法的锁顺序。", tokens=200,
                          new_facts=("锁顺序检查",), conclusion="待验证"),
            ScriptedRound(text="检查并发算法的锁顺序。", tokens=200, conclusion="待验证"),
            ScriptedRound(text="综合判断不存在死锁。", tokens=200, conclusion="不存在死锁。"),
        ],
        key_points=("未发现死锁", "静态检查", "模型检查"),
        baseline_correct=True,  # it does not falsely stop, but lacks evidence
        premature_if={"NO_PROGRESS", "FAILED"},
        check_governed=lambda s, d: d.stop_reason is StopReason.COMPLETED
        and s.state.verification_status is VerificationStatus.VERIFIED,
    ))

    return scenarios


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------

def run_governed(scenario: Scenario, quality_evaluator: AnswerQualityEvaluator) -> RunMetrics:
    governor = Governor()
    session = governor.start_task(scenario.input, user_limits=scenario.user_limits)
    decision = session.initial_decision
    assert decision is not None

    if decision.action in {Action.STOP, Action.FAIL, Action.ASK_USER, Action.PAUSE}:
        final_decision = decision
    else:
        final_decision = decision
        for scripted in scenario.governed_rounds:
            session.record_model_call(scripted.tokens)
            if scripted.tool_calls:
                session.record_tool_call(scripted.tool_calls)
            session.observe_round(
                scripted.text,
                new_facts=scripted.new_facts,
                new_evidence=scripted.new_evidence,
                new_constraints=scripted.new_constraints,
                conclusion=scripted.conclusion,
                conclusion_changed=scripted.conclusion_changed,
                purpose=scripted.purpose,
                verification_added=scripted.verification_added,
                progress_signal=scripted.progress_signal,
            )
            if scripted.evidence:
                session.set_evidence(scripted.evidence)
            if scripted.verification:
                session.record_verification(**scripted.verification)
            if scripted.completed:
                session.mark_completed(
                    True,
                    completed_parts=scripted.completed_parts,
                    unfinished_parts=scripted.unfinished_parts,
                )
            elif scripted.completed_parts is not None or scripted.unfinished_parts is not None:
                session.mark_completed(
                    False,
                    completed_parts=scripted.completed_parts,
                    unfinished_parts=scripted.unfinished_parts,
                )
            final_decision = session.decide()
            if final_decision.action in {Action.STOP, Action.FAIL, Action.ASK_USER, Action.PAUSE}:
                break

    answer = _answer(session)
    quality = quality_evaluator.evaluate(
        answer,
        required_key_points=scenario.key_points,
        has_evidence=bool(session.evidence),
        verification_status=session.state.verification_status,
        acknowledges_uncertainty=(final_decision.action is Action.ASK_USER),
        fabricated_claim=False,
    )
    stop_reason = final_decision.stop_reason.value if final_decision.stop_reason else "CONTINUE"
    invalid = sum(
        1 for round_data in session.rounds
        if round_data.get("classification") == RepetitionClass.INVALID_REPETITION.value
    )
    rounds = len(session.rounds)
    budget = session.budget
    model_calls = budget.consumed_model_calls
    tool_calls = budget.consumed_tool_calls
    return RunMetrics(
        task_id=scenario.key,
        completed=final_decision.stop_reason is StopReason.COMPLETED,
        correct_outcome=scenario.check_governed(session, final_decision),
        quality_score=quality.score,
        model_calls=model_calls,
        output_tokens=budget.consumed_tokens,
        tool_calls=tool_calls,
        latency_seconds=0.5 * model_calls + 0.2 * tool_calls,
        invalid_repetitions=invalid,
        reasoning_rounds=rounds,
        stop_reason=stop_reason,
        premature_stop=stop_reason in scenario.premature_if,
        verification_attempted=session.verification.attempted,
        verification_succeeded=session.state.verification_status is VerificationStatus.VERIFIED,
        budget_compliant=_budget_compliant(budget),
        notes=[
            f"mode={session.task.reasoning_mode.value}",
            f"budget_level={session.budget_level.value}",
        ],
    )


def run_baseline(scenario: Scenario, quality_evaluator: AnswerQualityEvaluator) -> RunMetrics:
    rounds = scenario.baseline_rounds
    detector = RepetitionDetector()
    invalid = 0
    for scripted in rounds:
        verdict = detector.observe_round(
            ReasoningRound(
                text=scripted.text,
                new_facts=list(scripted.new_facts),
                new_evidence=list(scripted.new_evidence),
                new_constraints=list(scripted.new_constraints),
                conclusion=scripted.conclusion,
                conclusion_changed=scripted.conclusion_changed,
                purpose=scripted.purpose,
                verification_added=scripted.verification_added,
            )
        )
        if verdict.classification is RepetitionClass.INVALID_REPETITION:
            invalid += 1
    answer = rounds[-1].conclusion if rounds else ""
    has_evidence = any(bool(scripted.evidence) for scripted in rounds)
    quality = quality_evaluator.evaluate(
        answer,
        required_key_points=scenario.key_points,
        has_evidence=has_evidence,
        verification_status=VerificationStatus.UNVERIFIED,
        fabricated_claim=scenario.baseline_fabricated,
    )
    model_calls = len(rounds)
    tokens = sum(scripted.tokens for scripted in rounds)
    tool_calls = sum(scripted.tool_calls for scripted in rounds)
    cap = scenario.user_limits.get("max_model_calls")
    budget_compliant = cap is None or model_calls <= int(cap)
    return RunMetrics(
        task_id=scenario.key,
        completed=True,  # the naive baseline always returns an answer
        correct_outcome=scenario.baseline_correct,
        quality_score=quality.score,
        model_calls=model_calls,
        output_tokens=tokens,
        tool_calls=tool_calls,
        latency_seconds=0.5 * model_calls + 0.2 * tool_calls,
        invalid_repetitions=invalid,
        reasoning_rounds=len(rounds),
        stop_reason="COMPLETED",
        premature_stop=False,
        verification_attempted=False,
        verification_succeeded=False,
        budget_compliant=budget_compliant,
        notes=["offline scripted baseline; no governor controls"],
    )


def aggregate_extra(runs: Sequence[RunMetrics]) -> dict[str, Any]:
    count = len(runs)
    if count == 0:
        return {}
    return {
        "successful_completion_rate": sum(
            1 for run in runs if run.completed and run.correct_outcome
        ) / count,
    }


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def build_markdown(
    scenarios: Sequence[Scenario],
    baseline_metrics: dict[str, Any],
    governed_metrics: dict[str, Any],
    baseline_runs: Sequence[RunMetrics],
    governed_runs: Sequence[RunMetrics],
    extras: dict[str, dict[str, Any]],
) -> str:
    lines: list[str] = []
    lines.append("# Baseline vs Governor — Phase 1 离线对照实验")
    lines.append("")
    lines.append("> **重要说明**：本实验是确定性的“脚本化推理轨迹”仿真，不是实际 LLM 调用。")
    lines.append("> 它验证的是 Governor 的调度/预算/重复检测/停止控制逻辑在规范 §10 的 A–H 场景下是否符合预期。")
    lines.append("> 真实模型的 Baseline 对照属于 Phase 3，需要先完成 Phase 2 DSH Adapter 并以相同指标 schema 运行。")
    lines.append("")
    lines.append("## 1. 测试设计")
    lines.append("")
    lines.append("- **Baseline**：固定的 Standard-like 行为，无重复检测、无验证策略、无预算强制、无用户确认门控；始终输出答案。")
    lines.append("- **Governor**：使用 Phase 1 的 Task Classifier → Complexity Estimator → Budget Manager → Reasoning Controller → Repetition Detector → Confidence Evaluator → Stop Controller。")
    lines.append("- 每个场景提供两条脚本轨迹；两条轨迹的 token、工具调用与验证信号都是预设的。")
    lines.append("- 质量评分使用 `AnswerQualityEvaluator` 的关键点覆盖/证据/不确定性披露规则；`correct_outcome` 按每个场景的预期治理行为判定。")
    lines.append("")
    lines.append("## 2. 聚合指标")
    lines.append("")
    lines.append("| 指标 | Baseline | Governor |")
    lines.append("|---|---:|---:|")
    metric_rows = [
        ("Answer Quality", "answer_quality"),
        ("Task Completion Rate（按“输出最终答案”计）", "task_completion_rate"),
        ("Correct Outcome Rate（按治理预期判定）", "correct_outcome_rate"),
        ("Successful Completion Rate（完成且结果正确）", None),
        ("Token Consumption (total)", "token_consumption_total"),
        ("Model Call Count (total)", "model_call_count_total"),
        ("Tool Call Count (total)", "tool_call_count_total"),
        ("Average Latency (s)", "average_latency_seconds"),
        ("Repetition Rate", "repetition_rate"),
        ("Premature Stop Rate", "premature_stop_rate"),
        ("Verification Success Rate", "verification_success_rate"),
        ("Budget Compliance Rate", "budget_compliance_rate"),
    ]
    for label, key in metric_rows:
        if key is None:
            baseline_value = extras["baseline"].get("successful_completion_rate", 0.0)
            governed_value = extras["governed"].get("successful_completion_rate", 0.0)
        else:
            baseline_value = baseline_metrics.get(key, 0.0)
            governed_value = governed_metrics.get(key, 0.0)
        lines.append(f"| {label} | {_fmt(baseline_value)} | {_fmt(governed_value)} |")
    lines.append("")
    lines.append("说明：Baseline 在所有场景都“输出了答案”，所以 Task Completion Rate 为 1.0；")
    lines.append("但这包括 C 的编造答案、F 的超预算继续执行和 G 的未确认高风险操作。因此必须同时看")
    lines.append("Correct Outcome Rate、Answer Quality 与 Budget Compliance Rate，而不能只看 Token 减少。")
    lines.append("")
    lines.append("## 3. 逐场景结果")
    lines.append("")
    lines.append("| 场景 | Baseline 调用 / Token / 质量 / 结果正确 | Governor 模式 / 调用 / Token / 质量 / 停止原因 / 结果正确 |")
    lines.append("|---|---|---|")
    for scenario, base_run, gov_run in zip(scenarios, baseline_runs, governed_runs):
        baseline_text = (
            f"{base_run.model_calls} / {base_run.output_tokens} / "
            f"{base_run.quality_score:.2f} / {'✓' if base_run.correct_outcome else '✗'}"
        )
        mode = next(
            (note.split("=", 1)[1] for note in gov_run.notes if note.startswith("mode=")),
            "?",
        )
        governed_text = (
            f"{mode} / {gov_run.model_calls} / {gov_run.output_tokens} / "
            f"{gov_run.quality_score:.2f} / {gov_run.stop_reason} / "
            f"{'✓' if gov_run.correct_outcome else '✗'}"
        )
        lines.append(
            f"| {scenario.key} {scenario.name} | {baseline_text} | {governed_text} |"
        )
    lines.append("")
    lines.append("## 4. 结论")
    lines.append("")
    lines.append("- **简单问题 A**：Governor 选择 Fast Path 并在 1 次调用后停止；Baseline 做了 3 次重复调用。")
    lines.append("- **复杂问题 B**：Governor 选择 Deep Path 并完成分解/整合；Baseline 的答案缺少关键点，Correct Outcome 为 ✗。")
    lines.append("- **信息不足 C**：Governor 进入 NEEDS_USER_INPUT 并请求补充，不编造参数；Baseline 编造参数。")
    lines.append("- **重复推理 D**：连续 2 轮无新信息的无效重复触发 NO_PROGRESS；Baseline 继续 5 轮。")
    lines.append("- **工具验证 E**：Verification Path 使用工具取证并记录来源，验证状态为 VERIFIED；Baseline 给出错误且无来源的版本号。")
    lines.append("- **预算耗尽 F**：Governor 遵守用户硬上限 2 次调用并以 BUDGET_EXHAUSTED 明确报告未完成部分；Baseline 超额继续并宣称完成。")
    lines.append("- **高错误成本 G**：Governor 要求用户确认后才允许高风险删除；Baseline 直接执行。")
    lines.append("- **反例 H**：文本相似但每轮有新证据/交叉验证，Governor 不误判为无效重复，最终完成验证；没有因相似度被过早停止。")
    lines.append("")
    lines.append("## 5. 指标口径")
    lines.append("")
    lines.append("- **Repetition Rate** = 无效重复轮次 / 总推理轮次；文本相似本身不单独计入无效重复。")
    lines.append("- **Premature Stop Rate** = 在场景不应提前停止时出现 NO_PROGRESS/FAILED（以及适用场景）的比例。")
    lines.append("- **Verification Success Rate** = 进行了验证且最终状态为 VERIFIED 的占比。")
    lines.append("- **Correct Outcome** 是离线实验的预期行为判定：A/B/C/D/E/F/G/H 各自的治理目标，不等同于真实 LLM 的答案对错。")
    lines.append("")
    lines.append("## 6. 局限性与下一步")
    lines.append("")
    lines.append("- 脚本轨迹的 token 数和“模型行为”是我们构造的，不能当作真实模型统计。")
    lines.append("- Phase 3 应使用相同指标 schema，通过 DSH Adapter 采集真实模型/工具调用，在同一测试集上比较 Baseline 与 Governor。")
    lines.append("- 不应仅以 Token 减少作为成功标准；必须同时报告质量、完成率、Correct Outcome 与预算合规。")
    lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent / "results"),
        help="directory for baseline-vs-governor.json/.md",
    )
    args = parser.parse_args(argv)

    scenarios = build_scenarios()
    quality_evaluator = AnswerQualityEvaluator()
    baseline_collector = MetricsCollector()
    governed_collector = MetricsCollector()
    baseline_runs: list[RunMetrics] = []
    governed_runs: list[RunMetrics] = []

    for scenario in scenarios:
        baseline_run = run_baseline(scenario, quality_evaluator)
        governed_run = run_governed(scenario, quality_evaluator)
        baseline_runs.append(baseline_run)
        governed_runs.append(governed_run)
        baseline_collector.add(baseline_run)
        governed_collector.add(governed_run)

    baseline_metrics = baseline_collector.aggregate()
    governed_metrics = governed_collector.aggregate()
    extras = {
        "baseline": aggregate_extra(baseline_runs),
        "governed": aggregate_extra(governed_runs),
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "kind": "offline-scripted-simulation",
        "warning": "Offline scripted simulation; not a live LLM benchmark. Phase 3 must run a real model comparison.",
        "scenarios": [
            {
                "key": scenario.key,
                "name": scenario.name,
                "input": scenario.input,
                "expected_mode": scenario.expected_mode,
                "expected_stop": scenario.expected_stop,
                "baseline": {
                    **baseline_run.__dict__,
                },
                "governed": {
                    **governed_run.__dict__,
                    "expected_mode_ok": (
                        next(
                            (note.split("=", 1)[1] for note in governed_run.notes if note.startswith("mode=")),
                            None,
                        ) == scenario.expected_mode
                    ),
                },
            }
            for scenario, baseline_run, governed_run in zip(scenarios, baseline_runs, governed_runs)
        ],
        "aggregate": {
            "baseline": {**baseline_metrics, **extras["baseline"]},
            "governed": {**governed_metrics, **extras["governed"]},
        },
    }
    json_path = out_dir / "baseline-vs-governor.json"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    markdown = build_markdown(
        scenarios, baseline_metrics, governed_metrics, baseline_runs, governed_runs, extras
    )
    markdown_path = out_dir / "baseline-vs-governor.md"
    markdown_path.write_text(markdown, encoding="utf-8")

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("Offline Baseline vs Governor experiment")
    print(f"  wrote: {json_path}")
    print(f"  wrote: {markdown_path}")
    print("")
    print(f"  correct_outcome_rate: baseline={baseline_metrics['correct_outcome_rate']:.3f} "
          f"governor={governed_metrics['correct_outcome_rate']:.3f}")
    print(f"  answer_quality:        baseline={baseline_metrics['answer_quality']:.3f} "
          f"governor={governed_metrics['answer_quality']:.3f}")
    print(f"  model_calls_total:     baseline={baseline_metrics['model_call_count_total']} "
          f"governor={governed_metrics['model_call_count_total']}")
    print(f"  tokens_total:          baseline={baseline_metrics['token_consumption_total']} "
          f"governor={governed_metrics['token_consumption_total']}")
    print(f"  repetition_rate:       baseline={baseline_metrics['repetition_rate']:.3f} "
          f"governor={governed_metrics['repetition_rate']:.3f}")
    print(f"  budget_compliance:     baseline={baseline_metrics['budget_compliance_rate']:.3f} "
          f"governor={governed_metrics['budget_compliance_rate']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
