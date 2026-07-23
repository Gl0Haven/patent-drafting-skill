from __future__ import annotations

import http.server
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

import fitz


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import patent_fulltext_fetch  # noqa: E402


def _pdf_bytes() -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "EP 1 234 567 A1\nABSTRACT\nDESCRIPTION\nCLAIMS")
    payload = document.tobytes()
    document.close()
    return payload


class _Handler(http.server.BaseHTTPRequestHandler):
    pdf_payload = _pdf_bytes()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/redirect.pdf":
            self.send_response(302)
            self.send_header("Location", "/valid.pdf")
            self.end_headers()
            return
        if self.path == "/fake.pdf":
            payload = b"<!doctype html><html>captcha login</html>"
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        payload = self.pdf_payload
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


class PatentFulltextFetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _fetch(self, url: str, output: Path, **overrides: object) -> dict[str, object]:
        options: dict[str, object] = {
            "timeout": 5.0,
            "max_bytes": 10 * 1024 * 1024,
            "allow_http": True,
            "allow_private": True,
            "allow_benchmark_proxy": False,
            "redirect_hosts": [],
            "overwrite": False,
        }
        options.update(overrides)
        return patent_fulltext_fetch.fetch_pdf(url, output, **options)  # type: ignore[arg-type]

    def test_valid_pdf_is_acquired_but_not_claimed_as_verified_fulltext(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "patent.pdf"
            result = self._fetch(f"{self.base_url}/valid.pdf", output)
            self.assertEqual(
                result["status"],
                "ARTIFACT_ACQUIRED_NOT_FULLTEXT_VERIFIED",
            )
            self.assertEqual(result["page_count"], 1)
            self.assertTrue(output.read_bytes().startswith(b"%PDF-"))

    def test_same_host_redirect_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "redirected.pdf"
            result = self._fetch(f"{self.base_url}/redirect.pdf", output)
            self.assertTrue(str(result["final_url"]).endswith("/valid.pdf"))
            self.assertTrue(output.is_file())

    def test_html_disguised_as_pdf_is_rejected_and_cleaned_up(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "fake.pdf"
            with self.assertRaisesRegex(patent_fulltext_fetch.FetchError, "HTML/login/CAPTCHA"):
                self._fetch(f"{self.base_url}/fake.pdf", output)
            self.assertFalse(output.exists())
            self.assertFalse(Path(str(output) + ".part").exists())

    def test_private_destination_is_refused_without_explicit_test_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "private.pdf"
            with self.assertRaisesRegex(patent_fulltext_fetch.FetchError, "non-public destination"):
                self._fetch(
                    f"{self.base_url}/valid.pdf",
                    output,
                    allow_private=False,
                )
            self.assertFalse(output.exists())

    def test_declared_oversize_response_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "oversize.pdf"
            with self.assertRaisesRegex(patent_fulltext_fetch.FetchError, "exceeds limit"):
                self._fetch(
                    f"{self.base_url}/valid.pdf",
                    output,
                    max_bytes=16,
                )
            self.assertFalse(output.exists())

    def test_redirect_allowlist_does_not_implicitly_trust_subdomains(self) -> None:
        self.assertTrue(patent_fulltext_fetch._host_allowed("example.com", {"example.com"}))
        self.assertFalse(
            patent_fulltext_fetch._host_allowed("sub.example.com", {"example.com"})
        )

    @patch("patent_fulltext_fetch.socket.getaddrinfo")
    def test_benchmark_proxy_requires_narrow_explicit_flag(self, mocked_resolve) -> None:
        mocked_resolve.return_value = [
            (2, 1, 6, "", ("198.18.0.59", 443)),
        ]
        with self.assertRaisesRegex(patent_fulltext_fetch.FetchError, "non-public"):
            patent_fulltext_fetch._resolve_public(
                "public.example",
                allow_private=False,
                allow_benchmark_proxy=False,
            )
        patent_fulltext_fetch._resolve_public(
            "public.example",
            allow_private=False,
            allow_benchmark_proxy=True,
        )

    @patch("patent_fulltext_fetch.socket.getaddrinfo")
    def test_benchmark_proxy_flag_does_not_allow_rfc1918(self, mocked_resolve) -> None:
        mocked_resolve.return_value = [
            (2, 1, 6, "", ("192.168.1.10", 443)),
        ]
        with self.assertRaisesRegex(patent_fulltext_fetch.FetchError, "non-public"):
            patent_fulltext_fetch._resolve_public(
                "public.example",
                allow_private=False,
                allow_benchmark_proxy=True,
            )


if __name__ == "__main__":
    unittest.main()
