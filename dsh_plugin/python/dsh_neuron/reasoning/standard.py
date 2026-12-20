"""Standard path: plan, execute, then perform a necessary quality check."""
from __future__ import annotations

from ..models import ReasoningMode
from .base import ReasoningController


class StandardPath(ReasoningController):
    mode = ReasoningMode.STANDARD
    stages = ("plan", "execute", "self_check", "finalize")
    description = "普通分析和常规编程；先形成方案，再进行必要的质量检查。"
    guidance = "先形成简要方案，再执行并做必要的质量检查；只有证据不足或高风险时才转入验证。"
    verification_policy = "conditional"
