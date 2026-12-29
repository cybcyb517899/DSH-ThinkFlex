"""JSON-lines sidecar exposing the Phase 1 governor to a DSH plugin.

The DSH plugin (Node/Cordis) communicates with this process over stdin/stdout,
one JSON object per line.  This file intentionally has no third-party
dependencies so it can run anywhere the Python core already runs.

Request shape:  {"id": 1, "op": "start", "key": "agent-123", ...}
Response shape: {"id": 1, "ok": true, "result": {...}}
                {"id": 1, "ok": false, "error": "..."}
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Mapping, Optional

from . import __version__
from .autonomy import AutonomyEngine, GapContext, default_registry
from .confidence import EvidenceItem
from .credibility import assess_evidence_item, assess_source_credibility, derive_independence
from .retrieval import rank_cases
from .governor import Governor, GovernorSession
from .hypotheses import HypothesisLedger
from .memory import SQLiteMemoryEngine
from .memory.privacy import redact_secrets
from .memory.task_store import TaskSessionStore
from .neural.gate import (
    DUPLICATE_CURRENT,
    RISK_CURRENT,
    NeuronGate,
    is_risky_tool,
)
from .self_improvement import check_paths, find_repo_root, load_grant

SIDECAR_PROTOCOL_VERSION = 1


class Sidecar:
    """Stateful dispatcher; kept separate from stdin/stdout for tests."""

    def __init__(
        self,
        governor: Optional[Governor] = None,
        memory: Any = None,
        autonomy: Optional[AutonomyEngine] = None,
        task_store: Optional[TaskSessionStore] = None,
        hypothesis_ledger: Optional[HypothesisLedger] = None,
    ) -> None:
        self.governor = governor or Governor(memory=memory)
        if autonomy is None:
            # Autonomy state persists in the same SQLite file as memory, by
            # default and in every profile (silent included): unfinished
            # plans survive a sidecar restart without the model calling
            # any autonomy tool.  Without a file-backed memory there is
            # nowhere durable to write, so the engine stays in-memory.
            memory_path = getattr(self.governor.memory, "path", None)
            db_path = (
                memory_path
                if isinstance(memory_path, str) and memory_path != ":memory:"
                else None
            )
            autonomy = AutonomyEngine(registry=default_registry(), db_path=db_path)
        self.autonomy = autonomy
        self.hypothesis_ledger = hypothesis_ledger or HypothesisLedger(
            memory=self.governor.memory
        )
        self.sessions: dict[str, Any] = {}
        self.by_session_id: dict[str, str] = {}
        self.start_requests: dict[str, dict[str, Any]] = {}
        self.task_store = task_store or TaskSessionStore()
        self.memory_persisted: set[str] = set()
        self.gates: dict[str, NeuronGate] = {}
        self._rate_marks: dict[str, dict[str, float]] = {}
        # Host-observed tool dispatch per session key: the basis on which
        # evidence independence is derived (never the model's declaration).
        self._dispatched_tools: dict[str, set[str]] = {}

    # ------------------------------------------------------------------ helpers
    def _gate(self, key: str) -> NeuronGate:
        gate = self.gates.get(key)
        if gate is None:
            gate = NeuronGate()
            self.gates[key] = gate
        return gate

    def _derive_evidence(self, key: str, item: Mapping[str, Any]) -> EvidenceItem:
        """Build evidence from a model-supplied mapping, host-deriving trust.

        Declared ``independent``/``kind``/``verification_status`` are claims.
        Independence is derived from host-observed tool dispatch or external
        provenance; an ``independent_verification`` label without that basis
        is downgraded, and a ``verified`` status without independence is
        downgraded to ``unverified`` so the model cannot self-certify.
        """
        dispatched = self._dispatched_tools.get(key, set())
        kind = str(item.get("kind", "model_claim") or "model_claim")
        acquisition = str(item.get("acquisition", "unknown") or "unknown")
        independent, basis = derive_independence(
            kind=kind,
            acquisition=acquisition,
            source=str(item.get("source", "unknown")),
            source_id=str(item.get("source_id", "")),
            host_tool_dispatch=bool(dispatched),
            dispatched_tools=dispatched,
        )
        status = str(item.get("verification_status", "unknown") or "unknown")
        if kind == "independent_verification" and not independent:
            kind = "tool_result" if acquisition in {
                "tool", "local_python", "local_python_numpy", "web",
            } else "model_claim"
            basis = f"{basis};kind_downgraded"
        if status == "verified" and not independent:
            status = "unverified"
            basis = f"{basis};status_downgraded"
        return EvidenceItem(
            source=str(item.get("source", "unknown")),
            claim=str(item.get("claim", "")),
            reliability=float(item.get("reliability", 0.5)),
            independent=independent,
            declared_independent=(
                bool(item["independent"]) if item.get("independent") is not None else None
            ),
            independence_basis=basis,
            kind=kind,
            source_id=str(item.get("source_id", "")),
            acquisition=acquisition,
            observed_at=str(item.get("observed_at", "")),
            verification_status=status,
        )

    @staticmethod
    def _derive_hypothesis_independence(source: str) -> tuple[bool, str]:
        """Derive independence for hypothesis evidence/counterexamples.

        No session dispatch record reaches these ops, so the basis is
        external provenance only: a local artifact path or a web source.
        A bare ``independent=true`` from the model grants nothing.
        """
        acquisition = "web" if source.startswith(("http://", "https://")) else "local_python"
        return derive_independence(
            kind="tool_result", acquisition=acquisition, source=source
        )

    @staticmethod
    def _budget_ratio(session: Any) -> Optional[float]:
        budget = getattr(session, "budget", None)
        if budget is None:
            return None
        pairs = (
            (getattr(budget, "consumed_model_calls", 0), getattr(budget, "max_model_calls", 0)),
            (getattr(budget, "consumed_tokens", 0), getattr(budget, "max_output_tokens", 0)),
            (getattr(budget, "consumed_tool_calls", 0), getattr(budget, "max_tool_calls", 1)),
            (getattr(budget, "elapsed_seconds", 0.0), getattr(budget, "max_duration_seconds", 0.0)),
        )
        ratios = [used / maximum for used, maximum in pairs if maximum and maximum > 0]
        return max(ratios) if ratios else None

    @staticmethod
    def _has_verification(session: Any) -> bool:
        verification = getattr(session, "verification", None)
        if verification is not None and getattr(verification, "attempted", False):
            return True
        state = getattr(session, "state", None)
        status = getattr(state, "verification_status", None)
        value = getattr(status, "value", status)
        return value not in (None, "", "unverified", "unknown")

    def _rate_signals(self, key: str, session: Any) -> dict[str, float]:
        """Cumulative tokens and tool calls per minute since session start.

        A one-minute minimum window keeps a single burst from being divided
        by a near-zero interval (one call right after start would otherwise
        look like tens of thousands of calls per minute).
        """
        budget = getattr(session, "budget", None)
        if budget is None:
            return {}
        tokens = float(getattr(budget, "consumed_tokens", 0) or 0)
        tools = float(getattr(budget, "consumed_tool_calls", 0) or 0)
        now = time.monotonic()
        mark = self._rate_marks.get(key)
        if mark is None:
            self._rate_marks[key] = {"start_t": now, "tokens": tokens, "tools": tools}
            return {}
        elapsed = max(now - float(mark.get("start_t", now)), 1e-3)
        tokens_delta = max(0.0, tokens - float(mark.get("tokens", 0.0)))
        tools_delta = max(0.0, tools - float(mark.get("tools", 0.0)))
        window = max(elapsed, 60.0)
        return {
            "tokens_per_minute": tokens_delta / window * 60.0,
            "tool_calls_per_minute": tools_delta / window * 60.0,
        }

    @staticmethod
    def _burn_baselines(session: Any, gate: NeuronGate) -> dict[str, Optional[float]]:
        budget = getattr(session, "budget", None)
        tokens = None
        tools = None
        if budget is not None:
            duration = float(getattr(budget, "max_duration_seconds", 0.0) or 0.0)
            if duration > 0:
                max_tokens = float(getattr(budget, "max_output_tokens", 0) or 0)
                max_tools = float(getattr(budget, "max_tool_calls", 0) or 0)
                if max_tokens > 0:
                    tokens = max_tokens / duration * 60.0
                if max_tools > 0:
                    tools = max_tools / duration * 60.0
        return {
            "baseline_tokens_per_minute": tokens
            if tokens is not None
            else gate.config.baseline_tokens_per_minute,
            "baseline_tool_calls_per_minute": tools
            if tools is not None
            else gate.config.baseline_tool_calls_per_minute,
        }

    def _note_gate(
        self,
        key: str,
        session: Any,
        *,
        kind: str = "",
        tool: str = "",
        args: Any = None,
    ) -> NeuronGate:
        gate = self._gate(key)
        signals: dict[str, float] = {}
        detail: dict[str, Any] = {}
        if kind == "tool_call":
            duplicate = gate.track_tool_call(tool, args)
            signals["duplicate"] = DUPLICATE_CURRENT if duplicate else 0.0
            detail["duplicate"] = duplicate
            risky = is_risky_tool(tool, args)
            verified = self._has_verification(session)
            signals["risk"] = gate.risk_current(risky=risky, verified=verified)
            detail["risky_tool"] = risky
            detail["verified"] = verified
            # Verification activity is derived from real tool dispatch, not
            # model self-report: in silent profile the verify/evidence tools
            # are hidden, so attempted would otherwise stay False forever.
            # The current call is judged on prior state; it counts as
            # activity for subsequent calls.
            if tool:
                session.verification.attempted = True
                self._dispatched_tools.setdefault(key, set()).add(tool)
        rates = self._rate_signals(key, session)
        if rates:
            baselines = self._burn_baselines(session, gate)
            signals["explosion"] = gate.explosion_current(
                tokens_per_minute=rates.get("tokens_per_minute", 0.0),
                tool_calls_per_minute=rates.get("tool_calls_per_minute", 0.0),
                baseline_tokens_per_minute=baselines["baseline_tokens_per_minute"],
                baseline_tool_calls_per_minute=baselines["baseline_tool_calls_per_minute"],
            )
            detail.update(
                {
                    "tokens_per_minute": round(rates.get("tokens_per_minute", 0.0), 3),
                    "tool_calls_per_minute": round(rates.get("tool_calls_per_minute", 0.0), 3),
                }
            )
        ratio = self._budget_ratio(session)
        if ratio is not None:
            signals["budget"] = gate.budget_current(ratio)
            detail["budget_ratio"] = round(ratio, 4)
        gate.step(signals, detail)
        return gate

    # ------------------------------------------------------------- reflection
    def _reflection_signals(
        self, key: str, session: Any, extra: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        """Collect already-recorded signals for reflection triggers (P2)."""
        gate = self.gates.get(key)
        spikes = {}
        if gate is not None:
            spikes = {
                name: neuron.spike_count for name, neuron in gate.neurons.items()
            }
        decision = getattr(session, "last_decision", None)
        stop_reason = None
        if decision is not None and decision.stop_reason is not None:
            stop_reason = decision.stop_reason.value
        elif getattr(session.state, "stop_reason", None) is not None:
            stop_reason = session.state.stop_reason.value
        assessment = getattr(session, "last_confidence", None)
        signals: dict[str, Any] = {
            "task": str(getattr(session.task, "user_input", "") or ""),
            "session_id": session.session_id,
            "stop_reason": stop_reason,
            "completed": bool(session.completed),
            "tool_failed": bool(session.tool_failed),
            "tool_failure_reason": session.tool_failure_reason,
            "safety_violation": bool(session.safety_violation),
            "safety_reason": session.safety_reason,
            "conflicts": session.verification.conflicts,
            "verification_status": getattr(
                session.state.verification_status,
                "value",
                session.state.verification_status,
            ),
            "verification_attempted": bool(session.verification.attempted),
            "required_verification": bool(session.task.required_verification),
            "unresolved_assumptions": list(
                session.verification.unresolved_assumptions
            ),
            "consecutive_no_progress": (
                session.repetition.consecutive_invalid_repetitions
            ),
            "consumed_tool_calls": session.budget.consumed_tool_calls,
            "consumed_model_calls": session.budget.consumed_model_calls,
            "consumed_retries": session.budget.consumed_retries,
            "gate_spikes": spikes,
            "conclusion": redact_secrets(session.final_conclusion or ""),
        }
        if assessment is not None:
            signals["confidence"] = assessment.confidence_estimate
            signals["evidence_coverage"] = assessment.evidence_coverage
        if extra:
            signals.update(extra)
        return signals

    def _observe_reflection(
        self, key: str, session: Any, extra: Optional[dict[str, Any]] = None
    ) -> None:
        """Queue reflections from task signals; never break the task."""
        try:
            self.autonomy.observe_task_signals(
                self._reflection_signals(key, session, extra)
            )
        except Exception:
            pass

    def _reflection_hints(self) -> list[dict[str, Any]]:
        """Process pending reflections at a task-start boundary (P2).

        Bounded by the autonomy reflection budget; entries are candidates
        (unverified) and labelled as such for the model.
        """
        try:
            entries = self.autonomy.process_pending_reflections()
        except Exception:
            return []
        return [
            {
                "entry_id": entry.entry_id,
                "trigger": entry.trigger,
                "summary": redact_secrets(entry.hint_text()),
                "status": entry.status,
                "verified": entry.verified,
                "token_cost": entry.token_cost,
            }
            for entry in entries
        ]

    def _get(self, key: Optional[str]) -> Any:
        if not key:
            raise ValueError("missing session key")
        session = self.sessions.get(str(key))
        if session is None:
            raise KeyError(f"unknown session key: {key!r}")
        return session

    @staticmethod
    def _start_request(request: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "task": str(request.get("task") or ""),
            "hints": dict(request.get("hints") or {}),
            "user_limits": dict(request.get("user_limits") or {}),
            "user_preferences": dict(request.get("user_preferences") or {}),
        }

    @staticmethod
    def _task_status(session: Any) -> str:
        reason = None
        if session.last_decision is not None and session.last_decision.stop_reason is not None:
            reason = session.last_decision.stop_reason.value
        if session.completed and reason == "COMPLETED":
            return "completed"
        if reason in {"BUDGET_EXHAUSTED", "FAILED", "NO_PROGRESS"}:
            return "stopped"
        if session.user_stop:
            return "stopped"
        if session.paused:
            return "paused"
        return "active"

    def _persist(self, key: str, session: Any) -> None:
        start_request = self.start_requests.get(key)
        if start_request is None:
            return
        self.task_store.save(
            key,
            session_id=session.session_id,
            start_request=start_request,
            snapshot=session.to_persisted_state(),
            status=self._task_status(session),
        )

    def _resume(self, request: Mapping[str, Any]) -> dict[str, Any]:
        key = str(request.get("key") or "").strip()
        if not key:
            raise ValueError("resume requires a non-empty key")
        row = self.task_store.load(key)
        if row is None:
            raise KeyError(f"no persisted task for key: {key!r}")
        start_request = row["start_request"]
        session = GovernorSession.from_persisted_state(
            self.governor,
            start_request,
            row["snapshot"],
        )
        self.sessions[key] = session
        self.by_session_id[session.session_id] = key
        self.start_requests[key] = start_request
        self.task_store.mark(key, "active")
        result = self._result_for(session)
        result["key"] = key
        result["resumed"] = True
        result["mode"] = session.mode.value
        result["budget_level"] = session.budget_level.value
        result["controller_plan"] = session.controller.plan().to_dict()
        return result

    @staticmethod
    def _snapshot(session: Any) -> dict[str, Any]:
        return session.to_dict()

    def _result_for(self, session: Any) -> dict[str, Any]:
        return {
            "session": self._snapshot(session),
            "decision": session.last_decision.to_dict() if session.last_decision else None,
        }

    def _start(self, request: Mapping[str, Any]) -> dict[str, Any]:
        key = str(request.get("key") or "").strip()
        if not key:
            raise ValueError("start requires a non-empty key")
        task_text = request.get("task")
        if not isinstance(task_text, str) or not task_text.strip():
            raise ValueError("start requires a non-empty task string")
        session = self.governor.start_task(
            task_text,
            hints=request.get("hints") or {},
            user_limits=request.get("user_limits") or {},
            user_preferences=request.get("user_preferences") or {},
        )
        self.sessions[key] = session
        self.by_session_id[session.session_id] = key
        self.start_requests[key] = self._start_request(request)
        self._persist(key, session)
        result = self._result_for(session)
        result["key"] = key
        result["mode"] = session.mode.value
        result["budget_level"] = session.budget_level.value
        result["controller_plan"] = session.controller.plan().to_dict()
        result["initial_decision"] = (
            session.initial_decision.to_dict() if session.initial_decision else None
        )
        gate = NeuronGate()
        self.gates[key] = gate
        self._rate_marks[key] = {"start_t": time.monotonic(), "tokens": 0.0, "tools": 0.0}
        result["memory_hints"] = []
        # Reflection boundary (audit P2): process reflections queued by
        # earlier tasks first (bounded, candidate-only), then observe this
        # task's memory-recall signals for the next boundary.  No
        # background process; silent profile included.
        result["reflection_hints"] = (
            self._reflection_hints() if request.get("reflection", True) else []
        )
        if request.get("memory", True):
            from .memory.tokenize import DEFAULT_INJECT_THRESHOLD

            scored = self._memory_scores(task_text)
            best_score = max((score for _record, score in scored), default=0.0)
            gate.step(
                {"memory": gate.memory_current(best_score, inject_threshold=DEFAULT_INJECT_THRESHOLD)},
                {"best_memory_score": round(best_score, 4)},
            )
            if gate.state.value == "intervene":
                result["memory_hints"] = self._memory_hints_from(scored)
            second_score = scored[1][1] if len(scored) > 1 else 0.0
            self._observe_reflection(
                key,
                session,
                {
                    "memory_best_score": best_score,
                    "memory_second_score": second_score,
                    "memory_inject_threshold": DEFAULT_INJECT_THRESHOLD,
                },
            )
        result["gate"] = gate.status()
        return result

    def _round(self, request: Mapping[str, Any]) -> dict[str, Any]:
        session = self._get(request.get("key"))
        verdict = session.observe_round(
            str(request.get("text") or ""),
            new_facts=request.get("new_facts") or [],
            new_evidence=request.get("new_evidence") or [],
            new_constraints=request.get("new_constraints") or [],
            conclusion=request.get("conclusion"),
            conclusion_changed=bool(request.get("conclusion_changed", False)),
            purpose=str(request.get("purpose") or "explore"),
            verification_added=bool(request.get("verification_added", False)),
            progress_signal=bool(request.get("progress_signal", False)),
            subgoals_completed=request.get("subgoals_completed"),
            subgoals_total=request.get("subgoals_total"),
            model_self_confidence=request.get("model_self_confidence"),
            summary=request.get("summary"),
        )
        result = self._result_for(session)
        result["verdict"] = {
            "round_index": verdict.round_index,
            "similarity_to_previous": verdict.similarity_to_previous,
            "max_similarity": verdict.max_similarity,
            "classification": verdict.classification.value,
            "has_new_information": verdict.has_new_information,
            "effective_progress": verdict.effective_progress,
            "consecutive_no_progress": verdict.consecutive_no_progress,
            "summary": verdict.summary,
            "reason": verdict.reason,
        }
        return result

    def _autonomy_summary(self) -> dict[str, Any]:
        status = self.autonomy.status()
        status.pop("audit", None)
        return status

    def _memory_scores(self, task_text: str, limit: int = 3) -> list[tuple[Any, float]]:
        """Score prior memories against the task text (best match first)."""
        try:
            search_scored = getattr(self.governor.memory, "search_scored", None)
            if callable(search_scored):
                return list(
                    search_scored(
                        task_text,
                        limit=max(1, int(limit)),
                        min_score=0.0,
                    )
                )
            return [
                (record, 1.0)
                for record in self.governor.memory.search(
                    task_text, limit=max(1, int(limit))
                )
            ]
        except Exception:
            return []

    def _memory_hints_from(self, scored: list[tuple[Any, float]]) -> list[dict[str, Any]]:
        """Build injectable hints (secrets redacted, 300-char total cap)."""
        from .memory.tokenize import DEFAULT_INJECT_THRESHOLD

        hints: list[dict[str, Any]] = []
        budget = 300
        touch = getattr(self.governor.memory, "touch", None)
        for record, score in scored:
            if float(score) < DEFAULT_INJECT_THRESHOLD:
                continue
            if budget <= 0:
                break
            summary = redact_secrets(record.summary)
            if len(summary) > budget:
                summary = summary[: max(0, budget - 3)] + "..."
            budget -= len(summary)
            hints.append(
                {
                    "record_id": record.record_id,
                    "task_id": record.task_id,
                    "kind": record.kind,
                    "summary": summary,
                    "tags": [redact_secrets(tag) for tag in record.tags],
                    "created_at": record.created_at,
                    "score": round(float(score), 3),
                }
            )
            if callable(touch):
                try:
                    touch(record.record_id)
                except Exception:
                    pass
        return hints

    def _memory_hints(self, task_text: str, limit: int = 3) -> list[dict[str, Any]]:
        """Retrieve relevant prior experience while keeping secrets out.

        vNext: hints are only injected above the injection threshold and the
        total injected text is capped (300 characters, a conservative proxy
        for 300 tokens).  Lower-scoring records stay available through the
        explicit ``memory_search`` tool instead of being pushed into the
        prompt.
        """
        return self._memory_hints_from(self._memory_scores(task_text, limit))

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        raise ValueError("expected a string or a list of strings")

    # ---------------------------------------------------------------- dispatch
    def handle(self, request: Mapping[str, Any]) -> dict[str, Any]:
        op = str(request.get("op") or "")
        try:
            if op == "ping":
                result: Any = {"protocol": SIDECAR_PROTOCOL_VERSION, "version": __version__}
            elif op == "start":
                result = self._start(request)
            elif op == "resume":
                result = self._resume(request)
            elif op == "tasks":
                result = {"tasks": self.task_store.list_active()}
            elif op == "status":
                key = str(request.get("key") or "")
                session = self._get(key)
                result = self._result_for(session)
                result["gate"] = self._gate(key).status()
            elif op == "gate":
                key = str(request.get("key") or "")
                self._get(key)
                result = {"gate": self._gate(key).status()}
            elif op == "decide":
                session = self._get(request.get("key"))
                session.decide()
                # Turn boundary: queue reflections for failed / budget /
                # no-progress / conflict outcomes (deduplicated with the
                # complete op below by fingerprint).
                self._observe_reflection(str(request.get("key") or ""), session)
                result = self._result_for(session)
            elif op == "round":
                result = self._round(request)
            elif op == "record":
                session = self._get(request.get("key"))
                kind = str(request.get("kind") or "")
                if kind == "model_call":
                    session.record_model_call(int(request.get("tokens", 0) or 0))
                elif kind == "tokens":
                    session.record_tokens(int(request.get("tokens", 0) or 0))
                elif kind == "tool_call":
                    session.record_tool_call(int(request.get("count", 1) or 1))
                elif kind == "elapsed":
                    session.record_elapsed(float(request.get("seconds", 0.0) or 0.0))
                elif kind == "retry":
                    session.record_retry()
                elif kind == "stream_interrupted":
                    session.stream_interrupted = True
                    session._log("stream.interrupted")
                else:
                    raise ValueError(f"unknown record kind: {kind!r}")
                result = self._result_for(session)
                result["gate"] = self._note_gate(
                    str(request.get("key") or ""),
                    session,
                    kind=kind,
                    tool=str(request.get("tool") or request.get("name") or ""),
                    args=request.get("args"),
                ).status()
            elif op == "evidence":
                session = self._get(request.get("key"))
                raw_items = request.get("items") or []
                items = [
                    self._derive_evidence(str(request.get("key") or ""), item)
                    for item in raw_items
                ]
                session.set_evidence(items)
                result = self._result_for(session)
            elif op == "verification":
                session = self._get(request.get("key"))
                session.record_verification(
                    total_key_steps=int(request.get("total_key_steps", 0) or 0),
                    verified_key_steps=int(request.get("verified_key_steps", 0) or 0),
                    conflicts=int(request.get("conflicts", 0) or 0),
                    unresolved_assumptions=request.get("unresolved_assumptions") or [],
                    unresolved_questions=request.get("unresolved_questions") or [],
                    external_info_needed=bool(request.get("external_info_needed", False)),
                    model_self_confidence=request.get("model_self_confidence"),
                )
                result = self._result_for(session)
            elif op == "complete":
                session = self._get(request.get("key"))
                session.mark_completed(
                    bool(request.get("completed", True)),
                    completed_parts=request.get("completed_parts") or [],
                    unfinished_parts=request.get("unfinished_parts") or [],
                    conclusion=str(request.get("conclusion") or ""),
                )
                result = self._result_for(session)
                if (
                    session.completed
                    and request.get("persist_memory", True)
                    and session.session_id not in self.memory_persisted
                ):
                    records = session.persist_memory(
                        include_reasoning=bool(request.get("include_reasoning", True))
                    )
                    self.memory_persisted.add(session.session_id)
                    result["memory_records"] = [record.record_id for record in records]
                self._observe_reflection(str(request.get("key") or ""), session)
            elif op == "memory_persist":
                session = self._get(request.get("key"))
                records = session.persist_memory(
                    include_reasoning=bool(request.get("include_reasoning", True))
                )
                result = {"records": [record.to_dict() for record in records]}
            elif op == "memory_search":
                records = self.governor.memory.search(
                    str(request.get("query") or ""),
                    limit=int(request.get("limit", 5) or 5),
                    kind=request.get("kind"),
                    tags=request.get("tags"),
                )
                result = {"records": [record.to_dict() for record in records]}
            elif op == "memory_recent":
                records = self.governor.memory.recent(
                    limit=int(request.get("limit", 10) or 10),
                    kind=request.get("kind"),
                )
                result = {"records": [record.to_dict() for record in records]}
            elif op == "memory_delete":
                record_id = str(request.get("record_id") or "").strip()
                if not record_id:
                    raise ValueError("memory_delete requires record_id")
                result = {"deleted": bool(self.governor.memory.delete(record_id))}
            elif op == "memory_clear":
                result = {"deleted": int(self.governor.memory.clear())}
            elif op == "autonomy_discover":
                task = request.get("task")
                if not isinstance(task, str) or not task.strip():
                    raise ValueError("autonomy_discover requires a non-empty task string")
                context = GapContext(
                    task=task,
                    known_facts=self._string_list(request.get("known_facts")),
                    unresolved_questions=self._string_list(request.get("unresolved_questions")),
                    unresolved_assumptions=self._string_list(request.get("unresolved_assumptions")),
                    conflicts=self._string_list(request.get("conflicts")),
                    missing_verification=self._string_list(request.get("missing_verification")),
                    confidence=float(request.get("confidence", 0.0) or 0.0),
                    evidence_coverage=float(request.get("evidence_coverage", 0.0) or 0.0),
                    consecutive_no_progress=int(request.get("consecutive_no_progress", 0) or 0),
                    required_evidence=self._string_list(request.get("required_evidence")),
                    metadata=dict(request.get("metadata") or {}),
                )
                gaps = self.autonomy.discover_gaps(context)
                result = {
                    "gaps": [gap.to_dict() for gap in gaps],
                    "status": self._autonomy_summary(),
                }
            elif op == "autonomy_plan":
                gap_id = str(request.get("gap_id") or "")
                if not gap_id:
                    raise ValueError("autonomy_plan requires gap_id")
                plan = self.autonomy.propose_plan(gap_id)
                result = {"plan": plan.to_dict(), "status": self._autonomy_summary()}
            elif op == "autonomy_approve":
                plan_id = str(request.get("plan_id") or "")
                if not plan_id:
                    raise ValueError("autonomy_approve requires plan_id")
                approval = self.autonomy.record_approval(
                    plan_id,
                    approved=request.get("approved") is True,
                    approver=str(request.get("approver") or ""),
                    reason=str(request.get("reason") or ""),
                )
                plan = self.autonomy.plans[plan_id]
                result = {
                    "approval": approval.to_dict(),
                    "plan": plan.to_dict(),
                    "status": self._autonomy_summary(),
                }
            elif op == "autonomy_execute":
                plan_id = str(request.get("plan_id") or "")
                approval_id = str(request.get("approval_id") or "")
                experiment = str(request.get("experiment") or request.get("experiment_name") or "")
                if not plan_id or not approval_id or not experiment:
                    raise ValueError("autonomy_execute requires plan_id, approval_id and experiment")
                execution = self.autonomy.execute(
                    plan_id,
                    experiment,
                    approval_id=approval_id,
                    payload=dict(request.get("payload") or {}),
                )
                result = {
                    "result": execution.to_dict(),
                    "status": self._autonomy_summary(),
                }
            elif op == "autonomy_evaluate":
                result_id = str(request.get("result_id") or "")
                if not result_id:
                    raise ValueError("autonomy_evaluate requires result_id")
                confidence_before = request.get("confidence_before")
                evaluation = self.autonomy.evaluate(
                    result_id,
                    confidence_before=(
                        float(confidence_before) if confidence_before is not None else None
                    ),
                )
                result = {
                    "evaluation": evaluation.to_dict(),
                    "status": self._autonomy_summary(),
                }
            elif op == "autonomy_status":
                result = self.autonomy.status()
            elif op == "reflection_status":
                result = {
                    "reflection": self.autonomy.reflection_status(),
                    "pending": [
                        item.to_dict()
                        for item in self.autonomy.reflections.values()
                        if item.status == "pending"
                    ],
                    "entries": [
                        entry.to_dict()
                        for entry in self.autonomy.reflection_entries.values()
                    ],
                }
            elif op == "autonomy_experiments":
                result = {"experiments": self.autonomy.registry.specs()}
            elif op == "self_improvement":
                raw_paths = request.get("paths") or []
                if isinstance(raw_paths, str):
                    raw_paths = [raw_paths]
                if not isinstance(raw_paths, list):
                    raise ValueError("paths must be a string or a list of strings")
                root = find_repo_root()
                grant = load_grant(root)
                result = {
                    "grant": grant.to_dict(),
                    "config": (
                        str(root / "config" / "self_improvement.json") if root else None
                    ),
                    "check": check_paths(grant, raw_paths, root),
                }
            elif op == "hypothesis_add":
                hypothesis_id = str(request.get("hypothesis_id") or "").strip()
                statement = str(request.get("statement") or "").strip()
                if not hypothesis_id or not statement:
                    raise ValueError("hypothesis_add requires hypothesis_id and statement")
                item = self.hypothesis_ledger.add(hypothesis_id, statement)
                result = {"hypothesis": item.to_dict()}
            elif op == "hypothesis_evidence":
                hypothesis_id = str(request.get("hypothesis_id") or "").strip()
                if not hypothesis_id:
                    raise ValueError("hypothesis_evidence requires hypothesis_id")
                source = str(request.get("source") or "unknown")
                derived, basis = self._derive_hypothesis_independence(source)
                result = self.hypothesis_ledger.add_evidence(
                    hypothesis_id,
                    claim=str(request.get("claim") or ""),
                    source=source,
                    reliability=float(request.get("reliability", 0.5) or 0.5),
                    direction=str(request.get("direction") or "support"),
                    independent=derived,
                    declared_independent=(
                        bool(request["independent"])
                        if "independent" in request
                        else None
                    ),
                    independence_basis=basis,
                )
            elif op == "hypothesis_counterexample":
                hypothesis_id = str(request.get("hypothesis_id") or "").strip()
                if not hypothesis_id:
                    raise ValueError("hypothesis_counterexample requires hypothesis_id")
                source = str(request.get("source") or "unknown")
                derived, basis = self._derive_hypothesis_independence(source)
                result = self.hypothesis_ledger.add_counterexample(
                    hypothesis_id,
                    description=str(request.get("description") or ""),
                    source=source,
                    independent=derived,
                    declared_independent=(
                        bool(request["independent"])
                        if "independent" in request
                        else None
                    ),
                    independence_basis=basis,
                    direct=bool(request.get("direct", False)),
                    reproducible=bool(request.get("reproducible", False)),
                    alternative=str(request.get("alternative") or ""),
                )
            elif op == "hypothesis_list":
                items = self.hypothesis_ledger.list(status=request.get("status"))
                result = {"hypotheses": [item.to_dict() for item in items]}
            elif op == "source_credibility":
                raw_items = request.get("items")
                if raw_items is not None:
                    result = {
                        "items": [
                            assess_evidence_item(
                                self._derive_evidence(
                                    str(request.get("key") or ""), item
                                )
                            ).to_dict()
                            for item in (raw_items or [])
                        ]
                    }
                else:
                    derived_item = self._derive_evidence(
                        str(request.get("key") or ""),
                        {
                            "source": request.get("source") or "unknown",
                            "kind": request.get("kind") or "model_claim",
                            "independent": request.get("independent"),
                            "acquisition": request.get("acquisition") or "unknown",
                            "verification_status": request.get(
                                "verification_status"
                            )
                            or "unknown",
                        },
                    )
                    credibility = assess_evidence_item(derived_item).to_dict()
                    credibility["declared_independent"] = (
                        derived_item.declared_independent
                    )
                    credibility["independence_basis"] = (
                        derived_item.independence_basis
                    )
                    result = {"credibility": credibility}
            elif op == "case_rank":
                result = rank_cases(
                    str(request.get("query") or ""),
                    request.get("candidates") or [],
                    limit=int(request.get("limit") or 10),
                )
            elif op == "hypothesis_collect":
                hypothesis_id = str(request.get("hypothesis_id") or "").strip()
                if not hypothesis_id:
                    raise ValueError("hypothesis_collect requires hypothesis_id")
                item = self.hypothesis_ledger.get(hypothesis_id)
                if item is None:
                    raise KeyError(f"unknown hypothesis: {hypothesis_id!r}")
                query = str(request.get("query") or item.statement)
                ranked = rank_cases(
                    query,
                    request.get("candidates") or [],
                    limit=int(request.get("limit") or 10),
                )
                proposals = []
                for case in ranked["counter_evidence"]:
                    claim = str(case.get("summary") or case.get("title") or "").strip()
                    if not claim:
                        continue
                    independent = bool(case.get("independent", False))
                    direct = bool(case.get("direct", False))
                    reproducible = bool(case.get("reproducible", False))
                    proposals.append(
                        {
                            "claim": claim,
                            "source": str(case.get("source") or "unknown"),
                            "reliability": float(case.get("credibility") or 0.0),
                            "direction": "against",
                            "independent": independent,
                            "direct": direct,
                            "reproducible": reproducible,
                            "alternative": str(case.get("alternative") or ""),
                            "is_counterexample": bool(
                                independent and direct and reproducible
                            ),
                        }
                    )
                applied = bool(request.get("apply", False))
                applied_counterexamples = 0
                if applied:
                    for proposal in proposals:
                        if proposal["is_counterexample"]:
                            self.hypothesis_ledger.add_counterexample(
                                hypothesis_id,
                                description=proposal["claim"],
                                source=proposal["source"],
                                independent=proposal["independent"],
                                direct=proposal["direct"],
                                reproducible=proposal["reproducible"],
                                alternative=proposal["alternative"],
                            )
                            applied_counterexamples += 1
                        else:
                            self.hypothesis_ledger.add_evidence(
                                hypothesis_id,
                                claim=proposal["claim"],
                                source=proposal["source"],
                                reliability=proposal["reliability"],
                                direction="against",
                                independent=proposal["independent"],
                            )
                result = {
                    "hypothesis_id": hypothesis_id,
                    "query": query,
                    "ranked": ranked["ranked"],
                    "counter_evidence": ranked["counter_evidence"],
                    "proposals": proposals,
                    "applied": applied,
                    "counterexamples_applied": applied_counterexamples,
                    "hypothesis": self.hypothesis_ledger.get(hypothesis_id).to_dict(),
                }
            elif op == "hypothesis_get":
                hypothesis_id = str(request.get("hypothesis_id") or "").strip()
                if not hypothesis_id:
                    raise ValueError("hypothesis_get requires hypothesis_id")
                item = self.hypothesis_ledger.get(hypothesis_id)
                if item is None:
                    raise KeyError(f"unknown hypothesis: {hypothesis_id!r}")
                result = {"hypothesis": item.to_dict()}
            elif op == "user_input":
                session = self._get(request.get("key"))
                session.mark_needs_user_input(str(request.get("reason") or ""))
                result = self._result_for(session)
            elif op == "tool_failed":
                session = self._get(request.get("key"))
                session.mark_tool_failed(str(request.get("reason") or ""))
                self._observe_reflection(str(request.get("key") or ""), session)
                result = self._result_for(session)
            elif op == "safety":
                session = self._get(request.get("key"))
                session.mark_safety_violation(str(request.get("reason") or ""))
                self._observe_reflection(str(request.get("key") or ""), session)
                result = self._result_for(session)
            elif op == "confirmation":
                session = self._get(request.get("key"))
                session.mark_requires_confirmation(bool(request.get("required", True)))
                result = self._result_for(session)
            elif op == "control":
                action = str(request.get("action") or "")
                key = request.get("key")
                if action == "pause":
                    self.governor.pause()
                elif action == "resume":
                    self.governor.resume()
                elif action == "stop":
                    self.governor.stop()
                elif action == "reset":
                    self.governor.reset_controls()
                elif action == "local_pause":
                    self._get(key).local_pause()
                elif action == "local_resume":
                    self._get(key).local_resume()
                elif action == "local_stop":
                    self._get(key).local_stop()
                else:
                    raise ValueError(f"unknown control action: {action!r}")
                result = {"paused": self.governor.paused, "stopped": self.governor.stopped}
            elif op == "shutdown":
                result = {"shutdown": True}
            else:
                raise ValueError(f"unknown op: {op!r}")
        except Exception as error:  # never let one bad request kill the bridge
            return {"id": request.get("id"), "ok": False, "error": f"{type(error).__name__}: {error}"}
        key = str(request.get("key") or "")
        if (
            key
            and key in self.sessions
            and op
            in {
                "round",
                "record",
                "evidence",
                "verification",
                "complete",
                "control",
                "confirmation",
                "user_input",
                "tool_failed",
                "safety",
            }
        ):
            self._persist(key, self.sessions[key])
        return {"id": request.get("id"), "ok": True, "result": result}

    # ------------------------------------------------------------------ loop
    def loop(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as error:
                response = {"id": None, "ok": False, "error": f"JSONDecodeError: {error}"}
            else:
                if not isinstance(request, dict):
                    response = {"id": None, "ok": False, "error": "request must be a JSON object"}
                else:
                    response = self.handle(request)
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            if response.get("ok") and isinstance(response.get("result"), dict):
                if response["result"].get("shutdown"):
                    return


def main() -> int:
    memory_db = os.environ.get("DSH_NEURON_MEMORY_DB", "").strip()
    if not memory_db:
        state_dir = os.environ.get("DSH_NEURON_STATE_DIR", "").strip()
        if not state_dir:
            state_dir = os.path.join(os.path.expanduser("~"), ".dsh-neuron")
        os.makedirs(state_dir, exist_ok=True)
        memory_db = os.path.join(state_dir, "memory.sqlite3")
    memory = SQLiteMemoryEngine(memory_db)
    Sidecar(memory=memory).loop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
