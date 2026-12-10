import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "papercut.py"


class PapercutCliTests(unittest.TestCase):
    def cli(self, *args, env=None):
        return subprocess.run(["python3", str(SCRIPT), *args], text=True,
                              capture_output=True, check=False, env=env)

    def add(self, record, incident="run-1", severity="low", breaking="no", minutes=2):
        return self.cli("--file", str(record), "add", "--category", "tool",
                        "--summary", "Missing helper", "--context", "unit test",
                        "--severity", severity, "--breaking", breaking,
                        "--reason", "Fallback took time", "--minutes-lost", str(minutes),
                        "--incident", incident)

    def observe(self, record, identifier, incident, minutes=2, *extra):
        return self.cli("--file", str(record), "observe", "--id", identifier,
                        "--incident", incident, "--minutes-lost", str(minutes), *extra)

    def test_e2e_capture_escalate_and_close(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            added = self.add(record)
            self.assertEqual(added.returncode, 0, added.stderr)
            identifier = added.stdout.split()[1]
            self.assertEqual(self.add(record, "other-run", "high", "yes", 30).returncode, 0)
            for n in (2, 3, 4, 5):
                observed = self.observe(record, identifier, f"run-{n}", 20)
                self.assertEqual(observed.returncode, 0, observed.stderr)
            content = record.read_text()
            self.assertIn("Severity: high (agent: low)", content)
            self.assertIn("Occurrences: 5", content)
            self.assertIn("Time lost: 82 min (observed)", content)
            self.assertIn("Escalation: 5 distinct incidents and at least 60 minutes lost", content)
            self.assertEqual(content.count("- [ ] **PC-"), 2)
            self.assertIn(identifier, self.cli("--file", str(record), "list").stdout)
            self.assertIn("unchanged", self.observe(record, identifier, "run-5", 99).stdout)
            self.assertEqual(record.read_text(), content)
            closed = self.cli("--file", str(record), "close", "--id", identifier,
                              "--resolution", "Added a fallback")
            self.assertEqual(closed.returncode, 0, closed.stderr)
            self.assertIn(f"- [x] **{identifier}**", record.read_text())
            self.assertNotIn(identifier, self.cli("--file", str(record), "list").stdout)
            self.assertNotEqual(self.observe(record, identifier, "run-6").returncode, 0)

    def test_frequency_and_critical_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            self.assertNotEqual(self.add(record, severity="critical").returncode, 0)
            self.assertFalse(record.exists())
            identifier = self.add(record, minutes=0).stdout.split()[1]
            for n in range(2, 12):
                self.assertEqual(self.observe(record, identifier, f"run-{n}", 0).returncode, 0)
            self.assertIn("Severity: medium (agent: low)", record.read_text())
            self.assertNotIn("critical", record.read_text())
            blocked = self.add(record, "blocked-1", breaking="yes", minutes=0).stdout.split()[1]
            for n in range(2, 6):
                self.assertEqual(self.observe(record, blocked, f"blocked-{n}", 0).returncode, 0)
            self.assertIn("Severity: high (agent: low)", record.read_text())

    def test_legacy_entry_first_rating_without_invented_history(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            identifier = "PC-20200101-000000-old"
            record.write_text(f"# Papercuts\n\n## Open\n\n- [ ] **{identifier}** [tool] Old issue\n  - Context: test\n\n## Closed\n")
            self.assertIn(identifier, self.cli("--file", str(record), "list").stdout)
            self.assertNotEqual(self.observe(record, identifier, "run-1").returncode, 0)
            rated = self.observe(record, identifier, "run-1", 5, "--severity", "low",
                                 "--breaking", "no", "--reason", "Fallback took time")
            self.assertEqual(rated.returncode, 0, rated.stderr)
            self.assertIn("Occurrences: 1", record.read_text())
            self.assertIn("Time lost: 5 min (observed)", record.read_text())

    def test_agent_raise_supersedes_stale_automatic_escalation(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            identifier = self.add(record).stdout.split()[1]
            for n in (2, 3):
                self.assertEqual(self.observe(record, identifier, f"run-{n}").returncode, 0)
            self.assertIn("Escalation: 3 distinct incidents", record.read_text())
            raised = self.observe(record, identifier, "run-4", 2, "--severity", "high",
                                  "--breaking", "yes", "--reason", "Workflow now blocked")
            self.assertEqual(raised.returncode, 0, raised.stderr)
            self.assertIn("Severity: high (agent: high)", record.read_text())
            self.assertNotIn("Escalation:", record.read_text())
            critical = self.observe(record, identifier, "run-5", 2, "--severity", "critical",
                                    "--reason", "Essential workflow now blocked broadly")
            self.assertEqual(critical.returncode, 0, critical.stderr)
            self.assertIn("Severity: critical (agent: critical)", record.read_text())
            self.assertNotIn("Escalation:", record.read_text())

    def test_duplicate_and_bad_input_do_not_mutate_record(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            self.assertNotEqual(self.add(record, "run/1").returncode, 0)
            self.assertFalse(record.exists())
            self.assertEqual(self.add(record).returncode, 0)
            before = record.read_text()
            identifier = before.split("**")[1]
            self.assertIn("unchanged", self.observe(record, identifier, "run-1").stdout)
            self.assertEqual(before, record.read_text())
            # One task may encounter two different issues; incident identity is per entry.
            self.assertEqual(self.add(record, "run-1").returncode, 0)
            before = record.read_text()
            self.assertNotEqual(self.observe(record, identifier, "run-2", -1).returncode, 0)
            self.assertEqual(before, record.read_text())
            self.assertEqual(self.cli("--file", str(record), "add", "--category", "tool",
                                      "--summary", "Authorization: Bearer 9f8e7d6c5b4a3210ffee leaked",
                                      "--context", "test", "--severity", "low", "--breaking", "no",
                                      "--reason", "unsafe", "--minutes-lost", "0",
                                      "--incident", "run-2").returncode, 2)
            self.assertEqual(before, record.read_text())

    def test_secret_shaped_values_rejected_without_echoing_them(self):
        secrets = {
            "Authorization: Bearer 9f8e7d6c5b4a3210ffee": "authorization header value",
            "Authorization: Basic dXNlcjpwYXNz": "authorization header value",
            "retry with password=hunter2xyz": "credential assignment",
            "Cookie: sid=abc123def": "credential assignment",
            '"client_secret":"xyz987abc"': "credential assignment",
            "sent Bearer 9f8e7d6c5b4a3210ffee upstream": "bearer token",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl": "JSON web token",
            "key AKIAIOSFODNN7EXAMPLE in a log": "known token prefix",
            "ghp_" + "a1" * 18: "known token prefix",
            "clone https://user:pass@example.invalid/repo": "credentials in a URL",
            # Shapes the first narrowing let through.
            "password:hunter2abc": "credential assignment",
            "token:abc123def456ghi789": "credential assignment",
            "password=$ecretP4ss": "credential assignment",
            "password=*hunter2": "credential assignment",
            "password=<x>hunter2real": "credential assignment",
            "secret wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY": "high-entropy value after a credential name",
            "run with --password hunter2xyz": "credential flag",
            "Bearer abcdefghijklmnopqrstuvwxyz": "bearer token",
            "pwd=hunter2xyz": "credential assignment",
            "pass=letmein99": "credential assignment",
            "Cookie: PHPSESSID=8f14e45fceea167a5a36dedd4bea2543": "credential assignment",
            "sid=s3cr3tvalue": "credential assignment",
            "sk_test_" + "a1" * 12: "known token prefix",
            "npm_" + "b2" * 18: "known token prefix",
            "AIza" + "c3" * 18: "known token prefix",
        }
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            for text, kind in secrets.items():
                with self.subTest(text=text[:24]):
                    result = self.cli("--file", str(record), "add", "--category", "tool",
                                      "--summary", "Helper failed", "--context", "test",
                                      "--evidence", text, "--severity", "low", "--breaking", "no",
                                      "--reason", "unit test", "--minutes-lost", "0", "--incident", "run-1")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(f"--evidence contains a secret-shaped value ({kind})", result.stderr)
                    self.assertNotIn(text.rsplit(" ", 1)[-1][-8:], result.stderr)
            self.assertFalse(record.exists())

    def test_security_vocabulary_and_redacted_values_are_accepted(self):
        prose = (
            "reviewed the authorization checks on the password reset flow",
            "no secret value present; the bearer scheme and api key rotation docs were read",
            "Authorization header leaked in a cookie jar of secret-shaped values",
            "Authorization: Bearer [REDACTED] and password=[REDACTED] and Cookie: sid=<redacted>",
            "password file not found: <cmd>",
            "api_key=${API_KEY} and password=*** and bypass=true; tests passed=12",
            "bw unlock --passwordfile ~/.config/.bw.txt failed",
            "session bunny-cloudinary-d08-uwjs-20261125T0413Z stalled",
        )
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            for n, text in enumerate(prose):
                with self.subTest(text=text[:24]):
                    result = self.cli("--file", str(record), "add", "--category", "tool",
                                      "--summary", text, "--context", "security wording test",
                                      "--evidence", text, "--severity", "low", "--breaking", "no",
                                      "--reason", text, "--minutes-lost", "0",
                                      "--incident", f"hunter-password-reset:run-{n}")
                    self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(record.read_text().count("- [ ] **PC-"), len(prose))

    def test_leftover_lock_file_does_not_block_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            Path(directory, "PAPERCUTS.md.lock").write_text("")  # left behind by an earlier writer
            result = subprocess.run(["python3", str(SCRIPT), "--file", str(record), "add", "--category", "tool",
                                     "--summary", "Missing helper", "--context", "unit test",
                                     "--severity", "low", "--breaking", "no", "--reason", "Fallback took time",
                                     "--minutes-lost", "1", "--incident", "run-1"],
                                    text=True, capture_output=True, check=False, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)


    def test_shared_default_concurrent_observations_and_empty_file(self):
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ | {"HOME": directory, "PAPERCUTS_SOURCE": "hoster"}
            result = self.cli("add", "--category", "tool", "--summary", "Missing helper",
                              "--context", "shared test", "--severity", "low", "--breaking", "no",
                              "--reason", "fallback took time", "--minutes-lost", "1",
                              "--incident", "run-1", env=env)
            record = Path(directory) / "Shared" / "PAPERCUTS.md"
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Source: hoster", record.read_text())
            identifier = result.stdout.split()[1]
            with ThreadPoolExecutor(max_workers=12) as executor:
                results = list(executor.map(lambda n: self.observe(record, identifier, f"run-{n}", 1), range(2, 22)))
            self.assertTrue(all(r.returncode == 0 for r in results), [r.stderr for r in results])
            self.assertIn("Occurrences: 21", record.read_text())
            self.assertIn("Time lost: 21 min (observed)", record.read_text())
            empty = Path(directory) / "empty.md"
            empty.write_text("# Papercuts\n\n## Open\n\n## Closed\n")
            self.assertIn("no open papercuts", self.cli("--file", str(empty), "list").stdout)

ENTRY_A_OPEN = """- [ ] **PC-20261101-000000-aaaaaaaa** [tool] Shared issue
  - Context: test
  - Severity: low (agent: low)
  - Breaking: no
  - Severity reason: fallback took time
  - Occurrences: 2
  - Time lost: 3 min (observed)
  - Occurrence: run-1 @ 2026-11-01T00:00:00Z (+1 min)
  - Occurrence: run-2 @ 2026-11-02T00:00:00Z (+2 min)"""


def record_text(open_entries=(), closed_entries=()):
    def body(items):
        return "".join(item + "\n\n" for item in items)
    return "# Papercuts\n\n## Open\n\n" + body(open_entries) + "## Closed\n\n" + body(closed_entries)


class PapercutMergeTests(unittest.TestCase):
    def merge(self, record, *args):
        return subprocess.run(["python3", str(SCRIPT), "--file", str(record), "merge", *args],
                              text=True, capture_output=True, check=False)

    def test_merge_folds_conflict_copies_entry_by_entry(self):
        only_record = "- [ ] **PC-20261101-000000-bbbbbbbb** [docs] Only in the record\n  - Context: test"
        only_copy = "- [ ] **PC-20261101-000000-cccccccc** [docs] Only in the copy\n  - Context: test"
        closed_in_copy = ("- [x] **PC-20261101-000000-dddddddd** [tool] Closed on the other host\n"
                          "  - Context: test\n  - Resolution: fixed elsewhere")
        open_here = "- [ ] **PC-20261101-000000-dddddddd** [tool] Closed on the other host\n  - Context: test"
        copy_a = ENTRY_A_OPEN.replace(
            "  - Occurrence: run-1", "  - Note (2026-11-03): progress on the other host\n  - Occurrence: run-1"
        ) + "\n  - Occurrence: run-3 @ 2026-11-03T00:00:00Z (+5 min)"
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            record.write_text(record_text([ENTRY_A_OPEN, only_record, open_here]))
            copy = Path(directory) / "PAPERCUTS.sync-conflict-20261124-143519-ABCDEFG.md"
            copy.write_text(record_text([copy_a, only_copy], [closed_in_copy]))
            before, copy_before = record.read_text(), copy.read_text()

            dry = self.merge(record)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("dry run: 3 change(s)", dry.stdout)
            self.assertEqual(record.read_text(), before)

            applied = self.merge(record, "--apply")
            self.assertEqual(applied.returncode, 0, applied.stderr)
            merged = record.read_text()
            open_part, closed_part = merged.split("## Closed", 1)
            for identifier in ("aaaaaaaa", "bbbbbbbb", "cccccccc"):
                self.assertIn(f"- [ ] **PC-20261101-000000-{identifier}**", open_part)
            self.assertNotIn("dddddddd", open_part)
            self.assertIn("- [x] **PC-20261101-000000-dddddddd**", closed_part)
            self.assertIn("Resolution: fixed elsewhere", closed_part)
            self.assertEqual(merged.count("Occurrence: run-1 @"), 1)
            self.assertEqual(merged.count("Occurrence: run-3 @"), 1)
            self.assertIn("Occurrences: 3", merged)
            self.assertIn("Time lost: 8 min (observed)", merged)
            self.assertIn("Severity: medium (agent: low)", merged)
            self.assertIn("Escalation: 3 distinct incidents", merged)
            self.assertIn("Note (2026-11-03): progress on the other host", merged)
            self.assertEqual(copy.read_text(), copy_before)
            again = self.merge(record, "--apply")
            self.assertIn("nothing to merge", again.stdout)
            self.assertEqual(record.read_text(), merged)

    def test_closed_record_entry_keeps_occurrences_from_open_copy(self):
        closed = ENTRY_A_OPEN.replace("- [ ]", "- [x]", 1) + "\n  - Resolution: fixed here"
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            record.write_text(record_text([], [closed]))
            copy = Path(directory) / "elsewhere.md"
            copy.write_text(record_text([ENTRY_A_OPEN + "\n  - Occurrence: run-9 @ 2026-11-09T00:00:00Z (+4 min)"]))
            self.assertEqual(self.merge(record, str(copy), "--apply").returncode, 0)
            merged = record.read_text()
            self.assertNotIn("- [ ] **PC-20261101-000000-aaaaaaaa**", merged)
            self.assertIn("Resolution: fixed here", merged)
            self.assertIn("Occurrence: run-9 @", merged)
            self.assertIn("Occurrences: 3", merged)

    def merged_with(self, record_entries, copy_entries):
        """Write a record and one conflict copy, dry-run then apply; return (dry, merged text)."""
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        record = Path(directory) / "PAPERCUTS.md"
        record.write_text(record_text(*record_entries))
        copy = Path(directory) / "PAPERCUTS.sync-conflict-20261124-183638-ABCDEFG.md"
        copy.write_text(record_text(*copy_entries))
        dry = self.merge(record)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertNotIn("nothing to merge", dry.stdout)
        applied = self.merge(record, "--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertNotIn("delete them", applied.stdout)
        again = self.merge(record)
        self.assertIn("nothing to merge", again.stdout)
        return dry, record.read_text()

    def test_two_differing_lines_with_one_name_are_both_kept(self):
        mine = ENTRY_A_OPEN + "\n  - Triage: owner is BBH"
        theirs = ENTRY_A_OPEN + "\n  - Triage: owner is general-skills"
        _dry, merged = self.merged_with(([mine],), ([theirs],))
        self.assertIn("  - Triage: owner is BBH", merged)
        self.assertIn("  - Triage: owner is general-skills", merged)

    def test_differing_resolutions_of_a_closed_entry_are_both_kept(self):
        closed = ENTRY_A_OPEN.replace("- [ ]", "- [x]", 1)
        _dry, merged = self.merged_with(([], [closed + "\n  - Resolution: closed by the sweep"]),
                                        ([], [closed + "\n  - Resolution: fixed in BBH 42992b9e"]))
        self.assertIn("Resolution: closed by the sweep", merged)
        self.assertIn("Resolution: fixed in BBH 42992b9e", merged)

    def test_closing_from_the_copy_keeps_the_record_lines(self):
        mine = ENTRY_A_OPEN + "\n  - Progress: patch drafted on Ghost"
        theirs = (ENTRY_A_OPEN.replace("- [ ]", "- [x]", 1)
                  + "\n  - Progress: reproduced on Hoster\n  - Resolution: fixed elsewhere")
        dry, merged = self.merged_with(([mine],), ([], [theirs]))
        self.assertIn("closed in the copy", dry.stdout)
        open_part, closed_part = merged.split("## Closed", 1)
        self.assertNotIn("aaaaaaaa", open_part)
        for line in ("Progress: patch drafted on Ghost", "Progress: reproduced on Hoster",
                     "Resolution: fixed elsewhere"):
            self.assertIn(line, closed_part)

    def test_an_edited_summary_is_kept(self):
        theirs = ENTRY_A_OPEN.replace("Shared issue", "Shared issue, now also on Ghost", 1)
        _dry, merged = self.merged_with(([ENTRY_A_OPEN],), ([theirs],))
        self.assertIn("**PC-20261101-000000-aaaaaaaa** [tool] Shared issue\n", merged)
        self.assertIn("  - Summary (other copy): [tool] Shared issue, now also on Ghost", merged)

    def test_unmerged_names_every_line_a_merge_would_lose(self):
        spec = importlib.util.spec_from_file_location("papercut", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source = (ENTRY_A_OPEN.replace("Shared issue", "Edited", 1)
                  + "\n  - Resolution: kept only here\n  - Severity reason: other reason")
        merged = ENTRY_A_OPEN.replace("Occurrences: 2", "Occurrences: 9", 1)  # recomputed fields may differ
        self.assertEqual(module.unmerged(merged, source), ["summary", "Resolution", "Severity reason"])
        folded, _notes = module.fold_entry(ENTRY_A_OPEN, source)
        self.assertEqual(module.unmerged(folded, source), [])
        self.assertEqual(module.unmerged(folded, ENTRY_A_OPEN), [])

    def test_merge_without_copies_is_a_no_op(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            record.write_text(record_text([ENTRY_A_OPEN]))
            result = self.merge(record, "--apply")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no sync-conflict copies", result.stdout)

    def test_open_entry_span_stops_at_a_misplaced_closed_entry(self):
        stray = "- [x] **PC-20261101-000000-eeeeeeee** [tool] Closed but left in Open\n  - Resolution: done"
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "PAPERCUTS.md"
            record.write_text(record_text([ENTRY_A_OPEN, stray]))
            closed = subprocess.run(["python3", str(SCRIPT), "--file", str(record), "close",
                                     "--id", "PC-20261101-000000-aaaaaaaa", "--resolution", "fixed"],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(closed.returncode, 0, closed.stderr)
            self.assertIn(stray, record.read_text().split("## Closed", 1)[0])


if __name__ == "__main__":
    unittest.main()
