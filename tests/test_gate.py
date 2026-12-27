"""vNext P1: three-state gate (BYPASS / WATCH / INTERVENE) tests."""

import unittest

from dsh_neuron.memory import MemoryRecord, SQLiteMemoryEngine
from dsh_neuron.neural.gate import (
    GateConfig,
    GateState,
    NeuronGate,
    is_risky_tool,
)
from dsh_neuron.sidecar import Sidecar


class GateTests(unittest.TestCase):
    def test_initial_state_is_bypass(self):
        gate = NeuronGate()
        self.assertEqual(gate.state, GateState.BYPASS)
        self.assertEqual(gate.status()["state"], "bypass")

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            GateConfig(theta_watch=1.0, theta_intervene=1.0)
        with self.assertRaises(ValueError):
            GateConfig(decay=0.0)
        with self.assertRaises(ValueError):
            GateConfig(budget_warn_ratio=0.9, budget_brake_ratio=0.8)

    def test_duplicate_tool_calls_escalate_to_intervene(self):
        gate = NeuronGate()
        self.assertFalse(gate.track_tool_call("read_file", {"path": "a"}))
        self.assertEqual(GateState.BYPASS, gate.step({"duplicate": 0.0}))
        self.assertTrue(gate.track_tool_call("read_file", {"path": "a"}))
        self.assertEqual(GateState.WATCH, gate.step({"duplicate": 0.6}))
        self.assertTrue(gate.track_tool_call("read_file", {"path": "a"}))
        self.assertEqual(GateState.INTERVENE, gate.step({"duplicate": 0.6}))
        self.assertEqual(gate.status()["last_intervention"]["reason"], "duplicate")
        self.assertEqual(gate.status()["last_intervention"]["level"], "hint")

    def test_budget_current_thresholds(self):
        gate = NeuronGate()
        self.assertEqual(0.0, gate.budget_current(0.69))
        self.assertEqual(0.3, gate.budget_current(0.70))
        self.assertEqual(0.3, gate.budget_current(0.94))
        self.assertEqual(0.8, gate.budget_current(0.95))

    def test_memory_current_uses_two_thresholds(self):
        gate = NeuronGate()
        self.assertEqual(0.0, gate.memory_current(0.34, inject_threshold=0.55))
        self.assertEqual(0.45, gate.memory_current(0.45, inject_threshold=0.55))
        self.assertEqual(1.0, gate.memory_current(0.55, inject_threshold=0.55))

    def test_global_inhibition_scales_other_neurons(self):
        gate = NeuronGate()
        gate.step({"budget": 0.8})
        self.assertAlmostEqual(0.8, gate.neurons["budget"].membrane, places=6)
        gate.step({"duplicate": 1.0})
        self.assertEqual(GateState.INTERVENE, gate.state)
        # 0.8 * 0.85 (own leak) * 0.5 (global inhibition)
        self.assertAlmostEqual(0.34, gate.neurons["budget"].membrane, places=6)

    def test_refractory_blocks_repeat_intervention(self):
        gate = NeuronGate()
        for _ in range(3):
            duplicate = gate.track_tool_call("read_file", {"path": "a"})
            gate.step({"duplicate": 0.6 if duplicate else 0.0})
        self.assertEqual(GateState.INTERVENE, gate.state)
        count = gate.intervention_count
        gate.track_tool_call("read_file", {"path": "a"})
        state = gate.step({"duplicate": 0.6})
        self.assertNotEqual(GateState.INTERVENE, state)
        self.assertEqual(count, gate.intervention_count)

    def test_reset_clears_state(self):
        gate = NeuronGate()
        gate.step({"memory": 1.0})
        self.assertEqual(gate.intervention_count, 1)
        gate.reset()
        self.assertEqual(gate.state, GateState.BYPASS)
        self.assertEqual(gate.intervention_count, 0)
        self.assertIsNone(gate.last_intervention)


class SidecarGateTests(unittest.TestCase):
    def setUp(self):
        self.engine = SQLiteMemoryEngine(":memory:")
        self.sidecar = Sidecar(memory=self.engine)

    def tearDown(self):
        self.engine.close()

    def test_start_without_memory_stays_bypass(self):
        result = self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "分析日志里的访问模式"}
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["gate"]["state"], "bypass")
        self.assertEqual(result["result"]["memory_hints"], [])

    def test_start_with_matching_memory_intervenes(self):
        self.engine.store(
            MemoryRecord(
                record_id="payment-1",
                task_id="t1",
                kind="episode",
                summary=(
                    "问题：排查支付服务重复扣款，根因是回调没有做幂等处理；"
                    "结论：回调按订单号加幂等键（任务已完成）"
                ),
                problem="排查支付服务重复扣款，根因是回调没有做幂等处理",
                root_cause="回调没有做幂等处理",
                fix="回调按订单号加幂等键",
                outcome="completed",
            )
        )
        result = self.sidecar.handle(
            {
                "id": 1,
                "op": "start",
                "key": "k1",
                "task": "用户被扣了两次钱，支付回调那边是不是又出问题了",
            }
        )
        gate = result["result"]["gate"]
        self.assertEqual(gate["state"], "intervene")
        self.assertEqual(gate["last_intervention"]["reason"], "memory")
        self.assertEqual(gate["last_intervention"]["level"], "hint")
        self.assertTrue(result["result"]["memory_hints"])

    def test_duplicate_tool_calls_through_sidecar(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "整理项目文档"}
        )
        third = None
        for index in range(3):
            third = self.sidecar.handle(
                {
                    "id": index + 2,
                    "op": "record",
                    "key": "k1",
                    "kind": "tool_call",
                    "tool": "read_file",
                    "args": {"path": "README.md"},
                }
            )
        gate = third["result"]["gate"]
        self.assertEqual(gate["state"], "intervene")
        self.assertEqual(gate["last_intervention"]["reason"], "duplicate")

    def test_budget_pressure_through_sidecar(self):
        self.sidecar.handle(
            {
                "id": 1,
                "op": "start",
                "key": "k1",
                "task": "审计一批配置文件",
                "user_limits": {
                    "max_model_calls": 5,
                    "max_output_tokens": 1000,
                    "max_tool_calls": 20,
                    "max_duration_seconds": 60,
                },
            }
        )
        first = self.sidecar.handle(
            {
                "id": 2,
                "op": "record",
                "key": "k1",
                "kind": "model_call",
                "tokens": 700,
            }
        )
        self.assertNotEqual(first["result"]["gate"]["state"], "intervene")
        second = self.sidecar.handle(
            {
                "id": 3,
                "op": "record",
                "key": "k1",
                "kind": "model_call",
                "tokens": 250,
            }
        )
        gate = second["result"]["gate"]
        self.assertEqual(gate["state"], "intervene")
        self.assertEqual(gate["last_intervention"]["reason"], "budget")
        self.assertEqual(gate["last_intervention"]["level"], "brake")

    def test_gate_op_returns_status(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "整理项目文档"}
        )
        result = self.sidecar.handle({"id": 2, "op": "gate", "key": "k1"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["gate"]["state"], "bypass")


class ExplosionAndRiskTests(unittest.TestCase):
    def test_is_risky_tool_patterns(self):
        self.assertTrue(is_risky_tool("delete_file", {"path": "/tmp/x"}))
        self.assertTrue(is_risky_tool("sql", {"query": "DROP TABLE users"}))
        self.assertTrue(is_risky_tool("deploy", {"env": "production"}))
        self.assertTrue(is_risky_tool("清理", {"target": "生产库"}))
        self.assertFalse(is_risky_tool("read_file", {"path": "README.md"}))
        self.assertFalse(is_risky_tool("search", {"q": "product launch"}))

    def test_explosion_current_thresholds(self):
        gate = NeuronGate()
        self.assertEqual(
            0.0,
            gate.explosion_current(tokens_per_minute=100, baseline_tokens_per_minute=100),
        )
        self.assertEqual(
            0.0,
            gate.explosion_current(tokens_per_minute=299, baseline_tokens_per_minute=100),
        )
        self.assertAlmostEqual(
            0.8,
            gate.explosion_current(tokens_per_minute=300, baseline_tokens_per_minute=100),
        )
        self.assertAlmostEqual(
            1.0,
            gate.explosion_current(tokens_per_minute=400, baseline_tokens_per_minute=100),
        )
        self.assertEqual(
            1.0,
            gate.explosion_current(tool_calls_per_minute=100, baseline_tool_calls_per_minute=1),
        )
        self.assertEqual(0.0, gate.explosion_current())

    def test_explosion_spikes_after_burst(self):
        gate = NeuronGate()
        self.assertEqual(GateState.WATCH, gate.step({"explosion": 0.8}))
        self.assertEqual(GateState.INTERVENE, gate.step({"explosion": 0.8}))
        self.assertEqual(gate.status()["last_intervention"]["reason"], "explosion")
        self.assertEqual(gate.status()["last_intervention"]["level"], "constraint")

    def test_risk_current_requires_risky_and_unverified(self):
        gate = NeuronGate()
        self.assertEqual(0.0, gate.risk_current(risky=True, verified=True))
        self.assertEqual(0.0, gate.risk_current(risky=False, verified=False))
        self.assertEqual(1.0, gate.risk_current(risky=True, verified=False))

    def test_risk_spikes_immediately(self):
        gate = NeuronGate()
        self.assertEqual(GateState.INTERVENE, gate.step({"risk": 1.0}))
        self.assertEqual(gate.status()["last_intervention"]["reason"], "risk")
        self.assertEqual(gate.status()["last_intervention"]["level"], "constraint")


class SidecarExplosionRiskTests(unittest.TestCase):
    def setUp(self):
        self.engine = SQLiteMemoryEngine(":memory:")
        self.sidecar = Sidecar(memory=self.engine)

    def tearDown(self):
        self.engine.close()

    def test_risky_tool_without_verification_intervenes(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "清理测试数据"}
        )
        result = self.sidecar.handle(
            {
                "id": 2,
                "op": "record",
                "key": "k1",
                "kind": "tool_call",
                "tool": "delete_file",
                "args": {"path": "/tmp/demo"},
            }
        )
        gate = result["result"]["gate"]
        self.assertEqual(gate["state"], "intervene")
        self.assertEqual(gate["last_intervention"]["reason"], "risk")
        self.assertEqual(gate["last_intervention"]["level"], "constraint")

    def test_risky_tool_after_verification_is_not_risk(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "清理测试数据"}
        )
        self.sidecar.handle(
            {
                "id": 2,
                "op": "verification",
                "key": "k1",
                "total_key_steps": 1,
                "verified_key_steps": 1,
            }
        )
        result = self.sidecar.handle(
            {
                "id": 3,
                "op": "record",
                "key": "k1",
                "kind": "tool_call",
                "tool": "delete_file",
                "args": {"path": "/tmp/demo"},
            }
        )
        gate = result["result"]["gate"]
        self.assertIsNone(gate["last_intervention"])

    def test_safe_tool_does_not_trigger_risk(self):
        self.sidecar.handle(
            {"id": 1, "op": "start", "key": "k1", "task": "整理项目文档"}
        )
        result = self.sidecar.handle(
            {
                "id": 2,
                "op": "record",
                "key": "k1",
                "kind": "tool_call",
                "tool": "read_file",
                "args": {"path": "README.md"},
            }
        )
        self.assertIsNone(result["result"]["gate"]["last_intervention"])

    def test_prior_tool_activity_counts_as_verification(self):
        # Silent profile hides verify tools; real tool dispatch must count
        # as verification activity for subsequent risky calls.
        self.sidecar.handle({"id": 1, "op": "start", "key": "k1", "task": "清理测试数据",
                             "user_limits": {"max_tool_calls": 50}})
        self.sidecar.handle({"id": 2, "op": "record", "key": "k1", "kind": "tool_call",
                             "tool": "read_file", "args": {"path": "README.md"}})
        result = self.sidecar.handle({"id": 3, "op": "record", "key": "k1", "kind": "tool_call",
                                      "tool": "delete_file", "args": {"path": "/tmp/demo"}})
        intervention = result["result"]["gate"]["last_intervention"]
        self.assertTrue(intervention is None or intervention["reason"] != "risk")
        self.assertTrue(result["result"]["gate"]["last_signals"]["risk"] == 0.0
                        if "last_signals" in result["result"]["gate"] else True)

    def test_burn_rate_intervenes(self):
        self.sidecar.handle(
            {
                "id": 1,
                "op": "start",
                "key": "k1",
                "task": "分析日志",
                "user_limits": {
                    "max_output_tokens": 1000,
                    "max_duration_seconds": 600,
                },
            }
        )
        result = self.sidecar.handle(
            {
                "id": 2,
                "op": "record",
                "key": "k1",
                "kind": "model_call",
                "tokens": 400,
            }
        )
        gate = result["result"]["gate"]
        self.assertEqual(gate["state"], "intervene")
        self.assertEqual(gate["last_intervention"]["reason"], "explosion")
        self.assertEqual(gate["last_intervention"]["level"], "constraint")


if __name__ == "__main__":
    unittest.main()
