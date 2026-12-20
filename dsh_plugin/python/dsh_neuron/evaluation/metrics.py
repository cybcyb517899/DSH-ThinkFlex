"""Aggregate evaluation metrics for baseline-vs-governor comparisons."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class RunMetrics:
    task_id: str
    completed: bool = False
    correct_outcome: bool = False
    quality_score: float = 0.0
    model_calls: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    latency_seconds: float = 0.0
    invalid_repetitions: int = 0
    reasoning_rounds: int = 0
    stop_reason: Optional[str] = None
    premature_stop: bool = False
    verification_attempted: bool = False
    verification_succeeded: bool = False
    budget_compliant: bool = True
    notes: list[str] = field(default_factory=list)


class MetricsCollector:
    def __init__(self) -> None:
        self.runs: list[RunMetrics] = []

    def add(self, run: RunMetrics) -> None:
        self.runs.append(run)

    def aggregate(self) -> dict[str, Any]:
        runs = self.runs
        count = len(runs)
        if count == 0:
            return {
                "scenarios": 0,
                "answer_quality": 0.0,
                "task_completion_rate": 0.0,
                "correct_outcome_rate": 0.0,
                "token_consumption_total": 0,
                "token_consumption_mean": 0.0,
                "model_call_count_total": 0,
                "model_call_count_mean": 0.0,
                "tool_call_count_total": 0,
                "tool_call_count_mean": 0.0,
                "average_latency_seconds": 0.0,
                "repetition_rate": 0.0,
                "premature_stop_rate": 0.0,
                "verification_success_rate": 0.0,
                "budget_compliance_rate": 0.0,
                "stop_reasons": {},
            }
        total_rounds = sum(run.reasoning_rounds for run in runs)
        invalid_repetitions = sum(run.invalid_repetitions for run in runs)
        verification_attempts = [run for run in runs if run.verification_attempted]
        verification_successes = [run for run in verification_attempts if run.verification_succeeded]
        stop_reasons: dict[str, int] = {}
        for run in runs:
            key = run.stop_reason or "CONTINUE"
            stop_reasons[key] = stop_reasons.get(key, 0) + 1
        return {
            "scenarios": count,
            "answer_quality": sum(run.quality_score for run in runs) / count,
            "task_completion_rate": sum(1 for run in runs if run.completed) / count,
            "correct_outcome_rate": sum(1 for run in runs if run.correct_outcome) / count,
            "token_consumption_total": sum(run.output_tokens for run in runs),
            "token_consumption_mean": sum(run.output_tokens for run in runs) / count,
            "model_call_count_total": sum(run.model_calls for run in runs),
            "model_call_count_mean": sum(run.model_calls for run in runs) / count,
            "tool_call_count_total": sum(run.tool_calls for run in runs),
            "tool_call_count_mean": sum(run.tool_calls for run in runs) / count,
            "average_latency_seconds": sum(run.latency_seconds for run in runs) / count,
            "repetition_rate": (invalid_repetitions / total_rounds) if total_rounds else 0.0,
            "premature_stop_rate": sum(1 for run in runs if run.premature_stop) / count,
            "verification_success_rate": (
                len(verification_successes) / len(verification_attempts)
                if verification_attempts
                else 0.0
            ),
            "budget_compliance_rate": sum(1 for run in runs if run.budget_compliant) / count,
            "stop_reasons": stop_reasons,
        }


METRIC_LABELS = {
    "answer_quality": "Answer Quality",
    "task_completion_rate": "Task Completion Rate",
    "token_consumption_total": "Token Consumption (total)",
    "token_consumption_mean": "Token Consumption (mean)",
    "model_call_count_total": "Model Call Count (total)",
    "model_call_count_mean": "Model Call Count (mean)",
    "tool_call_count_total": "Tool Call Count (total)",
    "tool_call_count_mean": "Tool Call Count (mean)",
    "average_latency_seconds": "Average Latency (s)",
    "repetition_rate": "Repetition Rate",
    "premature_stop_rate": "Premature Stop Rate",
    "verification_success_rate": "Verification Success Rate",
    "correct_outcome_rate": "Correct Outcome Rate",
    "budget_compliance_rate": "Budget Compliance Rate",
}
