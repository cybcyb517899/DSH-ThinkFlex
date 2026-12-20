"""Rule-based task classifier and heuristic feature extractor.

The classifier deliberately does NOT use raw input length as a complexity
signal.  It inspects task structure: logical operators, dependency chains,
uncertainty/missing-information cues, error cost and verification demands.
Length may only influence a bounded structural term (the number of clauses).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .complexity import ComplexityEstimate, ComplexityEstimator, ComplexityMetrics, clamp01
from .models import ReasoningMode, TaskType


DEFAULT_THRESHOLDS = {
    "verification_need_threshold": 0.60,
    "verification_error_cost_threshold": 0.70,
    "verification_uncertainty_threshold": 0.70,
    "deep_complexity_threshold": 0.60,
    "standard_complexity_threshold": 0.35,
}


@dataclass
class ClassificationResult:
    task_type: TaskType
    metrics: ComplexityMetrics
    complexity: ComplexityEstimate
    uncertainty: float
    error_cost: float
    required_verification: bool
    recommended_reasoning_mode: ReasoningMode
    missing_information: bool = False
    clarification_question: Optional[str] = None
    matched_signals: dict[str, list[str]] = field(default_factory=dict)
    classification_confidence: float = 0.5

    @property
    def estimated_complexity(self) -> float:
        return self.complexity.score


_TASK_PATTERNS: dict[TaskType, list[str]] = {
    TaskType.CODING: [
        r"\bpython\b", r"\bjava\b", r"\bjavascript\b", r"\btypescript\b", r"\bc\+\+\b",
        r"\brust\b", r"\bgolang\b", r"\bsql\b", r"\breact\b", r"\bnode(?:\.js)?\b",
        r"\bcode\b", r"\bfunction\b", r"\bclass\b", r"\bbug\b", r"\bexception\b",
        r"\bstack trace\b", r"\bcompile\b", r"\brefactor\b", r"\bunit test\b",
        r"\bapi\b", r"\bendpoint\b",
        r"代码", r"编程", r"函数", r"报错", r"编译", r"重构", r"单元测试",
        r"接口", r"变量", r"脚本", r"算法实现",
    ],
    TaskType.MATH_CALCULATION: [
        r"计算", r"求解", r"证明", r"推导", r"方程", r"概率", r"积分", r"导数",
        r"矩阵", r"排列组合", r"不等式", r"几何",
        r"\bcalculate\b", r"\bsolve\b", r"\bprove\b", r"\bderive\b",
        r"\bderivation\b", r"\bintegral\b", r"\bderivative\b",
        r"\bprobability\b", r"\bequation\b", r"\bmatrix\b",
    ],
    TaskType.TECHNICAL_ANALYSIS: [
        r"分析", r"为什么", r"原因", r"根因", r"架构", r"性能", r"权衡",
        r"原理", r"机制", r"诊断", r"排查", r"比较", r"对比", r"评估",
        r"算法", r"并发", r"死锁", r"分布式", r"审计",
        r"\banaly[sz]e\b", r"\banalysis\b", r"\bwhy\b", r"\broot cause\b",
        r"\btrade-?off\b", r"\barchitecture\b", r"\bperformance\b",
        r"\bdiagnos(?:e|is)\b", r"\bcompare\b", r"\bbenchmark\b",
    ],
    TaskType.MULTI_STEP_PLANNING: [
        r"计划", r"规划", r"方案", r"路线图", r"步骤", r"阶段",
        r"分步", r"多步", r"拆解", r"实施", r"落地", r"里程碑", r"排期",
        r"\bplan\b", r"\broadmap\b", r"\bstep-?by-?step\b", r"\bmilestones?\b",
        r"\bschedule\b", r"\bimplementation plan\b", r"\bphases?\b",
    ],
    TaskType.RESEARCH: [
        r"研究", r"调研", r"文献", r"综述", r"调查", r"最新", r"现状",
        r"引用", r"来源", r"官方", r"检索", r"搜索", r"查一下",
        r"\bresearch\b", r"\bliterature\b", r"\bsurvey\b", r"\bcite\b",
        r"\bcitation\b", r"\bsources?\b", r"\blatest\b", r"\bcurrent\b",
        r"\bofficial\b", r"\blook up\b",
    ],
    TaskType.INFORMATION_EXTRACTION: [
        r"提取", r"抽取", r"摘要", r"总结", r"列出", r"表单", r"表格",
        r"字段", r"从.{0,12}中", r"整理", r"归纳", r"汇总",
        r"\bextract\b", r"\bsummari[sz]e\b", r"\bsummary\b", r"\blist\b",
        r"\btable\b", r"\bfields?\b", r"\bfrom the .+ above\b",
    ],
    TaskType.HIGH_UNCERTAINTY: [
        r"不确定", r"不清楚", r"模糊", r"歧义", r"未知", r"信息不足",
        r"无法确定", r"需要确认", r"没有提供", r"未提供", r"缺少",
        r"未给出", r"没有给出",
        r"\buncertain\b", r"\bambiguous\b", r"\bunclear\b", r"\bunknown\b",
        r"\bmissing information\b", r"\bnot sure\b", r"\binsufficient\b",
    ],
}

_UNCERTAINTY_PATTERNS = [
    r"不确定", r"不清楚", r"模糊", r"歧义", r"未知", r"信息不足", r"无法确定",
    r"需要确认", r"需要更多信息", r"未说明", r"没有说明", r"不知道",
    r"\buncertain\b", r"\bambiguous\b", r"\bunclear\b", r"\bnot sure\b",
    r"\binsufficient\b", r"\bunknown\b", r"\bassume(?:d|s|ption)?\b",
]

_MISSING_INFO_PATTERNS = [
    r"没有提供", r"未提供", r"缺少", r"缺失", r"未给出", r"没有给出",
    r"未说明", r"没有说明", r"需要我提供", r"信息不足", r"没有上下文",
    r"\bnot provided\b", r"\bwithout providing\b", r"\bmissing (?:information|data|context)\b",
    r"\binsufficient (?:information|data|context)\b",
]

_STRONG_ERROR_COST_PATTERNS = [
    r"生产", r"线上", r"不可逆", r"资金", r"支付", r"转账", r"医疗",
    r"法律", r"合规", r"隐私数据", r"安全漏洞", r"权限配置", r"发布到",
    r"删除全部", r"清空", r"drop table", r"truncate",
    r"\bproduction\b", r"\birreversible\b", r"\bpayment\b", r"\bmedical\b",
    r"\blegal\b", r"\bprivacy\b", r"\bsecurity vulnerability\b",
]

_ACTION_ERROR_COST_PATTERNS = [
    r"删除", r"销毁", r"覆盖", r"回滚", r"迁移", r"发布", r"部署",
    r"写入", r"修改权限", r"执行命令",
    r"\bdelete\b", r"\bdrop\b", r"\bdestroy\b", r"\boverwrite\b",
    r"\brollback\b", r"\bmigrate\b", r"\bdeploy\b", r"\brelease\b",
    r"\bexecute\b",
]

_VERIFICATION_PATTERNS = [
    r"核实", r"验证", r"查证", r"检查", r"测试", r"审计", r"取证",
    r"证据", r"来源", r"官方", r"最新", r"引用", r"交叉验证", r"是否存在",
    r"benchmark", r"基准测试",
    r"\bverify\b", r"\bvalidate\b", r"\bcheck\b", r"\btest\b",
    r"\baudit\b", r"\bevidence\b", r"\bsources?\b", r"\bcite\b",
    r"\breview\b", r"\blatest\b", r"\bofficial\b",
]

_LOGICAL_DEPTH_PATTERNS = [
    r"为什么", r"推导", r"证明", r"分析", r"设计", r"架构", r"权衡",
    r"机制", r"原理", r"求解", r"优化", r"根因", r"对比", r"评估",
    r"\bwhy\b", r"\bderive\b", r"\bprove\b", r"\banaly[sz]e\b",
    r"\bdesign\b", r"\btrade-?off\b", r"\boptimi[sz]e\b",
    r"\barchitecture\b", r"\broot cause\b",
]

_CONDITIONAL_PATTERNS = [
    r"如果", r"假如", r"若", r"在.{0,12}情况下", r"depending on",
    r"\bif\b", r"\bwhen\b", r"\bunless\b", r"\botherwise\b",
]

_SEQUENCE_PATTERNS = [
    r"首先", r"其次", r"然后", r"接着", r"最后", r"之后", r"先.{0,8}再",
    r"第一步", r"第二步", r"分阶段", r"依次",
    r"\bfirst\b", r"\bthen\b", r"\bnext\b", r"\bfinally\b",
    r"\bafter that\b", r"\bstep by step\b",
]

_DEPENDENCY_PATTERNS = [
    r"并", r"并且", r"同时", r"以及", r"分别", r"依赖", r"基于",
    r"\band\b", r"\balso\b", r"\bdepends on\b", r"\bbased on\b", r"\bplus\b",
]

_DEEP_TASK_TYPES = {
    TaskType.TECHNICAL_ANALYSIS,
    TaskType.MULTI_STEP_PLANNING,
    TaskType.RESEARCH,
}
_STANDARD_TASK_TYPES = {TaskType.CODING, TaskType.MATH_CALCULATION,
                        TaskType.INFORMATION_EXTRACTION,
                        TaskType.HIGH_UNCERTAINTY}


def _find_all(text: str, patterns: list[str]) -> list[str]:
    matches: list[str] = []
    for pattern in patterns:
        try:
            if re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE):
                matches.append(pattern)
        except re.error:
            continue
    return matches


def _count_clauses(text: str) -> int:
    # A bounded structural term, never a length-only signal: one sentence has
    # one clause no matter how many characters it contains.
    return max(1, len(re.findall(r"[。；;！？!?\n]|[.]\s", text)))


class TaskClassifier:
    """Infer task type and initial complexity features from user input."""

    def __init__(
        self,
        estimator: Optional[ComplexityEstimator] = None,
        thresholds: Optional[Mapping[str, float]] = None,
    ) -> None:
        self.estimator = estimator or ComplexityEstimator()
        merged = dict(DEFAULT_THRESHOLDS)
        if thresholds:
            for key in DEFAULT_THRESHOLDS:
                if key in thresholds:
                    merged[key] = float(thresholds[key])
        self.thresholds = merged

    # ------------------------------------------------------------------ public
    def classify(self, user_input: str, hints: Optional[Mapping[str, Any]] = None) -> ClassificationResult:
        hints = dict(hints or {})
        text = (user_input or "").strip()

        type_scores, type_signals = self._score_task_types(text)
        task_type = self._pick_task_type(type_scores, hints)

        # -- feature extraction ------------------------------------------------
        uncertainty_cues = _find_all(text, _UNCERTAINTY_PATTERNS)
        missing_cues = _find_all(text, _MISSING_INFO_PATTERNS)
        strong_cost = _find_all(text, _STRONG_ERROR_COST_PATTERNS)
        action_cost = _find_all(text, _ACTION_ERROR_COST_PATTERNS)
        verification_cues = _find_all(text, _VERIFICATION_PATTERNS)
        depth_cues = _find_all(text, _LOGICAL_DEPTH_PATTERNS)
        conditional_cues = _find_all(text, _CONDITIONAL_PATTERNS)
        sequence_cues = _find_all(text, _SEQUENCE_PATTERNS)
        dependency_cues = _find_all(text, _DEPENDENCY_PATTERNS)
        list_items = len(re.findall(r"(?m)^\s*(?:\d+[.、)]|[-*])\s+\S", text))
        code_fence = 1.0 if "```" in text else 0.0

        missing_information = bool(missing_cues) or bool(hints.get("missing_information", False))

        # logical depth: reasoning markers + conditionals + type prior + clauses
        logical_depth = (
            0.15
            + min(0.45, 0.12 * len(depth_cues))
            + min(0.15, 0.05 * len(conditional_cues))
            + min(0.10, 0.02 * _count_clauses(text))
        )
        if task_type in {TaskType.TECHNICAL_ANALYSIS, TaskType.RESEARCH,
                         TaskType.MULTI_STEP_PLANNING, TaskType.CODING,
                         TaskType.MATH_CALCULATION}:
            logical_depth += 0.12
        if code_fence:
            logical_depth += 0.10

        # information uncertainty
        uncertainty = 0.10 + min(0.50, 0.18 * len(uncertainty_cues))
        if missing_information:
            uncertainty = max(uncertainty, 0.80)
        if task_type is TaskType.HIGH_UNCERTAINTY:
            uncertainty = max(uncertainty, 0.55)

        # dependency count: ordered steps + numbered lists + connectors
        dependency_raw = len(sequence_cues) + list_items + len(dependency_cues)
        dependency_count = min(1.0, 0.05 + dependency_raw / 8.0)
        if task_type is TaskType.MULTI_STEP_PLANNING:
            dependency_count = max(dependency_count, 0.45)

        # error cost
        error_cost = 0.10 + min(0.60, 0.45 * len(strong_cost)) + min(0.30, 0.20 * len(action_cost))
        if task_type is TaskType.HIGH_UNCERTAINTY:
            error_cost = max(error_cost, 0.15)

        # verification need
        verification_need = 0.10 + min(0.75, 0.25 * len(verification_cues))
        if task_type is TaskType.RESEARCH:
            verification_need = max(verification_need, 0.60)
        if error_cost >= self.thresholds["verification_error_cost_threshold"]:
            verification_need = max(verification_need, 0.80)

        # -- explicit hints override feature values ---------------------------
        if "logical_depth" in hints:
            logical_depth = clamp01(hints["logical_depth"])
        if "dependency_count" in hints:
            dependency_count = clamp01(hints["dependency_count"])
        if "verification_need" in hints:
            verification_need = clamp01(hints["verification_need"])
        if "uncertainty" in hints:
            uncertainty = clamp01(hints["uncertainty"])
        if "error_cost" in hints:
            error_cost = clamp01(hints["error_cost"])
        if "missing_information" in hints:
            missing_information = bool(hints["missing_information"])

        metrics = ComplexityMetrics(
            logical_depth=clamp01(logical_depth),
            information_uncertainty=clamp01(uncertainty),
            dependency_count=clamp01(dependency_count),
            error_cost=clamp01(error_cost),
            verification_need=clamp01(verification_need),
        ).normalised()
        estimate = self.estimator.estimate(metrics)

        required_verification = (
            metrics.verification_need >= self.thresholds["verification_need_threshold"]
            or metrics.error_cost >= self.thresholds["verification_error_cost_threshold"]
            or metrics.information_uncertainty >= self.thresholds["verification_uncertainty_threshold"]
        )
        if "required_verification" in hints:
            required_verification = bool(hints["required_verification"])

        toggles = {
            "verification_need_threshold": self.thresholds["verification_need_threshold"],
            "verification_error_cost_threshold": self.thresholds["verification_error_cost_threshold"],
            "verification_uncertainty_threshold": self.thresholds["verification_uncertainty_threshold"],
            "deep_complexity_threshold": self.thresholds["deep_complexity_threshold"],
            "standard_complexity_threshold": self.thresholds["standard_complexity_threshold"],
        }
        if missing_information:
            recommended_mode = ReasoningMode.VERIFICATION
        elif required_verification:
            recommended_mode = ReasoningMode.VERIFICATION
        elif estimate.score >= toggles["deep_complexity_threshold"] or task_type in _DEEP_TASK_TYPES:
            recommended_mode = ReasoningMode.DEEP
        elif estimate.score >= toggles["standard_complexity_threshold"] or task_type in _STANDARD_TASK_TYPES:
            recommended_mode = ReasoningMode.STANDARD
        else:
            recommended_mode = ReasoningMode.FAST
        if "reasoning_mode" in hints:
            try:
                recommended_mode = ReasoningMode(str(hints["reasoning_mode"]).lower())
            except ValueError:
                pass

        clarification = None
        if missing_information:
            clarification = (
                "当前问题缺少必要信息，无法可靠作答。请补充相关上下文（输入数据、接口/代码、约束或目标）后继续；"
                "在缺少依据时我不会编造答案。"
            )

        signals = {
            "task_type": type_signals.get(task_type, []),
            "uncertainty": uncertainty_cues,
            "missing_information": missing_cues,
            "error_cost_strong": strong_cost,
            "error_cost_action": action_cost,
            "verification": verification_cues,
            "logical_depth": depth_cues,
            "conditional": conditional_cues,
            "sequence": sequence_cues,
            "dependency": dependency_cues,
        }
        confidence = self._classification_confidence(type_scores, signals)

        return ClassificationResult(
            task_type=task_type,
            metrics=metrics,
            complexity=estimate,
            uncertainty=metrics.information_uncertainty,
            error_cost=metrics.error_cost,
            required_verification=required_verification,
            recommended_reasoning_mode=recommended_mode,
            missing_information=missing_information,
            clarification_question=clarification,
            matched_signals=signals,
            classification_confidence=confidence,
        )

    # ----------------------------------------------------------------- helpers
    def _score_task_types(self, text: str) -> tuple[dict[TaskType, float], dict[TaskType, list[str]]]:
        scores: dict[TaskType, float] = {task_type: 0.0 for task_type in TaskType}
        signals: dict[TaskType, list[str]] = {}
        for task_type, patterns in _TASK_PATTERNS.items():
            matched = _find_all(text, patterns)
            signals[task_type] = matched
            scores[task_type] = 1.0 * len(matched)
        # Structural bonuses.
        if "```" in text:
            scores[TaskType.CODING] += 2.0
        if re.search(r"\b(?:python|javascript|typescript|sql|java|c\+\+)\b", text, flags=re.I):
            scores[TaskType.CODING] += 1.5
        if re.search(r"\b\d+\s*[+\-*/=]\s*\d+\b", text):
            scores[TaskType.MATH_CALCULATION] += 1.5
        if re.search(r"(?m)^\s*(?:\d+[.、)]|[-*])\s+\S", text):
            scores[TaskType.MULTI_STEP_PLANNING] += 1.5
        if re.search(r"(?:首先|然后|接着|最后|首先.{0,30}然后|first.{0,40}then)", text, flags=re.I):
            scores[TaskType.MULTI_STEP_PLANNING] += 1.0
        if _find_all(text, _MISSING_INFO_PATTERNS):
            scores[TaskType.HIGH_UNCERTAINTY] += 2.0
        # An explicit verification demand is evidence of research/analysis, not
        # by itself a task type; it affects verification_need below.
        return scores, signals

    def _pick_task_type(self, scores: dict[TaskType, float], hints: Mapping[str, Any]) -> TaskType:
        if "task_type" in hints:
            try:
                return TaskType(str(hints["task_type"]).lower())
            except ValueError:
                pass
        best_type = TaskType.SIMPLE_QA
        best_score = 0.0
        # Deterministic tie-break: the more specific task types win.
        priority = [
            TaskType.HIGH_UNCERTAINTY,
            TaskType.MULTI_STEP_PLANNING,
            TaskType.CODING,
            TaskType.MATH_CALCULATION,
            TaskType.RESEARCH,
            TaskType.TECHNICAL_ANALYSIS,
            TaskType.INFORMATION_EXTRACTION,
            TaskType.SIMPLE_QA,
        ]
        for task_type in priority:
            score = scores.get(task_type, 0.0)
            if score > best_score:
                best_score = score
                best_type = task_type
        # A single incidental keyword should not override the default simple QA
        # unless it is a strong structural cue (code fence, list, missing info).
        if best_score < 1.0:
            return TaskType.SIMPLE_QA
        return best_type

    @staticmethod
    def _classification_confidence(scores: dict[TaskType, float], signals: dict[str, list[str]]) -> float:
        ordered = sorted(scores.values(), reverse=True)
        top = ordered[0] if ordered else 0.0
        second = ordered[1] if len(ordered) > 1 else 0.0
        if top <= 0.0:
            return 0.50
        margin = max(0.0, top - second)
        total_signal_count = sum(len(value) for value in signals.values())
        return clamp01(0.55 + 0.15 * min(1.0, margin / 3.0) + 0.02 * min(5, total_signal_count))
