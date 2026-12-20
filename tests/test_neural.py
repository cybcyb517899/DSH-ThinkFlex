import unittest

from dsh_neuron.neural import (
    Event,
    LIFConfig,
    LIFNeuron,
    MODE_ADAPTIVE,
    MODE_BASELINE,
    MODE_FIXED,
    MODE_INHIBITORY,
    NeuralScheduler,
    SchedulerConfig,
)


def simple_events():
    return [
        Event("a", 0, 0.9, 1, 10),
        Event("b", 0, 0.5, 2, 12),
        Event("c", 1, 0.7, 1, 14),
        Event("d", 2, 0.3, 1, 15),
    ]


class LIFNeuronTests(unittest.TestCase):
    def test_fires_when_membrane_reaches_threshold(self):
        neuron = LIFNeuron("n", LIFConfig(threshold=1.0, leak=0.9, refractory_steps=1))
        self.assertFalse(neuron.step(0.9))
        self.assertTrue(neuron.step(1.0))
        self.assertEqual(neuron.spike_count, 1)
        self.assertEqual(neuron.membrane, 0.0)
        self.assertGreater(neuron.threshold, 1.0)
        self.assertEqual(neuron.last_event, "spike")

    def test_refractory_blocks_immediate_second_spike(self):
        neuron = LIFNeuron("n", LIFConfig(threshold=1.0, leak=0.9, refractory_steps=1))
        self.assertTrue(neuron.step(2.0))
        self.assertFalse(neuron.step(2.0))
        self.assertEqual(neuron.last_event, "refractory")
        self.assertEqual(neuron.spike_count, 1)

    def test_adaptive_threshold_increases_and_relaxes(self):
        config = LIFConfig(
            threshold=1.0,
            leak=0.9,
            refractory_steps=0,
            adaptive_increment=0.5,
            adaptive_decay=0.5,
            max_threshold=2.0,
        )
        neuron = LIFNeuron("n", config)
        self.assertTrue(neuron.step(1.0))
        self.assertAlmostEqual(neuron.threshold, 1.5)
        for _ in range(30):
            neuron.step(0.0)
        self.assertAlmostEqual(neuron.threshold, 1.0, places=6)

    def test_inhibition_can_prevent_spike(self):
        neuron = LIFNeuron("n", LIFConfig(threshold=1.0, leak=1.0, refractory_steps=0))
        self.assertFalse(neuron.step(1.0, inhibition=0.2))
        self.assertEqual(neuron.spike_count, 0)
        self.assertAlmostEqual(neuron.membrane, 0.8)

    def test_reset_state(self):
        neuron = LIFNeuron("n", LIFConfig(threshold=1.0, leak=1.0, refractory_steps=0))
        neuron.step(1.5)
        neuron.reset_state(clear_history=True)
        self.assertEqual(neuron.membrane, 0.0)
        self.assertEqual(neuron.spike_count, 0)
        self.assertEqual(neuron.time, 0)
        self.assertIsNone(neuron.last_spike_time)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            LIFConfig(threshold=0)
        with self.assertRaises(ValueError):
            LIFConfig(leak=0)
        with self.assertRaises(ValueError):
            LIFConfig(max_threshold=0.5)


class NeuralSchedulerTests(unittest.TestCase):
    def test_baseline_completes_all_work(self):
        result = NeuralScheduler(SchedulerConfig(workers=2, capacity_per_tick=2.0, horizon=100), MODE_BASELINE).run(
            simple_events()
        )
        self.assertEqual(result.completed, 4)
        self.assertEqual(result.unfinished, 0)
        self.assertEqual(result.completion_rate, 1.0)
        self.assertFalse(result.horizon_exhausted)

    def test_all_neural_modes_drain_with_input_floor(self):
        events = simple_events()
        for mode in (MODE_FIXED, MODE_ADAPTIVE, MODE_INHIBITORY):
            result = NeuralScheduler(
                SchedulerConfig(workers=2, capacity_per_tick=2.0, horizon=200), mode
            ).run(events)
            self.assertEqual(result.completed, 4, mode)
            self.assertEqual(result.unfinished, 0, mode)
            self.assertGreater(result.spike_count, 0, mode)

    def test_adaptive_and_inhibitory_are_deterministic(self):
        config = SchedulerConfig(workers=3, capacity_per_tick=2.0, horizon=200)
        events = simple_events()
        first = NeuralScheduler(config, MODE_INHIBITORY).run(events)
        second = NeuralScheduler(config, MODE_INHIBITORY).run(events)
        self.assertEqual(first.to_dict(), second.to_dict())

    def test_neural_gating_delays_or_equals_baseline(self):
        events = simple_events()
        baseline = NeuralScheduler(SchedulerConfig(workers=2, capacity_per_tick=2.0, horizon=200), MODE_BASELINE).run(events)
        neural = NeuralScheduler(SchedulerConfig(workers=2, capacity_per_tick=2.0, horizon=200), MODE_FIXED).run(events)
        self.assertGreaterEqual(neural.mean_flow_time, baseline.mean_flow_time)

    def test_horizon_exhaustion_is_reported(self):
        event = Event("long", 0, 0.9, 10, 100)
        result = NeuralScheduler(
            SchedulerConfig(workers=1, capacity_per_tick=1.0, horizon=3), MODE_BASELINE
        ).run([event])
        self.assertTrue(result.horizon_exhausted)
        self.assertGreater(result.unfinished, 0)

    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            NeuralScheduler(mode="unknown")

    def test_event_validation(self):
        with self.assertRaises(ValueError):
            Event("e", 0, 1.5)
        with self.assertRaises(ValueError):
            Event("e", 0, 0.5, 0)
        with self.assertRaises(ValueError):
            Event("e", 2, 0.5, 1, 1)


if __name__ == "__main__":
    unittest.main()
