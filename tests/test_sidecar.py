"""Tests for the JSON-lines sidecar used by the DSH Phase 2 plugin."""
from __future__ import annotations

import unittest

from dsh_neuron import __version__
from dsh_neuron.sidecar import SIDECAR_PROTOCOL_VERSION, Sidecar


class SidecarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sidecar = Sidecar()

    def test_ping_and_protocol_version(self) -> None:
        response = self.sidecar.handle({"id": 1, "op": "ping"})
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["protocol"], SIDECAR_PROTOCOL_VERSION)
        self.assertEqual(response["result"]["version"], __version__)

    def test_start_round_verification_and_decide(self) -> None:
        started = self.sidecar.handle(
            {
                "id": 2,
                "op": "start",
                "key": "agent-1",
                "task": "核实 AcmeDB 的最新版本号并给出官方发布页链接。",
                "user_limits": {"max_model_calls": 3, "max_output_tokens": 500},
            }
        )
        self.assertTrue(started["ok"])
        session = started["result"]["session"]
        self.assertTrue(session["session_id"])
        self.assertEqual(session["budget"]["max_model_calls"], 3)
        self.assertEqual(session["budget"]["max_output_tokens"], 500)

        round_result = self.sidecar.handle(
            {
                "id": 3,
                "op": "round",
                "key": "agent-1",
                "text": "查询官方发布页，得到版本 2.4.1。",
                "new_evidence": ["官方发布页显示 2.4.1"],
                "conclusion": "2.4.1",
            }
        )
        self.assertTrue(round_result["ok"])
        self.assertEqual(round_result["result"]["verdict"]["classification"], "new_information")

        evidence = self.sidecar.handle(
            {
                "id": 4,
                "op": "evidence",
                "key": "agent-1",
                "items": [{"source": "official", "claim": "2.4.1", "reliability": 1.0}],
            }
        )
        self.assertTrue(evidence["ok"])
        self.assertEqual(evidence["result"]["session"]["evidence"][0]["source"], "official")

        verification = self.sidecar.handle(
            {
                "id": 5,
                "op": "verification",
                "key": "agent-1",
                "total_key_steps": 1,
                "verified_key_steps": 1,
            }
        )
        self.assertTrue(verification["ok"])
        verification_state = verification["result"]["session"]["verification"]
        self.assertEqual(verification_state["verified_key_steps"], 1)
        self.assertEqual(verification_state["total_key_steps"], 1)
        self.assertTrue(verification_state["attempted"])

        completed = self.sidecar.handle(
            {"id": 6, "op": "complete", "key": "agent-1", "completed": True}
        )
        self.assertTrue(completed["ok"])

        decided = self.sidecar.handle({"id": 7, "op": "decide", "key": "agent-1"})
        self.assertTrue(decided["ok"])
        self.assertIn(decided["result"]["decision"]["action"], {"continue", "stop", "verify", "ask_user"})

    def test_records_and_global_control(self) -> None:
        self.sidecar.handle(
            {"id": 8, "op": "start", "key": "agent-2", "task": "请计算 17 乘以 24。"}
        )
        recorded = self.sidecar.handle(
            {"id": 9, "op": "record", "key": "agent-2", "kind": "model_call", "tokens": 0}
        )
        self.assertTrue(recorded["ok"])
        budget = recorded["result"]["session"]["budget"]
        self.assertEqual(budget["consumed_model_calls"], 1)
        self.assertEqual(budget["consumed_tokens"], 0)

        token_record = self.sidecar.handle(
            {"id": 15, "op": "record", "key": "agent-2", "kind": "tokens", "tokens": 120}
        )
        self.assertTrue(token_record["ok"])
        budget = token_record["result"]["session"]["budget"]
        self.assertEqual(budget["consumed_model_calls"], 1)
        self.assertEqual(budget["consumed_tokens"], 120)

        paused = self.sidecar.handle({"id": 10, "op": "control", "action": "pause"})
        self.assertTrue(paused["ok"])
        self.assertTrue(paused["result"]["paused"])
        resumed = self.sidecar.handle({"id": 11, "op": "control", "action": "resume"})
        self.assertFalse(resumed["result"]["paused"])

    def test_errors_are_returned_not_raised(self) -> None:
        unknown = self.sidecar.handle({"id": 12, "op": "nope"})
        self.assertFalse(unknown["ok"])
        self.assertIn("unknown op", unknown["error"])

        missing = self.sidecar.handle({"id": 13, "op": "status", "key": "absent"})
        self.assertFalse(missing["ok"])
        self.assertIn("unknown session key", missing["error"])

        bad_task = self.sidecar.handle({"id": 14, "op": "start", "key": "x", "task": "  "})
        self.assertFalse(bad_task["ok"])


if __name__ == "__main__":
    unittest.main()
