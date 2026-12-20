"""Configuration loading: JSON, PyYAML when available, else a small YAML subset.

The bundled ``config/governor.yaml`` only uses mappings, scalar values and
inline lists, which this fallback parser supports.  It is deliberately small
so the standalone core has no third-party dependency.
"""
from __future__ import annotations

import ast
import copy
import json
import re
from pathlib import Path
from typing import Any, Optional


DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "complexity": {
        "weights": {
            "logical_depth": 0.25,
            "information_uncertainty": 0.20,
            "dependency_count": 0.20,
            "error_cost": 0.20,
            "verification_need": 0.15,
        },
        "levels": {"low_max": 0.35, "medium_max": 0.60, "high_max": 0.80},
    },
    "mode_selection": {
        "verification_need_threshold": 0.60,
        "verification_error_cost_threshold": 0.70,
        "verification_uncertainty_threshold": 0.70,
        "deep_complexity_threshold": 0.60,
        "standard_complexity_threshold": 0.35,
    },
    "budgets": {
        "low": {"max_model_calls": 2, "max_output_tokens": 1200, "max_tool_calls": 1,
                "max_duration_seconds": 60, "max_retries": 0},
        "medium": {"max_model_calls": 4, "max_output_tokens": 4000, "max_tool_calls": 3,
                   "max_duration_seconds": 180, "max_retries": 1},
        "high": {"max_model_calls": 8, "max_output_tokens": 12000, "max_tool_calls": 8,
                 "max_duration_seconds": 600, "max_retries": 2},
        "critical": {"max_model_calls": 12, "max_output_tokens": 20000, "max_tool_calls": 12,
                     "max_duration_seconds": 900, "max_retries": 2},
    },
    "repetition": {
        "similarity_threshold": 0.85,
        "no_progress_threshold": 2,
        "summary_max_chars": 240,
    },
    "confidence": {
        "expected_evidence": 3,
        "weights": {
            "evidence_coverage": 0.45,
            "verified_fraction": 0.45,
            "conflict_avoidance": 0.10,
        },
        "assumption_penalty": 0.15,
        "external_info_penalty": 0.20,
    },
    "stop": {
        "evidence_sufficiency_confidence": 0.85,
        "evidence_sufficiency_coverage": 0.60,
        "confirmation_error_cost_threshold": 0.70,
    },
}


def deep_merge(base: Any, override: Any) -> Any:
    """Recursively merge mappings; list/scalar override replaces base."""
    if isinstance(base, dict) and isinstance(override, dict):
        result = copy.deepcopy(base)
        for key, value in override.items():
            if key in result:
                result[key] = deep_merge(result[key], value)
            else:
                result[key] = copy.deepcopy(value)
        return result
    return copy.deepcopy(override)


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for index, char in enumerate(line):
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1].isspace():
                return line[:index]
    return line


def _split_inline(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    for char in text:
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if char in "[{":
                depth += 1
            elif char in "]}":
                depth -= 1
            elif char == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
        current.append(char)
    if current:
        parts.append("".join(current).strip())
    return parts


_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")


def _parse_scalar(text: str) -> Any:
    value = text.strip()
    if value == "":
        return None
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        try:
            return ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return value[1:-1]
    lowered = value.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    if lowered in {"null", "none", "~"}:
        return None
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        return [] if not inner else [_parse_scalar(item) for item in _split_inline(inner)]
    if value.startswith("{") and value.endswith("}"):
        inner = value[1:-1].strip()
        result: dict[str, Any] = {}
        if inner:
            for item in _split_inline(inner):
                key, sep, nested = item.partition(":")
                if not sep:
                    raise ValueError(f"invalid inline mapping item: {item!r}")
                result[_parse_scalar(key.strip())] = _parse_scalar(nested)
        return result
    if _INT_RE.match(value):
        return int(value)
    if _FLOAT_RE.match(value):
        try:
            return float(value)
        except ValueError:
            pass
    return value


class MiniYAML:
    """A tiny indentation-based YAML subset loader."""

    @classmethod
    def loads(cls, text: str) -> Any:
        lines: list[tuple[int, str]] = []
        for raw in text.splitlines():
            line = _strip_comment(raw).rstrip()
            if not line.strip():
                continue
            if line.lstrip(" ").startswith("\t"):
                raise ValueError("tabs are not supported in the MiniYAML subset")
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            lines.append((indent, stripped))
        if not lines:
            return {}
        value, index = cls._parse_block(lines, 0, lines[0][0])
        if index != len(lines):
            raise ValueError(f"unexpected trailing content at line {lines[index][1]!r}")
        return value

    @classmethod
    def _parse_block(cls, lines: list[tuple[int, str]], index: int, indent: int) -> tuple[Any, int]:
        if index >= len(lines):
            return {}, index
        if lines[index][1].startswith("-"):
            return cls._parse_list(lines, index, indent)
        return cls._parse_mapping(lines, index, indent)

    @classmethod
    def _parse_mapping(cls, lines: list[tuple[int, str]], index: int, indent: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        while index < len(lines):
            line_indent, content = lines[index]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise ValueError(f"unexpected indentation near: {content!r}")
            if content.startswith("-"):
                break
            key, separator, rest = content.partition(":")
            if not separator:
                raise ValueError(f"expected 'key: value' near: {content!r}")
            key = key.strip().strip("\"'")
            rest = rest.strip()
            index += 1
            if rest == "":
                if index < len(lines) and lines[index][0] > indent:
                    value, index = cls._parse_block(lines, index, lines[index][0])
                else:
                    value = {}
            else:
                value = _parse_scalar(rest)
            result[key] = value
        return result, index

    @classmethod
    def _parse_list(cls, lines: list[tuple[int, str]], index: int, indent: int) -> tuple[list[Any], int]:
        result: list[Any] = []
        while index < len(lines):
            line_indent, content = lines[index]
            if line_indent < indent:
                break
            if line_indent > indent or not content.startswith("-"):
                break
            item = content[1:].strip()
            index += 1
            if item == "":
                if index < len(lines) and lines[index][0] > indent:
                    value, index = cls._parse_block(lines, index, lines[index][0])
                else:
                    value = None
            elif ":" in item and not item.startswith(("[", "{", '"', "'")):
                # "- key: value" starts a mapping item; collect its indented lines.
                sub_lines = [(indent + 2, item)]
                while index < len(lines) and lines[index][0] > indent:
                    sub_lines.append(lines[index])
                    index += 1
                value, consumed = cls._parse_mapping(sub_lines, 0, indent + 2)
                if consumed != len(sub_lines):
                    raise ValueError(f"could not parse list mapping item: {item!r}")
            else:
                value = _parse_scalar(item)
            result.append(value)
        return result, index


def load_config(path: Optional[str | Path] = None) -> dict[str, Any]:
    """Load configuration merged over built-in defaults.

    If ``path`` is omitted, ``<project>/config/governor.yaml`` is attempted.
    Missing files silently yield defaults so the library remains embeddable.
    """
    config = copy.deepcopy(DEFAULT_CONFIG)
    if path is None:
        default_path = Path(__file__).resolve().parent.parent / "config" / "governor.yaml"
        path = default_path if default_path.exists() else None
    if path is None:
        return config
    file_path = Path(path)
    if not file_path.exists():
        return config
    text = file_path.read_text(encoding="utf-8")
    suffix = file_path.suffix.lower()
    if suffix == ".json":
        loaded = json.loads(text)
    else:
        try:
            import yaml  # type: ignore
        except ImportError:
            loaded = MiniYAML.loads(text)
        else:
            loaded = yaml.safe_load(text)
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError("configuration root must be a mapping")
    return deep_merge(config, loaded)
