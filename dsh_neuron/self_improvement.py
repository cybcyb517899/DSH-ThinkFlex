"""User-authorized self-improvement scope for the plugin's own repository.

The Phase 6 autonomy loop is deliberately read-only: it proposes research
plans and runs registered experiments.  Self-improvement is a separate,
explicit user grant.  While the grant is enabled, an agent governed by this
plugin may edit this repository within the granted scope.

The grant fails closed.  A missing, malformed, or disabled config file means
no write access; the plugin's own config file is never inside the scope, so
an agent cannot widen its own grant.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

DEFAULT_CONFIG_REL = Path("config") / "self_improvement.json"
DEFAULT_ALLOWED = (
    "dsh_neuron/",
    "dsh_plugin/",
    "tests/",
    "docs/",
    "config/",
    "README.md",
)
DEFAULT_DENIED = (
    "config/self_improvement.json",
    "dsh_plugin/node_modules/",
    "dsh_plugin/python/",
)


class SelfImprovementDenied(PermissionError):
    """Raised when an edit is requested but the user grant does not allow it."""


@dataclass(frozen=True)
class SelfImprovementGrant:
    enabled: bool = False
    authorized_by: str = ""
    authorized_at: str = ""
    allowed_paths: tuple[str, ...] = DEFAULT_ALLOWED
    denied_paths: tuple[str, ...] = DEFAULT_DENIED
    require_tests: bool = True
    test_commands: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "authorized_by": self.authorized_by,
            "authorized_at": self.authorized_at,
            "allowed_paths": list(self.allowed_paths),
            "denied_paths": list(self.denied_paths),
            "require_tests": self.require_tests,
            "test_commands": list(self.test_commands),
            "notes": self.notes,
        }


def _as_tuple(value: Any, default: tuple[str, ...]) -> tuple[str, ...]:
    if value is None:
        return default
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise ValueError("expected a list of paths")
    return tuple(str(part).strip().replace("\\", "/") for part in value if str(part).strip())


def grant_from_dict(data: dict[str, Any]) -> SelfImprovementGrant:
    """Build a grant from decoded JSON; unknown shapes fail closed."""
    if not isinstance(data, dict):
        return SelfImprovementGrant()
    try:
        enabled = bool(data.get("enabled", False))
        authorized_by = str(data.get("authorized_by") or "")
        authorized_at = str(data.get("authorized_at") or "")
        allowed = _as_tuple(data.get("allowed_paths"), DEFAULT_ALLOWED)
        denied = _as_tuple(data.get("denied_paths"), DEFAULT_DENIED)
        require_tests = bool(data.get("require_tests", True))
        commands = _as_tuple(data.get("test_commands"), ())
        notes = str(data.get("notes") or "")
    except (TypeError, ValueError):
        return SelfImprovementGrant()
    return SelfImprovementGrant(
        enabled=enabled,
        authorized_by=authorized_by,
        authorized_at=authorized_at,
        allowed_paths=allowed,
        denied_paths=denied,
        require_tests=require_tests,
        test_commands=commands,
        notes=notes,
    )


def find_repo_root(start: Path | None = None) -> Path | None:
    """Locate the repository root by walking up to config/self_improvement.json."""
    here = (start or Path(__file__)).resolve()
    for parent in (here, *here.parents):
        candidate = parent / DEFAULT_CONFIG_REL
        if candidate.is_file():
            return parent
    return None


def load_grant(root: Path | str | None = None) -> SelfImprovementGrant:
    """Load the grant for ``root``; missing or invalid files mean disabled."""
    if root is None:
        root = find_repo_root()
    if root is None:
        return SelfImprovementGrant()
    path = Path(root) / DEFAULT_CONFIG_REL
    if not path.is_file():
        return SelfImprovementGrant()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return SelfImprovementGrant()
    return grant_from_dict(data)


def _normalize(path: str) -> str:
    text = str(path).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def check_paths(
    grant: SelfImprovementGrant,
    paths: Iterable[str],
    root: Path | str | None = None,
) -> dict[str, Any]:
    """Return whether ``paths`` may be edited under ``grant``.

    A path must stay inside the repository, under one of ``allowed_paths``,
    and outside every ``denied_paths`` prefix.
    """
    target_root = None if root is None else Path(root).resolve()
    violations: list[str] = []
    checked: list[str] = []
    for raw in paths:
        normalized = _normalize(raw)
        checked.append(normalized)
        absolute = Path(normalized)
        if absolute.is_absolute() or ".." in absolute.parts:
            violations.append(f"escapes repository root: {normalized}")
            continue
        if target_root is not None:
            try:
                (target_root / absolute).resolve().relative_to(target_root)
            except ValueError:
                violations.append(f"escapes repository root: {normalized}")
                continue
        if any(normalized == denied.rstrip("/") or normalized.startswith(denied) for denied in grant.denied_paths):
            violations.append(f"denied by grant: {normalized}")
            continue
        if not any(normalized == allowed.rstrip("/") or normalized.startswith(allowed) for allowed in grant.allowed_paths):
            violations.append(f"outside allowed scope: {normalized}")
    allowed = grant.enabled and not violations
    if not grant.enabled:
        violations.insert(0, "self-improvement grant is disabled")
    return {
        "allowed": allowed,
        "paths": checked,
        "violations": violations,
        "grant": grant.to_dict(),
    }


def require_paths(
    grant: SelfImprovementGrant,
    paths: Iterable[str],
    root: Path | str | None = None,
) -> dict[str, Any]:
    """Like :func:`check_paths` but raises on a denied edit."""
    result = check_paths(grant, paths, root)
    if not result["allowed"]:
        raise SelfImprovementDenied("; ".join(result["violations"]) or "not allowed")
    return result


def status(root: Path | str | None = None) -> dict[str, Any]:
    """Serializable status for the sidecar/tool surface."""
    grant = load_grant(root)
    resolved = Path(root) if root is not None else find_repo_root()
    return {
        "grant": grant.to_dict(),
        "config": str(resolved / DEFAULT_CONFIG_REL) if resolved is not None else None,
    }
