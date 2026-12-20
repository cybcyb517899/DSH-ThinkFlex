import unittest

from dsh_neuron.autonomy import (
    ApprovalRequired,
    AutonomyBudget,
    AutonomyEngine,
    AutonomyError,
    BudgetExceeded,
    ExperimentRegistry,
    ExperimentSpec,
    GapContext,
    KnowledgeGapDetector,
    ResearchPlanner,
    SelfEvaluator,
    UnknownExperiment,
    UnsafeExperiment,
)
from dsh_neuron.sidecar import Sidecar


def make_engine(
    *,
    runner=None,
    read_only=True,
    budget=None,
    experiment_name="probe",
    tool_calls=1,
    tokens=10,
    duration_seconds=1.0,
):
    runner = runner or (lambda payload: {"verdict": "supported", "evidence": ["probe evidence"]})
    registry = ExperimentRegistry(
        [
            ExperimentSpec(
                name=experiment_name,
                description="test probe",
                runner=runner,
                tool_calls=tool_calls,
                tokens=tokens,
                duration_seconds=duration_seconds,
                read_only=read_only,
            )
        ]
    )
    if budget is None:
        budget = AutonomyBudget(
            max_experiments=2,
            max_tool_calls=3,
            max_tokens=100,
            max_duration_seconds=10.0,
        )
    return AutonomyEngine(budget=budget, registry=registry)


def discover_and_plan(engine, task="Does the hypothesis hold?"):
    gaps = engine.discover_gaps(
        GapContext(
            task=task,
            unresolved_questions=["Does the hypothesis hold?"],
            confidence=0.4,
            evidence_coverage=0.4,
        )
    )
    plan = engine.propose_plan(gaps[0].gap_id)
    return gaps, plan


class KnowledgeGapDiscoveryTests(unittest.TestCase):
    def test_explicit_signals_are_prioritized(self):
        detector = KnowledgeGapDetector()
        gaps = detector.discover(
            GapContext(
                task="analyse results",
                conflicts=["claim A conflicts with claim B"],
                missing_verification=["the key step is unverified"],
                unresolved_questions=["what explains the difference?"],
                unresolved_assumptions=["the sample is representative"],
            )
        )
        self.assertEqual(
            [gap.kind for gap in gaps],
            [
                "conflicting_evidence",
                "missing_verification",
                "unresolved_question",
                "unverified_assumption",
            ],
        )
        self.assertGreater(gaps[0].priority, gaps[-1].priority)

    def test_generic_gaps_only_when_no_specific_signal(self):
        detector = KnowledgeGapDetector()
        generic = detector.discover(
            GapContext(task="low signal", confidence=0.2, evidence_coverage=0.2)
        )
        self.assertEqual({gap.kind for gap in generic}, {"low_confidence", "evidence_gap"})

        specific = detector.discover(
            GapContext(
                task="low signal",
                unresolved_questions=["what is missing?"],
                confidence=0.2,
                evidence_coverage=0.2,
            )
        )
        self.assertEqual([gap.kind for gap in specific], ["unresolved_question"])

    def test_confident_complete_context_has_no_gaps(self):
        gaps = KnowledgeGapDetector().discover(
            GapContext(task="done", confidence=0.9, evidence_coverage=0.9)
        )
        self.assertEqual(gaps, [])

    def test_stalled_progress_is_reported(self):
        gaps = KnowledgeGapDetector().discover(
            GapContext(
                task="stuck",
                confidence=0.9,
                evidence_coverage=0.9,
                consecutive_no_progress=2,
            )
        )
        self.assertEqual([gap.kind for gap in gaps], ["stalled_progress"])

    def test_duplicate_questions_are_deduplicated(self):
        gaps = KnowledgeGapDetector().discover(
            GapContext(task="dup", unresolved_questions=["same?", "same?"])
        )
        self.assertEqual(len(gaps), 1)

    def test_invalid_context_is_rejected(self):
        with self.assertRaises(ValueError):
            GapContext(task="")
        with self.assertRaises(ValueError):
            GapContext(task="x", confidence=1.2)


class ResearchPlannerTests(unittest.TestCase):
    def test_plan_requires_approval(self):
        gap = KnowledgeGapDetector().discover(
            GapContext(task="plan", unresolved_questions=["why?"])
        )[0]
        plan = ResearchPlanner().propose(gap, ["probe", "other"])
        self.assertTrue(plan.requires_approval)
        self.assertEqual(plan.status, "proposed")
        self.assertEqual(plan.suggested_experiment, "other")

    def test_plan_without_registered_experiment_is_not_executable(self):
        gap = KnowledgeGapDetector().discover(
            GapContext(task="plan", unresolved_questions=["why?"])
        )[0]
        plan = ResearchPlanner().propose(gap)
        self.assertIsNone(plan.suggested_experiment)
        self.assertEqual(plan.risk, "unknown")

    def test_planner_uses_preferred_experiment(self):
        gap = KnowledgeGapDetector().discover(
            GapContext(task="plan", unresolved_questions=["why?"])
        )[0]
        plan = ResearchPlanner(preferred_experiment="probe").propose(gap, ["a", "probe"])
        self.assertEqual(plan.suggested_experiment, "probe")


class ApprovalAndExecutionTests(unittest.TestCase):
    def test_unapproved_execution_is_blocked(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        with self.assertRaises(ApprovalRequired):
            engine.execute(plan.plan_id, "probe", approval_id="missing")

    def test_rejected_plan_cannot_execute(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=False, approver="user")
        self.assertEqual(plan.status, "rejected")
        with self.assertRaises(ApprovalRequired):
            engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)

    def test_approved_experiment_runs_and_consumes_budget(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        self.assertEqual(plan.status, "approved")
        result = engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        self.assertTrue(result.success)
        self.assertEqual(result.name, "probe")
        self.assertEqual(result.evidence, ["probe evidence"])
        self.assertEqual(engine.budget.consumed_experiments, 1)
        self.assertEqual(engine.budget.consumed_tool_calls, 1)
        self.assertEqual(engine.budget.consumed_tokens, 10)
        self.assertEqual(plan.status, "completed")

    def test_unknown_experiment_is_rejected_without_spending_budget(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        with self.assertRaises(UnknownExperiment):
            engine.execute(plan.plan_id, "not-registered", approval_id=decision.approval_id)
        self.assertEqual(engine.budget.consumed_experiments, 0)

    def test_non_read_only_experiment_is_rejected(self):
        engine = make_engine(read_only=False)
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        with self.assertRaises(UnsafeExperiment):
            engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        self.assertEqual(engine.budget.consumed_experiments, 0)

    def test_hard_budget_stops_before_runner(self):
        called = []
        engine = make_engine(
            budget=AutonomyBudget(max_experiments=0, max_tool_calls=0, max_tokens=0, max_duration_seconds=0),
            runner=lambda payload: called.append(True) or {"verdict": "supported"},
        )
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        with self.assertRaises(BudgetExceeded):
            engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        self.assertEqual(called, [])
        self.assertEqual(engine.budget.consumed_experiments, 0)

    def test_failing_experiment_is_recorded_and_consumes_budget(self):
        def boom(payload):
            raise RuntimeError("probe failed")

        engine = make_engine(runner=boom)
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        result = engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        self.assertFalse(result.success)
        self.assertIn("RuntimeError", result.error or "")
        self.assertEqual(engine.budget.consumed_experiments, 1)
        self.assertEqual(plan.status, "failed")

    def test_audit_records_purpose_result_and_budget(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        result = engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        engine.evaluate(result.experiment_id)
        events = [entry["event"] for entry in engine.audit]
        self.assertEqual(
            events,
            [
                "gap_discovery",
                "plan_proposed",
                "approval_recorded",
                "experiment_executed",
                "self_evaluation",
            ],
        )
        for entry in engine.audit:
            self.assertIn("purpose", entry)
            self.assertIn("result", entry)
            self.assertIn("budget", entry)
        executed = engine.audit[-2]
        self.assertIn("consumed", executed)
        self.assertEqual(executed["result"]["success"], True)

    def test_duplicate_approval_is_rejected(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        engine.record_approval(plan.plan_id, approved=True, approver="user")
        with self.assertRaises(AutonomyError):
            engine.record_approval(plan.plan_id, approved=False, approver="user")

    def test_approval_requires_approver(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        with self.assertRaises(ValueError):
            engine.record_approval(plan.plan_id, approved=True, approver="")


class SelfEvaluationTests(unittest.TestCase):
    def _run(self, runner):
        engine = make_engine(runner=runner)
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        result = engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        evaluation = engine.evaluate(result.experiment_id)
        return engine, plan, result, evaluation

    def test_supported_result_raises_confidence(self):
        _engine, _plan, _result, evaluation = self._run(
            lambda payload: {"verdict": "supported", "evidence": ["yes"]}
        )
        self.assertEqual(evaluation.outcome, "supported")
        self.assertGreater(evaluation.confidence_after, evaluation.confidence_before)
        self.assertEqual(evaluation.next_action, "update_belief")

    def test_refuted_result_lowers_confidence(self):
        _engine, _plan, _result, evaluation = self._run(
            lambda payload: {"verdict": "refuted", "evidence": ["no"]}
        )
        self.assertEqual(evaluation.outcome, "refuted")
        self.assertLess(evaluation.confidence_after, evaluation.confidence_before)
        self.assertEqual(evaluation.next_action, "revise_hypothesis")

    def test_inconclusive_result_keeps_confidence(self):
        _engine, _plan, _result, evaluation = self._run(
            lambda payload: {"verdict": "inconclusive", "evidence": ["unclear"]}
        )
        self.assertEqual(evaluation.outcome, "inconclusive")
        self.assertAlmostEqual(evaluation.confidence_after, evaluation.confidence_before)
        self.assertEqual(evaluation.next_action, "refine_plan")

    def test_failed_result_lowers_confidence_and_asks_user(self):
        def boom(payload):
            raise RuntimeError("boom")

        _engine, _plan, result, evaluation = self._run(boom)
        self.assertFalse(result.success)
        self.assertEqual(evaluation.outcome, "failed")
        self.assertLess(evaluation.confidence_after, evaluation.confidence_before)
        self.assertEqual(evaluation.next_action, "request_user_input")

    def test_invalid_confidence_is_rejected(self):
        engine = make_engine()
        _gaps, plan = discover_and_plan(engine)
        decision = engine.record_approval(plan.plan_id, approved=True, approver="user")
        result = engine.execute(plan.plan_id, "probe", approval_id=decision.approval_id)
        with self.assertRaises(ValueError):
            SelfEvaluator().evaluate(plan, result, 1.5)


class AutonomyEngineStatusTests(unittest.TestCase):
    def test_status_reports_counts_and_remaining_budget(self):
        engine = make_engine()
        discover_and_plan(engine)
        status = engine.status()
        self.assertEqual(status["gaps"], 1)
        self.assertEqual(status["plans"], 1)
        self.assertEqual(status["awaiting_approval"], 1)
        self.assertEqual(status["available_experiments"], ["probe"])
        self.assertEqual(status["budget"]["remaining"]["experiments"], 2)
        self.assertEqual(status["audit_entries"], 2)

    def test_budget_validation(self):
        with self.assertRaises(ValueError):
            AutonomyBudget(max_tokens=-1)
        with self.assertRaises(ValueError):
            AutonomyBudget(consumed_experiments=-1)


class AutonomySidecarTests(unittest.TestCase):
    def test_sidecar_autonomy_flow(self):
        sidecar = Sidecar()
        discovered = sidecar.handle(
            {
                "id": 1,
                "op": "autonomy_discover",
                "task": "Does adaptive threshold improve on-time rate?",
                "unresolved_questions": ["Does adaptive threshold improve on-time rate?"],
                "confidence": 0.4,
                "evidence_coverage": 0.4,
            }
        )
        self.assertTrue(discovered["ok"], discovered)
        gaps = discovered["result"]["gaps"]
        self.assertEqual(len(gaps), 1)

        planned = sidecar.handle(
            {"id": 2, "op": "autonomy_plan", "gap_id": gaps[0]["gap_id"]}
        )
        self.assertTrue(planned["ok"], planned)
        plan = planned["result"]["plan"]
        self.assertTrue(plan["requires_approval"])
        self.assertEqual(plan["suggested_experiment"], "phase5_neural_probe")

        approved = sidecar.handle(
            {
                "id": 3,
                "op": "autonomy_approve",
                "plan_id": plan["plan_id"],
                "approved": True,
                "approver": "user",
                "reason": "manual test approval",
            }
        )
        self.assertTrue(approved["ok"], approved)
        approval_id = approved["result"]["approval"]["approval_id"]

        executed = sidecar.handle(
            {
                "id": 4,
                "op": "autonomy_execute",
                "plan_id": plan["plan_id"],
                "approval_id": approval_id,
                "experiment": "phase5_neural_probe",
                "payload": {"admission_cost": 1.0},
            }
        )
        self.assertTrue(executed["ok"], executed)
        result = executed["result"]["result"]
        self.assertTrue(result["success"])
        self.assertEqual(result["name"], "phase5_neural_probe")
        self.assertIn(result["output"]["verdict"], ("supported", "refuted", "inconclusive"))

        evaluated = sidecar.handle(
            {"id": 5, "op": "autonomy_evaluate", "result_id": result["experiment_id"]}
        )
        self.assertTrue(evaluated["ok"], evaluated)
        self.assertIn(
            evaluated["result"]["evaluation"]["outcome"],
            ("supported", "refuted", "inconclusive"),
        )

        status = sidecar.handle({"id": 6, "op": "autonomy_status"})
        self.assertTrue(status["ok"])
        self.assertEqual(status["result"]["experiments"], 1)
        self.assertEqual(status["result"]["evaluations"], 1)

    def test_sidecar_blocks_unapproved_execution(self):
        sidecar = Sidecar()
        discovered = sidecar.handle(
            {
                "id": 1,
                "op": "autonomy_discover",
                "task": "blocked",
                "unresolved_questions": ["missing check?"],
            }
        )
        plan_id = sidecar.handle(
            {
                "id": 2,
                "op": "autonomy_plan",
                "gap_id": discovered["result"]["gaps"][0]["gap_id"],
            }
        )["result"]["plan"]["plan_id"]
        blocked = sidecar.handle(
            {
                "id": 3,
                "op": "autonomy_execute",
                "plan_id": plan_id,
                "approval_id": "missing",
                "experiment": "phase5_neural_probe",
            }
        )
        self.assertFalse(blocked["ok"])
        self.assertIn("ApprovalRequired", blocked["error"])

    def test_sidecar_lists_registered_experiments(self):
        sidecar = Sidecar()
        listed = sidecar.handle({"id": 1, "op": "autonomy_experiments"})
        self.assertTrue(listed["ok"])
        names = [spec["name"] for spec in listed["result"]["experiments"]]
        self.assertIn("phase5_neural_probe", names)


if __name__ == "__main__":
    unittest.main()
