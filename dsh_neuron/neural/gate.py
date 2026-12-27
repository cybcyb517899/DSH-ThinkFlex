"""Inhibitory-first three-state gate (vNext P1).

The gate decides whether the plugin stays silent (BYPASS), only accumulates
signals locally (WATCH), or emits one short intervention (INTERVENE).  Each
signal family is a leaky integrate-and-fire neuron from Phase 5; a spike
resets that neuron, starts its refractory period and globally inhibits the
other neurons for a step.

P1 wires three neurons: duplicate tool calls, budget pressure, and high
relevance memory.  No-progress, burn-rate and risk neurons stay for P2.
"""
from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Any, Deque, Mapping, Optional

from .lif import LIFConfig, LIFNeuron


class GateState(str, Enum):
    BYPASS = "bypass"
    WATCH = "watch"
    INTERVENE = "intervene"


@dataclass
class GateConfig:
    """Default parameters from the vNext design (section 7)."""

    decay: float = 0.85
    theta_watch: float = 0.4
    theta_intervene: float = 1.0
    refractory_steps: int = 5
    inhibition_factor: float = 0.5
    adaptive_theta: bool = True
    duplicate_tool_window: int = 20
    no_progress_rounds: int = 3
    burn_rate_multiplier: float = 3.0
    budget_warn_ratio: float = 0.7
    budget_brake_ratio: float = 0.95

    def __post_init__(self) -> None:
        if not 0.0 < self.decay <= 1.0:
            raise ValueError("decay must be in (0, 1]")
        if not 0.0 < self.theta_watch < self.theta_intervene:
            raise ValueError("theta_watch must be in (0, theta_intervene)")
        if self.refractory_steps < 0:
            raise ValueError("refractory_steps must be non-negative")
        if not 0.0 <= self.inhibition_factor <= 1.0:
            raise ValueError("inhibition_factor must be in [0, 1]")
        if self.duplicate_tool_window < 1:
            raise ValueError("duplicate_tool_window must be >= 1")
        if not 0.0 < self.budget_warn_ratio < self.budget_brake_ratio <= 1.0:
            raise ValueError("budget ratios must satisfy 0 < warn < brake <= 1")


#: Excitatory currents injected by the signal normalizer.
DUPLICATE_CURRENT = 0.6
BUDGET_WARN_CURRENT = 0.3
BUDGET_BRAKE_CURRENT = 0.8
MEMORY_CURRENT = 1.0

NEURON_NAMES = ("duplicate", "budget", "memory")

#: P1 adaptation is fixed by the experience-gate defaults; weights are kept in
#: one place so later phases can tune them without touching the state machine.
_ACTION_LEVEL = {
    "duplicate": "hint",
    "budget": "constraint",
    "memory": "hint",
}


class NeuronGate:
    """Three-state gate driven by LIF neurons."""

    def __init__(self, config: Optional[GateConfig] = None) -> None:
        self.config = config or GateConfig()
        lif_config = LIFConfig(
            threshold=self.config.theta_intervene,
            leak=self.config.decay,
            refractory_steps=self.config.refractory_steps,
            adaptive_increment=0.0,
            adaptive_decay=1.0,
            max_threshold=self.config.theta_intervene,
        )
        self.neurons = {
            name: LIFNeuron(name, lif_config) for name in NEURON_NAMES
        }
        self.state = GateState.BYPASS
        self.step_count = 0
        self.intervention_count = 0
        self.last_intervention: Optional[dict[str, Any]] = None
        self._history: Deque[dict[str, Any]] = deque(maxlen=50)
        self._recent_tools: Deque[tuple[str, str]] = deque(
            maxlen=self.config.duplicate_tool_window
        )
        self._intervention_refractory = 0

    # ------------------------------------------------------------ signals
    @staticmethod
    def _fingerprint(name: str, args: Any) -> tuple[str, str]:
        payload = json.dumps(args, ensure_ascii=False, default=str, sort_keys=True)
        digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()
        return (str(name), digest)

    def track_tool_call(self, name: str, args: Any = None) -> bool:
        """Record a tool call and return whether an identical one is recent."""
        fingerprint = self._fingerprint(name, args)
        duplicate = fingerprint in self._recent_tools
        self._recent_tools.append(fingerprint)
        return duplicate

    def budget_current(self, used_ratio: Optional[float]) -> float:
        if used_ratio is None:
            return 0.0
        ratio = max(0.0, float(used_ratio))
        if ratio >= self.config.budget_brake_ratio:
            return BUDGET_BRAKE_CURRENT
        if ratio >= self.config.budget_warn_ratio:
            return BUDGET_WARN_CURRENT
        return 0.0

    def memory_current(self, best_score: float, *, inject_threshold: float) -> float:
        """Memory relevance is itself a signal: weak hits only reach WATCH."""
        score = max(0.0, float(best_score))
        if score >= inject_threshold:
            return MEMORY_CURRENT
        if score >= 0.35:
            return score
        return 0.0

    # ------------------------------------------------------------ core step
    def step(
        self,
        signals: Mapping[str, float],
        meta: Optional[Mapping[str, Any]] = None,
    ) -> GateState:
        self.step_count += 1
        suppressed = self._intervention_refractory > 0
        if suppressed:
            self._intervention_refractory -= 1

        spikes: list[str] = []
        for name, neuron in self.neurons.items():
            if neuron.step(float(signals.get(name, 0.0))):
                spikes.append(name)

        if spikes:
            for name, neuron in self.neurons.items():
                if name not in spikes:
                    neuron.membrane *= self.config.inhibition_factor

        if spikes and not suppressed:
            reason = spikes[0]
            level = _ACTION_LEVEL.get(reason, "hint")
            if reason == "budget" and float(signals.get("budget", 0.0)) >= BUDGET_BRAKE_CURRENT:
                level = "brake"
            self.state = GateState.INTERVENE
            self.intervention_count += 1
            self._intervention_refractory = self.config.refractory_steps
            self.last_intervention = {
                "step": self.step_count,
                "reason": reason,
                "level": level,
                "signals": {key: round(float(value), 4) for key, value in signals.items()},
                "meta": dict(meta or {}),
            }
        else:
            peak = max(neuron.membrane for neuron in self.neurons.values())
            self.state = (
                GateState.WATCH
                if peak >= self.config.theta_watch
                else GateState.BYPASS
            )

        self._history.append(
            {
                "step": self.step_count,
                "state": self.state.value,
                "signals": {key: round(float(value), 4) for key, value in signals.items()},
            }
        )
        return self.state

    def reset(self) -> None:
        for neuron in self.neurons.values():
            neuron.reset_state(clear_history=True)
        self.state = GateState.BYPASS
        self.step_count = 0
        self.intervention_count = 0
        self.last_intervention = None
        self._history.clear()
        self._recent_tools.clear()
        self._intervention_refractory = 0

    # ------------------------------------------------------------ reporting
    def status(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "step": self.step_count,
            "membrane": {
                name: round(neuron.membrane, 4)
                for name, neuron in self.neurons.items()
            },
            "threshold": {
                name: round(neuron.threshold, 4)
                for name, neuron in self.neurons.items()
            },
            "spikes": {
                name: neuron.spike_count for name, neuron in self.neurons.items()
            },
            "refractory": {
                name: neuron.refractory_remaining
                for name, neuron in self.neurons.items()
            },
            "intervention_count": self.intervention_count,
            "last_intervention": self.last_intervention,
            "recent": list(self._history),
        }


__all__ = [
    "BUDGET_BRAKE_CURRENT",
    "BUDGET_WARN_CURRENT",
    "DUPLICATE_CURRENT",
    "GateConfig",
    "GateState",
    "MEMORY_CURRENT",
    "NEURON_NAMES",
    "NeuronGate",
]
