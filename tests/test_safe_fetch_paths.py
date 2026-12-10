from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "safe-fetch" / "scripts" / "safe_fetch.py"


def load_module():
    spec = importlib.util.spec_from_file_location("safe_fetch", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SafeFetchPathTests(unittest.TestCase):
    def test_quarantine_override_is_an_exact_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            expected = Path(temporary) / "quarantine"
            with patch.dict(os.environ, {"SAFE_FETCH_QUARANTINE": str(expected)}, clear=False):
                module = load_module()

            self.assertEqual(module.DEFAULT_QUARANTINE, expected)


class SafeFetchContentTypeTests(unittest.TestCase):
    SOURCE = (
        "package main\n\n// Renders <script> tags only when a<b and b > c.\n"
        + "func less(a, b int) bool { return a<b }\n" * 200
    )

    def test_plain_text_mentioning_markup_is_not_stripped_as_html(self):
        module = load_module()
        for content_type in ("text/plain; charset=utf-8", "application/octet-stream", ""):
            with self.subTest(content_type=content_type):
                text, notes = module.canonicalize(self.SOURCE.encode(), content_type)
                self.assertEqual(notes, ["plain_text"])
                self.assertIn("return a<b", text)
                self.assertGreater(len(text), 0.9 * len(self.SOURCE))

    def test_local_source_file_keeps_its_text(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "render.go"
            source.write_text(self.SOURCE, encoding="utf-8")
            args = module.parse_args([str(source), "--docker", "never", "--quarantine", str(Path(temporary) / "q")])
            doc = module.build_document(args)
        self.assertEqual(doc["canonicalization"], ["plain_text"])
        self.assertGreater(len(doc["content"]), 0.9 * len(self.SOURCE))

    def test_html_is_still_reduced_to_inert_text(self):
        module = load_module()
        page = "<!DOCTYPE html><html><body><p>Hello</p><script>steal()</script></body></html>"
        for content_type in ("text/html; charset=utf-8", "application/xhtml+xml", "application/octet-stream"):
            with self.subTest(content_type=content_type):
                text, notes = module.canonicalize(page.encode(), content_type)
                self.assertEqual(notes[0], "html_to_inert_text")
                self.assertEqual(text, "Hello")

    def test_untyped_markup_with_scripts_is_still_sanitized(self):
        module = load_module()
        pages = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0//EN">'
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Hi</p><script>steal()</script></body></html>',
            '<meta charset="utf-8"><p>Hi</p><script>steal()</script>',
            '<style>p { color: red }</style><p>Hi</p><script>steal()</script>',
            '<div>Hi</div><script>steal()</script>',
            '<svg><script>steal()</script></svg><p>Hi</p>',
        )
        for page in pages:
            with self.subTest(page=page[:24]):
                text, notes = module.canonicalize(page.encode(), "application/octet-stream")
                self.assertEqual(notes[0], "html_to_inert_text")
                self.assertNotIn("steal", text)
                self.assertIn("Hi", text)

    def test_loader_only_page_is_flagged_as_js_rendered(self):
        module = load_module()
        shell = '<html><head><title>Help</title></head><body><div id="app">Loading application...</div>'
        shell += '<script src="/app.js"></script></body></html>'
        _text, notes = module.canonicalize(shell.encode(), "text/html")
        self.assertEqual(notes, ["html_to_inert_text", "likely_js_rendered"])


class SafeFetchSelectionTests(unittest.TestCase):
    def test_line_range_and_grep_select_numbered_sanitized_lines(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "big.c"
            source.write_text("".join(f"line {n}\n" for n in range(1, 101))
                              + "api_key = 'abcdefghijklmnopqrstuvwxyz123456'\n", encoding="utf-8")
            base = [str(source), "--docker", "never", "--quarantine", str(Path(temporary) / "q")]
            ranged = module.build_document(module.parse_args(base + ["--lines", "10:12"]))
            self.assertEqual(ranged["content"], "10: line 10\n11: line 11\n12: line 12")
            self.assertEqual(ranged["selection"], {"total_lines": 101, "lines": "10:12"})
            grepped = module.build_document(module.parse_args(base + ["--grep", r"line 5\b|redacted", "--context", "1"]))
            self.assertEqual(grepped["selection"]["match_lines"], [5, 101])
            self.assertEqual(grepped["content"].split("\n")[:4], ["4- line 4", "5: line 5", "6- line 6", "--"])
            self.assertIn("101: [REDACTED:secret_like_assignment]", grepped["content"])
            self.assertNotIn("abcdefghijklmnop", grepped["content"])


class SafeFetchPostTests(unittest.TestCase):
    PUBLIC = [(2, 1, 6, "", ("34.149.170.66", 443))]

    def build(self, module, url, temporary, *extra):
        body = Path(temporary) / "query.json"
        body.write_text('{"package": {"name": "jinja2", "ecosystem": "PyPI"}}', encoding="utf-8")
        args = module.parse_args([url, "--data-file", str(body), "--quarantine", str(Path(temporary) / "q"), *extra])
        return module.build_document(args)

    def test_post_refuses_loopback_lan_and_unlisted_hosts(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary:
            for url in ("http://127.0.0.1:8080/v1/query", "https://10.0.0.10/v1/query",
                        "https://target.example/api", "http://api.osv.dev/v1/query",
                        "https://api.osv.dev:8443/v1/query", "https://user:pw@api.osv.dev/v1/query"):
                with self.subTest(url=url), patch.object(module, "fetch_with_docker") as docker, \
                        patch.object(module, "fetch_with_urllib") as host:
                    with self.assertRaises(ValueError):
                        self.build(module, url, temporary)
                    docker.assert_not_called()
                    host.assert_not_called()

    def test_post_refuses_an_allowlisted_name_that_resolves_privately(self):
        module = load_module()
        private = [(2, 1, 6, "", ("10.0.0.5", 443))]
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module.socket, "getaddrinfo", return_value=private), \
                patch.object(module, "fetch_with_docker") as docker:
            with self.assertRaisesRegex(ValueError, "non-public address"):
                self.build(module, "https://api.osv.dev/v1/query", temporary)
            docker.assert_not_called()

    def test_post_never_falls_back_to_the_host(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module.socket, "getaddrinfo", return_value=self.PUBLIC), \
                patch.object(module, "docker_available", return_value=True), \
                patch.object(module, "fetch_with_docker", side_effect=RuntimeError("docker failed")), \
                patch.object(module, "fetch_with_urllib") as host:
            with self.assertRaisesRegex(RuntimeError, "docker failed"):
                self.build(module, "https://api.osv.dev/v1/query", temporary)
            with self.assertRaisesRegex(ValueError, "never falls back"):
                self.build(module, "https://api.osv.dev/v1/query", temporary, "--docker", "never")
            host.assert_not_called()

    def test_allowlisted_post_goes_through_docker_with_the_quarantined_body(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(module.socket, "getaddrinfo", return_value=self.PUBLIC), \
                patch.object(module, "docker_available", return_value=True):
            completed = module.subprocess.CompletedProcess([], 0, stdout="application/json\n200\nu\n", stderr="")

            def run(command, **_kwargs):
                if command[:2] == ["docker", "run"]:
                    out = Path(command[command.index("-v") + 1].split(":", 1)[0])
                    (out / "raw.bin").write_bytes(b'{"vulns": []}')
                return completed

            with patch.object(module.subprocess, "run", side_effect=run) as runner:
                doc = self.build(module, "https://api.osv.dev/v1/query", temporary)
            command = runner.call_args_list[0].args[0]
            self.assertTrue((Path(doc["artifact_dir"]) / "request.bin").is_file())
        self.assertEqual(doc["method"], "POST")
        self.assertEqual(doc["content"], '{"vulns": []}')
        self.assertIn("@/out/request.bin", command)
        self.assertEqual(command[command.index("-H") + 1], "Content-Type: application/json")
        self.assertNotIn("--location", command)
        self.assertNotIn("-fsSL", command)

    def test_data_file_rejects_local_sources(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as temporary:
            body = Path(temporary) / "q.json"
            body.write_text("{}", encoding="utf-8")
            args = module.parse_args([str(body), "--docker", "never", "--data-file", str(body),
                                      "--quarantine", str(Path(temporary) / "q")])
            with self.assertRaises(ValueError):
                module.build_document(args)


if __name__ == "__main__":
    unittest.main()
