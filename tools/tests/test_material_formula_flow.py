from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import formula_chain_check  # noqa: E402
import material_intake  # noqa: E402
import material_review  # noqa: E402


def run_quiet(function, arguments: list[str]) -> int:
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        return function(arguments)


def make_two_formula_ledger(
    source_id: str, manifest_hash: str, formula_refs: list[str]
) -> dict:
    first_ref, second_ref = formula_refs
    data = copy.deepcopy(formula_chain_check.template())
    data["case_id"] = "material-formula-flow"
    data["material_manifest_sha256"] = manifest_hash
    data["symbols"][0]["source_refs"] = [f"{source_id}:line2:input-x"]
    data["symbols"][1].update({
        "kind": "intermediate",
        "source_refs": [first_ref],
    })
    data["symbols"].append({
        "symbol": "z",
        "meaning": "由中间控制量加上固定偏置得到的最终执行器设定值",
        "kind": "final_output",
        "unit": "V",
        "shape": "scalar",
        "domain": "real",
        "scope": "inference",
        "source_refs": [second_ref],
    })
    data["formulas"][0]["source_refs"] = [first_ref]
    data["formulas"][0]["origin"].update({
        "evidence": f"公式由 {first_ref} 直接给出，未作静默修正或补写",
        "source_refs": [first_ref],
    })
    for dimension in ("parameter_provenance", "numerical_semantics"):
        data["formulas"][0]["semantic_profile"][dimension]["source_refs"] = [
            first_ref
        ]
    data["formulas"][0]["check_notes"]["transcription"] = (
        f"已逐字符对照 {first_ref} 核对等号、系数2及变量 x、y"
    )
    second = copy.deepcopy(data["formulas"][0])
    second.update({
        "id": "F2",
        "source_refs": [second_ref],
        "expression": "z = y + 1",
        "meaning": "在中间控制输入量上加入固定偏置以得到最终执行器设定值",
        "inputs": ["y"],
        "outputs": ["z"],
    })
    second["origin"] = {
        "type": "source_explicit",
        "evidence": f"公式由 {second_ref} 直接给出，未作静默修正或补写",
        "source_refs": [second_ref],
    }
    for dimension in ("parameter_provenance", "numerical_semantics"):
        second["semantic_profile"][dimension]["source_refs"] = [second_ref]
    second["check_notes"]["transcription"] = (
        f"已逐字符对照 {second_ref} 核对加号、常数1及变量 y、z"
    )
    second["check_notes"]["technical_semantics"] = (
        "该偏置映射把中间控制量转换为执行器最终采用的接口设定值"
    )
    data["formulas"].append(second)
    data["edges"] = [{
        "id": "E1",
        "from_formula": "F1",
        "output": "y",
        "to_formula": "F2",
        "input": "y",
        "transformation": "direct",
        "meaning": "F1 的中间控制量不经改名直接成为 F2 的输入量",
        "compatibility_note": "两端均使用规范化符号 y，单位 V、标量形状和 inference 作用域保持一致",
        "source_refs": [first_ref, second_ref],
        "carried_conditions": [],
    }]
    data["terminal_outputs"] = [{
        "formula_id": "F2",
        "symbol": "z",
        "technical_use": "作为执行器控制接口最终采用的设定值",
        "source_refs": [second_ref],
    }]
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
                "narrative": "原始观测量 x 经 F1 产生 y，随后沿 E1 作为 F2 输入并得到最终执行器设定值 z",
            }
        ],
    })
    return data


class MaterialFormulaFlowTests(unittest.TestCase):
    def test_material_review_and_formula_binding_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "technical_material.md"
            source.write_text(
                "# 控制关系\n\nF1: y = 2x\n\nF2: z = y + 1\n",
                encoding="utf-8",
            )
            output = root / "intake"
            self.assertEqual(
                run_quiet(
                    material_intake.main,
                    [str(source), "--output-dir", str(output)],
                ),
                0,
            )
            manifest_path = output / "material_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source_id = manifest["sources"][0]["source_id"]
            refs = [f"{source_id}:line3:eq1", f"{source_id}:line5:eq2"]

            self.assertEqual(
                run_quiet(
                    material_review.main,
                    ["check", "--manifest", str(manifest_path)],
                ),
                1,
            )

            shallow_review = root / "shallow_review.json"
            shallow_review.write_text(
                json.dumps({
                    "reviews": [],
                    "source_reviews": [{
                        "source_id": source_id,
                        "status": "REVIEWED",
                        "notes": ["无问题"],
                        "formula_presence": "PRESENT",
                        "formula_refs": refs,
                    }],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(
                run_quiet(
                    material_review.main,
                    [
                        "apply", "--manifest", str(manifest_path),
                        "--review-file", str(shallow_review),
                        "--reviewer", "flow-test",
                    ],
                ),
                2,
            )

            detailed_review = root / "detailed_review.json"
            detailed_review.write_text(
                json.dumps({
                    "reviews": [],
                    "source_reviews": [{
                        "source_id": source_id,
                        "status": "REVIEWED",
                        "notes": [
                            "逐行核对两个等式、变量首次出现位置、上下游使用及常数项，未发现转录缺失"
                        ],
                        "formula_presence": "PRESENT",
                        "formula_refs": refs,
                    }],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            self.assertEqual(
                run_quiet(
                    material_review.main,
                    [
                        "apply", "--manifest", str(manifest_path),
                        "--review-file", str(detailed_review),
                        "--reviewer", "flow-test",
                    ],
                ),
                0,
            )
            self.assertEqual(
                run_quiet(
                    material_review.main,
                    ["check", "--manifest", str(manifest_path)],
                ),
                0,
            )

            manifest_hash = material_review.sha256_file(manifest_path)
            ledger = make_two_formula_ledger(source_id, manifest_hash, refs)
            structural_errors, _, _ = formula_chain_check.validate(ledger)
            self.assertEqual(structural_errors, [])
            binding_errors, _, counts = formula_chain_check.bind_to_manifest(
                ledger, manifest_path
            )
            self.assertEqual(binding_errors, [])
            self.assertEqual(counts["manifest_formula_refs"], 2)
            self.assertEqual(counts["covered_formula_refs"], 2)

            ledger_path = root / "formula_chain_ledger.json"
            ledger_path.write_text(
                json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.assertEqual(
                run_quiet(
                    formula_chain_check.main,
                    [str(ledger_path), "--manifest", str(manifest_path)],
                ),
                0,
            )

            wrong_manifest = copy.deepcopy(ledger)
            wrong_manifest["material_manifest_sha256"] = "0" * 64
            errors, _, _ = formula_chain_check.bind_to_manifest(
                wrong_manifest, manifest_path
            )
            self.assertTrue(any("与本次材料清单不一致" in error for error in errors))

            omitted_formula = copy.deepcopy(ledger)
            omitted_formula["formulas"][1]["source_refs"] = [refs[0]]
            errors, _, _ = formula_chain_check.bind_to_manifest(
                omitted_formula, manifest_path
            )
            self.assertTrue(any("未进入公式关系账本" in error for error in errors))
            self.assertTrue(any("重复占用" in error for error in errors))

            foreign_evidence = copy.deepcopy(ledger)
            foreign_evidence["edges"][0]["source_refs"] = [
                "unrelated-material:p9:eq7"
            ]
            errors, _, _ = formula_chain_check.bind_to_manifest(
                foreign_evidence, manifest_path
            )
            self.assertTrue(
                any("材料清单之外的证据来源" in error for error in errors)
            )


if __name__ == "__main__":
    unittest.main()
