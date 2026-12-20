"""Outer-layer adapter contract for a future DeepSeek Harness plugin.

IMPORTANT: nothing in this module calls a DSH API directly.  DSH loads plugins
as Cordis modules and exposes its own services on ``ctx``; the exact host-side
bridge is Phase 2 work.  This module owns a *normalised* event vocabulary and a
``HostBridge`` protocol that a Phase 2 Node plugin can implement.  See
``docs/dsh-plugin-interface-investigation.md`` for the real DSH surfaces the
bridge should be wired to.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol

from .. import Governor, GovernorSession
from ..models import Action, GovernorDecision, TaskContext


@dataclass
class AdapterEvent:
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = ""


class HostBridge(Protocol):
    """Implemented by Phase 2 (in-process Node plugin or sidecar bridge)."""

    def append_governor_event(self, session_id: str, event_type: str, data: dict[str, Any]) -> None: ...

    def request_user_input(self, session_id: str, question: str) -> None: ...

    def steer_agent(self, session_id: str, text: str) -> None: ...

    def cancel_agent(self, session_id: str, reason: str) -> None: ...


class InMemoryBridge:
    """Test/demo bridge that records every call."""

    def __init__(self) -> None:
        self.events: list[AdapterEvent] = []
        self.user_requests: list[tuple[str, str]] = []
        self.steers: list[tuple[str, str]] = []
        self.cancellations: list[tuple[str, str]] = []

    def append_governor_event(self, session_id: str, event_type: str, data: dict[str, Any]) -> None:
        self.events.append(AdapterEvent(kind=event_type, payload={"session_id": session_id, **data}))

    def request_user_input(self, session_id: str, question: str) -> None:
        self.user_requests.append((session_id, question))

    def steer_agent(self, session_id: str, text: str) -> None:
        self.steers.append((session_id, text))

    def cancel_agent(self, session_id: str, reason: str) -> None:
        self.cancellations.append((session_id, reason))


@dataclass
class AdapterOutcome:
    decision: GovernorDecision
    session: GovernorSession


class DshAdapter:
    """Drive a GovernorSession from normalised host events.

    Normalised events correspond to real DSH extension points, but that
    mapping is a Phase 2 design decision, not an API this Phase 1 code fakes:

    ============================  =============================================
    Normalised input              Candidate DSH surface (documented)
    ============================  =============================================
    ``user_input``                session user message / agent inbox
    ``assistant_round``           agent/assistant-stream end + session events
    ``tool_result``               tools/result (observe-only)
    ``model_call``                request header / usage from token metering
    ``turn_end``                  agent/turn-stopping
    ============================  =============================================
    """

    def __init__(self, governor: Governor, bridge: HostBridge, session_id: str) -> None:
        self.governor = governor
        self.bridge = bridge
        self.session_id = session_id
        self.current_session: Optional[GovernorSession] = None

    # ------------------------------------------------------------- lifecycle
    def on_user_input(
        self,
        user_input: str,
        *,
        hints: Optional[Mapping[str, Any]] = None,
        user_limits: Optional[Mapping[str, Any]] = None,
        user_preferences: Optional[Mapping[str, Any]] = None,
    ) -> AdapterOutcome:
        session = self.governor.start_task(
            user_input,
            hints=hints,
            user_limits=user_limits,
            user_preferences=user_preferences,
        )
        self.current_session = session
        self.bridge.append_governor_event(
            self.session_id,
            "governor/classified",
            {"task": session.task.to_dict(), "classification": session.classification_to_dict()},
        )
        if session.initial_decision is not None:
            self._emit(session.initial_decision)
        return AdapterOutcome(decision=session.initial_decision, session=session)

    def _require_session(self) -> GovernorSession:
        if self.current_session is None:
            raise RuntimeError("on_user_input must be called before this event")
        return self.current_session

    def on_model_call(self, tokens_used: int = 0, *, elapsed_seconds: float = 0.0) -> GovernorDecision:
        session = self._require_session()
        session.record_model_call(tokens_used=tokens_used)
        if elapsed_seconds:
            session.record_elapsed(elapsed_seconds)
        decision = session.decide()
        self._emit(decision)
        return decision

    def on_assistant_round(self, text: str, **signals: Any) -> AdapterOutcome:
        session = self._require_session()
        session.record_model_call(tokens_used=int(signals.pop("tokens_used", 0)))
        elapsed = float(signals.pop("elapsed_seconds", 0.0))
        if elapsed:
            session.record_elapsed(elapsed)
        session.observe_round(text, **signals)
        decision = session.decide()
        self._emit(decision)
        return AdapterOutcome(decision=decision, session=session)

    def on_tool_result(self, name: str, *, succeeded: bool = True, detail: str = "") -> GovernorDecision:
        session = self._require_session()
        session.record_tool_call(1)
        if not succeeded:
            session.mark_tool_failed(f"工具 {name} 失败：{detail}".strip())
        decision = session.decide()
        self._emit(decision)
        return decision

    def on_turn_end(self, *, completed: bool, answer: str = "") -> AdapterOutcome:
        session = self._require_session()
        if answer:
            session.observe_round(answer, conclusion=answer, purpose="finalize")
        session.mark_completed(completed)
        decision = session.decide()
        self._emit(decision)
        return AdapterOutcome(decision=decision, session=session)

    # --------------------------------------------------------------- decision
    def _emit(self, decision: GovernorDecision) -> None:
        self.bridge.append_governor_event(self.session_id, "governor/decision", decision.to_dict())
        if decision.action is Action.ASK_USER:
            self.bridge.request_user_input(self.session_id, decision.reason)
        elif decision.action is Action.VERIFY:
            self.bridge.steer_agent(
                self.session_id,
                "进入验证步骤：列出待验证事项、使用可用工具取证并记录来源，区分已验证与推测。",
            )
        elif decision.action in {Action.STOP, Action.FAIL}:
            if decision.stop_reason is not None and decision.stop_reason.value in {"NO_PROGRESS", "FAILED"}:
                self.bridge.cancel_agent(self.session_id, decision.reason)
        elif decision.action is Action.CONTINUE and decision.next_mode is not None:
            # A mode change can be communicated as a steering note without
            # claiming to alter model internals.
            self.bridge.append_governor_event(
                self.session_id,
                "governor/mode",
                {"mode": decision.next_mode.value},
            )
