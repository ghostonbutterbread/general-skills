from __future__ import annotations

import base64
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "hoster-ssh" / "scripts" / "hoster_user_unit.py"


def load_module():
    spec = importlib.util.spec_from_file_location("hoster_user_unit", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HosterUserUnitTests(unittest.TestCase):
    def test_identity_config_is_generated_with_a_portable_home_relative_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "general-skills.toml"
            with patch.dict(os.environ, {"GENERAL_SKILLS_CONFIG": str(config)}, clear=False):
                module = load_module()
                identity_file = module.configured_identity_file()

            self.assertEqual(identity_file, Path.home() / ".ssh" / "hoster")
            self.assertTrue(config.is_file())
            self.assertIn('identity_file = "~/.ssh/hoster"', config.read_text())

    def test_fallback_host_comes_only_from_config_or_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "general-skills.toml"
            env = {"GENERAL_SKILLS_CONFIG": str(config)}
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("HOSTER_FALLBACK_HOST", None)
                module = load_module()
                self.assertEqual(module.configured_fallback_host(), "")
                self.assertIn('fallback_host = ""', config.read_text())
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    module.main(["--print-fallback-host"])
            with patch.dict(os.environ, {**env, "HOSTER_FALLBACK_HOST": "someone@fallback.invalid"}, clear=False), \
                    patch("builtins.print") as printed:
                self.assertEqual(module.main(["--print-fallback-host"]), 0)
                printed.assert_called_once_with("someone@fallback.invalid")
            config.write_text('[hoster]\nfallback_host = "someone@configured.invalid"\n')
            with patch.dict(os.environ, env, clear=False), patch.object(module, "run", return_value=0) as run:
                os.environ.pop("HOSTER_FALLBACK_HOST", None)
                self.assertEqual(module.main(["--fallback", "--unit", "hoster-demo-1", "--", "true"]), 0)
            self.assertEqual(run.call_args.args[0].host, "someone@configured.invalid")

    def test_dispatch_still_requires_a_unit(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch.dict(os.environ, {"GENERAL_SKILLS_CONFIG": str(Path(temporary) / "c.toml")}, clear=False):
            module = load_module()
            with self.assertRaises(SystemExit), patch("sys.stderr"):
                module.main(["--", "true"])

    def test_skill_text_carries_no_private_network_identifiers(self):
        skill = (ROOT / "skills" / "hoster-ssh" / "SKILL.md").read_text()
        self.assertNotIn(".ts.net", skill)
        self.assertNotRegex(skill, r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+\b")  # CGNAT/tailnet range

    def test_build_run_invocation_uses_a_bounded_user_systemd_service_and_preserves_command_argv(self):
        module = load_module()

        invocation = module.build_run_invocation(
            host="ryushe@hoster",
            identity_file="/home/ryushe/.ssh/hoster",
            unit="hoster-chromium-run-123",
            memory_high="2G",
            memory_max="3G",
            cpu_weight=100,
            command=["/bin/bash", "-lc", "cd /tmp/demo && python3 chromium_test.py demo smoke --json"],
        )

        self.assertEqual(
            invocation[:8],
            [
                "ssh",
                "-i",
                "/home/ryushe/.ssh/hoster",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
            ],
        )
        self.assertIn("systemd-run", invocation[-1])
        self.assertIn("--user", invocation[-1])
        self.assertNotIn("--scope", invocation[-1])
        self.assertIn("systemctl", invocation[-1])
        self.assertIn("MemoryHigh", invocation[-1])
        self.assertIn("MemoryMax", invocation[-1])
        self.assertNotIn("tmux", invocation[-1])
        self.assertNotIn("nohup", invocation[-1])

        encoded = invocation[-1].split("HOSTER_UNIT_PAYLOAD=", 1)[1].split(" ", 1)[0].strip("'")
        payload = json.loads(base64.b64decode(encoded))
        self.assertEqual(payload["unit"], "hoster-chromium-run-123")
        self.assertEqual(
            payload["command"],
            ["/bin/bash", "-lc", "cd /tmp/demo && python3 chromium_test.py demo smoke --json"],
        )

    def test_invalid_unit_name_is_rejected_before_any_ssh_command_is_built(self):
        module = load_module()

        with self.assertRaisesRegex(ValueError, "unit"):
            module.build_run_invocation(
                host="ryushe@hoster",
                identity_file="/home/ryushe/.ssh/hoster",
                unit="hoster bad; rm -rf /",
                memory_high="2G",
                memory_max="3G",
                cpu_weight=100,
                command=["true"],
            )


if __name__ == "__main__":
    unittest.main()
