"""Shared shape of the four reasoning-path controllers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import CognitionState, ReasoningMode, TaskContext


@dataclass(frozen=True)
class ReasoningPlan:
    mode: ReasoningMode
    stages: tuple[str, ...]
    description: str
    guidance: str
    verification_policy: str  # none | conditional | required

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "stages": list(self.stages),
            "description": self.description,
            "guidance": self.guidance,
            "verification_policy": self.verification_policy,
        }


class ReasoningController:
    mode: ReasoningMode
    stages: tuple[str, ...]
    description: str
    guidance: str
    verification_policy: str = "none"

    def plan(
        self,
        task: Optional[TaskContext] = None,
        state: Optional[CognitionState] = None,
    ) -> ReasoningPlan:
        return ReasoningPlan(
            mode=self.mode,
            stages=tuple(self.stages),
            description=self.description,
            guidance=self.guidance,
            verification_policy=self.verification_policy,
        )

    def initial_stage(self) -> str:
        return self.stages[0]

    def next_stage(self, current: Optional[str]) -> Optional[str]:
        if current not in self.stages:
            return self.stages[0]
        index = self.stages.index(current)
        if index + 1 >= len(self.stages):
            return None
        return self.stages[index + 1]

    def to_dict(self) -> dict:
        return self.plan().to_dict()
