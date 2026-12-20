"""Fast path: direct answers with minimal model calls."""
from __future__ import annotations

from ..models import ReasoningMode
from .base import ReasoningController


class FastPath(ReasoningController):
    mode = ReasoningMode.FAST
    stages = ("answer", "finalize")
    description = "简单问答、基础解释和直接计算；尽量减少模型调用，不启动多轮自主研究。"
    guidance = "直接给出答案与必要依据；除非用户补充要求，不启动多轮自主研究或额外工具调用。"
    verification_policy = "none"
