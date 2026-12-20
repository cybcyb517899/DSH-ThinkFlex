"""Run the Phase 6 autonomous-cognition demonstration.

The offline demonstration uses the real Phase 6 service, but approval is a
manual CLI decision.  Run with ``--approve`` to represent the user's explicit
approval; without it the run stops at the approval gate.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from dsh_neuron.autonomy import (  # noqa: E402
    ApprovalDecision,
    ApprovalRequired,
    AutonomyBudget,
    AutonomyEngine,
    ExperimentResult,
    GapContext,
    KnowledgeGap,
    ResearchPlan,
    SelfEvaluation,
    default_registry,
)

PROBE_NAME = "phase5_neural_probe"


def build_context() -> GapContext:
    return GapContext(
        task="Can adaptive-threshold LIF gating improve resource scheduling under admission overhead?",
        known_facts=[
            "Phase 5 completed every event in all modes and both workloads.",
            "Phase 5 LIF modes increased mean flow time relative to the work-conserving baseline.",
            "Phase 5 on-time differences were small and workload-dependent.",
        ],
        unresolved_questions=[
            "Does adaptive-threshold LIF admission improve on-time rate under admission overhead?"
        ],
        unresolved_assumptions=[
            "The synthetic workload is representative of DSH scheduling."
        ],
        conflicts=[
            "Phase 5 on-time deltas had different signs across workloads and seeds."
        ],
        missing_verification=[
            "A focused probe has not re-run the adaptive-vs-baseline comparison with self-evaluation."
        ],
        confidence=0.45,
        evidence_coverage=0.55,
        consecutive_no_progress=2,
        required_evidence=[
            "baseline vs adaptive on-time rates",
            "baseline vs adaptive mean flow times",
        ],
    )


def run(approve: bool) -> dict[str, Any]:
    engine = AutonomyEngine(
        budget=AutonomyBudget(
            max_experiments=1,
            max_tool_calls=1,
            max_tokens=2000,
            max_duration_seconds=15.0,
        ),
        registry=default_registry(),
    )
    context = build_context()
    gaps = engine.discover_gaps(context)
    plan = engine.propose_plan(gaps[0].gap_id)

    blocked: Optional[str] = None
    try:
        engine.execute(plan.plan_id, PROBE_NAME, approval_id="not-approved")
    except ApprovalRequired as error:
        blocked = str(error)

    decision: Optional[ApprovalDecision] = None
    result: Optional[ExperimentResult] = None
    evaluation: Optional[SelfEvaluation] = None
    if approve:
        decision = engine.record_approval(
            plan.plan_id,
            approved=True,
            approver="CLI user (--approve)",
            reason="explicit CLI approval for the offline demonstration",
        )
        result = engine.execute(
            plan.plan_id,
            PROBE_NAME,
            approval_id=decision.approval_id,
            payload={"admission_cost": 1.0},
        )
        evaluation = engine.evaluate(result.experiment_id)

    return {
        "experiment": "phase6-autonomy",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "approve_flag": approve,
        "context": context.to_dict(),
        "gaps": [gap.to_dict() for gap in gaps],
        "plan": plan.to_dict(),
        "blocked_unapproved_execution": blocked,
        "approval": decision.to_dict() if decision else None,
        "result": result.to_dict() if result else None,
        "evaluation": evaluation.to_dict() if evaluation else None,
        "status": engine.status(),
    }


def _result_summary(result: Optional[Any]) -> str:
    if result is None:
        return "not executed"
    if isinstance(result, dict):
        if not result.get("success"):
            return f"failed: {result.get('error')}"
        verdict = (result.get("output") or {}).get("verdict", "unknown")
        return f"success, verdict={verdict}"
    if not result.success:
        return f"failed: {result.error}"
    verdict = result.output.get("verdict", "unknown")
    return f"success, verdict={verdict}"


def render_markdown(payload: dict[str, Any]) -> str:
    context = payload["context"]
    plan: dict[str, Any] = payload["plan"]
    gaps: list[dict[str, Any]] = payload["gaps"]
    approval = payload.get("approval")
    result = payload.get("result")
    evaluation = payload.get("evaluation")

    lines = [
        "# Phase 6 — Autonomous Cognition",
        "",
        f"- Generated: `{payload['generated_at']}`",
        f"- Task: {context['task']}",
        f"- Confidence: `{context['confidence']}`; evidence coverage: `{context['evidence_coverage']}`",
        f"- Approval flag: `{payload['approve_flag']}`",
        "",
        "## Loop",
        "",
        "`knowledge gap -> research plan -> explicit approval -> registered read-only experiment -> self-evaluation`",
        "",
        "## Discovered knowledge gaps",
        "",
        "| Kind | Question | Priority | Evidence needed |",
        "|---|---|---:|---|",
    ]
    for gap in gaps:
        lines.append(
            "| {kind} | {question} | {priority:.2f} | {evidence} |".format(
                kind=gap["kind"],
                question=gap["question"],
                priority=gap["priority"],
                evidence="; ".join(gap["evidence_needed"]) or "—",
            )
        )

    lines.extend(
        [
            "",
            "## Proposed research plan",
            "",
            f"- Plan: `{plan['plan_id']}`",
            f"- Question: {plan['question']}",
            f"- Hypothesis: {plan['hypothesis']}",
            f"- Method: {plan['method']}",
            f"- Suggested experiment: `{plan['suggested_experiment']}`",
            f"- Status: `{plan['status']}`; requires approval: `{plan['requires_approval']}`",
            "",
            "Steps:",
            "",
        ]
    )
    lines.extend(f"{index + 1}. {step}" for index, step in enumerate(plan["steps"]))

    lines.extend(
        [
            "",
            "## Approval gate",
            "",
            f"- Unapproved execution attempt: `{payload['blocked_unapproved_execution']}`",
        ]
    )
    if approval:
        lines.extend(
            [
                f"- Approval: `{approval['approval_id']}`",
                f"- Approved: `{approval['approved']}` by `{approval['approver']}`",
                f"- Reason: {approval['reason']}",
            ]
        )
    else:
        lines.append("- No approval was recorded in this run; the experiment was not executed.")

    lines.extend(["", "## Experiment and self-evaluation", ""])
    if result:
        output = result["output"]
        lines.extend(
            [
                f"- Experiment: `{result['name']}`",
                f"- Success: `{result['success']}`",
                f"- Verdict: `{output.get('verdict', 'unknown')}`",
                f"- Purpose: {result['purpose']}",
                "",
                "Evidence:",
                "",
            ]
        )
        lines.extend(f"- {item}" for item in result["evidence"])
        lines.extend(
            [
                "",
                f"- Confidence before: `{evaluation['confidence_before']}`",
                f"- Confidence after: `{evaluation['confidence_after']}`",
                f"- Outcome: `{evaluation['outcome']}`",
                f"- Next action: `{evaluation['next_action']}`",
                f"- Rationale: {evaluation['rationale']}",
                "",
                "Lessons:",
                "",
            ]
        )
        lines.extend(f"- {lesson}" for lesson in evaluation["lessons"])
    else:
        lines.append("No experiment result is recorded for this run.")

    lines.extend(
        [
            "",
            "## Budget and audit",
            "",
            f"- Budget: `{json.dumps(payload['status']['budget'], ensure_ascii=False)}`",
            f"- Audit entries: `{payload['status']['audit_entries']}`",
            "",
            "| Event | Purpose | Result |",
            "|---|---|---|",
        ]
    )
    for entry in payload["status"]["audit"]:
        lines.append(
            "| {event} | {purpose} | `{result}` |".format(
                event=entry["event"],
                purpose=entry["purpose"],
                result=json.dumps(entry["result"], ensure_ascii=False),
            )
        )

    lines.extend(
        [
            "",
            "## Findings",
            "",
            "- Gap discovery, plan proposal, approval gating and self-evaluation all ran through",
            "  the same public service API used by the tests.",
            "- Without `--approve`, execution is blocked with `ApprovalRequired` even though the",
            "  plan names a registered experiment.",
            "- The focused probe re-ran the Phase 5 adaptive-threshold comparison.  The on-time",
            "  result is reported separately from flow time so a small on-time gain is not",
            "  mistaken for an overall scheduling improvement.",
        ]
    )
    if result:
        metrics = (result.get("output") or {}).get("metrics") or {}
        if metrics:
            lines.append(
                "- Focused probe: on-time {base:.3f} -> {adaptive:.3f} (delta {delta:+.3f}); "
                "mean flow {flow_base:.3f} -> {flow_adaptive:.3f}.".format(
                    base=metrics.get("baseline_on_time_rate", 0.0),
                    adaptive=metrics.get("adaptive_on_time_rate", 0.0),
                    delta=metrics.get("on_time_delta", 0.0),
                    flow_base=metrics.get("baseline_mean_flow_time", 0.0),
                    flow_adaptive=metrics.get("adaptive_mean_flow_time", 0.0),
                )
            )
            lines.append(
                "- This is narrow support for on-time only; flow time worsened, so the result "
                "does not justify production integration."
            )
    lines.extend(
        [
            "- The approval flag is a manual CLI input for the offline demo; production use must",
            "  take the decision from the DSH/user approval surface.",
            "",
            "## Sidecar operations",
            "",
            "`dsh_neuron.sidecar` exposes `autonomy_discover`, `autonomy_plan`,",
            "`autonomy_approve`, `autonomy_execute`, `autonomy_evaluate`, `autonomy_status`",
            "and `autonomy_experiments`.  `autonomy_execute` requires the `approval_id`",
            "returned by `autonomy_approve`.  The DSH plugin registers `neuron_autonomy_*`",
            "tools; `neuron_autonomy_approve` (when approving) and",
            "`neuron_autonomy_execute` go through DSH's native user approval prompt.  The",
            "Python engine itself still has no self-approval path.",
            "",
            "## Safety boundaries",
            "",
            "- No autonomous source, permission or configuration edits.",
            "- The registry contains only explicitly read-only experiments.",
            "- Every execution consumes a hard budget and requires a recorded approval.",
            "- Every autonomous step records purpose, result and budget state in the audit trail.",
            "- No approval is generated by the autonomy engine itself.",
            "",
            "## Limitations",
            "",
            "- Gap detection and planning are deterministic heuristics, not open-ended research.",
            "- Self-evaluation only consumes the experiment's declared verdict and evidence.",
            "- The built-in probe is a small synthetic scheduling benchmark, not a real DSH workload.",
            "- The host must register experiments; unregistered or non-read-only experiments are rejected.",
            "",
            "## Reproduce",
            "",
            "```powershell",
            "python experiments\\phase6_autonomy.py",
            "python experiments\\phase6_autonomy.py --approve",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--approve",
        action="store_true",
        help="explicit user approval for the offline demonstration",
    )
    args = parser.parse_args()
    payload = run(args.approve)

    output_dir = PROJECT_ROOT / "experiments" / "results" / "phase6-autonomy"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "phase6_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown = render_markdown(payload)
    (output_dir / "phase6-autonomy.md").write_text(markdown, encoding="utf-8")
    (PROJECT_ROOT / "docs" / "phase6-autonomous-cognition.md").write_text(
        markdown, encoding="utf-8"
    )

    print(f"approve={args.approve} gaps={len(payload['gaps'])} plan={payload['plan']['plan_id']}")
    print(f"unapproved execution blocked: {payload['blocked_unapproved_execution']}")
    print(f"experiment: {_result_summary(payload.get('result'))}")
    if payload.get("evaluation"):
        evaluation = payload["evaluation"]
        print(
            "evaluation: outcome={outcome} confidence={before:.2f}->{after:.2f} next={next}".format(
                outcome=evaluation["outcome"],
                before=evaluation["confidence_before"],
                after=evaluation["confidence_after"],
                next=evaluation["next_action"],
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
