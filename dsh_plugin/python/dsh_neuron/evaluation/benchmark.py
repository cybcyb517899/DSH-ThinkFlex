"""Helpers that turn real-model transcript records into Phase 3 metrics."""
from __future__ import annotations

import json
from typing import Any, Iterable

from .metrics import MetricsCollector, RunMetrics


def _stable(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


def tool_call_details_from_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract visible tool-call name/input pairs from DSH JSONL events."""
    calls: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "tool_call":
            continue
        calls.append(
            {
                "name": str(event.get("tool") or ""),
                "arguments": event.get("input"),
            }
        )
    return calls


def repetition_from_tool_calls(tool_calls: Iterable[dict[str, Any]]) -> tuple[int, int]:
    """Return (duplicate_calls, total_calls).

    This is a deliberately simple, observable proxy for unproductive repetition:
    a call is counted as repeated when the same tool name and argument payload
    appear again within one run.  It is not a semantic judgement of reasoning.
    """
    seen: set[tuple[str, str]] = set()
    total = 0
    duplicates = 0
    for call in tool_calls:
        total += 1
        key = (str(call.get("name") or ""), _stable(call.get("arguments")))
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
    return duplicates, total


def verification_from_snapshot(snapshot: dict[str, Any] | None) -> tuple[bool, bool]:
    """Return (attempted, succeeded) from a Governor status snapshot."""
    if not isinstance(snapshot, dict):
        return False, False
    verification = snapshot.get("verification") or {}
    attempted = bool(verification.get("attempted"))
    total = int(verification.get("total_key_steps") or 0)
    verified = int(verification.get("verified_key_steps") or 0)
    conflicts = int(verification.get("conflicts") or 0)
    status = str(verification.get("status") or "")
    if status:
        succeeded = status == "verified"
    else:
        succeeded = total > 0 and verified == total and conflicts == 0
    return attempted, succeeded


def run_metrics_from_result(result: dict[str, Any]) -> RunMetrics:
    """Convert one real-model run record into the shared RunMetrics model."""
    tool_calls = result.get("tool_call_details") or []
    invalid, rounds = repetition_from_tool_calls(tool_calls)
    attempted, succeeded = verification_from_snapshot(result.get("governor_snapshot"))
    final_text = str(result.get("final_text") or "").strip()
    completed = bool(final_text)
    budget_exhausted = bool(result.get("budget_exhausted"))
    if budget_exhausted:
        stop_reason = "BUDGET_EXHAUSTED"
    elif completed:
        stop_reason = "COMPLETED"
    else:
        stop_reason = "ABORTED"
    usage = result.get("usage") or {}
    return RunMetrics(
        task_id=f"{result.get('scenario', '?')}:{result.get('profile', '?')}",
        completed=completed,
        correct_outcome=bool(result.get("auto_score")),
        quality_score=float(result.get("auto_score") or 0.0),
        model_calls=int(result.get("successful_model_calls") or 0),
        output_tokens=int(usage.get("totalTokens") or 0),
        tool_calls=len(result.get("all_tool_names") or []),
        latency_seconds=float(result.get("elapsed_seconds") or 0.0),
        invalid_repetitions=invalid,
        reasoning_rounds=rounds,
        stop_reason=stop_reason,
        premature_stop=not completed,
        verification_attempted=attempted,
        verification_succeeded=succeeded,
        budget_compliant=True,
        notes=[],
    )


def aggregate_runs(results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    collector = MetricsCollector()
    for result in results:
        collector.add(run_metrics_from_result(result))
    return collector.aggregate()


def aggregate_by_profile(results: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        grouped.setdefault(str(result.get("profile") or "unknown"), []).append(result)
    return {profile: aggregate_runs(rows) for profile, rows in grouped.items()}
