import copy
import json
import unittest
from pathlib import Path

from tools.specification_architecture_check import (
    DEFAULT_TEMPLATE,
    validate_architecture,
)


class SpecificationArchitectureCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.canonical = json.loads(DEFAULT_TEMPLATE.read_text(encoding="utf-8"))

    def test_canonical_template_passes(self):
        self.assertEqual(validate_architecture(copy.deepcopy(self.canonical)), [])

    def test_missing_section_fails(self):
        data = copy.deepcopy(self.canonical)
        data["sections"] = [
            section for section in data["sections"] if section["id"] != "background"
        ]
        errors = validate_architecture(data)
        self.assertTrue(any("章节顺序" in error for error in errors))

    def test_global_equation_label_ban_fails(self):
        data = copy.deepcopy(self.canonical)
        data["formula_policy"]["equation_labels"] = "PROHIBITED"
        errors = validate_architecture(data)
        self.assertTrue(any("不能全局禁止" in error for error in errors))

    def test_absolute_case_path_leakage_fails(self):
        data = copy.deepcopy(self.canonical)
        data["sections"][0]["purpose"] = (
            r"从 C:\private-case\reference.docx 提取标题规则。"
        )
        errors = validate_architecture(data)
        self.assertTrue(any("个案泄漏" in error for error in errors))

    def test_broken_traceability_path_fails(self):
        data = copy.deepcopy(self.canonical)
        data["traceability"]["paths"]["problem_solution_effect"].remove(
            "technical_effect"
        )
        errors = validate_architecture(data)
        self.assertTrue(any("problem_solution_effect" in error for error in errors))

    def test_few_shot_without_leave_one_out_fails(self):
        data = copy.deepcopy(self.canonical)
        data["few_shot_learning_policy"]["abstraction_requirements"].remove(
            "LEAVE_ONE_OUT_RECONSTRUCTION"
        )
        errors = validate_architecture(data)
        self.assertTrue(any("留一重建" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
