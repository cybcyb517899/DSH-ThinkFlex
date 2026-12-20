"""Compute the Phase 3 metric set from an existing real-model results directory.

Usage:
    python experiments/phase3_metrics.py experiments/results/real-model-final
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from dsh_neuron.evaluation.benchmark import (  # noqa: E402
    aggregate_by_profile,
    run_metrics_from_result,
    tool_call_details_from_events,
)
from dsh_neuron.evaluation.metrics import METRIC_LABELS  # noqa: E402


def load_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def render_markdown(payload: dict, aggregates: dict, run_metrics: list[dict]) -> str:
    lines = [
        "# Phase 3 metrics",
        "",
        f"- Source: `{payload.get('generated_at')}`",
        f"- DSH: `{payload.get('dsh_bin')}`",
        "",
        "## Baseline vs Governor",
        "",
        "| Metric | Baseline | Governor |",
        "|---|---:|---:|",
    ]
    base = aggregates.get("baseline", {})
    gov = aggregates.get("governor", {})
    for key in (
        "answer_quality",
        "task_completion_rate",
        "correct_outcome_rate",
        "token_consumption_total",
        "token_consumption_mean",
        "model_call_count_total",
        "model_call_count_mean",
        "tool_call_count_total",
        "tool_call_count_mean",
        "average_latency_seconds",
        "repetition_rate",
        "premature_stop_rate",
        "verification_success_rate",
        "budget_compliance_rate",
    ):
        label = METRIC_LABELS.get(key, key)
        b = base.get(key, "n/a")
        g = gov.get(key, "n/a")
        if isinstance(b, float):
            b = f"{b:.4f}"
        if isinstance(g, float):
            g = f"{g:.4f}"
        lines.append(f"| {label} | {b} | {g} |")
    lines += [
        "",
        "`repetition_rate` is a tool-call repetition proxy: duplicate `(tool name, arguments)` "
        "pairs divided by total tool calls. `premature_stop_rate` treats a run without a final "
        "answer as premature; the budget-enforced F-governor run is one such case. "
        "`verification_success_rate` is computed only over runs where the Governor snapshot "
        "reported a verification attempt.",
        "",
        "## Per-run metrics",
        "",
        "| Scenario | Profile | Completed | Quality | Model calls | Total tokens | Tools | Latency (s) | Repetition | Verify attempted | Verify succeeded | Stop reason |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for run in run_metrics:
        lines.append(
            f"| {run['task_id'].split(':')[0]} | {run['task_id'].split(':')[1]} | "
            f"{int(run['completed'])} | {run['quality_score']:.2f} | "
            f"{run['model_calls']} | {run['output_tokens']} | {run['tool_calls']} | "
            f"{run['latency_seconds']:.2f} | {run['invalid_repetitions']}/{run['reasoning_rounds']} | "
            f"{int(run['verification_attempted'])} | {int(run['verification_succeeded'])} | "
            f"{run['stop_reason']} |"
        )
    lines += [
        "",
        "Per-run `Repetition` is `duplicate_tool_calls / total_tool_calls`; it is not a semantic "
        "judgement of reasoning. A run with zero tool calls has `0/0`.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    results_dir = Path(sys.argv[1])
    payload = json.loads((results_dir / "results.json").read_text(encoding="utf-8"))
    runs = payload.get("runs", [])
    run_metrics: list[dict] = []
    for run in runs:
        raw_path = results_dir / f"{run['scenario']}-{run['profile']}.jsonl"
        run["tool_call_details"] = tool_call_details_from_events(load_events(raw_path))
        run_metrics.append(asdict(run_metrics_from_result(run)))
    aggregates = aggregate_by_profile(runs)
    payload["phase3_metrics"] = {
        "aggregates": aggregates,
        "runs": run_metrics,
    }
    (results_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (results_dir / "phase3_metrics.json").write_text(
        json.dumps(
            {
                "aggregates": aggregates,
                "runs": run_metrics,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (results_dir / "phase3-metrics.md").write_text(
        render_markdown(payload, aggregates, run_metrics), encoding="utf-8"
    )
    print("baseline", json.dumps(aggregates.get("baseline", {}), ensure_ascii=False, indent=2))
    print("governor", json.dumps(aggregates.get("governor", {}), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
