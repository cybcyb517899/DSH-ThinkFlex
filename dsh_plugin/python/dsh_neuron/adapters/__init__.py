"""Adapters.  Phase 1 ships only a normalised, offline-testable contract."""
from __future__ import annotations

from .dsh_adapter import AdapterEvent, AdapterOutcome, DshAdapter, HostBridge, InMemoryBridge

__all__ = ["DshAdapter", "HostBridge", "InMemoryBridge", "AdapterEvent", "AdapterOutcome"]
