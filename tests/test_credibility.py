"""Tests for the source-credibility triage used by the Neuron plugin."""
from __future__ import annotations

import unittest

from dsh_neuron.credibility import assess_evidence_item, assess_source_credibility
from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.sidecar import Sidecar


class CredibilityTests(unittest.TestCase):
    def test_independent_local_verification_is_high(self):
        result = assess_source_credibility(
            source="results/mp_offset_shell_check_n32.json",
            kind="independent_verification",
            independent=True,
            acquisition="local_python_numpy",
            verification_status="verified",
        )
        self.assertEqual(result.label, "high")
        self.assertGreaterEqual(result.score, 0.9)

    def test_model_claim_is_low(self):
        result = assess_source_credibility(
            source="model",
            kind="model_claim",
            independent=True,
            acquisition="unknown",
            verification_status="unknown",
        )
        self.assertEqual(result.label, "low")
        self.assertLess(result.score, 0.4)

    def test_non_independent_is_penalized(self):
        independent = assess_source_credibility(
            source="model", kind="model_claim", independent=True, acquisition="unknown"
        )
        dependent = assess_source_credibility(
            source="model", kind="model_claim", independent=False, acquisition="unknown"
        )
        self.assertLess(dependent.score, independent.score)
        self.assertIn("not independent", dependent.reasons[-2] if dependent.reasons else "")

    def test_verified_beats_unverified(self):
        verified = assess_source_credibility(
            source="results/example.json",
            kind="tool_result",
            independent=True,
            acquisition="local_python",
            verification_status="verified",
        )
        unverified = assess_source_credibility(
            source="results/example.json",
            kind="tool_result",
            independent=True,
            acquisition="local_python",
            verification_status="unverified",
        )
        self.assertGreater(verified.score, unverified.score)

    def test_conflict_lowers_credibility(self):
        verified = assess_source_credibility(
            source="results/example.json",
            kind="tool_result",
            independent=True,
            acquisition="local_python",
            verification_status="verified",
        )
        conflict = assess_source_credibility(
            source="results/example.json",
            kind="tool_result",
            independent=True,
            acquisition="local_python",
            verification_status="conflict",
        )
        self.assertLess(conflict.score, verified.score)

    def test_known_host_bonus(self):
        arxiv = assess_source_credibility(
            source="https://arxiv.org/abs/2511.21829",
            kind="tool_result",
            independent=True,
            acquisition="web",
            verification_status="unverified",
        )
        unknown = assess_source_credibility(
            source="https://example.invalid/paper",
            kind="tool_result",
            independent=True,
            acquisition="web",
            verification_status="unverified",
        )
        self.assertGreater(arxiv.score, unknown.score)
        self.assertEqual(arxiv.label, "medium")

    def test_evidence_item_wrapper(self):
        result = assess_evidence_item(
            {
                "source": "https://arxiv.org/abs/2511.21829",
                "kind": "tool_result",
                "independent": True,
                "acquisition": "web",
                "verification_status": "unverified",
            }
        )
        self.assertEqual(result.label, "medium")

    def test_sidecar_op(self):
        sidecar = Sidecar(
            memory=SQLiteMemoryEngine(":memory:"),
            task_store=TaskSessionStore(":memory:"),
        )
        response = sidecar.handle(
            {
                "op": "source_credibility",
                "source": "results/mp_fine_slice_n32.json",
                "kind": "tool_result",
                "independent": True,
                "acquisition": "local_python_numpy",
                "verification_status": "verified",
            }
        )
        self.assertTrue(response["ok"])
        self.assertIn("credibility", response["result"])
        self.assertEqual(response["result"]["credibility"]["label"], "high")


if __name__ == "__main__":
    unittest.main()
