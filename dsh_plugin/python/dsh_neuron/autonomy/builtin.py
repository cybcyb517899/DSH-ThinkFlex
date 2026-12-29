"""Built-in, host-controlled read-only experiments for Phase 6."""
from __future__ import annotations

import random
import statistics
import sys
from typing import Any

from ..neural import (
    Event,
    LIFConfig,
    MODE_ADAPTIVE,
    MODE_BASELINE,
    NeuralScheduler,
    SchedulerConfig,
)
from .executor import ExperimentRegistry
from .models import ExperimentSpec

EXPERIMENT_NAME = "phase5_neural_probe"


def _events(seed: int, burst: bool, count: int = 60) -> list[Event]:
    rng = random.Random(seed)
    events: list[Event] = []
    for index in range(count):
        if burst:
            arrival = (index // 8) * 12 + rng.randint(0, 2)
        else:
            arrival = rng.randint(0, 60)
        events.append(
            Event(
                event_id=f"probe-{seed}-{index}",
                arrival=arrival,
                priority=round(rng.random(), 2),
                work_units=rng.randint(1, 4),
                deadline=arrival + rng.randint(4, 18),
            )
        )
    return events


def phase5_neural_probe(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Re-run a small LIF comparison and return evidence about on-time rate.

    The hypothesis under test is: adaptive-threshold LIF admission improves the
    on-time rate under admission overhead.  A difference smaller than 0.02 is
    reported as inconclusive rather than being spun as support.
    """
    payload = payload or {}
    cost = float(payload.get("admission_cost", 1.0))
    seeds = (0, 1, 2)
    on_time: dict[str, list[float]] = {MODE_BASELINE: [], MODE_ADAPTIVE: []}
    flow: dict[str, list[float]] = {MODE_BASELINE: [], MODE_ADAPTIVE: []}
    completed: dict[str, list[float]] = {MODE_BASELINE: [], MODE_ADAPTIVE: []}
    for burst in (False, True):
        for seed in seeds:
            events = _events(seed, burst)
            config = SchedulerConfig(
                workers=4,
                capacity_per_tick=2.0,
                admission_cost=cost,
                horizon=800,
                input_floor=0.2,
                inhibition_strength=0.25,
                neuron=LIFConfig(),
            )
            for mode in (MODE_BASELINE, MODE_ADAPTIVE):
                result = NeuralScheduler(config, mode).run(events)
                on_time[mode].append(result.on_time_rate)
                flow[mode].append(result.mean_flow_time)
                completed[mode].append(result.completion_rate)

    baseline_on_time = statistics.mean(on_time[MODE_BASELINE])
    adaptive_on_time = statistics.mean(on_time[MODE_ADAPTIVE])
    baseline_flow = statistics.mean(flow[MODE_BASELINE])
    adaptive_flow = statistics.mean(flow[MODE_ADAPTIVE])
    baseline_completion = statistics.mean(completed[MODE_BASELINE])
    adaptive_completion = statistics.mean(completed[MODE_ADAPTIVE])
    delta = adaptive_on_time - baseline_on_time

    if delta >= 0.02:
        verdict = "supported"
    elif delta <= -0.02:
        verdict = "refuted"
    else:
        verdict = "inconclusive"

    evidence = [
        f"baseline mean on-time rate: {baseline_on_time:.3f}",
        f"adaptive mean on-time rate: {adaptive_on_time:.3f}",
        f"adaptive - baseline on-time delta: {delta:+.3f}",
        f"baseline mean flow time: {baseline_flow:.3f}",
        f"adaptive mean flow time: {adaptive_flow:.3f}",
        f"baseline completion rate: {baseline_completion:.3f}",
        f"adaptive completion rate: {adaptive_completion:.3f}",
    ]
    return {
        "verdict": verdict,
        "supported": verdict == "supported",
        "evidence": evidence,
        "metrics": {
            "admission_cost": cost,
            "seeds": list(seeds),
            "baseline_on_time_rate": baseline_on_time,
            "adaptive_on_time_rate": adaptive_on_time,
            "on_time_delta": delta,
            "baseline_mean_flow_time": baseline_flow,
            "adaptive_mean_flow_time": adaptive_flow,
            "baseline_completion_rate": baseline_completion,
            "adaptive_completion_rate": adaptive_completion,
        },
    }


def default_registry() -> ExperimentRegistry:
    return ExperimentRegistry(
        [
            ExperimentSpec(
                name=EXPERIMENT_NAME,
                description=(
                    "Re-run a small adaptive-threshold LIF comparison and test "
                    "whether it improves on-time rate under admission overhead."
                ),
                runner=phase5_neural_probe,
                # Preferred: command spec in a fresh interpreter; the
                # callable above is the fork fallback if spawning fails.
                command=[sys.executable, "-m", "dsh_neuron.autonomy.builtin"],
                timeout_seconds=30.0,
                tool_calls=1,
                tokens=0,
                duration_seconds=1.0,
                read_only=True,
                tags=["neural", "phase5", "read-only"],
            )
        ]
    )


if __name__ == "__main__":
    import json

    try:
        _payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        _payload = {}
    print(json.dumps(phase5_neural_probe(_payload)))
