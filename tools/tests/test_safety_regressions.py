from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import material_intake  # noqa: E402
import material_review  # noqa: E402
import mermaid_render  # noqa: E402


class MaterialIntakeSafetyTests(unittest.TestCase):
    def test_invalid_input_does_not_create_output_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = root / "missing.md"
            output = root / "should-not-exist"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                result = material_intake.main(
                    [str(missing), "--output-dir", str(output)]
                )
            self.assertEqual(result, 2)
            self.assertFalse(output.exists())

    def test_content_change_changes_source_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source.md"
            source.write_text("version A", encoding="utf-8")
            first_hash = material_intake.sha256_file(source)
            first_id = material_intake.source_id(source, first_hash)
            source.write_text("version B", encoding="utf-8")
            second_hash = material_intake.sha256_file(source)
            second_id = material_intake.source_id(source, second_hash)
            self.assertNotEqual(first_hash, second_hash)
            self.assertNotEqual(first_id, second_id)

    def test_failed_publish_restores_previous_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            materials = Path(temporary) / "materials"
            material_dir = materials / "source-id"
            staging_dir = materials / ".source-id.staging-test"
            material_dir.mkdir(parents=True)
            staging_dir.mkdir()
            (material_dir / "marker.txt").write_text("old", encoding="utf-8")
            (staging_dir / "marker.txt").write_text("new", encoding="utf-8")

            original_replace = Path.replace

            def fail_staging_publish(path: Path, target: Path) -> Path:
                if path == staging_dir:
                    raise OSError("simulated publish failure")
                return original_replace(path, target)

            with patch.object(Path, "replace", new=fail_staging_publish):
                with self.assertRaisesRegex(OSError, "simulated publish failure"):
                    material_intake.publish_material_dir(
                        staging_dir, material_dir, overwrite=True
                    )

            self.assertTrue(material_dir.is_dir())
            self.assertEqual(
                (material_dir / "marker.txt").read_text(encoding="utf-8"), "old"
            )
            self.assertTrue(staging_dir.is_dir())


class MaterialReviewSafetyTests(unittest.TestCase):
    def test_future_timestamp_is_rejected(self) -> None:
        future = datetime.now(timezone.utc) + timedelta(minutes=10)
        with self.assertRaisesRegex(material_review.ReviewError, "晚于当前时间"):
            material_review.parse_utc(future.isoformat(), "reviewed_utc")

    def test_reverse_history_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            review_file = Path(temporary) / "review.json"
            review_file.write_text("{}\n", encoding="utf-8")
            digest = hashlib.sha256(review_file.read_bytes()).hexdigest()
            now = datetime.now(timezone.utc)
            created_at = now - timedelta(hours=1)
            later = (now - timedelta(minutes=10)).isoformat(timespec="seconds")
            earlier = (now - timedelta(minutes=20)).isoformat(timespec="seconds")

            def entry(timestamp: str) -> dict[str, str]:
                return {
                    "reviewer": "regression-test",
                    "last_applied_utc": timestamp,
                    "review_file": str(review_file),
                    "review_file_sha256": digest,
                }

            manifest = {
                "review_ledger": {
                    **entry(earlier),
                    "history": [entry(later), entry(earlier)],
                }
            }
            errors: list[str] = []
            material_review.validate_ledger(manifest, created_at, errors)
            self.assertTrue(any("时间顺序倒置" in error for error in errors))

    def test_manifest_lock_rejects_concurrent_writer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "material_manifest.json"
            with material_review.manifest_lock(manifest):
                with self.assertRaisesRegex(
                    material_review.ReviewError, "另一审阅进程占用"
                ):
                    with material_review.manifest_lock(manifest):
                        self.fail("second lock must not be acquired")


class DocumentToolSafetyTests(unittest.TestCase):
    def test_mermaid_does_not_fall_back_to_npx_without_consent(self) -> None:
        with patch.object(mermaid_render, "_local_mmdc", return_value=None), patch.object(
            mermaid_render.shutil, "which", return_value=None
        ):
            with self.assertRaisesRegex(RuntimeError, "--allow-npx-download"):
                mermaid_render._find_mmdc_invocation(allow_npx_download=False)

    def test_requested_word_export_failure_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.md"
            output = root / "output.md"
            source.write_text("# Test\n\nNo diagram.\n", encoding="utf-8")
            with patch.object(
                mermaid_render,
                "render_markdown_mermaid",
                return_value=(source.read_text(encoding="utf-8"), 0, 0),
            ), patch.object(mermaid_render, "try_write_docx", return_value=False):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    result = mermaid_render.main(
                        ["-i", str(source), "-o", str(output), "--no-math"]
                    )
            self.assertEqual(result, 4)
            self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
