from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from formula_chain_check import template, validate  # noqa: E402


def two_formula_chain(*, carry_condition: bool = True) -> dict:
    data = copy.deepcopy(template())
    condition = "仅在传感器观测值 x 大于等于零时该比例映射成立"
    data["formulas"][0]["assumptions"] = [condition]
    data["symbols"][1]["kind"] = "intermediate"
    data["symbols"].append(
        {
            "symbol": "z",
            "meaning": "由中间控制量换算得到的最终执行器设定值",
            "kind": "final_output",
            "unit": "V",
            "shape": "scalar",
            "domain": "real",
            "scope": "inference",
            "source_refs": ["source-A:p1:eq2"],
        }
    )
    downstream = copy.deepcopy(data["formulas"][0])
    downstream.update(
        {
            "id": "F2",
            "source_refs": ["source-A:p1:eq2"],
            "expression": "z = y + 1",
            "meaning": "在中间控制输入量上加入固定偏置以得到最终执行器设定值",
            "inputs": ["y"],
            "outputs": ["z"],
            "assumptions": [],
        }
    )
    downstream["origin"] = {
        "type": "source_explicit",
        "evidence": "公式由 source-A 第1页公式2直接给出，未作静默修正或补写",
        "source_refs": ["source-A:p1:eq2"],
    }
    for dimension in ("parameter_provenance", "numerical_semantics"):
        downstream["semantic_profile"][dimension]["source_refs"] = [
            "source-A:p1:eq2"
        ]
    data["formulas"].append(downstream)
    data["edges"] = [
        {
            "id": "E1",
            "from_formula": "F1",
            "output": "y",
            "to_formula": "F2",
            "input": "y",
            "transformation": "direct",
            "meaning": "F1 产生的控制输入量不经改名直接作为 F2 的输入",
            "compatibility_note": "两端均使用规范化符号 y，单位 V、标量形状和 inference 作用域保持一致",
            "source_refs": ["source-A:p1:eq1", "source-A:p1:eq2"],
            "carried_conditions": [condition] if carry_condition else [],
        }
    ]
    data["terminal_outputs"] = [
        {
            "formula_id": "F2",
            "symbol": "z",
            "technical_use": "作为执行器控制接口最终采用的设定值",
            "source_refs": ["source-A:p1:eq2"],
        }
    ]
    for check in data["adversarial_checks"]:
        check["affected_formulas"] = ["F1", "F2"]
        check["case"] += "，并沿依赖边核对 F2 的下游响应"
        check["expected"] += "，且 F2 输出按偏置关系同步变化"
        check["observed"] += "，F2 的代入结果与依赖关系一致"
    data["independent_reconstruction"].update({
        "formula_ids": ["F1", "F2"],
        "edge_ids": ["E1"],
        "reconstructed_paths": [
            {
                "id": "P1",
                "formula_ids": ["F1", "F2"],
                "edge_ids": ["E1"],
                "narrative": "原始观测量 x 先经 F1 比例映射得到 y，再沿 E1 直接进入 F2 并产生最终设定值 z",
            }
        ],
    })
    return data


class FormulaChainCheckTests(unittest.TestCase):
    def test_template_is_valid(self) -> None:
        errors, warnings, counts = validate(template())
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(counts["formulas"], 1)

    def test_valid_two_formula_chain_with_condition_propagation(self) -> None:
        errors, warnings, counts = validate(two_formula_chain())
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(counts["edges"], 1)

    def test_rejects_shallow_pass_note(self) -> None:
        data = template()
        data["formulas"][0]["check_notes"]["algebra_relation"] = "检查通过"
        errors, _, _ = validate(data)
        self.assertTrue(any("check_notes.algebra_relation" in error for error in errors))

    def test_rejects_na_for_core_formula_check(self) -> None:
        data = template()
        data["formulas"][0]["checks"]["units_dimensions"] = "NA"
        data["formulas"][0]["check_notes"]["units_dimensions"] = (
            "该示例变量均为无量纲量，因此把本项暂时标成不适用"
        )
        errors, _, _ = validate(data)
        self.assertTrue(any("checks.units_dimensions 不允许为 NA" in error for error in errors))

    def test_rejects_missing_dependency_edge(self) -> None:
        data = two_formula_chain()
        data["edges"] = []
        errors, _, _ = validate(data)
        self.assertTrue(
            any("F2 的非原始输入 y 必须恰有一条上游边" in error for error in errors)
        )

    def test_rejects_lost_upstream_assumption(self) -> None:
        data = two_formula_chain(carry_condition=False)
        errors, _, _ = validate(data)
        self.assertTrue(any("carried_conditions 未继承 F1 的条件" in error for error in errors))

    def test_rejects_formula_without_per_formula_adversarial_coverage(self) -> None:
        data = two_formula_chain()
        for check in data["adversarial_checks"]:
            check["affected_formulas"] = ["F1"]
        errors, _, _ = validate(data)
        self.assertTrue(any("F2 缺少状态为 PASS" in error for error in errors))

    def test_rejects_failed_adversarial_check_even_with_issue(self) -> None:
        data = template()
        data["adversarial_checks"][0]["status"] = "FAIL"
        data["issues"] = [{
            "id": "I1",
            "severity": "P2",
            "status": "OPEN",
            "description": "零输入边界下的技术行为与材料文字说明暂时不一致",
            "required_action": "核对来源页和实现后修正关系并重新执行边界测试",
            "affected_formulas": ["F1"],
            "source_refs": ["source-A:p1:eq1"],
        }]
        errors, _, _ = validate(data)
        self.assertTrue(any("修正并复测为 PASS" in error for error in errors))
        self.assertTrue(any("不得声明 formula_chain_understood=YES" in error for error in errors))

    def test_rejects_unknown_semantic_dimension(self) -> None:
        data = template()
        entry = data["formulas"][0]["semantic_profile"]["statistical_semantics"]
        entry["status"] = "UNKNOWN"
        entry["evidence"] = "材料未说明 x 是随机变量、单次样本还是统计量，当前无法唯一判断"
        errors, _, _ = validate(data)
        self.assertTrue(any("statistical_semantics.status=UNKNOWN" in error for error in errors))
        self.assertTrue(any("没有对应的未关闭 issue" in error for error in errors))

    def test_rejects_verified_semantics_without_test_coverage(self) -> None:
        data = template()
        data["adversarial_checks"][3]["semantic_dimensions"] = []
        errors, _, _ = validate(data)
        self.assertTrue(any("parameter_provenance" in error and "缺少 PASS" in error for error in errors))

    def test_rejects_incompatible_test_type_for_semantic_claim(self) -> None:
        data = template()
        data["adversarial_checks"][3]["type"] = "numeric_spot"
        errors, _, _ = validate(data)
        self.assertTrue(
            any(
                "不能证明语义维度 parameter_provenance" in error
                for error in errors
            )
        )

    def test_rejects_source_derived_formula_without_derivation_test(self) -> None:
        data = template()
        data["formulas"][0]["origin"]["type"] = "source_derived"
        errors, _, _ = validate(data)
        self.assertTrue(
            any(
                "来源性质 source_derived 缺少专项 PASS 检查: derivation" in error
                for error in errors
            )
        )

    def test_rejects_code_inferred_formula_without_code_alignment(self) -> None:
        data = template()
        data["formulas"][0]["origin"]["type"] = "code_inferred"
        errors, _, _ = validate(data)
        self.assertTrue(
            any(
                "origin.type=code_inferred 时 source_code_alignment 必须为 PASS"
                in error
                for error in errors
            )
        )
        self.assertTrue(
            any(
                "来源性质 code_inferred 缺少专项 PASS 检查: code_trace" in error
                for error in errors
            )
        )

    def test_rejects_objective_relation_without_optimization_proof(self) -> None:
        data = template()
        data["formulas"][0]["relation_type"] = "objective"
        errors, _, _ = validate(data)
        self.assertTrue(
            any(
                "关系类型 objective 要求语义维度 optimization_semantics=VERIFIED"
                in error
                for error in errors
            )
        )
        self.assertTrue(
            any(
                "关系类型 objective 缺少专项 PASS 检查: optimization_behavior"
                in error
                for error in errors
            )
        )

    def test_rejects_semantic_evidence_not_bound_to_formula(self) -> None:
        data = template()
        data["formulas"][0]["semantic_profile"]["parameter_provenance"][
            "source_refs"
        ] = ["source-A:p99"]
        errors, _, _ = validate(data)
        self.assertTrue(
            any("至少一项须与本公式 source_refs 相交" in error for error in errors)
        )

    def test_rejects_edge_evidence_not_bound_to_connected_formulas(self) -> None:
        data = two_formula_chain()
        data["edges"][0]["source_refs"] = ["source-A:p99"]
        errors, _, _ = validate(data)
        self.assertTrue(
            any(
                "至少一项须与上游或下游公式 source_refs 相交" in error
                for error in errors
            )
        )

    def test_rejects_declared_feedback_edge_that_does_not_close_loop(self) -> None:
        data = two_formula_chain()
        data["feedback_loops"] = [
            {
                "id": "L1",
                "edge_ids": ["E1"],
                "initialization": "以来源给出的初始观测值 x 初始化 F1",
                "update_order": "先执行 F1，再沿 E1 执行 F2",
                "termination": "达到材料规定的收敛条件后停止",
                "final_output": "采用 F2 输出 z 作为最终设定值",
                "fixed_quantities": ["比例系数2与固定偏置1"],
                "updated_quantities": ["y 与 z"],
                "loop_invariants": ["单位保持为 V 且变量为标量"],
                "max_iterations": "最多执行100次，超过即报告不收敛",
            }
        ]
        errors, _, _ = validate(data)
        self.assertTrue(any("未实际闭合反馈循环" in error for error in errors))

    def test_rejects_future_review_timestamp(self) -> None:
        data = template()
        data["independent_reconstruction"]["reviewed_at"] = (
            "2099-01-01T00:00:00+08:00"
        )
        errors, _, _ = validate(data)
        self.assertTrue(any("不得为未来时间" in error for error in errors))

    def test_rejects_same_reviewer_despite_case_or_whitespace(self) -> None:
        data = template()
        data["independent_reconstruction"]["reviewer"] = " Reviewer-Name "
        errors, _, _ = validate(data)
        self.assertTrue(
            any("独立重建 reviewer 必须与主审 reviewer 不同" in error for error in errors)
        )

    def test_rejects_empty_review_limitations(self) -> None:
        data = template()
        data["review_conclusion"]["limitations"] = []
        errors, _, _ = validate(data)
        self.assertTrue(
            any("review_conclusion.limitations" in error and "不能为空" in error for error in errors)
        )

    def test_rejects_duplicate_semantic_evidence(self) -> None:
        data = template()
        profile = data["formulas"][0]["semantic_profile"]
        profile["statistical_semantics"]["evidence"] = profile[
            "temporal_sampling_discretization"
        ]["evidence"]
        errors, _, _ = validate(data)
        self.assertTrue(any("完全重复" in error for error in errors))

    def test_rejects_reviewer_hypothesis_as_formula_origin(self) -> None:
        data = template()
        data["formulas"][0]["origin"]["type"] = "reviewer_hypothesis"
        errors, _, _ = validate(data)
        self.assertTrue(any("reviewer_hypothesis" in error for error in errors))

    def test_rejects_incomplete_independent_reconstruction(self) -> None:
        data = two_formula_chain()
        data["independent_reconstruction"]["edge_ids"] = []
        errors, _, _ = validate(data)
        self.assertTrue(any("edge_ids 必须与依赖边集合完全一致" in error for error in errors))

    def test_rejects_path_summary_without_structured_relation_coverage(self) -> None:
        data = two_formula_chain()
        data["independent_reconstruction"]["reconstructed_paths"] = [
            "F1 和 F2 的公式关系经独立检查后确认一致"
        ]
        errors, _, _ = validate(data)
        self.assertTrue(any("不得只写结论性路径摘要" in error for error in errors))

    def test_rejects_reconstruction_path_missing_edge(self) -> None:
        data = two_formula_chain()
        data["independent_reconstruction"]["reconstructed_paths"][0]["edge_ids"] = []
        errors, _, _ = validate(data)
        self.assertTrue(any("缺少连接相邻公式 F1->F2" in error for error in errors))

    def test_rejects_ungrounded_dependency_edge(self) -> None:
        data = two_formula_chain()
        del data["edges"][0]["source_refs"]
        data["edges"][0]["compatibility_note"] = "一致"
        errors, _, _ = validate(data)
        self.assertTrue(any("compatibility_note 必须是具体说明" in error for error in errors))
        self.assertTrue(any("source_refs 必须是数组" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
