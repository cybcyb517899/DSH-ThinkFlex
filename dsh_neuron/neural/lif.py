"""Leaky integrate-and-fire neuron used by the Phase 5 experiment.

The implementation is deliberately small and deterministic.  It is a software
model for scheduling experiments, not a claim of biological fidelity.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class LIFConfig:
    """Parameters for one LIF neuron.

    ``leak`` is the fraction of the membrane potential retained after one tick.
    ``adaptive_increment`` raises the threshold after each spike; the threshold
    relaxes back toward ``threshold`` by ``adaptive_decay`` per tick.
    """

    threshold: float = 1.0
    leak: float = 0.9
    reset: float = 0.0
    refractory_steps: int = 1
    adaptive_increment: float = 0.1
    adaptive_decay: float = 0.95
    max_threshold: float = 2.0

    def __post_init__(self) -> None:
        if self.threshold <= 0:
            raise ValueError("threshold must be positive")
        if not 0.0 < self.leak <= 1.0:
            raise ValueError("leak must be in (0, 1]")
        if self.refractory_steps < 0:
            raise ValueError("refractory_steps must be non-negative")
        if self.adaptive_increment < 0:
            raise ValueError("adaptive_increment must be non-negative")
        if not 0.0 < self.adaptive_decay <= 1.0:
            raise ValueError("adaptive_decay must be in (0, 1]")
        if self.max_threshold < self.threshold:
            raise ValueError("max_threshold must be >= threshold")


@dataclass
class LIFNeuron:
    """A single leaky integrate-and-fire neuron."""

    neuron_id: str = "neuron-0"
    config: LIFConfig = field(default_factory=LIFConfig)
    membrane: float = 0.0
    threshold: float = field(init=False)
    refractory_remaining: int = 0
    spike_count: int = 0
    time: int = 0
    last_spike_time: Optional[int] = None
    last_event: str = "idle"

    def __post_init__(self) -> None:
        self.threshold = self.config.threshold

    def reset_state(self, *, clear_history: bool = False) -> None:
        """Return the membrane/threshold to rest.

        ``clear_history`` also resets the spike counter and clock, which is
        useful for independent simulations.
        """
        self.membrane = self.config.reset
        self.threshold = self.config.threshold
        self.refractory_remaining = 0
        self.last_event = "idle"
        if clear_history:
            self.spike_count = 0
            self.time = 0
            self.last_spike_time = None

    def step(self, current: float = 0.0, inhibition: float = 0.0) -> bool:
        """Advance one tick and return ``True`` when the neuron spikes.

        ``current`` is the excitatory drive; ``inhibition`` is subtracted from
        it.  A refractory neuron leaks and relaxes its threshold but cannot
        spike.
        """
        self.time += 1
        self._relax_threshold()

        if self.refractory_remaining > 0:
            self.refractory_remaining -= 1
            self.membrane = max(0.0, self.membrane * self.config.leak)
            self.last_event = "refractory"
            return False

        self.membrane = max(
            0.0,
            self.membrane * self.config.leak + float(current) - float(inhibition),
        )
        if self.membrane >= self.threshold:
            self.spike_count += 1
            self.last_spike_time = self.time
            self.membrane = self.config.reset
            self.threshold = min(
                self.config.max_threshold,
                self.threshold + self.config.adaptive_increment,
            )
            self.refractory_remaining = self.config.refractory_steps
            self.last_event = "spike"
            return True

        self.last_event = "integrate"
        return False

    def _relax_threshold(self) -> None:
        base = self.config.threshold
        if self.threshold > base:
            self.threshold = max(
                base,
                base + (self.threshold - base) * self.config.adaptive_decay,
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
