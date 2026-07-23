import json
import tempfile
import unittest
from pathlib import Path

import fitz

from tools.golden_case_runner import (
    inspect_pdf,
    run_suite,
    validate_catalog,
    validate_review,
)


def make_pdf(path: Path, pages: int, marker: str) -> None:
    document = fitz.open()
    for index in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 72), f"page {index + 1} {marker}")
    document.save(path)
    document.close()


class GoldenCaseRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.pdf = self.root / "sample.pdf"
        make_pdf(self.pdf, 4, "specific embodiment")
        from tools.golden_case_runner import sha256_file

        self.case = {
            "case_id": "sample",
            "title": "sample",
            "domains": ["device"],
            "learning_role": "test",
            "input": {
                "preferred_filename": "sample.pdf",
                "sha256": sha256_file(self.pdf),
                "bytes": self.pdf.stat().st_size,
                "page_count": 4,
                "encrypted": False,
                "page_size_points": [595, 842],
                "minimum_text_characters": 20,
            },
            "sections": {
                "cover_and_abstract": [1, 1],
                "claims": [2, 2],
                "description": [3, 3],
                "description_drawings": [4, 4],
            },
            "text_marker_checks": [
                {"marker": "specific embodiment", "allowed_pages": [3, 3]}
            ],
            "review_file": "golden_reviews/sample.json",
        }
        self.review = {
            "schema_version": 1,
            "case_id": "sample",
            "source_sha256": self.case["input"]["sha256"],
            "review_status": "MODEL_VISUAL_AND_TEXT_REVIEWED",
            "human_approved": False,
            "review_scope": {
                "description_pages": [3, 3],
                "description_drawing_pages": [4, 4],
                "all_scoped_pages_visually_checked": True,
                "text_layer_cross_checked": True,
            },
            "quality_dimensions": {
                "writing_style": ["overview then detail"],
                "writing_content": ["structure relation action effect"],
                "writing_requirements": ["trace every relation"],
                "writing_logic": ["input process output closure"],
            },
            "regression_assertions": [
                {"id": f"a{i}", "assertion": "a sufficiently detailed assertion"}
                for i in range(4)
            ],
            "transfer_boundary": {
                "transferable": ["abstract structure"],
                "forbidden": ["case facts"],
            },
        }

    def tearDown(self):
        self.tempdir.cleanup()

    def test_pdf_identity_and_markers_pass(self):
        result = inspect_pdf(self.pdf, self.case)
        self.assertEqual(result["status"], "PASS")
        self.assertGreater(result["text_characters"], 20)

    def test_changed_pdf_fails_frozen_hash(self):
        changed = self.root / "changed.pdf"
        make_pdf(changed, 4, "specific embodiment changed")
        result = inspect_pdf(changed, self.case)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("SHA-256" in error for error in result["errors"]))

    def test_review_distinguishes_model_review_from_human_approval(self):
        self.assertEqual(
            validate_review(
                self.review, self.case, require_human_approved=False
            ),
            [],
        )
        errors = validate_review(
            self.review, self.case, require_human_approved=True
        )
        self.assertTrue(any("人工" in error for error in errors))

    def test_review_rejects_absolute_path_leakage(self):
        review = json.loads(json.dumps(self.review))
        review["known_limitations"] = [r"read C:\private\case.pdf"]
        errors = validate_review(
            review, self.case, require_human_approved=False
        )
        self.assertTrue(any("绝对 Windows 路径" in error for error in errors))

    def test_catalog_rejects_page_gap(self):
        case = json.loads(json.dumps(self.case))
        case["sections"]["description_drawings"] = [3, 4]
        catalog = {"schema_version": 1, "cases": [case]}
        review_dir = self.root / "golden_reviews"
        review_dir.mkdir()
        (review_dir / "sample.json").write_text("{}", encoding="utf-8")
        errors = validate_catalog(catalog, self.root)
        self.assertTrue(any("无重叠" in error for error in errors))

    def test_suite_report_never_contains_absolute_input_path(self):
        review_dir = self.root / "golden_reviews"
        review_dir.mkdir()
        (review_dir / "sample.json").write_text(
            json.dumps(self.review), encoding="utf-8"
        )
        catalog_path = self.root / "golden_cases.json"
        catalog = {"schema_version": 1, "cases": [self.case]}
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        report = run_suite(
            catalog_path,
            catalog,
            {"sample": self.pdf},
            require_human_approved=False,
        )
        self.assertEqual(report["status"], "PASS")
        self.assertNotIn(str(self.root), json.dumps(report))


if __name__ == "__main__":
    unittest.main()
