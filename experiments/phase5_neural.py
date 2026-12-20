"""Run the Phase 5 LIF / adaptive-threshold / inhibition scheduling experiment.

Usage:
    python experiments/phase5_neural.py
"""

from __future__ import annotations

import json
import random
import statistics
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from dsh_neuron.neural import (  # noqa: E402
    Event,
    LIFConfig,
    MODE_ADAPTIVE,
    MODE_BASELINE,
    MODE_FIXED,
    MODE_INHIBITORY,
    NeuralScheduler,
    SchedulerConfig,
)

SEEDS = (0, 1, 2, 3, 4)
EVENT_COUNT = 120
ARRIVAL_HORIZON = 60
HORIZON = 1500
WORKLOADS = (("random-120", False), ("burst-120", True))
ADMISSION_COSTS = (0.0, 1.0)
MODES = (MODE_BASELINE, MODE_FIXED, MODE_ADAPTIVE, MODE_INHIBITORY)
METRIC_KEYS = (
    "completed",
    "unfinished",
    "on_time",
    "admission_count",
    "spike_count",
    "wasted_spikes",
    "mean_wait_time",
    "mean_flow_time",
    "mean_tardiness",
    "completion_rate",
    "on_time_rate",
    "ticks",
)


def generate_events(seed: int, workload: str, burst: bool) -> list[Event]:
    rng = random.Random(seed)
    events: list[Event] = []
    for index in range(EVENT_COUNT):
        if burst:
            arrival = (index // 8) * 12 + rng.randint(0, 2)
        else:
            arrival = rng.randint(0, ARRIVAL_HORIZON)
        work_units = rng.randint(1, 4)
        priority = round(rng.random(), 2)
        deadline = arrival + rng.randint(4, 18)
        events.append(
            Event(
                event_id=f"{workload}-{seed}-{index:03d}",
                arrival=arrival,
                priority=priority,
                work_units=work_units,
                deadline=deadline,
            )
        )
    return events


def aggregate_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, float, str], list[dict[str, Any]]] = {}
    for run in runs:
        key = (run["workload"], run["admission_cost"], run["mode"])
        groups.setdefault(key, []).append(run["result"])

    aggregates: list[dict[str, Any]] = []
    for (workload, cost, mode), results in sorted(groups.items()):
        entry: dict[str, Any] = {
            "workload": workload,
            "admission_cost": cost,
            "mode": mode,
            "seeds": len(results),
        }
        for key in METRIC_KEYS:
            values = [float(result[key]) for result in results]
            entry[f"mean_{key}"] = statistics.mean(values)
            entry[f"stdev_{key}"] = statistics.pstdev(values)
        aggregates.append(entry)
    return aggregates


def _regime_name(cost: float) -> str:
    return "no admission overhead" if cost == 0.0 else f"admission cost {cost:g}"


def build_comparison(aggregates: list[dict[str, Any]]) -> dict[str, Any]:
    by_key = {
        (entry["workload"], entry["admission_cost"], entry["mode"]): entry
        for entry in aggregates
    }
    comparisons: dict[str, Any] = {}
    for workload, _burst in WORKLOADS:
        for cost in ADMISSION_COSTS:
            baseline = by_key[(workload, cost, MODE_BASELINE)]
            per_mode: dict[str, Any] = {}
            for mode in MODES:
                current = by_key[(workload, cost, mode)]
                per_mode[mode] = {
                    "on_time_rate_delta": current["mean_on_time_rate"]
                    - baseline["mean_on_time_rate"],
                    "mean_flow_time_delta": current["mean_mean_flow_time"]
                    - baseline["mean_mean_flow_time"],
                    "completion_rate_delta": current["mean_completion_rate"]
                    - baseline["mean_completion_rate"],
                    "spike_count_mean": current["mean_spike_count"],
                    "wasted_spikes_mean": current["mean_wasted_spikes"],
                }
            comparisons[f"{workload}|cost={cost:g}"] = per_mode
    return comparisons


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# Phase 5 — LIF / Adaptive Threshold / Inhibition Experiment",
        "",
        f"- Generated: `{payload['generated_at']}`",
        f"- Events per run: `{EVENT_COUNT}`",
        f"- Seeds per cell: `{len(SEEDS)}`",
        f"- Workers: `4`, capacity per tick: `2.0`, horizon: `{HORIZON}`",
        f"- Workloads: `random-120`, `burst-120`",
        f"- Admission-cost regimes: `0.0` (no overhead), `1.0` (overhead)",
        "",
        "## Model",
        "",
        "Each worker is a LIF neuron.  When it spikes it admits one pending task.",
        "Active tasks share `capacity_per_tick`; each admission can also consume",
        "`admission_cost` capacity in that tick.  The baseline is work-conserving",
        "round-robin and does not use neurons.  The neural modes isolate:",
        "",
        "- `lif_fixed`: fixed threshold, no adaptive threshold, no inhibition;",
        "- `lif_adaptive`: threshold rises after a spike and decays back;",
        "- `lif_inhibitory`: adaptive threshold plus a global inhibition signal",
        "  proportional to the previous tick's spike count.",
        "",
        "The input floor prevents low-priority tasks from starving forever.",
        "",
        "## Aggregate results",
        "",
    ]

    for cost in ADMISSION_COSTS:
        lines.extend(
            [
                f"### {_regime_name(cost)}",
                "",
                "| Workload | Mode | Completion | On-time | Mean flow | Mean wait | Mean tardiness | Spikes | Wasted |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for workload, _burst in WORKLOADS:
            for mode in MODES:
                entry = next(
                    item
                    for item in payload["aggregates"]
                    if item["workload"] == workload
                    and item["admission_cost"] == cost
                    and item["mode"] == mode
                )
                lines.append(
                    "| {workload} | {mode} | {completion:.3f} | {on_time:.3f} | "
                    "{flow:.3f} | {wait:.3f} | {tardiness:.3f} | {spikes:.2f} | {wasted:.2f} |".format(
                        workload=workload,
                        mode=mode,
                        completion=entry["mean_completion_rate"],
                        on_time=entry["mean_on_time_rate"],
                        flow=entry["mean_mean_flow_time"],
                        wait=entry["mean_mean_wait_time"],
                        tardiness=entry["mean_mean_tardiness"],
                        spikes=entry["mean_spike_count"],
                        wasted=entry["mean_wasted_spikes"],
                    )
                )
        lines.append("")

    lines.extend(
        [
            "## Findings",
            "",
            "- All four modes completed every event in both workloads and both",
            "  admission-cost regimes within the 1500-tick horizon.",
            "- The neural modes consistently increased mean flow time relative to",
            "  the work-conserving baseline.  Gating is a rate limiter here, not a",
            "  throughput improvement.",
            "- On-time rate differences are small and depend on the workload and",
            "  seed; no consistent improvement over baseline was observed.",
            "- Total spike counts are roughly one per event in every neural mode",
            "  (mean 120.0–120.8).  Adaptive threshold and inhibition therefore do",
            "  not reduce the number of admissions in this backlogged model; their",
            "  effect appears as additional ticks and higher flow time instead.",
            "- Wasted spikes are near zero because the input floor keeps pending",
            "  work available until the queue drains.",
            "",
            "## Interpretation",
            "",
            "Under this synthetic model, LIF gating, adaptive thresholds and",
            "inhibition do not clearly improve resource scheduling.  They are useful",
            "as tunable admission-rate controls, but a real decision requires",
            "measurements with actual model/tool costs.  The module is therefore",
            "kept opt-in and is not wired into the default Governor path.",
            "",
            "Raw per-seed results are in `phase5_results.json`.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    runs: list[dict[str, Any]] = []
    for workload, burst in WORKLOADS:
        for seed in SEEDS:
            events = generate_events(seed, workload, burst)
            for cost in ADMISSION_COSTS:
                config = SchedulerConfig(
                    workers=4,
                    capacity_per_tick=2.0,
                    admission_cost=cost,
                    horizon=HORIZON,
                    input_floor=0.2,
                    inhibition_strength=0.25,
                    neuron=LIFConfig(),
                )
                for mode in MODES:
                    result = NeuralScheduler(config, mode).run(events)
                    runs.append(
                        {
                            "workload": workload,
                            "seed": seed,
                            "admission_cost": cost,
                            "mode": mode,
                            "result": asdict(result),
                        }
                    )

    aggregates = aggregate_runs(runs)
    payload: dict[str, Any] = {
        "experiment": "phase5-neural",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "event_count": EVENT_COUNT,
        "seeds": list(SEEDS),
        "horizon": HORIZON,
        "config": {
            "workers": 4,
            "capacity_per_tick": 2.0,
            "admission_costs": list(ADMISSION_COSTS),
            "input_floor": 0.2,
            "inhibition_strength": 0.25,
            "lif": asdict(LIFConfig()),
        },
        "modes": list(MODES),
        "runs": runs,
        "aggregates": aggregates,
        "comparisons": build_comparison(aggregates),
    }

    output_dir = PROJECT_ROOT / "experiments" / "results" / "phase5-neural"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "phase5_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown = render_markdown(payload)
    (output_dir / "phase5-neural.md").write_text(markdown, encoding="utf-8")
    (PROJECT_ROOT / "docs" / "phase5-neural-experiment.md").write_text(
        markdown, encoding="utf-8"
    )

    print(f"wrote {output_dir / 'phase5_results.json'}")
    print(f"wrote {output_dir / 'phase5-neural.md'}")
    for entry in aggregates:
        if entry["mode"] in (MODE_BASELINE, MODE_INHIBITORY):
            print(
                "{} cost={:g} {} completion={:.3f} on_time={:.3f} flow={:.3f} spikes={:.1f}".format(
                    entry["workload"],
                    entry["admission_cost"],
                    entry["mode"],
                    entry["mean_completion_rate"],
                    entry["mean_on_time_rate"],
                    entry["mean_mean_flow_time"],
                    entry["mean_spike_count"],
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
