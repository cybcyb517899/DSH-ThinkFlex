"""Tests for real-case retrieval and counter-evidence grouping."""
from __future__ import annotations

import unittest

from dsh_neuron.memory import SQLiteMemoryEngine
from dsh_neuron.memory.task_store import TaskSessionStore
from dsh_neuron.retrieval import rank_cases
from dsh_neuron.sidecar import Sidecar


def _candidate(title, summary, source, stance, **extra):
    return {
        "title": title,
        "summary": summary,
        "source": source,
        "stance": stance,
        **extra,
    }


class RetrievalTests(unittest.TestCase):
    def test_relevant_case_ranks_first(self):
        result = rank_cases(
            "offset circular shadow undercount",
            [
                _candidate(
                    "Offset circle fit of the MP shadow",
                    "Fitted circles contain 3624 points versus 3756 analytic.",
                    "results/mp_circle_fit_n32.json",
                    "support",
                    acquisition="local_python_numpy",
                    verification_status="verified",
                ),
                _candidate(
                    "Direct trace of 132 shell points",
                    "40 captured and 92 escaped; the offset-circle model is refuted.",
                    "results/mp_offset_shell_check_n32.json",
                    "against",
                    acquisition="local_python_numpy",
                    verification_status="verified",
                ),
                _candidate(
                    "EHT image of M87",
                    "A very different black-hole observation.",
                    "https://arxiv.org/abs/0000.00000",
                    "unknown",
                    acquisition="web",
                ),
            ],
        )
        self.assertEqual(result["ranked"][0]["title"], "Offset circle fit of the MP shadow")
        self.assertEqual(result["ranked"][0]["stance"], "support")

    def test_counter_evidence_is_grouped(self):
        result = rank_cases(
            "MP undercount finite observer",
            [
                _candidate(
                    "Offset circle fit",
                    "Fitted circles and analytic points.",
                    "results/mp_circle_fit_n32.json",
                    "support",
                ),
                _candidate(
                    "Direct 132-point shell trace",
                    "40 captured, 92 escaped.",
                    "results/mp_offset_shell_check_n32.json",
                    "against",
                ),
                _candidate(
                    "Uniform radial shrink predicts 536 misses",
                    "The observed 128 misses do not match a uniform shrink.",
                    "results/mp_critical_surface_n32.json",
                    "against",
                ),
            ],
        )
        counter_titles = {item["title"] for item in result["counter_evidence"]}
        self.assertIn("Direct 132-point shell trace", counter_titles)
        self.assertIn("Uniform radial shrink predicts 536 misses", counter_titles)
        self.assertNotIn("Offset circle fit", counter_titles)
        self.assertEqual(len(result["supporting_evidence"]), 1)

    def test_credibility_breaks_relevance_tie(self):
        shared = "same wording about the MP undercount"
        result = rank_cases(
            "MP undercount shadow",
            [
                _candidate(
                    "Same case",
                    shared,
                    "model",
                    "unknown",
                    kind="model_claim",
                    acquisition="unknown",
                ),
                _candidate(
                    "Same case",
                    shared,
                    "results/mp_fine_slice_n32.json",
                    "unknown",
                    kind="independent_verification",
                    acquisition="local_python_numpy",
                    verification_status="verified",
                ),
            ],
        )
        self.assertEqual(result["ranked"][0]["credibility_label"], "high")
        self.assertGreater(result["ranked"][0]["score"], result["ranked"][1]["score"])

    def test_unknown_stance_is_grouped(self):
        result = rank_cases(
            "MP undercount",
            [_candidate("Some case", "A claim", "model", "unknown")],
        )
        self.assertEqual(len(result["unknown_stance"]), 1)
        self.assertEqual(result["counter_evidence"], [])

    def test_sidecar_case_rank(self):
        sidecar = Sidecar(
            memory=SQLiteMemoryEngine(":memory:"),
            task_store=TaskSessionStore(":memory:"),
        )
        response = sidecar.handle(
            {
                "op": "case_rank",
                "query": "offset circle shadow",
                "candidates": [
                    _candidate(
                        "Offset circle",
                        "Fitted circles.",
                        "results/mp_circle_fit_n32.json",
                        "support",
                    ),
                    _candidate(
                        "Direct trace",
                        "40 captured, 92 escaped.",
                        "results/mp_offset_shell_check_n32.json",
                        "against",
                    ),
                ],
            }
        )
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["ranked"][0]["title"], "Offset circle")
        self.assertEqual(len(response["result"]["counter_evidence"]), 1)


if __name__ == "__main__":
    unittest.main()
