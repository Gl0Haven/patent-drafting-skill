from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

import fitz


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import cnipa_access_policy  # noqa: E402
import cnipa_publication_download  # noqa: E402


class CnipaAccessPolicyTests(unittest.TestCase):
    def test_normalizes_only_cn_publication_numbers(self) -> None:
        self.assertEqual(
            cnipa_access_policy.normalize_cn_publication_number("cn 122197993-a"),
            "CN122197993A",
        )
        for value in ("EP2511824A2", "CNIPA", "https://epub.cnipa.gov.cn/", "CN1A"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    cnipa_access_policy.normalize_cn_publication_number(value)

    def test_publication_url_is_host_locked_and_rejects_credentials(self) -> None:
        valid = "http://epub.cnipa.gov.cn/patent/CN122197993A"
        self.assertEqual(cnipa_access_policy.require_publication_url(valid), valid)
        for value in (
            "https://example.com/patent/CN122197993A",
            "https://user:secret@epub.cnipa.gov.cn/patent/CN122197993A",
            "file:///tmp/patent.pdf",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    cnipa_access_policy.require_publication_url(value)

    def test_http_access_controls_are_hard_stops(self) -> None:
        for status in (401, 403, 412, 429, 503):
            reason = cnipa_access_policy.detect_access_stop(
                blocked_responses=[
                    cnipa_access_policy.BlockedResponse(
                        status=status,
                        url="https://epub.cnipa.gov.cn/error",
                    )
                ]
            )
            self.assertIn(str(status), reason or "")

    def test_visible_challenge_frequency_and_login_are_hard_stops(self) -> None:
        for body in ("请完成验证码", "访问过于频繁", "CAPTCHA", "Too Many Requests"):
            with self.subTest(body=body):
                self.assertIsNotNone(
                    cnipa_access_policy.detect_access_stop(body_text=body)
                )
        self.assertIsNotNone(
            cnipa_access_policy.detect_access_stop(
                current_url="https://epub.cnipa.gov.cn/login.do"
            )
        )
        self.assertIsNotNone(
            cnipa_access_policy.detect_access_stop(
                body_text="账号登录", has_password_form=True
            )
        )

    def test_exact_cnipa_security_protection_message_is_a_hard_stop(self) -> None:
        reason = cnipa_access_policy.detect_access_stop(
            body_text="业务访问触发安全防护规则，请刷新页面后访问业务"
        )
        self.assertIsNotNone(reason)
        self.assertIn("触发安全防护规则", reason or "")

    def test_persistent_blank_pss_result_is_terminal_but_not_called_waf(self) -> None:
        common = {
            "current_url": (
                "https://pss-system.cponline.cnipa.gov.cn/"
                "retrieveList?prevPageTit=changgui"
            ),
            "ready_state": "complete",
            "title": "",
            "body_text": "",
        }
        self.assertIsNone(
            cnipa_access_policy.detect_terminal_blank_result(
                **common,
                persisted_seconds=4.9,
            )
        )
        reason = cnipa_access_policy.detect_terminal_blank_result(
            **common,
            persisted_seconds=5.0,
        )
        self.assertIsNotNone(reason)
        self.assertIn("cause is ambiguous", reason or "")
        self.assertIn("success cannot be asserted", reason or "")
        self.assertNotIn("WAF", reason or "")

        for overrides in (
            {"title": "检索结果"},
            {"body_text": "共 1 条"},
            {"ready_state": "interactive"},
            {"current_url": "https://www.cnipa.gov.cn/"},
        ):
            with self.subTest(overrides=overrides):
                values = {**common, **overrides, "persisted_seconds": 30.0}
                self.assertIsNone(
                    cnipa_access_policy.detect_terminal_blank_result(**values)
                )

    def test_normal_page_with_login_navigation_link_is_not_false_positive(self) -> None:
        self.assertIsNone(
            cnipa_access_policy.detect_access_stop(
                current_url="https://epub.cnipa.gov.cn/",
                title="专利公布公告",
                body_text="公布公告查询  登录  帮助",
                has_password_form=False,
            )
        )

    def test_supervised_mode_allows_only_manual_auth_and_captcha(self) -> None:
        self.assertIsNone(
            cnipa_access_policy.detect_access_stop(
                current_url="https://pss-system.cponline.cnipa.gov.cn/Login",
                body_text="账号登录 请完成验证码",
                has_password_form=True,
                allow_manual_captcha=True,
                allow_manual_authentication=True,
            )
        )
        self.assertIsNotNone(
            cnipa_access_policy.detect_access_stop(
                body_text="访问过于频繁",
                allow_manual_captcha=True,
                allow_manual_authentication=True,
            )
        )

    def test_source_contains_no_stealth_or_script_forced_submit(self) -> None:
        crawler = (TOOLS_DIR / "cnipa_epub_crawler.py").read_text(encoding="utf-8")
        self.assertNotIn("AutomationControlled", crawler)
        self.assertNotIn("form.evaluate", crawler)
        self.assertNotIn("el.submit()", crawler)


class CnipaPublicationDownloadTests(unittest.TestCase):
    def test_dry_run_is_network_free_and_reports_batch_route(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = cnipa_publication_download.main(
                ["--dry-run", "CN122197993A"]
            )
        self.assertEqual(code, 0)
        self.assertIn("ipdps.cnipa.gov.cn", stdout.getvalue())
        self.assertIn('"one_document_per_run": true', stdout.getvalue())
        self.assertIn("说明书附图", stdout.getvalue())
        self.assertIn('"automatic_login_or_captcha": false', stdout.getvalue())

    def test_more_than_one_document_is_refused(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = cnipa_publication_download.main(
                [
                    "--dry-run",
                    "CN122197993A",
                    "CN122197994A",
                ]
            )
        self.assertEqual(code, 2)
        self.assertIn("exactly one", stderr.getvalue())

    def test_capture_timeout_below_supervised_floor_is_refused(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = cnipa_publication_download.main(
                ["--dry-run", "--capture-timeout-seconds", "1", "CN122197993A"]
            )
        self.assertEqual(code, 2)
        self.assertIn("between 60 and 1800", stderr.getvalue())

    def test_network_mode_requires_explicit_terms_acknowledgement(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = cnipa_publication_download.main(["CN122197993A"])
        self.assertEqual(code, 2)
        self.assertIn("--accept-cnipa-site-terms", stderr.getvalue())

    def test_manual_handoff_is_offline_and_never_claims_retrieval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "fulltext"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = cnipa_publication_download.main(
                    [
                        "--output-dir",
                        str(output_dir),
                        "--portal",
                        "pss",
                        "--manual-handoff-reason",
                        (
                            "PSS retrieveList readyState=complete，标题和正文持续为空；"
                            "未出现明确 WAF 文本；未刷新或重试。"
                        ),
                        "CN122197993A",
                    ]
                )
            self.assertEqual(code, 3)
            handoff_dir = output_dir / "_manual_handoff" / "CN122197993A"
            json_paths = list(handoff_dir.glob("*.json"))
            markdown_paths = list(handoff_dir.glob("*.md"))
            self.assertEqual(len(json_paths), 1)
            self.assertEqual(len(markdown_paths), 1)
            payload = json.loads(json_paths[0].read_text(encoding="utf-8"))
            self.assertEqual(
                payload["state"],
                cnipa_publication_download.MANUAL_HANDOFF_STATE,
            )
            self.assertFalse(payload["retrieval_success"])
            self.assertFalse(payload["fulltext_verified"])
            self.assertFalse(payload["eligible_for_writing_exemplar"])
            self.assertEqual(payload["required_components"], ["说明书正文", "说明书附图"])
            self.assertIn("--local-artifact", payload["next_command"])
            self.assertTrue(
                any("不循环刷新" in item for item in payload["safety_rules"])
            )
            self.assertIn("MANUAL_DOWNLOAD_REQUIRED", stdout.getvalue())

    def _write_pdf(self, path: Path, pages: list[str]) -> None:
        document = fitz.open()
        for text in pages:
            page = document.new_page()
            page.insert_text((72, 72), text, fontname="china-s", fontsize=10)
        document.save(path)
        document.close()

    def test_local_artifact_import_copies_and_marks_origin_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "CN122197993A.pdf"
            output_dir = root / "fulltext"
            self._write_pdf(
                source,
                [
                    "CN 122197993 A\n中华人民共和国国家知识产权局",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                    "说明书附图\n图1",
                ],
            )
            source_size = source.stat().st_size
            source_hash = cnipa_publication_download._sha256(source)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = cnipa_publication_download.main(
                    [
                        "--local-artifact",
                        str(source),
                        "--output-dir",
                        str(output_dir),
                        "CN122197993A",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(source.is_file())
            self.assertEqual(source.stat().st_size, source_size)
            self.assertEqual(cnipa_publication_download._sha256(source), source_hash)

            manifest_path = (
                output_dir
                / "CN122197993A"
                / "acquisition-manifest.json"
            )
            manifest_text = manifest_path.read_text(encoding="utf-8")
            manifest = json.loads(manifest_text)
            self.assertEqual(
                manifest["state"],
                cnipa_publication_download.STRUCTURAL_COMPLETE_STATE,
            )
            self.assertEqual(
                manifest["source"]["authority"],
                "USER_SUPPLIED_UNVERIFIED_ORIGIN",
            )
            self.assertFalse(manifest["source"]["origin_verified"])
            self.assertFalse(manifest["source"]["source_path_persisted"])
            self.assertFalse(manifest["eligible_for_writing_exemplar"])
            self.assertNotIn(str(source.resolve()), manifest_text)
            self.assertIn("USER_SUPPLIED_UNVERIFIED_ORIGIN", stdout.getvalue())

    def test_local_filename_only_identity_returns_non_success_consistently(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "CN122197993A_user_bundle.pdf"
            output_dir = root / "fulltext"
            self._write_pdf(
                source,
                [
                    "内部技术材料，无公布号",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                    "说明书附图\n图1",
                ],
            )
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = cnipa_publication_download.main(
                    [
                        "--local-artifact",
                        str(source),
                        "--output-dir",
                        str(output_dir),
                        "CN122197993A",
                    ]
                )
            payload = json.loads(stdout.getvalue())
            manifest = json.loads(
                (output_dir / "CN122197993A" / "acquisition-manifest.json").read_text(
                    encoding="utf-8"
                )
            )
        self.assertEqual(code, 4)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["state"], cnipa_publication_download.MANUAL_REVIEW_STATE)
        self.assertFalse(manifest["identity"]["confirmed"])
        self.assertEqual(manifest["missing_required_sections"], [])

    def test_pdf_inspection_reads_every_page_and_records_sections(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "CN122197993A.pdf"
            self._write_pdf(
                path,
                [
                    "CN 122197993 A\n中华人民共和国国家知识产权局",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                    "说明书附图\n图1",
                ],
            )
            result = cnipa_publication_download._inspect_pdf(path, "CN122197993A")
        self.assertEqual(result["pages"], 3)
        self.assertTrue(result["publication_number_text_match"])
        self.assertTrue(result["section_evidence"]["description"])
        self.assertTrue(result["section_evidence"]["description_drawings"])

    def test_complete_pdf_is_still_pending_visual_review_and_not_writing_ready(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            root.mkdir()
            artifact = root / "captured.part"
            self._write_pdf(
                artifact,
                [
                    "CN 122197993 A\n中华人民共和国国家知识产权局",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                    "说明书附图\n图1",
                ],
            )
            result = cnipa_publication_download._audit_artifact(
                artifact,
                "CN122197993A",
                suggested_filename="CN122197993A.pdf",
                package_root=root,
            )
        self.assertEqual(
            result["state"],
            cnipa_publication_download.STRUCTURAL_COMPLETE_STATE,
        )
        self.assertEqual(result["missing_required_sections"], [])
        self.assertFalse(result["eligible_for_writing_exemplar"])

    def test_filename_only_match_is_candidate_not_confirmed_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            root.mkdir()
            artifact = root / "captured.part"
            self._write_pdf(
                artifact,
                [
                    "内部技术材料，无公布号",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                    "说明书附图\n图1",
                ],
            )
            result = cnipa_publication_download._audit_artifact(
                artifact,
                "CN122197993A",
                suggested_filename="CN122197993A_user_bundle.pdf",
                package_root=root,
            )
        self.assertFalse(result["identity"]["confirmed"])
        self.assertTrue(result["identity"]["filename_candidate_match"])
        self.assertIsNone(result["identity"]["confirmation_basis"])
        self.assertEqual(result["missing_required_sections"], [])
        self.assertEqual(result["state"], cnipa_publication_download.MANUAL_REVIEW_STATE)
        self.assertTrue(any("文件名可被重命名" in item for item in result["warnings"]))

    def test_missing_description_drawings_is_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            root.mkdir()
            artifact = root / "captured.part"
            self._write_pdf(
                artifact,
                [
                    "CN 122197993 A\n中华人民共和国国家知识产权局",
                    "说明书\n技术领域\n背景技术\n具体实施方式",
                ],
            )
            result = cnipa_publication_download._audit_artifact(
                artifact,
                "CN122197993A",
                suggested_filename="CN122197993A.pdf",
                package_root=root,
            )
        self.assertEqual(result["state"], cnipa_publication_download.INCOMPLETE_STATE)
        self.assertEqual(result["missing_required_sections"], ["description_drawings"])

    def test_zip_xml_description_and_drawings_are_detected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            root.mkdir()
            artifact = root / "captured.part"
            with zipfile.ZipFile(artifact, "w") as bundle:
                bundle.writestr(
                    "CN122197993A/fulltext.xml",
                    "<patent><publication>CN122197993A</publication>"
                    "<description>具体实施方式</description>"
                    "<drawings><figure>图1</figure></drawings>"
                    "<claims>权利要求书</claims><abstract>说明书摘要</abstract></patent>",
                )
                bundle.writestr("CN122197993A/images/page001.png", b"not-a-real-image")
            result = cnipa_publication_download._audit_artifact(
                artifact,
                "CN122197993A",
                suggested_filename="CN122197993A.zip",
                package_root=root,
            )
        self.assertEqual(result["state"], cnipa_publication_download.STRUCTURAL_COMPLETE_STATE)
        self.assertTrue(result["detected_sections"]["description"])
        self.assertTrue(result["detected_sections"]["description_drawings"])

    def test_zip_path_traversal_is_rejected_and_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "unsafe.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../escape.txt", "no")
            with self.assertRaises(cnipa_publication_download.DownloadError):
                cnipa_publication_download._safe_extract_zip(archive, destination)
            self.assertFalse(destination.exists())

    def test_artifact_audit_honors_configured_uncompressed_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "package"
            root.mkdir()
            artifact = root / "captured.part"
            with zipfile.ZipFile(artifact, "w") as bundle:
                bundle.writestr("CN122197993A/fulltext.xml", "说明书" * 100)
            with self.assertRaisesRegex(
                cnipa_publication_download.DownloadError,
                "uncompressed size exceeds",
            ):
                cnipa_publication_download._audit_artifact(
                    artifact,
                    "CN122197993A",
                    suggested_filename="CN122197993A.zip",
                    package_root=root,
                    max_uncompressed_bytes=16,
                )
            self.assertFalse((root / "extracted").exists())


if __name__ == "__main__":
    unittest.main()
