"""Exercise bw-session.sh against a fake `bw` stub; the real Bitwarden CLI never runs."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills/bitwarden/scripts/bw-session.sh"
FAKE_BW = """#!/bin/sh
printf '%s\\n' "$*" >> "$HOME/bw-calls.log"
case "$1" in
  --version) echo 2026.1.0 ;;
  unlock) echo fake-session ;;
esac
"""


TEST_PATH = "/usr/bin:/bin"


class BitwardenSessionTests(unittest.TestCase):
    def setUp(self):
        if shutil.which("bw", path=TEST_PATH):
            self.skipTest("a real bw is on the test PATH; the helper would run it instead of the stub")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        password = self.home / ".config/.bw.txt"
        password.parent.mkdir()
        password.write_text("not-a-real-password\n")
        password.chmod(0o600)
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        fake = self.bin / "bw"
        fake.write_text(FAKE_BW)
        fake.chmod(0o755)

    def source(self, body, **extra_env):
        # PATH deliberately omits ~/.local/bin, like a non-interactive SSH shell on Hoster.
        env = {"HOME": str(self.home), "USER": os.environ.get("USER", ""), "PATH": TEST_PATH, **extra_env}
        script = f'set +e\nSCRIPT="{SCRIPT}"\n{body}\n'
        return subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True, check=False)

    def test_inherited_positional_arguments_are_not_a_password_file(self):
        result = self.source('wrapper() { source "$SCRIPT"; echo "session=$BW_SESSION bin=$BW_BIN"; }\n'
                             'wrapper claude --print "forwarded command"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"session=fake-session bin={self.bin}/bw", result.stdout)
        calls = (self.home / "bw-calls.log").read_text()
        self.assertIn(f"--passwordfile {self.home}/.config/.bw.txt", calls)
        self.assertNotIn("password file not found", result.stderr)

    def test_password_file_override_comes_from_the_environment(self):
        other = self.home / "other.txt"
        other.write_text("x\n")
        other.chmod(0o600)
        result = self.source('source "$SCRIPT" && echo ok', BW_PASSWORD_FILE=str(other))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"--passwordfile {other}", (self.home / "bw-calls.log").read_text())

    def test_missing_cli_names_the_probed_locations(self):
        if Path("/home/linuxbrew/.linuxbrew/bin/bw").exists():
            self.skipTest("a real linuxbrew bw exists on this host; never run it from a test")
        (self.bin / "bw").unlink()
        result = self.source('source "$SCRIPT" || echo "rc=$?"')
        self.assertIn("rc=1", result.stdout)
        self.assertIn("Bitwarden CLI not found on PATH, at ~/.local/bin/bw", result.stderr)


if __name__ == "__main__":
    unittest.main()
