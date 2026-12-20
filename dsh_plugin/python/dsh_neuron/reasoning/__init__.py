"""Reasoning-path controllers (Fast / Standard / Deep / Verification)."""
from __future__ import annotations

from ..models import ReasoningMode
from .base import ReasoningController, ReasoningPlan
from .deep import DeepPath
from .fast import FastPath
from .standard import StandardPath
from .verification import VerificationPath


class ReasoningRegistry:
    def __init__(self) -> None:
        self._controllers: dict[ReasoningMode, ReasoningController] = {
            ReasoningMode.FAST: FastPath(),
            ReasoningMode.STANDARD: StandardPath(),
            ReasoningMode.DEEP: DeepPath(),
            ReasoningMode.VERIFICATION: VerificationPath(),
        }

    def get(self, mode: ReasoningMode | str) -> ReasoningController:
        if not isinstance(mode, ReasoningMode):
            mode = ReasoningMode(str(mode).lower())
        return self._controllers[mode]

    def all(self) -> dict[ReasoningMode, ReasoningController]:
        return dict(self._controllers)


__all__ = [
    "ReasoningController",
    "ReasoningPlan",
    "ReasoningRegistry",
    "FastPath",
    "StandardPath",
    "DeepPath",
    "VerificationPath",
]
