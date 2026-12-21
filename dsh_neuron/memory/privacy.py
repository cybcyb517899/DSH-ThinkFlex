"""Secret redaction for memory hints.

Memory is injected into a future model prompt, so anything resembling a
credential must be removed before it leaves the store.  This is a conservative
pattern-based filter, not a guarantee; it is paired with the rule that callers
should not persist secret-bearing content in the first place.
"""
from __future__ import annotations

import re

_SECRET_PATTERNS = (
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|secret|token|password|passwd|authorization)\b"
        r"\s*[:=]\s*([^\s,;]{3,})"
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
)


def redact_secrets(text: object, *, placeholder: str = "[REDACTED]") -> str:
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            value = pattern.sub(lambda match: f"{match.group(1)}={placeholder}", value)
        else:
            value = pattern.sub(placeholder, value)
    return value


def contains_secret(text: object) -> bool:
    value = str(text or "")
    return any(pattern.search(value) for pattern in _SECRET_PATTERNS)
