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

import specification_learning_check  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _ref(component: str, page: int, anchor: str, *, sample_id: str = "S1") -> dict[str, object]:
    value: dict[str, object] = {
        "sample_id": sample_id,
        "component": component,
        "page": page,
        "anchor": anchor,
    }
    if component == "DESCRIPTION_DRAWINGS":
        value["figure"] = "图1"
    return value


class SpecificationLearningCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        description = self.root / "description.pdf"
        drawings = self.root / "drawings.pdf"
        description.write_bytes(b"description-pages")
        drawings.write_bytes(b"drawing-pages")
        self.description_sha = _sha256(description)
        self.drawings_sha = _sha256(drawings)

        manifest = {
            "schema_version": 5,
            "sources": [
                {
                    "source_id": "SRC-DESC",
                    "source_path": str(description),
                    "source_sha256": self.description_sha,
                    "status": "SUCCESS",
                    "pdf_analysis": {
                        "page_count": 6,
                        "visually_reviewed_page_count": 6,
                        "visual_review_complete": True,
                    },
                },
                {
                    "source_id": "SRC-DRAW",
                    "source_path": str(drawings),
                    "source_sha256": self.drawings_sha,
                    "status": "SUCCESS",
                    "pdf_analysis": {
                        "page_count": 2,
                        "visually_reviewed_page_count": 2,
                        "visual_review_complete": True,
                    },
                },
            ],
        }
        self.manifest_path = self.root / "material_manifest.json"
        _write_json(self.manifest_path, manifest)
        self.ledger_path = self.root / "specification_learning_ledger.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _valid_ledger(self) -> dict[str, object]:
        sections = []
        section_pages = {
            "TECHNICAL_FIELD": 1,
            "BACKGROUND": 1,
            "INVENTION_CONTENT": 2,
            "DRAWING_EXPLANATION": 3,
            "EMBODIMENTS": 4,
        }
        for section, page in section_pages.items():
            sections.append(
                {
                    "sample_id": "S1",
                    "section": section,
                    "purpose": f"{section} 在样本中承担具体技术信息的定位、承接和展开功能。",
                    "information_order": ["先限定本节对象和前提", "再给出与后续章节的承接关系"],
                    "source_refs": [_ref("DESCRIPTION", page, f"{section} 对应段落")],
                }
            )

        requirements = []
        for requirement in sorted(specification_learning_check.REQUIRED_REQUIREMENTS):
            requirements.append(
                {
                    "sample_id": "S1",
                    "requirement": requirement,
                    "status": "PASS",
                    "analysis": "样本以一般方案、必要关系和具体实施细节分层公开，判断有正文定位支持。",
                    "source_refs": [_ref("DESCRIPTION", 4, "具体实施方式展开段落")],
                }
            )

        findings = []
        transfer = []
        for number, category in enumerate(sorted(specification_learning_check.REQUIRED_CATEGORIES), 1):
            finding_id = f"F{number}"
            findings.append(
                {
                    "finding_id": finding_id,
                    "category": category,
                    "classification": "SINGLE_EXEMPLAR_OBSERVATION",
                    "observation": "该样本先给出一般技术链，再在实施方式中按相同编号逐步补足结构、参数和作用关系。",
                    "writing_action": "本案仅在材料支持时沿同一技术主线分层展开，并逐步说明输入、处理、输出和约束。",
                    "limits": "这只是单篇样本的组织动作，不能推出该领域均采用相同结构，也不能迁入样本参数。",
                    "source_refs": [
                        _ref("DESCRIPTION", 2, "发明内容的一般方案"),
                        _ref("DESCRIPTION", 4, "实施方式的细化段落"),
                    ],
                }
            )
            transfer.append(
                {
                    "finding_id": finding_id,
                    "action": "根据本案证据决定是否采用先概括技术链、后逐步骤细化的写作动作。",
                    "current_case_evidence_required": True,
                    "copy_source_facts": False,
                    "copy_distinctive_phrase": False,
                }
            )

        return {
            "schema_version": 1,
            "case_id": "unit-test-case",
            "learning_scope": ["DESCRIPTION", "DESCRIPTION_DRAWINGS"],
            "excluded_components": [
                "CLAIMS",
                "ABSTRACT",
                "ABSTRACT_DRAWING",
                "BIBLIOGRAPHIC_DATA",
            ],
            "material_manifest": self.manifest_path.name,
            "material_manifest_sha256": _sha256(self.manifest_path),
            "samples": [
                {
                    "sample_id": "S1",
                    "family_id": "CN-TEST-FAMILY",
                    "publication_number": "CN100000001A",
                    "title": "一种测试技术的处理方法",
                    "language": "zh-CN",
                    "source_status": "USER_SUPPLIED_LEARNING_ONLY",
                    "legal_evidence_eligible": False,
                    "components": {
                        "DESCRIPTION": {
                            "source_id": "SRC-DESC",
                            "sha256": self.description_sha,
                            "page_count": 6,
                        },
                        "DESCRIPTION_DRAWINGS": {
                            "source_id": "SRC-DRAW",
                            "sha256": self.drawings_sha,
                            "page_count": 2,
                        },
                    },
                }
            ],
            "section_function_map": sections,
            "content_disclosure_map": [
                {
                    "sample_id": "S1",
                    "technical_object": "把输入数据经受约束的连续处理转换为目标输出的完整技术对象。",
                    "indispensable_means": ["建立输入和中间状态的关系", "依据约束处理并生成目标输出"],
                    "disclosure_granularity": "先公开总体关系，再按步骤说明数据状态、参数条件和实施细节。",
                    "evidence_boundary": "仅确认样本的公开层级，不把其中参数、效果数值或专有名词迁入本案。",
                    "source_refs": [
                        _ref("DESCRIPTION", 2, "总体技术方案"),
                        _ref("DESCRIPTION", 4, "具体实施步骤"),
                    ],
                }
            ],
            "logic_chains": [
                {
                    "sample_id": "S1",
                    "technical_problem": "既有处理链分离导致中间信息不能联合优化并影响最终输出质量。",
                    "technical_means": ["建立统一输入到中间状态的关系", "在约束下联合处理并输出结果"],
                    "technical_effect": "使中间状态与输出目标共同受约束，从而改善处理链的一致性。",
                    "input": "待处理的原始采样数据和必要的系统条件。",
                    "process": ["形成受约束的中间表示", "对中间表示执行联合处理"],
                    "output": "满足目标表达要求的最终处理结果。",
                    "embodiment_support": "实施方式沿总体步骤补充数据形状、处理次序、参数含义和结果验证。",
                    "source_refs": [
                        _ref("DESCRIPTION", 1, "背景技术的问题描述"),
                        _ref("DESCRIPTION", 2, "发明内容的技术方案"),
                        _ref("DESCRIPTION", 4, "实施方式的步骤展开"),
                    ],
                }
            ],
            "inverse_reconstructions": [
                {
                    "sample_id": "S1",
                    "target_output": "最终输出必须由完成约束处理的中间表示生成。",
                    "preceding_state": "在输出之前存在由输入构造且满足边界条件的中间表示。",
                    "operations": ["由输出逆推最后处理", "再逆推中间状态和原始输入"],
                    "required_conditions": ["处理顺序固定", "各阶段输入输出和约束能够对应"],
                    "uncertainties": ["NONE：样本在总体方案和实施方式中均给出相同依赖顺序。"],
                    "source_refs": [
                        _ref("DESCRIPTION", 2, "总体步骤顺序"),
                        _ref("DESCRIPTION", 5, "实施例输入输出关系"),
                    ],
                }
            ],
            "drawing_text_map": [
                {
                    "sample_id": "S1",
                    "figure": "图1",
                    "role": "用流程框图固定总体步骤顺序，并供实施方式逐步骤回指。",
                    "drawing_ref": _ref("DESCRIPTION_DRAWINGS", 1, "图1整体流程框图"),
                    "body_refs": [
                        _ref("DESCRIPTION", 3, "附图说明中的图1定义"),
                        _ref("DESCRIPTION", 4, "实施方式参见图1的段落"),
                    ],
                }
            ],
            "sample_quality_assessments": [
                {
                    "sample_id": "S1",
                    "usable_writing_moves": [
                        "发明内容先固定总体技术链，实施方式再沿相同步骤编号补充输入状态、处理条件和输出。"
                    ],
                    "defects_not_to_copy": [
                        "部分边界条件只在后文出现，迁移写法时应把必要条件放回首次定义该关系的位置。"
                    ],
                    "unresolved_ambiguities": [
                        "样本没有单独解释全部中间状态的异常分支，因此不能推出这些分支均由同一约束处理。"
                    ],
                    "source_refs": [
                        _ref("DESCRIPTION", 2, "发明内容中的总体技术链"),
                        _ref("DESCRIPTION", 4, "实施方式对步骤和条件的展开"),
                    ],
                }
            ],
            "counterfactual_checks": [
                {
                    "sample_id": "S1",
                    "dimension": "LOGIC_RELATION",
                    "target_relation": "总体方案中的联合处理必须继承输入状态和系统约束后才能形成目标输出。",
                    "hypothetical_change": "假设删除中间状态的约束处理，直接由原始输入生成最终输出。",
                    "expected_break": "实施方式中的处理次序与效果来源会失去中间关系支撑，输出也无法对应总体方案。",
                    "reasoning": "背景问题指向分离处理造成的信息割裂，而发明内容和实施方式都用联合约束承接该问题。",
                    "source_refs": [
                        _ref("DESCRIPTION", 1, "背景技术的问题来源"),
                        _ref("DESCRIPTION", 4, "实施方式的联合处理步骤"),
                    ],
                },
                {
                    "sample_id": "S1",
                    "dimension": "DRAWING_TEXT_RELATION",
                    "target_relation": "图1中的流程节点顺序应与实施方式的步骤编号和正文回指保持一致。",
                    "hypothetical_change": "假设互换图1中第二和第三流程节点，但不改动正文步骤。",
                    "expected_break": "附图展示的先后依赖将与正文实施顺序冲突，读者无法确定真实的数据流向。",
                    "reasoning": "附图说明定义图1为总体流程，实施方式又按图1顺序逐项展开，因此二者共同固定依赖关系。",
                    "source_refs": [
                        _ref("DESCRIPTION_DRAWINGS", 1, "图1流程节点和连接箭头"),
                        _ref("DESCRIPTION", 4, "参见图1的步骤展开"),
                    ],
                },
                {
                    "sample_id": "S1",
                    "dimension": "DISCLOSURE_COMPLETENESS",
                    "target_relation": "一般方案中的每个必要处理环节都应由实施方式补充可执行条件和结果去向。",
                    "hypothetical_change": "假设保留总体步骤名称，但删除实施方式中的输入条件和参数含义。",
                    "expected_break": "读者只能知道处理目标而不能重现处理过程，清楚完整公开和可实施性将失去支撑。",
                    "reasoning": "发明内容只给出一般关系，真正使方案可实施的是后续对输入、条件、次序和输出的展开。",
                    "source_refs": [
                        _ref("DESCRIPTION", 2, "发明内容的一般方案"),
                        _ref("DESCRIPTION", 5, "实施方式的条件和参数解释"),
                    ],
                },
            ],
            "requirements_checklist": requirements,
            "learning_findings": findings,
            "transfer_plan": transfer,
            "declarations": {
                "learning_only_not_legal_evidence": True,
                "semantic_findings_manually_reviewed": True,
                "no_source_facts_or_distinctive_phrases_transferred": True,
            },
            "learning_complete": True,
        }

    def _validate(self, data: dict[str, object]) -> tuple[list[str], list[str], dict[str, int]]:
        _write_json(self.ledger_path, data)
        return specification_learning_check.validate_ledger(data, self.ledger_path)

    def test_valid_single_sample_learning_passes_with_scope_warning(self) -> None:
        errors, warnings, counts = self._validate(self._valid_ledger())
        self.assertEqual([], errors)
        self.assertTrue(any("单例观察" in warning for warning in warnings))
        self.assertEqual(4, counts["findings"])
        self.assertEqual(1, counts["sample_quality_assessments"])
        self.assertEqual(3, counts["counterfactual_checks"])
        self.assertGreaterEqual(counts["source_refs"], 20)

    def test_composite_domain_profile_is_evidence_bound_at_case_scope(self) -> None:
        ledger = self._valid_ledger()
        ledger["samples"][0]["domain_profile"] = {  # type: ignore[index]
            "domains": [
                {
                    "domain_key": "communications.signal-processing",
                    "role": "PRIMARY",
                    "route_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        _ref("DESCRIPTION", 1, "通信对象与信道估计实现路线")
                    ],
                },
                {
                    "domain_key": "artificial-intelligence.deep-learning",
                    "role": "ENABLING",
                    "route_key": "supervised-end-to-end",
                    "evidence_refs": [
                        _ref("DESCRIPTION", 4, "神经网络输入输出与训练路线")
                    ],
                },
            ],
            "integration_links": [
                {
                    "from_domain": "artificial-intelligence.deep-learning",
                    "to_domain": "communications.signal-processing",
                    "relation_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        _ref(
                            "DESCRIPTION_DRAWINGS",
                            1,
                            "图1中模型输出参与信道估计的连接关系",
                        )
                    ],
                }
            ],
        }
        for transfer in ledger["transfer_plan"]:  # type: ignore[index]
            transfer.update(
                {
                    "transfer_scope": "CASE_ONLY",
                    "target_domain_keys": [],
                    "target_route_keys": [],
                }
            )
        errors, _, counts = self._validate(ledger)
        self.assertEqual([], errors)
        self.assertEqual(1, counts["domain_profiles"])
        self.assertEqual(1, counts["integration_links"])

    def test_domain_integration_link_requires_same_sample_evidence(self) -> None:
        ledger = self._valid_ledger()
        ledger["samples"][0]["domain_profile"] = {  # type: ignore[index]
            "domains": [
                {
                    "domain_key": "communications.signal-processing",
                    "role": "PRIMARY",
                    "route_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        _ref("DESCRIPTION", 1, "通信对象与信道估计实现路线")
                    ],
                },
                {
                    "domain_key": "artificial-intelligence.deep-learning",
                    "role": "ENABLING",
                    "route_key": "supervised-end-to-end",
                    "evidence_refs": [
                        _ref("DESCRIPTION", 4, "神经网络输入输出与训练路线")
                    ],
                },
            ],
            "integration_links": [
                {
                    "from_domain": "artificial-intelligence.deep-learning",
                    "to_domain": "communications.signal-processing",
                    "relation_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        _ref(
                            "DESCRIPTION_DRAWINGS",
                            1,
                            "图1中模型输出参与信道估计的连接关系",
                            sample_id="S2",
                        )
                    ],
                }
            ],
        }
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("sample_id 未指向已登记样本" in error for error in errors))

    def test_field_pattern_requires_two_independent_families(self) -> None:
        ledger = self._valid_ledger()
        ledger["learning_findings"][0]["classification"] = "FIELD_PATTERN"  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("不足两个独立专利族" in error for error in errors))
        self.assertTrue(any("只有一个样本" in error for error in errors))

    def test_excluded_claim_reference_is_rejected(self) -> None:
        ledger = self._valid_ledger()
        ledger["learning_findings"][0]["source_refs"][0]["component"] = "CLAIMS"  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("不在当前学习范围" in error for error in errors))
        self.assertTrue(any("已排除组成部分" in error for error in errors))

    def test_optional_scope_requires_explicit_request_and_supplied_component(self) -> None:
        ledger = self._valid_ledger()
        ledger["learning_scope"].append("CLAIMS")  # type: ignore[union-attr]
        ledger["excluded_components"].remove("CLAIMS")  # type: ignore[union-attr]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("explicit_user_request" in error for error in errors))
        self.assertTrue(any("components 必须与 learning_scope" in error for error in errors))

    def test_manifest_and_source_tampering_are_detected(self) -> None:
        ledger = self._valid_ledger()
        description_path = self.root / "description.pdf"
        description_path.write_bytes(b"tampered")
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["sources"][0]["source_sha256"] = _sha256(description_path)
        _write_json(self.manifest_path, manifest)
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("material_manifest_sha256" in error for error in errors))
        self.assertTrue(any("sha256 与 material_manifest" in error for error in errors))

    def test_shallow_learning_without_inverse_reconstruction_is_rejected(self) -> None:
        ledger = self._valid_ledger()
        ledger["inverse_reconstructions"] = []
        ledger["learning_findings"][0]["observation"] = "逻辑清晰"  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("inverse_reconstructions" in error for error in errors))
        self.assertTrue(any("泛化评价" in error or "具体且有边界" in error for error in errors))

    def test_malformed_scope_array_reports_error_instead_of_crashing(self) -> None:
        ledger = self._valid_ledger()
        ledger["learning_scope"] = ["DESCRIPTION", {"component": "DESCRIPTION_DRAWINGS"}]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("learning_scope[1] 必须是非空字符串" in error for error in errors))

    def test_missing_counterfactual_dimension_is_rejected(self) -> None:
        ledger = self._valid_ledger()
        ledger["counterfactual_checks"] = ledger["counterfactual_checks"][:-1]  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("counterfactual_checks 缺少" in error for error in errors))

    def test_unknown_and_duplicate_requirement_are_rejected(self) -> None:
        ledger = self._valid_ledger()
        duplicate = copy.deepcopy(ledger["requirements_checklist"][0])  # type: ignore[index]
        ledger["requirements_checklist"].append(duplicate)  # type: ignore[union-attr]
        ledger["requirements_checklist"][1]["requirement"] = "UNKNOWN_REQUIREMENT"  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("requirement 非法" in error for error in errors))
        self.assertTrue(any("要求重复" in error for error in errors))

    def test_manifest_source_path_is_mandatory(self) -> None:
        ledger = self._valid_ledger()
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        del manifest["sources"][0]["source_path"]
        _write_json(self.manifest_path, manifest)
        ledger["material_manifest_sha256"] = _sha256(self.manifest_path)
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("source_path 缺失" in error for error in errors))

    def test_duplicate_source_references_cannot_satisfy_evidence_minimum(self) -> None:
        ledger = self._valid_ledger()
        repeated = copy.deepcopy(ledger["content_disclosure_map"][0]["source_refs"][0])  # type: ignore[index]
        ledger["content_disclosure_map"][0]["source_refs"] = [repeated, copy.deepcopy(repeated)]  # type: ignore[index]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("重复定位凑足证据数量" in error for error in errors))

    def test_every_sample_requires_its_own_complete_analysis_matrix(self) -> None:
        ledger = self._valid_ledger()
        second = copy.deepcopy(ledger["samples"][0])  # type: ignore[index]
        second["sample_id"] = "S2"
        second["family_id"] = "CN-SECOND-FAMILY"
        second["publication_number"] = "CN100000002A"
        ledger["samples"].append(second)  # type: ignore[union-attr]
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("S2:TECHNICAL_FIELD" in error for error in errors))
        self.assertTrue(any("缺少内容公开分析" in error and "S2" in error for error in errors))
        self.assertTrue(any("缺少独立逻辑链重建" in error and "S2" in error for error in errors))
        self.assertTrue(any("缺少独立逆向重建" in error and "S2" in error for error in errors))
        self.assertTrue(any("缺少正文—附图映射" in error and "S2" in error for error in errors))
        self.assertTrue(any("缺少逐篇检查" in error and "S2" in error for error in errors))
        self.assertTrue(any("缺少逐篇要求分析" in error and "S2" in error for error in errors))

    def test_field_pattern_rejects_two_labels_for_the_same_artifacts(self) -> None:
        ledger = self._valid_ledger()
        second = copy.deepcopy(ledger["samples"][0])  # type: ignore[index]
        second["sample_id"] = "S2"
        second["family_id"] = "CN-SECOND-FAMILY"
        second["publication_number"] = "CN100000002A"
        ledger["samples"].append(second)  # type: ignore[union-attr]
        finding = ledger["learning_findings"][0]  # type: ignore[index]
        finding["classification"] = "FIELD_PATTERN"
        second_ref = copy.deepcopy(finding["source_refs"][0])
        second_ref["sample_id"] = "S2"
        finding["source_refs"].append(second_ref)
        errors, _, _ = self._validate(ledger)
        self.assertTrue(any("没有两个不同的样本文档指纹" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
