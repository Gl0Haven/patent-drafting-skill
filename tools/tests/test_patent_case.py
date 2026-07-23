import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tools.legal_baseline import verify_snapshot
from tools.patent_case import (
    CaseError,
    MANIFEST_NAME,
    approve_one,
    attach_path,
    full_artifacts,
    learning_only_artifacts,
    load_case,
    package_case,
    refresh_case,
    save_case,
    set_applicability,
    topological_order,
    validate_artifact,
    verify_one,
)
from tools.tests.test_legal_baseline import (
    manifest as legal_manifest_fixture,
    snapshot as legal_snapshot_fixture,
)


class PatentCaseTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name) / "case"
        self.root.mkdir()
        self.manifest = {
            "schema_version": 1,
            "case_id": "golden-learning",
            "mode": "learning-only",
            "owner": "tester",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "artifacts": learning_only_artifacts(),
        }
        save_case(self.root, self.manifest)

    def tearDown(self):
        self.tempdir.cleanup()

    def _write(self, relative: str, content: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _pass_learning_chain(self):
        self._write("inputs/learning_samples/sample.txt", "reference pages")
        self._write("evidence/material_manifest.json", '{"files": ["sample.txt"]}')
        self._write("evidence/material_review_pass.json", '{"status": "PASS"}')
        self._write(
            "evidence/specification_learning_pass.json",
            '{"status": "PASS"}',
        )
        self._write("audit/learning_audit.json", '{"status": "PASS"}')

        passed, _ = verify_one(
            self.root, self.manifest, "learning_materials", "unit-test"
        )
        self.assertTrue(passed)
        passed, _ = verify_one(
            self.root, self.manifest, "material_manifest", "unit-test"
        )
        self.assertTrue(passed)
        passed, _ = verify_one(
            self.root, self.manifest, "material_review", "unit-test"
        )
        self.assertTrue(passed)
        set_applicability(
            self.root,
            self.manifest,
            "formula_chain",
            "not-applicable",
            "reviewer",
            "样本没有数学公式或更新关系。",
        )
        passed, _ = verify_one(
            self.root, self.manifest, "specification_learning", "unit-test"
        )
        self.assertTrue(passed)
        passed, _ = verify_one(
            self.root, self.manifest, "learning_audit", "unit-test"
        )
        self.assertTrue(passed)

    def test_full_downstream_staleness_propagates_after_upstream_change(self):
        self._pass_learning_chain()
        self._write(
            "evidence/material_manifest.json",
            '{"files": ["sample.txt"], "revision": 2}',
        )

        self.assertTrue(refresh_case(self.root, self.manifest))
        artifacts = self.manifest["artifacts"]
        self.assertEqual(
            artifacts["material_manifest"]["status"], "PRESENT_UNVERIFIED"
        )
        self.assertEqual(artifacts["material_review"]["status"], "STALE")
        self.assertEqual(artifacts["specification_learning"]["status"], "STALE")
        self.assertEqual(artifacts["learning_audit"]["status"], "STALE")
        self.assertEqual(artifacts["formula_chain"]["status"], "NOT_APPLICABLE")

    def test_package_requires_all_gates_and_excludes_raw_inputs_by_default(self):
        with self.assertRaises(CaseError):
            package_case(
                self.root,
                self.manifest,
                None,
                include_inputs=False,
                replace=False,
            )

        self._pass_learning_chain()
        package = package_case(
            self.root,
            self.manifest,
            None,
            include_inputs=False,
            replace=False,
        )
        with zipfile.ZipFile(package) as archive:
            members = set(archive.namelist())
        self.assertIn(MANIFEST_NAME, members)
        self.assertIn("audit/learning_audit.json", members)
        self.assertFalse(
            any(member.startswith("inputs/learning_samples") for member in members)
        )

    def test_optional_artifact_restores_from_disk_as_unverified(self):
        formula = self._write(
            "evidence/formula_chain_pass.json", '{"status": "PASS"}'
        )
        self.assertTrue(formula.exists())
        set_applicability(
            self.root,
            self.manifest,
            "formula_chain",
            "not-applicable",
            "reviewer",
            "先按无公式样本处理并记录理由。",
        )
        set_applicability(
            self.root,
            self.manifest,
            "formula_chain",
            "applicable",
            "reviewer",
            "复核发现存在需要理解的公式关系。",
        )
        artifact = self.manifest["artifacts"]["formula_chain"]
        self.assertEqual(artifact["status"], "PRESENT_UNVERIFIED")
        self.assertIsNotNone(artifact["observed_digest"])

    def test_attach_does_not_overwrite_without_explicit_replace(self):
        first = self._write("incoming/first.txt", "first")
        second = self._write("incoming/second.txt", "second")
        attach_path(
            self.root,
            self.manifest,
            "learning_materials",
            first,
            replace=False,
        )
        with self.assertRaises(CaseError):
            attach_path(
                self.root,
                self.manifest,
                "learning_materials",
                second,
                replace=False,
            )

    def test_load_rejects_path_escape_and_dependency_cycle(self):
        manifest = json.loads(json.dumps(self.manifest))
        manifest["artifacts"]["learning_materials"]["path"] = "../escape"
        (self.root / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
        with self.assertRaises(CaseError):
            load_case(self.root)

        artifacts = learning_only_artifacts()
        artifacts["learning_materials"]["dependencies"] = ["learning_audit"]
        with self.assertRaises(CaseError):
            topological_order(artifacts)

    def test_manual_approval_requires_existing_artifact_and_reason(self):
        with self.assertRaises(CaseError):
            approve_one(
                self.root,
                self.manifest,
                "learning_materials",
                "reviewer",
                "产物不存在，不能批准。",
            )
        self._write("inputs/learning_samples/sample.txt", "reference")
        with self.assertRaises(CaseError):
            approve_one(
                self.root,
                self.manifest,
                "learning_materials",
                "reviewer",
                "太短",
            )

    def test_structured_gate_cannot_be_manually_overridden(self):
        self._write("evidence/material_manifest.json", '{"files": ["sample.txt"]}')
        with self.assertRaisesRegex(CaseError, "不可人工绕过"):
            approve_one(
                self.root,
                self.manifest,
                "material_manifest",
                "reviewer",
                "材料清单看起来没有问题，人工直接通过。",
            )

    def test_specialized_validators_reject_bare_pass_receipt(self):
        receipt = self._write("evidence/bare-pass.json", '{"status": "PASS"}')
        for validator in (
            "legal_manifest",
            "resolved_profile",
            "evolution_effectiveness",
            "prior_art_candidates",
        ):
            with self.subTest(validator=validator):
                passed, detail = validate_artifact(
                    receipt, validator, case_root=self.root
                )
                self.assertFalse(passed)
                self.assertTrue(detail)

    def test_full_graph_gates_prior_art_evidence_on_candidate_minimum(self):
        artifacts = full_artifacts()
        self.assertEqual(
            artifacts["prior_art_candidates"]["dependencies"],
            ["technical_map"],
        )
        self.assertEqual(
            artifacts["prior_art_candidates"]["validator"],
            "prior_art_candidates",
        )
        self.assertIn(
            "prior_art_candidates",
            artifacts["prior_art_evidence"]["dependencies"],
        )

    def test_expired_legal_snapshot_invalidates_every_downstream_artifact(self):
        self.manifest["mode"] = "full"
        self.manifest["artifacts"] = full_artifacts()
        save_case(self.root, self.manifest)

        legal_manifest = legal_manifest_fixture()
        legal_snapshot = legal_snapshot_fixture(legal_manifest)
        self._write(
            "evidence/legal_baseline_manifest.json",
            json.dumps(legal_manifest, ensure_ascii=False),
        )
        self._write(
            "evidence/legal_snapshot.json",
            json.dumps(legal_snapshot, ensure_ascii=False),
        )
        passed, _ = verify_one(
            self.root, self.manifest, "legal_manifest", "unit-test"
        )
        self.assertTrue(passed)
        passed, _ = verify_one(
            self.root, self.manifest, "legal_snapshot", "unit-test"
        )
        self.assertTrue(passed)

        for name in (
            "legal_baseline",
            "specification",
            "claims",
            "drawings",
            "evolution_effectiveness",
            "final_audit",
        ):
            artifact = self.manifest["artifacts"][name]
            artifact["status"] = "PASS"
            artifact["digest"] = "pre-expiry-digest"

        future = datetime.now(timezone.utc) + timedelta(days=31)

        def verify_in_future(manifest_payload, snapshot_payload):
            return verify_snapshot(
                manifest_payload,
                snapshot_payload,
                now=future,
            )

        with patch(
            "tools.patent_case.verify_legal_snapshot",
            side_effect=verify_in_future,
        ):
            self.assertTrue(refresh_case(self.root, self.manifest))

        artifacts = self.manifest["artifacts"]
        self.assertEqual(artifacts["legal_snapshot"]["status"], "FAIL")
        self.assertIn("超过 30 天", artifacts["legal_snapshot"]["note"])
        for name in (
            "legal_baseline",
            "specification",
            "claims",
            "drawings",
            "evolution_effectiveness",
            "final_audit",
        ):
            with self.subTest(artifact=name):
                self.assertEqual(artifacts[name]["status"], "STALE")


if __name__ == "__main__":
    unittest.main()
