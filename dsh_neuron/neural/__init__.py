"""Phase 5 bionic-neuron experiment: LIF neurons and event-driven scheduling."""
from __future__ import annotations

from .lif import LIFConfig, LIFNeuron
from .scheduler import (
    Event,
    MODES,
    MODE_ADAPTIVE,
    MODE_BASELINE,
    MODE_FIXED,
    MODE_INHIBITORY,
    NeuralScheduler,
    SchedulerConfig,
    SimulationResult,
)

__all__ = [
    "LIFConfig",
    "LIFNeuron",
    "Event",
    "MODES",
    "MODE_BASELINE",
    "MODE_FIXED",
    "MODE_ADAPTIVE",
    "MODE_INHIBITORY",
    "SchedulerConfig",
    "SimulationResult",
    "NeuralScheduler",
]
