"""Regression tests for the hypothesis / counterexample ledger.

The first fixture is the AP-001 C68 -> C69 case: an offset-circle explanation
of the MP undercount was refuted by a direct trace of the 132 shell points
(40 captured, 92 escaped).  AP-001 is training data for the plugin.
"""
from __future__ import annotations

import unittest

from dsh_neuron.hypotheses import HypothesisLedger
from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.sidecar import Sidecar


class HypothesisLedgerTests(unittest.TestCase):
    def test_ap001_counterexample_refutes_and_suggests_revision(self):
        ledger = HypothesisLedger()
        item = ledger.add(
            "C68",
            "The MP undercount is caused by an offset circular finite-observer shadow.",
        )
        ledger.add_evidence(
            "C68",
            claim="fitted circles contain 3624 points vs 3756 analytic in the same X range",
            source="results/mp_circle_fit_n32.json",
            reliability=0.8,
            direction="support",
        )
        result = ledger.add_counterexample(
            "C68",
            description="direct trace of 132 shell points: 40 captured, 92 escaped",
            source="results/mp_offset_shell_check_n32.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative="a non-circular/asymmetric finite-observer surface",
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])
        self.assertEqual(result["validation"]["status"], "refuted")
        self.assertIn("boundary condition", item.revision_suggestion)
        self.assertIn("non-circular", item.revision_suggestion)

    def test_ap001_table2_printed_deficit_is_not_the_count_derived_value(self):
        """Phase 6p: distinguish the printed loss fraction from count arithmetic.

        AP-001's Table 2 row for a=b, b=0.45 prints a 24.0% deficit, while
        100*(35112-26118)/35112 = 25.615%.  The 25.62% value is count-derived,
        not the value the paper printed.
        """
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-DEFICIT",
            "Published Table 2 reports a 25.62% deficit for the a=b, b=0.45 row.",
        )
        ledger.add_evidence(
            "T2-DEFICIT",
            claim="100*(35112-26118)/35112 = 25.615%, so 25.62% is count-derived",
            source="results/phase6p_table_audit.json",
            reliability=0.9,
            direction="support",
        )
        result = ledger.add_counterexample(
            "T2-DEFICIT",
            description=(
                "the paper prints 24.0%; with N_cap^MP=26118 and N_loss=8444, "
                "8444/35112=24.049%, while 26118+8444=34562 leaves residual -550"
            ),
            source="results/phase6p_table_audit.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the printed loss fraction is 24.0% (24.049% from the loss count); "
                "25.62% is count-derived, not printed"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])
        self.assertIn("24.0%", item.revision_suggestion)
        self.assertIn("count-derived", item.revision_suggestion)

    def test_ap001_table2_row_does_not_conserve_capacity(self):
        """Phase 6p: the published row leaves a 550-point capacity residual."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-SUM",
            "The published Table 2 row partitions N_cap^ST exactly into N_cap^MP + N_loss.",
        )
        result = ledger.add_counterexample(
            "T2-SUM",
            description="26118 + 8444 = 34562, which is 550 short of N_cap^ST=35112",
            source="results/phase6p_table_audit.json",
            independent=True,
            direct=True,
            reproducible=True,
        )
        self.assertEqual(item.status, "refuted")
        self.assertEqual(result["validation"]["status"], "refuted")

    def test_ap001_dlam_refinement_is_not_monotone(self):
        """Phase 6q: the finer dlambda did not move the deficit toward analytic."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-DLAM",
            "At N=32, refining dlambda from 0.005 to 0.002 moves the ray-traced deficit closer to the analytic 6.47%.",
        )
        ledger.add_evidence(
            "T2-DLAM",
            claim="N=32 dlambda=0.005 gives 6.18%, close to analytic 6.47%",
            source="results/five_d_raytrace_32_dlam0005.json",
            reliability=0.8,
            direction="support",
        )
        result = ledger.add_counterexample(
            "T2-DLAM",
            description=(
                "N=32 dlambda=0.002 gives 5.76%: ST stays 4272, MP rises from 4008 to 4026, "
                "so the deficit moves from 6.18% to 5.76%, away from the analytic 6.47%"
            ),
            source="results/five_d_raytrace_32_dlam0002.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the dlambda=0.005 agreement is not a monotone convergence trend; "
                "the ray tracer is not dlambda-converged"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])
        self.assertIn("not a monotone convergence trend", item.revision_suggestion)

    def test_ap001_resolution_sweep_does_not_reach_published_deficit(self):
        """Phase 6r: at the paper's own N=64 the ray deficit is still ~7%, not 24%."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-RES",
            "Increasing the grid to the paper's N=64 brings the ray-traced deficit close to the published 24.0%.",
        )
        ledger.add_evidence(
            "T2-RES",
            claim="N=48 dlambda=0.005 gives 6.92%, still near the analytic 6.47%",
            source="results/five_d_raytrace_48_dlam0005.json",
            reliability=0.8,
            direction="support",
        )
        result = ledger.add_counterexample(
            "T2-RES",
            description=(
                "N=64 dlambda=0.005 (the paper's grid) gives ST 34504/262144 and MP 32049, "
                "deficit 7.12%, not 24.0% or 25.62%; both ST and MP remain undercounted "
                "vs analytic grid membership (-704 and -991)"
            ),
            source="results/five_d_raytrace_64_dlam0005.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "grid resolution up to the paper's N=64 does not explain the published "
                "deficit; the difference is not a small-resolution artifact"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])
        self.assertIn("not a small-resolution artifact", item.revision_suggestion)

    def test_ap001_boundary_shell_localizes_st_undercount_at_n48_n64(self):
        """Phase 6s: the +-0.25 shell accounts for every ST miss at N=48 and N=64."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-BND",
            "The N=48/N=64 ST undercount is spread through the cube rather than localized at the analytic boundary.",
        )
        ledger.add_evidence(
            "T2-BND",
            claim="N=32 boundary shell already holds all 144 ST misses",
            source="results/raytrace_boundary_diagnostic_n32.json",
            reliability=0.8,
            direction="against",
        )
        result = ledger.add_counterexample(
            "T2-BND",
            description=(
                "N=48: ST shell 11416 selected, 5048 analytic inside, 4608 captured, 440 missed, "
                "0 extra; N=64: 26904 selected, 11464 inside, 10760 captured, 704 missed, 0 extra; "
                "both missed counts equal the full-cube ST undercount exactly. MP net undercount "
                "is also in the shell (449-14=435, 1027-36=991) but with 14/36 extra captures."
            ),
            source="results/raytrace_boundary_diagnostic_n64.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the ST undercount is the discrete volume of the thin shell between the "
                "effective capture radius ~1.98-1.99 and the analytic R=2, not a bulk effect"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])
        self.assertIn("effective capture radius", item.revision_suggestion)

    def test_ap001_boundary_shell_still_localizes_undercount_at_dlam0002(self):
        """Phase 6v: at dlam=0.002 the undercount is still boundary-localized at N=32/48/64."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-BND2",
            "At dlam=0.002 the ST undercount is no longer localized at the analytic boundary.",
        )
        result = ledger.add_counterexample(
            "T2-BND2",
            description=(
                "At dlam=0.002: N=32 ST shell 144 missed / 0 extra, MP 110 / 0; "
                "N=48 ST 408 / 0, MP 398 / 14; N=64 ST 628 / 0, MP 937 / 36. "
                "ST missed equals the full-cube ST undercount exactly (144/408/628), and "
                "MP missed-extra equals the full-cube MP undercount (110/384/901)."
            ),
            source="results/raytrace_boundary_diagnostic_n64_dlam0002.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the undercount is the discrete volume of the thin boundary shell at the "
                "effective capture radius ~1.98-1.99; dlam=0.002 only reduces the number of "
                "missed shell points, not their location"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])

    def test_ap001_dlam_refinement_changes_sign_with_grid(self):
        """Phase 6t: refining dlam moves N=48 toward analytic but N=32 away."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-DLAM",
            "Halving the ray-tracing step uniformly moves the volume deficit toward the analytic 6.47% at every grid size.",
        )
        result = ledger.add_counterexample(
            "T2-DLAM",
            description=(
                "N=32: dlam 0.005 -> 0.002 moves the deficit from 6.1798% to 5.7584% (away "
                "from analytic); N=48: dlam 0.005 -> 0.002 moves it from 6.9162% to 6.7708% "
                "(toward analytic). The direction of the dlam effect changes with N."
            ),
            source="results/five_d_raytrace_48_dlam0002.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "step-size error and grid-sampling error interact, so no single-direction "
                "dlam convergence can be assumed"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])

    def test_ap001_n64_dlam_refinement_does_not_give_grid_convergence(self):
        """Phase 6u: at fixed dlam=0.002, N=48 -> N=64 moves the deficit away from analytic."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-DLAM64",
            "At fixed dlam=0.002, increasing N from 48 to 64 moves the deficit toward the analytic 6.47%.",
        )
        result = ledger.add_counterexample(
            "T2-DLAM64",
            description=(
                "N=48 dlam=0.002 gives 6.7708%; N=64 dlam=0.002 gives 7.0590% (ST 34580, MP 32139), "
                "i.e. the deficit moves away from the analytic 6.4691%. Earlier, at dlam=0.005, "
                "N=48 6.9162% -> N=64 7.1151% also moved away."
            ),
            source="results/five_d_raytrace_64_dlam0002.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the dlam refinement lowers the deficit at fixed N (N=32/48/64) by more than the "
                "grid-sampling error, which dominates the N dependence"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])

    def test_ap001_two_integrators_agree_at_dlam0001(self):
        """Phase 6x: at dlam=0.001 the Hamiltonian and Christoffel tracers agree bit for bit."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-ALT",
            "The 1-7% missed-count gap between the two integrators is a structural difference between the Hamiltonian and Christoffel formulations.",
        )
        result = ledger.add_counterexample(
            "T2-ALT",
            description=(
                "At dlam=0.001 both integrators give identical shell counts: "
                "N=48 ST 4640/408/0 and MP 3410/400/14; N=64 ST 10840/624/0 and MP 7990/906/36. "
                "Halving dlam from 0.002 moved the Christoffel tracer onto the Hamiltonian values "
                "(ST missed 412->408, 660->624; MP 426->400, 985->906), so the gap is the "
                "Christoffel tracer's step-size error, not a formulation difference."
            ),
            source="results/raytrace_alt_shell_n64_dlam0001.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the second-order geodesic equations with numerically differenced Christoffel "
                "symbols carry larger truncation error at dlam=0.002; both formulations converge "
                "to the same shell counts once dlam=0.001"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])

    def test_ap001_n32_shell_counts_are_step_independent(self):
        """Phase 6y: N=32 shell counts at dlam=0.001 equal the dlam=0.002 counts."""
        ledger = HypothesisLedger()
        item = ledger.add(
            "T2-N32",
            "The N=32 shell undercount is a step-size artifact and should shrink when dlam is halved.",
        )
        result = ledger.add_counterexample(
            "T2-N32",
            description=(
                "At N=32, dlam=0.001 gives ST 1256 captured / 144 missed / 0 extra and MP 998 / 110 / 0, "
                "with both integrators identical; the dlam=0.002 shell counts were ST 144 and MP 110. "
                "So halving dlam leaves the N=32 undercount unchanged."
            ),
            source="results/raytrace_alt_shell_n32_dlam0001.json",
            independent=True,
            direct=True,
            reproducible=True,
            alternative=(
                "the residual N=32 undercount is not a time-integration error but a property of the "
                "grid/boundary classification; step-size sensitivity only appears at N=48/64"
            ),
        )
        self.assertEqual(item.status, "refuted")
        self.assertTrue(result["validation"]["valid"])

    def test_unreproduced_counterexample_does_not_refute(self):
        ledger = HypothesisLedger()
        item = ledger.add("H1", "candidate explanation")
        result = ledger.add_counterexample(
            "H1",
            description="one unrepeated observation",
            source="local",
            independent=True,
            direct=True,
            reproducible=False,
        )
        self.assertEqual(item.status, "active")
        self.assertEqual(result["validation"]["status"], "needs_reproduction")
        self.assertEqual(item.revision_suggestion, "")

    def test_invalid_counterexample_is_rejected(self):
        ledger = HypothesisLedger()
        item = ledger.add("H2", "candidate explanation")
        result = ledger.add_counterexample(
            "H2",
            description="not an independent test",
            source="local",
            independent=False,
            direct=True,
            reproducible=True,
        )
        self.assertEqual(item.status, "active")
        self.assertEqual(result["validation"]["status"], "rejected")
        self.assertIn("not_independent", result["validation"]["reasons"])

    def test_conflicting_evidence_is_detected(self):
        ledger = HypothesisLedger()
        ledger.add("H3", "candidate explanation")
        ledger.add_evidence(
            "H3", claim="support", source="a", reliability=0.7, direction="support"
        )
        result = ledger.add_evidence(
            "H3", claim="against", source="b", reliability=0.7, direction="against"
        )
        self.assertTrue(result["conflict"])
        self.assertTrue(ledger.get("H3").conflict)

    def test_persistence_roundtrip(self):
        memory = SQLiteMemoryEngine(":memory:")
        ledger = HypothesisLedger(memory)
        ledger.add("H4", "candidate explanation")
        ledger.add_counterexample(
            "H4",
            description="valid direct test",
            source="local",
            independent=True,
            direct=True,
            reproducible=True,
        )
        reloaded = HypothesisLedger(memory)
        item = reloaded.get("H4")
        self.assertIsNotNone(item)
        self.assertEqual(item.status, "refuted")
        self.assertIn("boundary condition", item.revision_suggestion)


class SidecarHypothesisTests(unittest.TestCase):
    def test_sidecar_exposes_hypothesis_workflow(self):
        memory = SQLiteMemoryEngine(":memory:")
        sidecar = Sidecar(memory=memory, task_store=TaskSessionStore(":memory:"))
        added = sidecar.handle(
            {
                "op": "hypothesis_add",
                "hypothesis_id": "C68",
                "statement": "The MP undercount is caused by an offset circular shadow.",
            }
        )
        self.assertTrue(added["ok"])
        result = sidecar.handle(
            {
                "op": "hypothesis_counterexample",
                "hypothesis_id": "C68",
                "description": "40 of 132 shell points are still captured",
                "source": "results/mp_offset_shell_check_n32.json",
                "independent": True,
                "direct": True,
                "reproducible": True,
            }
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["hypothesis"]["status"], "refuted")
        self.assertIn("revision_suggestion", result["result"])
        listed = sidecar.handle({"op": "hypothesis_list", "status": "refuted"})
        self.assertTrue(listed["ok"])
        self.assertEqual(len(listed["result"]["hypotheses"]), 1)

    def test_collect_counter_evidence_updates_ledger(self):
        memory = SQLiteMemoryEngine(":memory:")
        sidecar = Sidecar(memory=memory, task_store=TaskSessionStore(":memory:"))
        sidecar.handle(
            {
                "op": "hypothesis_add",
                "hypothesis_id": "C68",
                "statement": "The MP undercount is caused by an offset circular shadow.",
            }
        )
        sidecar.handle(
            {
                "op": "hypothesis_evidence",
                "hypothesis_id": "C68",
                "claim": "offset circle fit",
                "source": "results/mp_circle_fit_n32.json",
                "reliability": 0.8,
                "direction": "support",
            }
        )
        response = sidecar.handle(
            {
                "op": "hypothesis_collect",
                "hypothesis_id": "C68",
                "query": "MP undercount offset circular shadow",
                "apply": True,
                "candidates": [
                    {
                        "title": "Offset circle fit",
                        "summary": "fitted circles versus analytic points",
                        "source": "results/mp_circle_fit_n32.json",
                        "stance": "support",
                        "acquisition": "local_python_numpy",
                    },
                    {
                        "title": "Direct 132-point shell trace",
                        "summary": "40 captured, 92 escaped",
                        "source": "results/mp_offset_shell_check_n32.json",
                        "stance": "against",
                        "acquisition": "local_python_numpy",
                        "verification_status": "verified",
                    },
                ],
            }
        )
        self.assertTrue(response["ok"])
        result = response["result"]
        self.assertTrue(result["applied"])
        self.assertEqual(len(result["counter_evidence"]), 1)
        self.assertTrue(result["hypothesis"]["conflict"])
        directions = [item["direction"] for item in result["hypothesis"]["evidence"]]
        self.assertIn("against", directions)

    def test_collect_valid_counterexample_refutes(self):
        memory = SQLiteMemoryEngine(":memory:")
        sidecar = Sidecar(memory=memory, task_store=TaskSessionStore(":memory:"))
        sidecar.handle(
            {
                "op": "hypothesis_add",
                "hypothesis_id": "C68-refute",
                "statement": "The MP undercount is caused by an offset circular shadow.",
            }
        )
        sidecar.handle(
            {
                "op": "hypothesis_evidence",
                "hypothesis_id": "C68-refute",
                "claim": "offset circle fit",
                "source": "results/mp_circle_fit_n32.json",
                "reliability": 0.8,
                "direction": "support",
            }
        )
        response = sidecar.handle(
            {
                "op": "hypothesis_collect",
                "hypothesis_id": "C68-refute",
                "query": "MP undercount offset circular shadow",
                "apply": True,
                "candidates": [
                    {
                        "title": "Direct 132-point shell trace",
                        "summary": "40 captured, 92 escaped",
                        "source": "results/mp_offset_shell_check_n32.json",
                        "stance": "against",
                        "acquisition": "local_python_numpy",
                        "verification_status": "verified",
                        "independent": True,
                        "direct": True,
                        "reproducible": True,
                        "alternative": "a non-circular/asymmetric finite-observer surface",
                    }
                ],
            }
        )
        self.assertTrue(response["ok"])
        result = response["result"]
        self.assertEqual(result["counterexamples_applied"], 1)
        self.assertEqual(result["hypothesis"]["status"], "refuted")
        self.assertTrue(result["hypothesis"]["conflict"])
        self.assertIn("boundary condition", result["hypothesis"]["revision_suggestion"])


if __name__ == "__main__":
    unittest.main()
