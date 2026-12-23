"""Tests for the user-authorized self-improvement grant (fail-closed)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dsh_neuron.self_improvement import (
    SelfImprovementDenied,
    SelfImprovementGrant,
    check_paths,
    find_repo_root,
    grant_from_dict,
    load_grant,
    require_paths,
)
from dsh_neuron.sidecar import Sidecar


class SelfImprovementGrantTest(unittest.TestCase):
    def test_missing_config_means_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            grant = load_grant(Path(tmp))
            self.assertFalse(grant.enabled)
            result = check_paths(grant, ["dsh_neuron/cli.py"], Path(tmp))
            self.assertFalse(result["allowed"])
            self.assertIn("self-improvement grant is disabled", result["violations"][0])

    def test_malformed_config_means_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "config" / "self_improvement.json").write_text("{not json", encoding="utf-8")
            self.assertFalse(load_grant(root).enabled)

    def test_enabled_grant_allows_scoped_path(self):
        grant = SelfImprovementGrant(
            enabled=True,
            authorized_by="user",
            authorized_at="2026-12-23",
        )
        result = check_paths(grant, ["dsh_neuron/cli.py", "tests/test_budget.py"])
        self.assertTrue(result["allowed"])
        self.assertEqual(result["violations"], [])

    def test_disabled_grant_denies_even_in_scope(self):
        result = check_paths(SelfImprovementGrant(enabled=False), ["dsh_neuron/cli.py"])
        self.assertFalse(result["allowed"])

    def test_traversal_and_absolute_paths_are_rejected(self):
        grant = SelfImprovementGrant(enabled=True)
        for path in ["../dsh_neuron/x.py", "/etc/passwd", "dsh_neuron/../../x.py"]:
            result = check_paths(grant, [path])
            self.assertFalse(result["allowed"], path)

    def test_outside_scope_is_rejected(self):
        result = check_paths(SelfImprovementGrant(enabled=True), ["secrets.txt"])
        self.assertFalse(result["allowed"])
        self.assertIn("outside allowed scope", result["violations"][0])

    def test_grant_file_cannot_edit_itself(self):
        grant = SelfImprovementGrant(enabled=True)
        result = check_paths(grant, ["config/self_improvement.json"])
        self.assertFalse(result["allowed"])
        self.assertIn("denied by grant", result["violations"][0])

    def test_generated_python_copy_is_read_only(self):
        grant = SelfImprovementGrant(enabled=True)
        result = check_paths(grant, ["dsh_plugin/python/dsh_neuron/cli.py"])
        self.assertFalse(result["allowed"])
        self.assertIn("denied by grant", result["violations"][0])

    def test_require_paths_raises(self):
        with self.assertRaises(SelfImprovementDenied):
            require_paths(SelfImprovementGrant(enabled=True), ["outside.txt"])

    def test_load_grant_reads_enabled_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            payload = {
                "enabled": True,
                "authorized_by": "user",
                "authorized_at": "2026-12-23",
                "allowed_paths": ["dsh_neuron/"],
            }
            (root / "config" / "self_improvement.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )
            grant = load_grant(root)
            self.assertTrue(grant.enabled)
            self.assertEqual(grant.allowed_paths, ("dsh_neuron/",))
            # default denied list still protects the grant and generated copies
            self.assertFalse(
                check_paths(grant, ["config/self_improvement.json"], root)["allowed"]
            )

    def test_grant_from_dict_tolerates_bad_types(self):
        grant = grant_from_dict({"enabled": True, "allowed_paths": 5})
        self.assertFalse(grant.enabled)


class SidecarSelfImprovementTest(unittest.TestCase):
    def test_sidecar_reports_grant_and_check(self):
        repo_root = find_repo_root()
        self.assertIsNotNone(repo_root)
        response = Sidecar().handle(
            {"op": "self_improvement", "paths": ["dsh_neuron/cli.py"]}
        )
        self.assertTrue(response["ok"], response)
        result = response["result"]
        self.assertIn("grant", result)
        self.assertIn("check", result)
        self.assertTrue(result["grant"]["enabled"])

    def test_sidecar_denies_grant_file(self):
        response = Sidecar().handle(
            {"op": "self_improvement", "paths": ["config/self_improvement.json"]}
        )
        self.assertTrue(response["ok"], response)
        self.assertFalse(response["result"]["check"]["allowed"])

    def test_sidecar_rejects_non_list_paths(self):
        response = Sidecar().handle({"op": "self_improvement", "paths": 3})
        self.assertFalse(response["ok"])


if __name__ == "__main__":
    unittest.main()
