from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from docx.oxml.ns import qn

from tools.md_to_docx import convert_md_to_docx
from tools.template_profile import (
    TemplateProfileError,
    resolve_profile,
    validate_profile,
    verify_resolved_profile,
)


LOCKS = {
    "source_grounding_required": True,
    "unsupported_content_forbidden": True,
    "unknowns_must_be_disclosed": True,
    "reference_facts_nontransferable": True,
    "distinctive_reference_phrases_nontransferable": True,
    "formula_chain_review_required_when_applicable": True,
    "formula_free_overview_before_formula_detail": True,
    "formula_symbols_explained_at_first_use": True,
    "claims_supported_by_description": True,
    "description_drawing_crosscheck_required": True,
    "current_law_human_confirmation_required": True,
    "final_authorized_human_review_required": True,
}


def base_profile(profile_id: str = "base-profile") -> dict:
    return {
        "schema_version": 1,
        "profile_id": profile_id,
        "extends": None,
        "description": "测试根配置，完整定义全部版式与硬约束。",
        "locked_constraints": copy.deepcopy(LOCKS),
        "formatting": {
            "page": {
                "size": "A4",
                "orientation": "portrait",
                "margin_top_cm": 2.5,
                "margin_bottom_cm": 2.5,
                "margin_left_cm": 3.0,
                "margin_right_cm": 3.0,
            },
            "body": {
                "east_asia_font": "宋体",
                "latin_font": "Times New Roman",
                "size_pt": 10.5,
                "line_spacing": 1.15,
                "space_before_pt": 0,
                "space_after_pt": 6,
            },
            "headings": {
                "1": {
                    "east_asia_font": "黑体",
                    "latin_font": "Arial",
                    "size_pt": 16,
                    "bold": True,
                    "space_before_pt": 12,
                    "space_after_pt": 6,
                },
                "2": {
                    "east_asia_font": "黑体",
                    "latin_font": "Arial",
                    "size_pt": 14,
                    "bold": True,
                    "space_before_pt": 10,
                    "space_after_pt": 6,
                },
                "3": {
                    "east_asia_font": "宋体",
                    "latin_font": "Times New Roman",
                    "size_pt": 12,
                    "bold": True,
                    "space_before_pt": 8,
                    "space_after_pt": 4,
                },
            },
            "images": {"max_width_inches": 5.5, "max_height_inches": 8.2},
        },
        "style_preferences": {
            "description_architecture": "overview_then_relations_then_detail_then_effect",
            "step_heading_style": "inline_step_without_extra_subheading",
            "formula_reference_style": "semantic_name_first_optional_number",
            "symbol_explanation_style": "explain_once_at_first_use",
            "embodiment_style": "repeat_logic_with_material_supported_parameters",
            "title_preferred_max_characters": None,
        },
        "delivery": {
            "language": "zh-CN",
            "markdown_encoding": "utf-8",
            "output_basename": "申请文件",
            "include_change_log": True,
        },
    }


def child_profile() -> dict:
    return {
        "schema_version": 1,
        "profile_id": "child-profile",
        "extends": "base-profile",
        "description": "测试子配置，只覆盖允许的呈现字段。",
        "locked_constraints": copy.deepcopy(LOCKS),
        "formatting": {"body": {"line_spacing": 1.5}},
        "style_preferences": {"title_preferred_max_characters": 25},
        "delivery": {"output_basename": "客户号_申请文件"},
    }


def write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class TemplateProfileTests(unittest.TestCase):
    def test_root_profile_is_complete(self) -> None:
        validate_profile(base_profile(), require_base_complete=True)

    def test_child_inherits_and_overrides_presentation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write(root / "base-profile.json", base_profile())
            write(root / "child-profile.json", child_profile())
            resolved = resolve_profile("child-profile", root)
            self.assertEqual(resolved["formatting"]["body"]["line_spacing"], 1.5)
            self.assertEqual(resolved["formatting"]["body"]["east_asia_font"], "宋体")
            self.assertEqual(resolved["delivery"]["output_basename"], "客户号_申请文件")
            self.assertEqual(verify_resolved_profile(resolved)["status"], "PASS")

    def test_child_cannot_disable_locked_constraint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = child_profile()
            child["locked_constraints"]["unsupported_content_forbidden"] = False
            write(root / "base-profile.json", base_profile())
            write(root / "child-profile.json", child)
            with self.assertRaises(TemplateProfileError):
                resolve_profile("child-profile", root)

    def test_cycle_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = child_profile()
            first["profile_id"] = "first-profile"
            first["extends"] = "second-profile"
            second = child_profile()
            second["profile_id"] = "second-profile"
            second["extends"] = "first-profile"
            write(root / "first-profile.json", first)
            write(root / "second-profile.json", second)
            with self.assertRaises(TemplateProfileError):
                resolve_profile("first-profile", root)

    def test_path_traversal_profile_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(TemplateProfileError):
                resolve_profile("../outside", Path(directory))

    def test_resolved_tamper_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write(root / "base-profile.json", base_profile())
            resolved = resolve_profile("base-profile", root)
            resolved["formatting"]["body"]["size_pt"] = 18
            with self.assertRaises(TemplateProfileError):
                verify_resolved_profile(resolved)

    def test_resolved_profile_is_applied_to_docx(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = base_profile()
            profile["formatting"]["page"]["margin_left_cm"] = 3.2
            profile["formatting"]["body"]["line_spacing"] = 1.4
            write(root / "base-profile.json", profile)
            resolved = resolve_profile("base-profile", root)

            doc = convert_md_to_docx(
                "# 一级标题\n\n正文 ABC。",
                base_dir=None,
                render_profile=resolved,
            )

            self.assertAlmostEqual(doc.sections[0].left_margin.cm, 3.2, places=1)
            self.assertEqual(doc.paragraphs[0].runs[0].font.name, "Arial")
            self.assertEqual(
                doc.paragraphs[0].runs[0]._element.rPr.rFonts.get(qn("w:eastAsia")),
                "黑体",
            )
            self.assertEqual(doc.paragraphs[1].runs[0].font.name, "Times New Roman")
            self.assertEqual(doc.paragraphs[1].paragraph_format.line_spacing, 1.4)


if __name__ == "__main__":
    unittest.main()
