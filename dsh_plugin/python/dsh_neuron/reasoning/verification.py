"""Verification path: enumerate checks, gather evidence, cross-check, report."""
from __future__ import annotations

from ..models import ReasoningMode
from .base import ReasoningController


class VerificationPath(ReasoningController):
    mode = ReasoningMode.VERIFICATION
    stages = (
        "list_verification_items",
        "gather_evidence",
        "cross_check",
        "report_verification",
        "finalize",
    )
    description = "高不确定性或高错误成本任务；列出待验证事项、使用可用工具取证并记录来源。"
    guidance = (
        "先列出待验证事项，再使用可用工具取证并记录来源；区分已验证结论与推测，"
        "未验证时不得宣称已确认。"
    )
    verification_policy = "required"
