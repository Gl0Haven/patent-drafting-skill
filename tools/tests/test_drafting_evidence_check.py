from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import drafting_evidence_check  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


class DraftingEvidenceCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.case_source = self.root / "current-case.pdf"
        self.learning_source = self.root / "learning-sample.pdf"
        self.case_source.write_bytes(b"current-case-pages")
        self.learning_source.write_bytes(b"learning-sample-pages")

        self.manifest_path = self.root / "material_manifest.json"
        self.manifest = {
            "schema_version": 5,
            "sources": [
                {
                    "source_id": "CASE-SRC",
                    "source_path": str(self.case_source),
                    "source_sha256": _sha256(self.case_source),
                    "status": "SUCCESS",
                    "pdf_analysis": {
                        "page_count": 4,
                        "visually_reviewed_page_count": 4,
                        "visual_review_complete": True,
                    },
                },
                {
                    "source_id": "LEARN-SRC",
                    "source_path": str(self.learning_source),
                    "source_sha256": _sha256(self.learning_source),
                    "status": "SUCCESS",
                    "pdf_analysis": {
                        "page_count": 6,
                        "visually_reviewed_page_count": 6,
                        "visual_review_complete": True,
                    },
                },
            ],
        }
        _write_json(self.manifest_path, self.manifest)
        self.ledger_path = self.root / "drafting_evidence_ledger.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _valid_ledger(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "case_id": "case-mixed-domain-001",
            "material_manifest": self.manifest_path.name,
            "material_manifest_sha256": _sha256(self.manifest_path),
            "current_case_source_ids": ["CASE-SRC"],
            "units": [
                {
                    "unit_id": "U-TECH-001",
                    "section": "EMBODIMENTS",
                    "content_kind": "FORMULA_RELATION",
                    "statement": "模型输出与通信信号估计量之间的关系按公式(2)确定。",
                    "support_status": "MATERIAL_EXPLICIT",
                    "disposition": "ADOPT",
                    "source_refs": [
                        {
                            "source_id": "CASE-SRC",
                            "page": 2,
                            "anchor": "公式(2)及其后对输入输出变量的说明",
                        }
                    ],
                    "confirmation_ref": None,
                    "learned_rule_ids": ["rule.logic.problem-means-effect"],
                    "gap_note": None,
                },
                {
                    "unit_id": "U-GAP-001",
                    "section": "EMBODIMENTS",
                    "content_kind": "PARAMETER",
                    "statement": "训练轮数尚未由本案材料给出。",
                    "support_status": "MISSING",
                    "disposition": "ASK_USER",
                    "source_refs": [],
                    "confirmation_ref": None,
                    "learned_rule_ids": [],
                    "gap_note": "当前材料没有给出训练轮数，须由用户确认后才能写入。",
                },
                {
                    "unit_id": "U-WRITE-001",
                    "section": "INVENTION_CONTENT",
                    "content_kind": "WRITING_MOVE",
                    "statement": "按问题、必要手段、跨域耦合与直接效果组织已有事实。",
                    "support_status": "NOT_APPLICABLE_WRITING_MOVE",
                    "disposition": "ADOPT",
                    "source_refs": [],
                    "confirmation_ref": None,
                    "learned_rule_ids": ["rule.logic.cross-domain-coupling"],
                    "gap_note": None,
                },
            ],
            "declarations": {
                "current_case_sources_separated_from_learning_samples": True,
                "learned_rules_not_used_as_technical_evidence": True,
                "missing_material_reported_without_invention": True,
                "all_adopted_technical_units_bound_to_case_evidence": True,
            },
            "audit_complete": True,
        }

    def _validate(self, ledger: dict[str, object]) -> tuple[list[str], list[str], dict[str, int]]:
        _write_json(self.ledger_path, ledger)
        return drafting_evidence_check.validate_ledger(ledger, self.ledger_path)

    def test_valid_case_evidence_and_objective_gap_pass(self) -> None:
        errors, warnings, counts = self._validate(self._valid_ledger())
        self.assertEqual([], errors)
        self.assertEqual([], warnings)
        self.assertEqual(1, counts["adopted_technical_units"])
        self.assertEqual(1, counts["reported_gaps"])
        self.assertEqual(1, counts["writing_moves"])

    def test_learning_sample_cannot_support_current_case_technical_fact(self) -> None:
        ledger = self._valid_ledger()
        unit = ledger["units"][0]  # type: ignore[index]
        unit["source_refs"][0]["source_id"] = "LEARN-SRC"  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("学习样本不得充当技术事实证据" in item for item in errors))

    def test_missing_fact_cannot_be_adopted_even_with_learned_rule(self) -> None:
        ledger = self._valid_ledger()
        unit = ledger["units"][1]  # type: ignore[index]
        unit["disposition"] = "ADOPT"  # type: ignore[index]
        unit["learned_rule_ids"] = ["rule.content.force-fit"]  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("不得 disposition=ADOPT" in item for item in errors))
        self.assertTrue(any("不得写入草稿" in item for item in errors))

    def test_user_confirmation_must_be_traceable(self) -> None:
        ledger = self._valid_ledger()
        unit = ledger["units"][0]  # type: ignore[index]
        unit["support_status"] = "USER_CONFIRMED"  # type: ignore[index]
        unit["source_refs"] = []  # type: ignore[index]
        unit["confirmation_ref"] = None  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("confirmation_ref" in item for item in errors))

        confirmed = copy.deepcopy(ledger)
        confirmed_unit = confirmed["units"][0]  # type: ignore[index]
        confirmed_unit["confirmation_ref"] = "conversation-turn-2026-07-22-01"  # type: ignore[index]
        errors, _, _ = self._validate(confirmed)
        self.assertEqual([], errors)

    def test_material_manifest_tamper_is_detected(self) -> None:
        ledger = self._valid_ledger()
        self.manifest["sources"][0]["status"] = "FAILED"  # type: ignore[index]
        _write_json(self.manifest_path, self.manifest)
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("material_manifest_sha256" in item for item in errors))
        self.assertTrue(any("接入状态不是 SUCCESS" in item for item in errors))


if __name__ == "__main__":
    unittest.main()
