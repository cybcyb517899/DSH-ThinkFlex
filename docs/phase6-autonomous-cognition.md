# Phase 6 — Autonomous Cognition

- Generated: `2026-12-20T11:22:52.332827+00:00`
- Task: Can adaptive-threshold LIF gating improve resource scheduling under admission overhead?
- Confidence: `0.45`; evidence coverage: `0.55`
- Approval flag: `True`

## Loop

`knowledge gap -> research plan -> explicit approval -> registered read-only experiment -> self-evaluation`

## Discovered knowledge gaps

| Kind | Question | Priority | Evidence needed |
|---|---|---:|---|
| conflicting_evidence | Which claim is supportable: Phase 5 on-time deltas had different signs across workloads and seeds. | 0.95 | baseline vs adaptive on-time rates; baseline vs adaptive mean flow times |
| missing_verification | How can this unverified claim be checked: A focused probe has not re-run the adaptive-vs-baseline comparison with self-evaluation. | 0.85 | baseline vs adaptive on-time rates; baseline vs adaptive mean flow times |
| unresolved_question | Does adaptive-threshold LIF admission improve on-time rate under admission overhead? | 0.75 | baseline vs adaptive on-time rates; baseline vs adaptive mean flow times |
| stalled_progress | What different method or narrower question would produce new information? | 0.70 | baseline vs adaptive on-time rates; baseline vs adaptive mean flow times |
| unverified_assumption | What would falsify the assumption: The synthetic workload is representative of DSH scheduling. | 0.65 | baseline vs adaptive on-time rates; baseline vs adaptive mean flow times |

## Proposed research plan

- Plan: `plan-9ad1c299e47b`
- Question: Which claim is supportable: Phase 5 on-time deltas had different signs across workloads and seeds.
- Hypothesis: At least one conflicting claim will be unsupported by an independent check.
- Method: Compare the conflicting claims against independent, read-only evidence.
- Suggested experiment: `phase5_neural_probe`
- Status: `evaluated`; requires approval: `True`

Steps:

1. Restate the gap and the claim it could change.
2. Run the registered read-only experiment `phase5_neural_probe` and record its purpose.
3. Collect raw evidence and record the result.
4. Self-evaluate the result and decide whether to update, revise, or stop.

## Approval gate

- Unapproved execution attempt: `no recorded approval matches approval_id`
- Approval: `appr-04b74327d5d7`
- Approved: `True` by `CLI user (--approve)`
- Reason: explicit CLI approval for the offline demonstration

## Experiment and self-evaluation

- Experiment: `phase5_neural_probe`
- Success: `True`
- Verdict: `supported`
- Purpose: Which claim is supportable: Phase 5 on-time deltas had different signs across workloads and seeds.

Evidence:

- baseline mean on-time rate: 0.403
- adaptive mean on-time rate: 0.431
- adaptive - baseline on-time delta: +0.028
- baseline mean flow time: 22.014
- adaptive mean flow time: 30.025
- baseline completion rate: 1.000
- adaptive completion rate: 1.000

- Confidence before: `0.45`
- Confidence after: `0.6`
- Outcome: `supported`
- Next action: `update_belief`
- Rationale: Experiment 'phase5_neural_probe' returned verdict 'supported' with 7 evidence item(s).

Lessons:

- Evidence supports the hypothesis; update the belief and retain the source.

## Budget and audit

- Budget: `{"max_experiments": 1, "max_tool_calls": 1, "max_tokens": 2000, "max_duration_seconds": 15.0, "consumed_experiments": 1, "consumed_tool_calls": 1, "consumed_tokens": 0, "consumed_duration_seconds": 1.0, "remaining": {"experiments": 0, "tool_calls": 0, "tokens": 2000, "duration_seconds": 14.0}}`
- Audit entries: `5`

| Event | Purpose | Result |
|---|---|---|
| gap_discovery | find knowledge gaps that could change the current conclusion | `{"gap_count": 5, "gap_ids": ["gap-29254817e76d", "gap-efbabf0a6e47", "gap-61bc45ebf5c0", "gap-6475fe44b5af", "gap-dd28ab3db7a5"], "kinds": ["conflicting_evidence", "missing_verification", "unresolved_question", "stalled_progress", "unverified_assumption"]}` |
| plan_proposed | propose a research plan for gap-29254817e76d | `{"plan_id": "plan-9ad1c299e47b", "experiment": "phase5_neural_probe", "requires_approval": true}` |
| approval_recorded | record an explicit user/host decision about a research plan | `{"plan_id": "plan-9ad1c299e47b", "approved": true, "approver": "CLI user (--approve)"}` |
| experiment_executed | Which claim is supportable: Phase 5 on-time deltas had different signs across workloads and seeds. | `{"experiment_id": "exp-869d739561ce", "name": "phase5_neural_probe", "success": true, "error": null, "evidence_count": 7}` |
| self_evaluation | self-evaluate the experiment against its hypothesis | `{"evaluation_id": "eval-16a9fb63698b", "outcome": "supported", "next_action": "update_belief", "confidence_before": 0.45, "confidence_after": 0.6}` |

## Findings

- Gap discovery, plan proposal, approval gating and self-evaluation all ran through
  the same public service API used by the tests.
- Without `--approve`, execution is blocked with `ApprovalRequired` even though the
  plan names a registered experiment.
- The focused probe re-ran the Phase 5 adaptive-threshold comparison.  The on-time
  result is reported separately from flow time so a small on-time gain is not
  mistaken for an overall scheduling improvement.
- Focused probe: on-time 0.403 -> 0.431 (delta +0.028); mean flow 22.014 -> 30.025.
- This is narrow support for on-time only; flow time worsened, so the result does not justify production integration.
- The approval flag is a manual CLI input for the offline demo; production use must
  take the decision from the DSH/user approval surface.

## Sidecar operations

`dsh_neuron.sidecar` exposes `autonomy_discover`, `autonomy_plan`,
`autonomy_approve`, `autonomy_execute`, `autonomy_evaluate`, `autonomy_status`
and `autonomy_experiments`.  `autonomy_execute` requires the `approval_id`
returned by `autonomy_approve`.  The DSH plugin registers `neuron_autonomy_*`
tools; `neuron_autonomy_approve` (when approving) and
`neuron_autonomy_execute` go through DSH's native user approval prompt.  The
Python engine itself still has no self-approval path.

## Safety boundaries

- No autonomous source, permission or configuration edits.
- The registry contains only explicitly read-only experiments.
- Every execution consumes a hard budget and requires a recorded approval.
- Every autonomous step records purpose, result and budget state in the audit trail.
- No approval is generated by the autonomy engine itself.

## Limitations

- Gap detection and planning are deterministic heuristics, not open-ended research.
- Self-evaluation only consumes the experiment's declared verdict and evidence.
- The built-in probe is a small synthetic scheduling benchmark, not a real DSH workload.
- The host must register experiments; unregistered or non-read-only experiments are rejected.

## Reproduce

```powershell
python experiments\phase6_autonomy.py
python experiments\phase6_autonomy.py --approve
```
