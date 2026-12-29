"""Automatic reflection triggers (audit P2).

Reflection closes the loop from single tool calls to continuous cognition
without a background process (architecture section 17): anomalous task
outcomes enqueue a pending reflection in the autonomy SQLite store, and the
next task start (the WATCH-state boundary) processes a bounded number of
them.  Zero resident cost, no model call, no dependence on the model
volunteering a tool.

Triggers are derived only from signals the system already records --
governor stop reasons, tool failure, verification conflicts, confidence /
evidence coverage, no-progress streaks, gate neuron spikes (duplicate /
risk / explosion), retries, and ambiguous memory recall scores.  No new
signal is invented here.

A reflection product is a *candidate*: error attribution and method-fix
suggestions labelled unverified.  It is never written to memory as fact and
never counts as independent evidence (same rule as audit P1-1); a later
verified outcome has to confirm it first.

Cost is bounded three ways: at most ``max_per_boundary`` entries are
produced at one task start, their estimated token cost is capped per
boundary, and a persisted daily ledger caps the total -- a restart cannot
refill it.  Identical triggers deduplicate by fingerprint and cool down
after processing, so a repeated failure does not spam every task start.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from ..models import utc_now_iso


@dataclass
class ReflectionConfig:
    enabled: bool = True
    # Entries produced at one task-start boundary.
    max_per_boundary: int = 2
    # Estimated-token caps: per boundary and per UTC day (persisted ledger).
    max_tokens_per_boundary: int = 300
    max_tokens_per_day: int = 1200
    # Same fingerprint is not re-enqueued within this window after it was
    # first queued (pending items always deduplicate).
    cooldown_seconds: float = 86400.0
    # Low-confidence trigger mirrors the gap detector threshold, but only
    # for tasks that actually spent effort (section 16.3: simple tasks do
    # not earn a reflection).
    low_confidence_threshold: float = 0.55
    min_effort_tool_calls: int = 3
    min_effort_model_calls: int = 4

    def __post_init__(self) -> None:
        if self.max_per_boundary < 0:
            raise ValueError("max_per_boundary must be non-negative")
        if self.max_tokens_per_boundary < 0 or self.max_tokens_per_day < 0:
            raise ValueError("reflection token caps must be non-negative")
        if self.cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be non-negative")
        if not 0.0 <= self.low_confidence_threshold <= 1.0:
            raise ValueError("low_confidence_threshold must be in [0, 1]")


@dataclass
class ReflectionItem:
    """One queued reflection request (persisted in autonomy_state)."""

    reflection_id: str
    fingerprint: str
    trigger: str
    task: str
    priority: float
    reason: str
    session_id: str = ""
    signals: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"  # pending | done | skipped
    created_at: str = field(default_factory=utc_now_iso)
    processed_at: str = ""
    entry_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReflectionEntry:
    """Candidate reflection product; unverified by construction."""

    entry_id: str
    reflection_id: str
    trigger: str
    task: str
    attribution: list[str]
    method_candidates: list[str]
    unverified: list[str] = field(default_factory=list)
    status: str = "candidate"
    verified: bool = False
    independent: bool = False
    token_cost: int = 0
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def hint_text(self) -> str:
        parts = [f"[{self.trigger}] {self.task}"]
        parts.extend(self.attribution)
        parts.extend(f"候选修正：{item}" for item in self.method_candidates)
        return "；".join(parts)


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (CJK-heavy text ~2 chars/token)."""
    return max(1, math.ceil(len(text) / 2))


def fingerprint(trigger: str, task: str, detail: str = "") -> str:
    payload = "|".join(
        part.strip().casefold() for part in (trigger, task, detail)
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _num(signals: Mapping[str, Any], name: str) -> float:
    try:
        return float(signals.get(name) or 0)
    except (TypeError, ValueError):
        return 0.0


# trigger -> (priority, reason, attribution template, method candidates)
_TRIGGER_INFO: dict[str, tuple[float, str, str, tuple[str, ...]]] = {
    "task_failed": (
        0.95,
        "任务以失败结束",
        "任务未完成即失败，先定位失败点是工具、环境还是判断错误，再谈结论",
        ("失败点先用最小复现确认，再决定重试或换路径", "未验证的失败原因不要写进记忆当事实"),
    ),
    "evidence_conflict": (
        0.9,
        "证据之间存在冲突",
        "冲突证据未仲裁就推进，结论可能建立在错误一侧",
        ("保留冲突双方与来源，用独立来源仲裁而不是按时间覆盖",),
    ),
    "budget_exhausted": (
        0.85,
        "任务被预算中止",
        "预算耗尽说明探索成本失控或任务拆分过大",
        ("先拆小任务并设检查点，预算过半未收敛就换方法",),
    ),
    "no_progress": (
        0.8,
        "连续多轮无有效进展",
        "重复推理没有产生新信息，方法或问题表述需要更换",
        ("换信息来源或缩小问题，不要同义改写重试",),
    ),
    "gate_intervention": (
        0.75,
        "风险/爆炸神经元放电",
        "高风险操作或烧钱速率触发门控，过程控制有缺口",
        ("高风险操作前先验证，批量调用前先估速率与上限",),
    ),
    "repeated_error": (
        0.7,
        "重复调用/重试过多",
        "相同调用或重试重复出现，缺少失败后的状态更新",
        ("每次失败后记录已排除路径，下一次调用必须带新信息",),
    ),
    "low_confidence": (
        0.65,
        "高投入任务结束时置信度仍低",
        "投入了多轮成本但证据覆盖不足，结论可靠性未建立",
        ("先补最关键的一条独立证据，再扩探索面",),
    ),
    "unverified_completion": (
        0.6,
        "需要验证的任务未验证即完成",
        "结论缺少验证活动支撑，可能把假设当事实落盘",
        ("完成前至少跑一次真实检查并记录结果",),
    ),
    "memory_ambiguous": (
        0.55,
        "记忆召回近邻分数接近，可能误召回",
        "两条记忆分数接近时选错一条会污染后续判断",
        ("近邻接近时两条都看适用条件，不要只取 top1",),
    ),
    "memory_near_miss": (
        0.5,
        "记忆召回差一点达到注入阈值",
        "相关经验存在但未被注入，可能重复踩坑或漏用旧结论",
        ("换说法检索一次旧记忆再下结论",),
    ),
}


def detect_triggers(
    signals: Mapping[str, Any],
    config: Optional[ReflectionConfig] = None,
) -> list[dict[str, Any]]:
    """Map already-recorded task signals to reflection triggers.

    Returns trigger dicts sorted by priority.  A clean, cheap, verified
    task returns an empty list -- silence is the default.
    """
    config = config or ReflectionConfig()
    if not config.enabled:
        return []
    task = str(signals.get("task") or "").strip()
    if not task:
        return []
    stop_reason = str(signals.get("stop_reason") or "").upper()
    spikes = signals.get("gate_spikes") or {}
    if not isinstance(spikes, Mapping):
        spikes = {}

    found: list[tuple[str, str]] = []  # (trigger, fingerprint detail)

    if stop_reason == "FAILED" or signals.get("tool_failed") or signals.get(
        "safety_violation"
    ):
        detail = str(
            signals.get("tool_failure_reason")
            or signals.get("safety_reason")
            or stop_reason
        )
        found.append(("task_failed", detail))
    if _num(signals, "conflicts") > 0 or str(
        signals.get("verification_status") or ""
    ).lower() == "conflicting":
        found.append(("evidence_conflict", f"conflicts={int(_num(signals, 'conflicts'))}"))
    if stop_reason == "BUDGET_EXHAUSTED":
        found.append(("budget_exhausted", ""))
    if stop_reason == "NO_PROGRESS" or _num(signals, "consecutive_no_progress") >= 2:
        found.append(
            ("no_progress", f"streak={int(_num(signals, 'consecutive_no_progress'))}")
        )
    if _num(spikes, "risk") > 0 or _num(spikes, "explosion") > 0:
        found.append(
            (
                "gate_intervention",
                f"risk={int(_num(spikes, 'risk'))},explosion={int(_num(spikes, 'explosion'))}",
            )
        )
    if _num(spikes, "duplicate") >= 2 or _num(signals, "consumed_retries") >= 2:
        found.append(
            (
                "repeated_error",
                f"duplicate={int(_num(spikes, 'duplicate'))},"
                f"retries={int(_num(signals, 'consumed_retries'))}",
            )
        )
    effort = (
        _num(signals, "consumed_tool_calls") >= config.min_effort_tool_calls
        or _num(signals, "consumed_model_calls") >= config.min_effort_model_calls
    )
    confidence = signals.get("confidence")
    if (
        effort
        and confidence is not None
        and _num(signals, "confidence") < config.low_confidence_threshold
    ):
        found.append(("low_confidence", ""))
    if (
        signals.get("completed")
        and signals.get("required_verification")
        and not signals.get("verification_attempted")
    ):
        found.append(("unverified_completion", ""))
    # Memory recall ambiguity / near-miss from the start-of-task scores.
    best = _num(signals, "memory_best_score")
    second = _num(signals, "memory_second_score")
    inject = _num(signals, "memory_inject_threshold")
    if inject > 0 and best >= inject and second >= inject and best - second < 0.05:
        found.append(("memory_ambiguous", ""))
    elif inject > 0 and 0.35 <= best < inject:
        found.append(("memory_near_miss", ""))

    triggers = []
    for trigger, detail in found:
        priority, reason, _attribution, _methods = _TRIGGER_INFO[trigger]
        triggers.append(
            {
                "trigger": trigger,
                "task": task,
                "priority": priority,
                "reason": reason,
                "fingerprint": fingerprint(trigger, task, detail),
                "detail": detail,
            }
        )
    triggers.sort(key=lambda item: (-item["priority"], item["trigger"]))
    return triggers


def build_entry(item: ReflectionItem) -> ReflectionEntry:
    """Deterministic candidate entry for one queued item (no model call)."""
    _priority, _reason, attribution, methods = _TRIGGER_INFO.get(
        item.trigger,
        (0.5, item.reason, "记录异常信号，待验证后再决定是否修正方法", ()),
    )
    unverified: list[str] = []
    signals = item.signals or {}
    for assumption in signals.get("unresolved_assumptions") or []:
        unverified.append(str(assumption))
    conclusion = str(signals.get("conclusion") or "").strip()
    if conclusion:
        unverified.append(f"原任务结论未经反思验证：{conclusion[:200]}")
    entry = ReflectionEntry(
        entry_id=f"refl-entry-{item.reflection_id.removeprefix('refl-')}",
        reflection_id=item.reflection_id,
        trigger=item.trigger,
        task=item.task[:200],
        attribution=[attribution],
        method_candidates=list(methods),
        unverified=unverified[:5],
    )
    entry.token_cost = estimate_tokens(entry.hint_text())
    return entry


def parse_iso(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()
