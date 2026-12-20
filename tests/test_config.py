import json
import tempfile
import unittest
from pathlib import Path

from dsh_neuron.config import (
    DEFAULT_CONFIG,
    MiniYAML,
    deep_merge,
    load_config,
)


class MiniYamlTests(unittest.TestCase):
    def test_nested_mapping(self):
        data = MiniYAML.loads(
            "a: 1\n"
            "b:\n"
            "  c: 2.5\n"
            "  d: true\n"
            "e: hello\n"
        )
        self.assertEqual(data, {"a": 1, "b": {"c": 2.5, "d": True}, "e": "hello"})

    def test_inline_list(self):
        data = MiniYAML.loads("weights: [1, 2, 3]\nnames: [a, b]\n")
        self.assertEqual(data, {"weights": [1, 2, 3], "names": ["a", "b"]})

    def test_list_of_scalars(self):
        data = MiniYAML.loads("items:\n  - one\n  - two\n")
        self.assertEqual(data, {"items": ["one", "two"]})

    def test_comments_and_quotes(self):
        data = MiniYAML.loads(
            "# comment\n"
            "url: 'https://example.invalid/a#b'\n"
            "name: \"quoted value\"\n"
            "number: -3.5\n"
            "nothing: null\n"
        )
        self.assertEqual(data["url"], "https://example.invalid/a#b")
        self.assertEqual(data["name"], "quoted value")
        self.assertEqual(data["number"], -3.5)
        self.assertIsNone(data["nothing"])

    def test_list_of_mappings(self):
        data = MiniYAML.loads(
            "items:\n"
            "  - id: a\n"
            "    value: 1\n"
            "  - id: b\n"
            "    value: 2\n"
        )
        self.assertEqual(data, {"items": [{"id": "a", "value": 1}, {"id": "b", "value": 2}]})


class ConfigTests(unittest.TestCase):
    def test_default_config_has_required_sections(self):
        for section in ["complexity", "mode_selection", "budgets", "repetition", "confidence", "stop"]:
            self.assertIn(section, DEFAULT_CONFIG)
        self.assertEqual(set(DEFAULT_CONFIG["budgets"]), {"low", "medium", "high", "critical"})

    def test_bundled_yaml_loads(self):
        config = load_config()
        self.assertAlmostEqual(config["complexity"]["weights"]["logical_depth"], 0.25)
        self.assertEqual(config["budgets"]["low"]["max_model_calls"], 2)
        self.assertEqual(config["repetition"]["no_progress_threshold"], 2)

    def test_deep_merge(self):
        base = {"a": {"x": 1, "y": 2}, "b": 1}
        merged = deep_merge(base, {"a": {"y": 3}, "c": 4})
        self.assertEqual(merged, {"a": {"x": 1, "y": 3}, "b": 1, "c": 4})
        self.assertEqual(base["a"]["y"], 2)

    def test_json_override(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "governor.json"
            path.write_text(json.dumps({"budgets": {"low": {"max_model_calls": 1}}}), encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config["budgets"]["low"]["max_model_calls"], 1)
            self.assertEqual(config["budgets"]["low"]["max_output_tokens"], 1200)
            self.assertEqual(config["complexity"]["weights"]["logical_depth"], 0.25)

    def test_missing_file_returns_defaults(self):
        config = load_config("does-not-exist.yaml")
        self.assertEqual(config["version"], 1)

    def test_non_mapping_root_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
