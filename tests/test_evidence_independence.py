"""P1-1: evidence independence is host-derived, never model-declared."""
from __future__ import annotations

import unittest

from dsh_neuron.confidence import ConfidenceEvaluator, EvidenceItem
from dsh_neuron.credibility import derive_independence
from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.models import VerificationStatus
from dsh_neuron.sidecar import Sidecar


def make_sidecar() -> Sidecar:
    return Sidecar(
        memory=SQLiteMemoryEngine(":memory:"),
        task_store=TaskSessionStore(":memory:"),
    )


class DeriveIndependenceTests(unittest.TestCase):
    def test_model_claim_never_independent(self):
        derived, basis = derive_independence(
            kind="model_claim", acquisition="tool", source="whatever",
            host_tool_dispatch=True, dispatched_tools={"whatever"},
        )
        self.assertFalse(derived)
        self.assertEqual(basis, "model_claim_not_independent")

    def test_bare_label_has_no_basis(self):
        derived, _ = derive_independence(
            kind="independent_verification", acquisition="unknown", source="model"
        )
        self.assertFalse(derived)

    def test_named_dispatched_tool_is_basis(self):
        derived, basis = derive_independence(
            kind="tool_result", acquisition="tool", source="x",
            source_id="run_tests", dispatched_tools={"run_tests"},
        )
        self.assertTrue(derived)
        self.assertEqual(basis, "host_tool_dispatch_named")

    def test_external_provenance_is_basis(self):
        self.assertTrue(derive_independence(
            kind="tool_result", acquisition="local_python",
            source="results/check.json")[0])
        self.assertTrue(derive_independence(
            kind="tool_result", acquisition="web",
            source="https://arxiv.org/abs/1")[0])


class ConfidenceSelfCertificationTests(unittest.TestCase):
    def test_declared_independent_mapping_cannot_self_certify(self):
        assessment = ConfidenceEvaluator().evaluate(
            [{
                "source": "model", "claim": "trust me", "reliability": 1.0,
                "independent": True, "kind": "independent_verification",
                "acquisition": "unknown", "verification_status": "verified",
            }],
            total_key_steps=1, verified_key_steps=1, required_verification=True,
        )
        self.assertNotEqual(assessment.verification_status, VerificationStatus.VERIFIED)
        self.assertEqual(
            assessment.components["independent_verification_supported"], 0.0
        )

    def test_host_constructed_independent_verification_counts(self):
        assessment = ConfidenceEvaluator().evaluate(
            [EvidenceItem(
                source="results/check.json", claim="checked", reliability=1.0,
                independent=True, independence_basis="local_artifact_provenance",
                kind="independent_verification", acquisition="local_python",
                verification_status="verified",
            )] * 3,
            total_key_steps=1, verified_key_steps=1, required_verification=True,
        )
        # Same source counts once for coverage; use distinct sources below.
        self.assertEqual(
            assessment.components["independent_verification_supported"], 1.0
        )

    def test_default_independent_is_false(self):
        self.assertFalse(EvidenceItem(source="s", claim="c").independent)


class SidecarEvidenceTests(unittest.TestCase):
    def _start(self, sidecar: Sidecar) -> str:
        response = sidecar.handle({"op": "start", "key": "k1", "task": "t"})
        self.assertTrue(response["ok"], response)
        return "k1"

    def test_model_self_certification_downgraded(self):
        sidecar = make_sidecar()
        key = self._start(sidecar)
        response = sidecar.handle({
            "op": "evidence", "key": key,
            "items": [{
                "source": "model", "claim": "trust me", "reliability": 1.0,
                "independent": True, "kind": "independent_verification",
                "acquisition": "unknown", "verification_status": "verified",
            }],
        })
        self.assertTrue(response["ok"], response)
        item = sidecar.sessions[key].evidence[0]
        self.assertFalse(item.independent)
        self.assertTrue(item.declared_independent)
        self.assertEqual(item.kind, "model_claim")
        self.assertEqual(item.verification_status, "unverified")

    def test_real_tool_dispatch_grants_independence(self):
        sidecar = make_sidecar()
        key = self._start(sidecar)
        sidecar.handle({
            "op": "record", "key": key, "kind": "tool_call",
            "tool": "run_tests", "count": 1,
        })
        response = sidecar.handle({
            "op": "evidence", "key": key,
            "items": [{
                "source": "pytest", "source_id": "run_tests",
                "claim": "304 passed", "reliability": 0.95,
                "kind": "independent_verification", "acquisition": "tool",
                "verification_status": "verified",
            }],
        })
        self.assertTrue(response["ok"], response)
        item = sidecar.sessions[key].evidence[0]
        self.assertTrue(item.independent)
        self.assertEqual(item.independence_basis, "host_tool_dispatch_named")
        self.assertEqual(item.kind, "independent_verification")
        self.assertEqual(item.verification_status, "verified")

    def test_credibility_op_ignores_declared_independent(self):
        sidecar = make_sidecar()
        response = sidecar.handle({
            "op": "source_credibility", "source": "model",
            "kind": "independent_verification", "independent": True,
            "acquisition": "unknown", "verification_status": "verified",
        })
        self.assertTrue(response["ok"], response)
        credibility = response["result"]["credibility"]
        self.assertFalse(credibility["independent"])
        self.assertTrue(credibility["declared_independent"])
        self.assertEqual(credibility["label"], "low")

    def test_counterexample_self_report_cannot_refute(self):
        sidecar = make_sidecar()
        sidecar.handle({
            "op": "hypothesis_add", "hypothesis_id": "H1", "statement": "s",
        })
        response = sidecar.handle({
            "op": "hypothesis_counterexample", "hypothesis_id": "H1",
            "description": "I checked, trust me", "source": "model",
            "independent": True, "direct": True, "reproducible": True,
        })
        self.assertTrue(response["ok"], response)
        result = response["result"]
        self.assertEqual(result["hypothesis"]["status"], "active")
        self.assertFalse(result["validation"]["valid"])
        self.assertIn("not_independent", result["validation"]["reasons"])

    def test_counterexample_external_artifact_can_refute(self):
        sidecar = make_sidecar()
        sidecar.handle({
            "op": "hypothesis_add", "hypothesis_id": "H2", "statement": "s",
        })
        response = sidecar.handle({
            "op": "hypothesis_counterexample", "hypothesis_id": "H2",
            "description": "40 of 132 captured",
            "source": "results/shell_check.json",
            "direct": True, "reproducible": True,
        })
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["result"]["hypothesis"]["status"], "refuted")
        self.assertEqual(
            response["result"]["validation"]["independence_basis"],
            "local_artifact_provenance",
        )

    def test_old_format_evidence_without_independent_field(self):
        sidecar = make_sidecar()
        key = self._start(sidecar)
        response = sidecar.handle({
            "op": "evidence", "key": key,
            "items": [{"source": "s", "claim": "c", "reliability": 0.9}],
        })
        self.assertTrue(response["ok"], response)
        item = sidecar.sessions[key].evidence[0]
        self.assertFalse(item.independent)
        self.assertIsNone(item.declared_independent)


if __name__ == "__main__":
    unittest.main()
