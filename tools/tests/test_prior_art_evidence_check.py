from __future__ import annotations

import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

import fitz


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import prior_art_evidence_check  # noqa: E402


EXCERPT_1 = "先根据采样信号构建中间估计量，再施加边界约束以限定更新范围"
EXCERPT_2 = "将满足约束的中间结果提供给后续输出处理模块"


def _make_pdf(path: Path, publication: str, excerpt: str) -> None:
    document = fitz.open()
    first = document.new_page()
    first.insert_text(
        (72, 72),
        f"{publication}\n中华人民共和国国家知识产权局\n著录项目\n说明书摘要\n{excerpt}",
        fontname="china-s",
        fontsize=10,
    )
    second = document.new_page()
    second.insert_text(
        (72, 72),
        f"说明书\n技术领域\n背景技术\n具体实施方式\n权利要求书\n权利要求1：一种测试方法。\n{excerpt}",
        fontname="china-s",
        fontsize=10,
    )
    third = document.new_page()
    third.insert_text(
        (72, 72),
        "说明书附图\n图1为处理关系示意图。",
        fontname="china-s",
        fontsize=10,
    )
    document.save(path)
    document.close()


def _document(
    root: Path,
    *,
    document_id: str,
    publication: str,
    family_id: str,
    excerpt: str,
    final_prior_art: bool,
) -> dict[str, object]:
    path = root / f"{publication}.pdf"
    _make_pdf(path, publication, excerpt)
    purposes = ["WRITING_EXEMPLAR"]
    if final_prior_art:
        purposes.append("FINAL_PRIOR_ART")
    value: dict[str, object] = {
        "id": document_id,
        "pub_number": publication,
        "family_id": family_id,
        "purposes": purposes,
        "jurisdiction": "CN",
        "language": "zh-CN",
        "source_authority": "CNIPA",
        "source_database": "CNIPA 专利公布公告系统",
        "source_url": f"https://epub.cnipa.gov.cn/{publication}.pdf",
        "ipc_subclasses": ["G06F"],
        "technical_alignment": {
            "shared_ipc_subclasses": ["G06F"],
            "shared_problem_or_chain": "该文献与本案都围绕中间估计量的生成、约束和输出依赖链展开。",
            "excluded_facts": "该文献特有的网络结构、训练参数和数值效果不得迁入本案。",
        },
        "retrieved_at": "2026-07-22T12:00:00+08:00",
        "fulltext_status": "FULLTEXT_VERIFIED",
        "artifact": {
            "path": path.name,
            "file_role": "ORIGINAL_PUBLICATION",
            "media_type": "application/pdf",
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "page_count": 3,
        },
        "identity": {
            "verified": True,
            "marker": publication,
            "location": "p.1 header",
            "method": "VISUAL_ORIGINAL_PAGE",
        },
        "sections": {
            "bibliographic": {"status": "PRESENT", "locations": ["p.1"]},
            "abstract": {"status": "PRESENT", "locations": ["p.1"]},
            "claims": {"status": "PRESENT", "locations": ["p.2 claim 1"]},
            "description": {"status": "PRESENT", "locations": ["p.2"]},
            "drawings": {
                "status": "PRESENT",
                "locations": ["p.3 图1"],
            },
        },
        "visual_review": {
            "status": "COMPLETE",
            "reviewer": "fixture-reviewer",
            "total_pages": 3,
            "page_records": [
                {"page": 1, "notes": "公开号、著录项目及摘要已逐项视觉核对"},
                {"page": 2, "notes": "说明书正文和权利要求边界已逐项视觉核对"},
                {"page": 3, "notes": "说明书附图、图号及正文引用已逐项视觉核对"},
            ],
        },
    }
    if final_prior_art:
        value["citations"] = [
            {
                "location": "p.2 claim 1",
                "proposition": "权利要求1明确记载所依赖的方法处理步骤及其输入输出关系",
            }
        ]
    return value


def _valid_ledger(root: Path) -> dict[str, object]:
    first_sentence = (
        "根据本案材料，处理器先依据采样信号构建中间估计量，"
        "并记录该估计量的组成边界。"
    )
    second_sentence = (
        "随后，处理器在材料给定的约束下更新中间估计量，"
        "并将更新结果提供给输出模块。"
    )
    return {
        "schema_version": 1,
        "case_id": "fixture-case",
        "current_case": {
            "language": "zh-CN",
            "ipc_subclasses": ["G06F"],
            "technical_problem_or_chain": "本案根据采样信号构建中间估计量，在边界约束下更新并交给输出模块。",
        },
        "documents": [
            _document(
                root,
                document_id="D1",
                publication="CN111111111A",
                family_id="FAMILY-ONE",
                excerpt=EXCERPT_1,
                final_prior_art=True,
            ),
            _document(
                root,
                document_id="D2",
                publication="CN122222222A",
                family_id="FAMILY-TWO",
                excerpt=EXCERPT_2,
                final_prior_art=False,
            ),
        ],
        "writing_patterns": [
            {
                "id": "WP1",
                "label": "先界定中间产出的组成边界，再连接约束和直接消费者",
                "classification": "FIELD_PATTERN",
                "source_evidence": [
                    {
                        "document_id": "D1",
                        "location": "p.1 说明书摘要",
                        "observation": "该段先定义中间估计量，再说明对该估计量施加的边界约束",
                        "source_excerpt": EXCERPT_1,
                        "excerpt_check_method": "PDF_TEXT",
                    },
                    {
                        "document_id": "D2",
                        "location": "p.1 说明书摘要",
                        "observation": "该段把满足约束的中间结果明确连接到其直接下游处理模块",
                        "source_excerpt": EXCERPT_2,
                        "excerpt_check_method": "PDF_TEXT",
                    },
                ],
                "abstract_pattern": (
                    "先界定中间产出的组成和适用边界，再陈述生成约束，"
                    "最后连接直接使用该产出的后续技术阶段。"
                ),
                "limits": (
                    "仅适用于本案材料同时说明中间产出、生成约束和直接消费者的技术链。"
                ),
                "allowed_terms": ["中间估计量", "输出模块"],
                "case_transfer": {
                    "draft": first_sentence + second_sentence,
                    "fit_reason": (
                        "本案材料明确给出中间估计量的组成、更新约束和输出去向，"
                        "该顺序与实际处理依赖一致并能暴露缺失环节。"
                    ),
                    "sentence_evidence": [
                        {
                            "sentence": first_sentence,
                            "source_ref": "current-material.pdf p.3",
                            "support_type": "MATERIAL",
                        },
                        {
                            "sentence": second_sentence,
                            "source_ref": "current-material.pdf p.4",
                            "support_type": "MATERIAL",
                        },
                    ],
                    "no_imported_facts": True,
                    "copy_check_completed": True,
                    "template_review_completed": True,
                },
            }
        ],
        "declarations": {
            "no_access_control_bypass": True,
            "ocr_used_for_navigation_only": True,
            "fulltext_gate_complete": True,
            "writing_learning_gate_complete": True,
        },
    }


class PriorArtEvidenceCheckTests(unittest.TestCase):
    def _validate(self, ledger: dict[str, object], root: Path) -> list[str]:
        errors, warnings = prior_art_evidence_check.validate_ledger(ledger, root)
        self.assertEqual(warnings, [])
        return errors

    def test_complete_two_family_transfer_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            errors = self._validate(_valid_ledger(root), root)
            self.assertEqual(errors, [])

    def test_html_renamed_as_pdf_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            fake = root / "fake.pdf"
            fake.write_text("<html>captcha</html>", encoding="utf-8")
            document = ledger["documents"][0]  # type: ignore[index]
            artifact = document["artifact"]  # type: ignore[index]
            artifact["path"] = fake.name  # type: ignore[index]
            artifact["bytes"] = fake.stat().st_size  # type: ignore[index]
            artifact["sha256"] = hashlib.sha256(fake.read_bytes()).hexdigest()  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("HTML/login/CAPTCHA" in error for error in errors))

    def test_writing_exemplar_cannot_be_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["fulltext_status"] = "METADATA_ONLY"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("require FULLTEXT_VERIFIED" in error for error in errors))

    def test_field_pattern_requires_two_independent_families(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][1]["family_id"] = "FAMILY-ONE"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("two independent patent families" in error for error in errors))

    def test_source_excerpt_must_be_locatable_in_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            source = ledger["writing_patterns"][0]["source_evidence"][0]  # type: ignore[index]
            source["source_excerpt"] = "这段中文原文在该公布文本中并不存在"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("was not found in the PDF text" in error for error in errors))

    def test_every_substantive_sentence_needs_current_case_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            transfer = ledger["writing_patterns"][0]["case_transfer"]  # type: ignore[index]
            transfer["sentence_evidence"] = transfer["sentence_evidence"][:1]  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("unmapped substantive sentence" in error for error in errors))

    def test_one_evidence_row_cannot_cover_the_whole_passage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            transfer = ledger["writing_patterns"][0]["case_transfer"]  # type: ignore[index]
            transfer["sentence_evidence"] = [
                {
                    "sentence": transfer["draft"],
                    "source_ref": "current-material.pdf pp.3-4",
                    "support_type": "MATERIAL",
                }
            ]
            errors = self._validate(ledger, root)
            self.assertTrue(any("exactly map one substantive draft sentence" in error for error in errors))

    def test_generic_effect_claim_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            transfer = ledger["writing_patterns"][0]["case_transfer"]  # type: ignore[index]
            sentences = prior_art_evidence_check._split_sentences(transfer["draft"])  # type: ignore[index]
            sentences[0] = sentences[0][:-1] + "，从而显著提高处理性能。"
            transfer["draft"] = "".join(sentences)
            transfer["sentence_evidence"][0]["sentence"] = sentences[0]  # type: ignore[index]
            transfer["sentence_evidence"][1]["sentence"] = sentences[1]  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("unsupported/template phrase" in error for error in errors))

    def test_long_source_phrase_cannot_be_copied_into_transfer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            transfer = ledger["writing_patterns"][0]["case_transfer"]  # type: ignore[index]
            first = EXCERPT_1 + "，并用于本案当前处理链。"
            second = "本案材料另行给出了中间结果与输出模块之间的关系。"
            transfer["draft"] = first + second
            ledger["writing_patterns"][0]["allowed_terms"] = []  # type: ignore[index]
            transfer["sentence_evidence"] = [
                {
                    "sentence": first,
                    "source_ref": "current-material.pdf p.3",
                    "support_type": "MATERIAL",
                },
                {
                    "sentence": second,
                    "source_ref": "current-material.pdf p.4",
                    "support_type": "MATERIAL",
                },
            ]
            errors = self._validate(ledger, root)
            self.assertTrue(any("overlaps source_evidence" in error for error in errors))

    def test_allowed_terms_cannot_hide_a_copied_sentence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            pattern = ledger["writing_patterns"][0]  # type: ignore[index]
            pattern["allowed_terms"] = ["copied sentence with punctuation; and extra words"]  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("short technical term" in error for error in errors))

    def test_writing_exemplar_must_be_cn_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["pub_number"] = "EP1111111A1"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("Chinese CN publication number" in error for error in errors))

    def test_writing_exemplar_must_use_official_cnipa_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["source_url"] = "https://example.test/CN111111111A.pdf"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(any("official cnipa.gov.cn URL" in error for error in errors))

    def test_writing_exemplar_requires_description_drawings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["sections"]["drawings"] = {  # type: ignore[index]
                "status": "NOT_APPLICABLE",
                "reason": "测试中故意标记为没有说明书附图",
            }
            errors = self._validate(ledger, root)
            self.assertTrue(
                any("drawings.status must be PRESENT" in error for error in errors)
            )

    def test_final_prior_art_also_requires_description_drawings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            document = ledger["documents"][0]  # type: ignore[index]
            document["purposes"] = ["FINAL_PRIOR_ART"]  # type: ignore[index]
            document["sections"]["drawings"] = {  # type: ignore[index]
                "status": "NOT_ACQUIRED",
                "reason": "官方下载包中没有取得说明书附图",
            }
            errors = self._validate(ledger, root)
            self.assertTrue(
                any("drawings.status must be PRESENT" in error for error in errors)
            )

    def test_best_effort_claims_may_be_explicitly_not_acquired(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["sections"]["claims"] = {  # type: ignore[index]
                "status": "NOT_ACQUIRED",
                "reason": "已尝试官方下载但本次包内未包含权利要求书",
            }
            errors = self._validate(ledger, root)
            self.assertFalse(any("sections.claims" in error for error in errors), errors)

    def test_writing_source_excerpt_must_be_chinese(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            source = ledger["writing_patterns"][0]["source_evidence"][0]  # type: ignore[index]
            source["source_excerpt"] = "this excerpt is deliberately written only in English"  # type: ignore[index]
            errors = self._validate(ledger, root)
            self.assertTrue(
                any("quote the Chinese publication text" in error for error in errors)
            )

    def test_writing_exemplar_requires_ipc_alignment_with_current_case(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = _valid_ledger(root)
            ledger["documents"][0]["technical_alignment"][  # type: ignore[index]
                "shared_ipc_subclasses"
            ] = ["H04L"]
            errors = self._validate(ledger, root)
            self.assertTrue(
                any("must occur in current_case" in error for error in errors)
            )


if __name__ == "__main__":
    unittest.main()
