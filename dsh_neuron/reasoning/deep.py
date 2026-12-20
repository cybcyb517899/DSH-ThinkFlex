"""Deep path: decompose, solve sub-tasks, integrate and check consistency."""
from __future__ import annotations

from ..models import ReasoningMode
from .base import ReasoningController


class DeepPath(ReasoningController):
    mode = ReasoningMode.DEEP
    stages = ("decompose", "solve_subtasks", "integrate", "consistency_check", "finalize")
    description = "复杂技术问题和多步骤研究；拆分子任务、分阶段解决并检查结论一致性。"
    guidance = "先拆解子任务并说明依赖，分阶段解决，最后整合并检查各结论之间的一致性。"
    verification_policy = "conditional"
