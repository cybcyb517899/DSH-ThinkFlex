"""Event-driven resource scheduling experiment for Phase 5.

The simulator compares a work-conserving round-robin baseline against LIF
gating with fixed thresholds, adaptive thresholds and an inhibition signal.
It is a small deterministic benchmark, not a production scheduler for DSH.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any, Iterable, Optional, Sequence

from .lif import LIFConfig, LIFNeuron

MODE_BASELINE = "baseline"
MODE_FIXED = "lif_fixed"
MODE_ADAPTIVE = "lif_adaptive"
MODE_INHIBITORY = "lif_inhibitory"
MODES = (MODE_BASELINE, MODE_FIXED, MODE_ADAPTIVE, MODE_INHIBITORY)


@dataclass(frozen=True)
class Event:
    """One unit of work arriving at the scheduler."""

    event_id: str
    arrival: int
    priority: float = 0.5
    work_units: int = 1
    deadline: Optional[int] = None

    def __post_init__(self) -> None:
        if int(self.arrival) < 0:
            raise ValueError("arrival must be non-negative")
        if not 0.0 <= float(self.priority) <= 1.0:
            raise ValueError("priority must be in [0, 1]")
        if int(self.work_units) < 1:
            raise ValueError("work_units must be >= 1")
        if self.deadline is not None and int(self.deadline) < int(self.arrival):
            raise ValueError("deadline must be >= arrival")


@dataclass
class SchedulerConfig:
    workers: int = 4
    capacity_per_tick: float = 2.0
    admission_cost: float = 0.0
    horizon: int = 1500
    input_floor: float = 0.2
    inhibition_strength: float = 0.25
    neuron: LIFConfig = field(default_factory=LIFConfig)

    def __post_init__(self) -> None:
        if self.workers < 1:
            raise ValueError("workers must be >= 1")
        if self.capacity_per_tick <= 0:
            raise ValueError("capacity_per_tick must be positive")
        if self.admission_cost < 0:
            raise ValueError("admission_cost must be non-negative")
        if self.horizon < 1:
            raise ValueError("horizon must be >= 1")
        if not 0.0 <= self.input_floor <= 1.0:
            raise ValueError("input_floor must be in [0, 1]")
        if self.inhibition_strength < 0:
            raise ValueError("inhibition_strength must be non-negative")


@dataclass
class SimulationResult:
    mode: str
    total_events: int
    completed: int
    unfinished: int
    on_time: int
    late_completed: int
    admission_count: int
    spike_count: int
    wasted_spikes: int
    mean_wait_time: float
    mean_flow_time: float
    mean_tardiness: float
    completion_rate: float
    on_time_rate: float
    horizon_exhausted: bool
    ticks: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _priority_order(event: Event) -> tuple[float, int, int, str]:
    deadline = event.deadline if event.deadline is not None else 10**12
    return (-float(event.priority), int(deadline), int(event.arrival), str(event.event_id))


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class NeuralScheduler:
    """Compare a greedy scheduler with LIF-gated schedulers.

    The same deterministic event stream is used for every mode.  A worker can
    process one task at a time; active tasks share ``capacity_per_tick``.  When
    ``admission_cost`` is positive, each admission consumes part of that
    capacity, which models scheduling/activation overhead.
    """

    def __init__(self, config: Optional[SchedulerConfig] = None, mode: str = MODE_INHIBITORY) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown mode: {mode!r}")
        self.config = config or SchedulerConfig()
        if self.config.neuron.refractory_steps < 0:
            raise ValueError("refractory_steps must be non-negative")
        self.mode = mode
        self._neurons = self._build_neurons() if mode != MODE_BASELINE else []

    def _neuron_config(self) -> LIFConfig:
        base = self.config.neuron
        if self.mode == MODE_FIXED:
            return replace(
                base,
                adaptive_increment=0.0,
                adaptive_decay=1.0,
            )
        if self.mode in (MODE_ADAPTIVE, MODE_INHIBITORY):
            return replace(base)
        return replace(base)

    def _build_neurons(self) -> list[LIFNeuron]:
        neuron_config = self._neuron_config()
        return [
            LIFNeuron(neuron_id=f"worker-{index}", config=neuron_config)
            for index in range(self.config.workers)
        ]

    def run(self, events: Iterable[Event]) -> SimulationResult:
        event_list = sorted(events, key=lambda event: (event.arrival, str(event.event_id)))
        pending: list[Event] = []
        active: list[list[Any]] = []  # [worker_index, event, remaining, started_at]
        completed: list[tuple[Event, int, int]] = []  # (event, finish, started)
        next_event = 0
        tick = 0
        admission_count = 0
        spike_count = 0
        wasted_spikes = 0
        last_spike_count = 0

        while (next_event < len(event_list) or pending or active) and tick < self.config.horizon:
            while next_event < len(event_list) and event_list[next_event].arrival <= tick:
                pending.append(event_list[next_event])
                next_event += 1

            pending.sort(key=_priority_order)
            idle = [
                index
                for index in range(self.config.workers)
                if all(item[0] != index for item in active)
            ]
            admissions_this_tick = 0

            if self.mode == MODE_BASELINE:
                for worker in idle:
                    if not pending:
                        break
                    event = pending.pop(0)
                    active.append([worker, event, float(event.work_units), tick])
                    admission_count += 1
                    admissions_this_tick += 1
            else:
                pressure = 0.0
                if pending:
                    max_priority = max(float(event.priority) for event in pending)
                    pressure = self.config.input_floor + (
                        1.0 - self.config.input_floor
                    ) * max_priority
                inhibition = (
                    self.config.inhibition_strength * last_spike_count
                    if self.mode == MODE_INHIBITORY
                    else 0.0
                )
                spikes_this_tick = 0
                for worker in idle:
                    spiked = self._neurons[worker].step(pressure, inhibition=inhibition)
                    if not spiked:
                        continue
                    spike_count += 1
                    spikes_this_tick += 1
                    if pending:
                        event = pending.pop(0)
                        active.append([worker, event, float(event.work_units), tick])
                        admission_count += 1
                        admissions_this_tick += 1
                    else:
                        wasted_spikes += 1
                last_spike_count = spikes_this_tick

            if active:
                available = max(
                    0.0,
                    self.config.capacity_per_tick
                    - self.config.admission_cost * admissions_this_tick,
                )
                progress = min(1.0, available / len(active))
                still_active: list[list[Any]] = []
                for item in active:
                    worker, event, remaining, started = item
                    remaining -= progress
                    if remaining <= 1e-9:
                        completed.append((event, tick + 1, started))
                    else:
                        still_active.append([worker, event, remaining, started])
                active = still_active

            tick += 1

        finished = {event.event_id for event, _finish, _start in completed}
        unfinished = len(event_list) - len(finished)
        tasks_with_deadline = [event for event in event_list if event.deadline is not None]
        on_time = sum(
            1
            for event, finish, _start in completed
            if event.deadline is not None and finish <= event.deadline
        )
        late_completed = sum(
            1
            for event, finish, _start in completed
            if event.deadline is not None and finish > event.deadline
        )
        waits = [start - event.arrival for event, _finish, start in completed]
        flows = [finish - event.arrival for event, finish, _start in completed]
        tardiness = [
            max(0, finish - event.deadline)
            for event, finish, _start in completed
            if event.deadline is not None
        ]
        total = len(event_list)

        return SimulationResult(
            mode=self.mode,
            total_events=total,
            completed=len(completed),
            unfinished=unfinished,
            on_time=on_time,
            late_completed=late_completed,
            admission_count=admission_count,
            spike_count=spike_count,
            wasted_spikes=wasted_spikes,
            mean_wait_time=_mean(waits),
            mean_flow_time=_mean(flows),
            mean_tardiness=_mean(tardiness),
            completion_rate=len(completed) / total if total else 0.0,
            on_time_rate=on_time / len(tasks_with_deadline) if tasks_with_deadline else 0.0,
            horizon_exhausted=bool(
                tick >= self.config.horizon and (next_event < len(event_list) or pending or active)
            ),
            ticks=tick,
        )
