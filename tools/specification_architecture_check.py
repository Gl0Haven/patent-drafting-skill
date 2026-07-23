#!/usr/bin/env python3
"""Validate the reusable, case-neutral Chinese patent specification architecture."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEMPLATE = ROOT / "templates" / "specification_architecture.json"

TOP_LEVEL_KEYS = {
    "schema_version",
    "template_type",
    "source_policy",
    "sections",
    "solution_layers",
    "step_microstructure",
    "traceability",
    "formula_policy",
    "domain_adapters",
    "few_shot_learning_policy",
    "leakage_guard",
}

SECTION_ORDER = [
    "title_and_technical_field",
    "background",
    "invention_content",
    "drawings",
    "embodiments",
    "alternatives_and_scope",
]

SOLUTION_LAYER_ORDER = [
    "technical_problem_model",
    "general_solution",
    "step_mechanisms",
    "formal_detail",
    "embodiment_instantiation",
]

TRACEABILITY_PATHS = {
    "problem_solution_effect": [
        "background_limitation",
        "technical_problem",
        "technical_feature",
        "step_result",
        "technical_effect",
        "claim_support",
    ],
    "data_flow": [
        "technical_input",
        "processing_operation",
        "intermediate_output",
        "next_step_input",
        "final_output",
        "technical_use",
    ],
    "formal_chain": [
        "source_or_definition",
        "formal_input",
        "relation_or_structure",
        "formal_output",
        "consumer",
        "technical_meaning",
    ],
    "cross_document": [
        "method_step",
        "system_module",
        "drawing_node",
        "embodiment_evidence",
        "claim_feature",
    ],
}

DOMAIN_ADAPTERS = {
    "communications_and_signal_processing",
    "artificial_intelligence_and_networks",
    "physical_device_and_process",
    "cross_domain_composite",
}

REQUIRED_FORMULA_SLOTS = {
    "semantic_name",
    "source_or_derivation_status",
    "input",
    "relation",
    "output",
    "symbol_scope",
    "conditions_and_boundaries",
    "upstream_producer",
    "downstream_consumer",
    "technical_meaning",
}

WINDOWS_ABSOLUTE_PATH = re.compile(r"(?i)(?:^|[\s\"'])[a-z]:[\\/]")
UNC_PATH = re.compile(r"(?:^|[\s\"'])\\\\[^\\\s]+\\")
REFERENCE_FILENAME = re.compile(
    r"(?i)(?:^|[\\/])[^\\/\n]+\.(?:docx?|pdf|pptx?|xlsx?)(?:$|[\s\"'])"
)


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonempty_string_list(value: Any, minimum: int = 1) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= minimum
        and all(_nonempty_string(item) for item in value)
    )


def _walk_strings(value: Any, location: str = "$"):
    if isinstance(value, str):
        yield location, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_strings(item, f"{location}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_strings(item, f"{location}.{key}")


def validate_architecture(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["根节点必须为 JSON 对象。"]

    actual_keys = set(data)
    missing_keys = TOP_LEVEL_KEYS - actual_keys
    unknown_keys = actual_keys - TOP_LEVEL_KEYS
    if missing_keys:
        errors.append(f"缺少顶层字段：{sorted(missing_keys)}")
    if unknown_keys:
        errors.append(f"出现未声明的顶层字段：{sorted(unknown_keys)}")

    if data.get("schema_version") != 1:
        errors.append("schema_version 必须为 1。")
    if data.get("template_type") != "ABSTRACT_CN_SPECIFICATION_ARCHITECTURE":
        errors.append("template_type 不正确。")

    source_policy = data.get("source_policy")
    if not isinstance(source_policy, dict):
        errors.append("source_policy 必须为对象。")
    else:
        sources = set(source_policy.get("case_fact_sources", []))
        if sources != {"CURRENT_CASE_MATERIAL", "TRACEABLE_USER_CONFIRMATION"}:
            errors.append("技术事实来源只能是当前案件材料或可追溯用户确认。")
        if source_policy.get("exemplar_role") != "WRITING_MOVE_ONLY":
            errors.append("参考样本只能承担 WRITING_MOVE_ONLY。")
        if set(source_policy.get("missing_fact_actions", [])) != {
            "ASK_USER",
            "HOLD",
            "OMIT",
        }:
            errors.append("缺失事实动作必须完整包含 ASK_USER/HOLD/OMIT。")

    sections = data.get("sections")
    if not isinstance(sections, list):
        errors.append("sections 必须为数组。")
    else:
        section_ids = [
            item.get("id") if isinstance(item, dict) else None for item in sections
        ]
        if section_ids != SECTION_ORDER:
            errors.append(
                f"章节顺序必须为 {SECTION_ORDER}，当前为 {section_ids}。"
            )
        for index, section in enumerate(sections):
            if not isinstance(section, dict):
                errors.append(f"sections[{index}] 必须为对象。")
                continue
            prefix = f"sections[{index}]"
            if not _nonempty_string(section.get("purpose")):
                errors.append(f"{prefix}.purpose 不能为空。")
            if not _nonempty_string_list(section.get("required_questions"), 2):
                errors.append(f"{prefix}.required_questions 至少需要两个问题。")
            if not _nonempty_string_list(section.get("required_elements"), 2):
                errors.append(f"{prefix}.required_elements 至少需要两个要素。")
            if not _nonempty_string_list(section.get("forbidden_shortcuts"), 1):
                errors.append(f"{prefix}.forbidden_shortcuts 至少需要一个反例。")

    layers = data.get("solution_layers")
    if not isinstance(layers, list):
        errors.append("solution_layers 必须为数组。")
    else:
        layer_ids = [
            item.get("id") if isinstance(item, dict) else None for item in layers
        ]
        if layer_ids != SOLUTION_LAYER_ORDER:
            errors.append(
                f"方案层顺序必须为 {SOLUTION_LAYER_ORDER}，当前为 {layer_ids}。"
            )
        for index, layer in enumerate(layers):
            if not isinstance(layer, dict):
                errors.append(f"solution_layers[{index}] 必须为对象。")
                continue
            if not _nonempty_string(layer.get("purpose")):
                errors.append(f"solution_layers[{index}].purpose 不能为空。")
            if not _nonempty_string_list(layer.get("required_slots"), 4):
                errors.append(
                    f"solution_layers[{index}].required_slots 至少需要四个槽位。"
                )

    micro = data.get("step_microstructure")
    if not isinstance(micro, dict):
        errors.append("step_microstructure 必须为对象。")
    else:
        required_slots = set(micro.get("required_slots", []))
        if required_slots != {"input", "operation", "output", "downstream_use"}:
            errors.append("步骤微结构必须闭合 input/operation/output/downstream_use。")
        if micro.get("wide_then_detailed") != "CONDITIONAL_STRATEGY":
            errors.append("先宽后细必须标记为 CONDITIONAL_STRATEGY。")
        if "FORMULA_LABEL_ONLY" not in set(micro.get("prohibited_substitutes", [])):
            errors.append("必须禁止用公式编号单独替代技术说明。")

    paths = (
        data.get("traceability", {}).get("paths")
        if isinstance(data.get("traceability"), dict)
        else None
    )
    if not isinstance(paths, dict):
        errors.append("traceability.paths 必须为对象。")
    else:
        if set(paths) != set(TRACEABILITY_PATHS):
            errors.append("traceability.paths 的路径集合不完整或包含未知路径。")
        for name, expected in TRACEABILITY_PATHS.items():
            if paths.get(name) != expected:
                errors.append(f"追踪链 {name} 必须保持完整顺序 {expected}。")

    formula = data.get("formula_policy")
    if not isinstance(formula, dict):
        errors.append("formula_policy 必须为对象。")
    else:
        if formula.get("overview_strategy_status") != "CONDITIONAL_STRATEGY":
            errors.append("无公式/低符号总述只能是条件性写作策略。")
        if formula.get("equation_labels") != "ALLOWED_WHEN_USEFUL":
            errors.append("式号必须允许按需作为定位锚点，不能全局禁止。")
        if formula.get("semantic_name_when_referenced") != "REQUIRED":
            errors.append("引用公式时必须给出语义名称。")
        slots = set(formula.get("required_formula_slots", []))
        if slots != REQUIRED_FORMULA_SLOTS:
            errors.append("公式公开槽位不完整或包含未声明槽位。")

    adapters = data.get("domain_adapters")
    if not isinstance(adapters, dict):
        errors.append("domain_adapters 必须为对象。")
    else:
        if set(adapters) != DOMAIN_ADAPTERS:
            errors.append(
                f"领域适配器必须完整包含 {sorted(DOMAIN_ADAPTERS)}。"
            )
        for name, adapter in adapters.items():
            if not isinstance(adapter, dict):
                errors.append(f"领域适配器 {name} 必须为对象。")
                continue
            for field, minimum in (
                ("trigger_evidence", 1),
                ("added_questions", 2),
                ("logic_order", 5),
                ("required_interfaces", 2),
                ("do_not_assume", 3),
            ):
                if not _nonempty_string_list(adapter.get(field), minimum):
                    errors.append(
                        f"领域适配器 {name}.{field} 至少需要 {minimum} 项。"
                    )

    few_shot = data.get("few_shot_learning_policy")
    if not isinstance(few_shot, dict):
        errors.append("few_shot_learning_policy 必须为对象。")
    else:
        levels = few_shot.get("epistemic_levels", {})
        if levels.get("2_to_5_independent_samples") != "FEW_SHOT_HYPOTHESIS":
            errors.append("2—5 个独立样本只能形成 FEW_SHOT_HYPOTHESIS。")
        if levels.get("more_than_5_independent_samples") != "MULTI_SAMPLE_HYPOTHESIS":
            errors.append("多于 5 个独立样本应标记 MULTI_SAMPLE_HYPOTHESIS。")
        abstraction = set(few_shot.get("abstraction_requirements", []))
        required_abstraction = {
            "INVARIANTS_SUPPORTED_BY_ALL_SAMPLES",
            "CURRENT_CASE_ONLY_VARIABLE_SLOTS",
            "AT_LEAST_TWO_RIVAL_HYPOTHESES",
            "LEAVE_ONE_OUT_RECONSTRUCTION",
        }
        if not required_abstraction.issubset(abstraction):
            errors.append("少样本抽象缺少不变量、槽位、竞争假设或留一重建。")
        if few_shot.get("falsification_tests") != {
            "LEXICAL_DECOY": "REJECT",
            "RELATION_SWAP": "REJECT",
            "MISSING_REQUIRED_SLOT": "HOLD",
        }:
            errors.append("少样本证伪测试及其预期决策不正确。")
        activation = set(few_shot.get("activation_requirements", []))
        if activation != {
            "INDEPENDENT_HELD_OUT_PASS",
            "INDEPENDENT_ADVERSARIAL_PASS",
            "NO_CRITICAL_REGRESSION",
            "EXPLICIT_HUMAN_APPROVAL",
        }:
            errors.append("规则启用必须同时满足独立留出、对抗、无回归和人工批准。")

    guard = data.get("leakage_guard")
    if not isinstance(guard, dict):
        errors.append("leakage_guard 必须为对象。")
    else:
        prohibited = set(guard.get("prohibited_persistence", []))
        required_prohibited = {
            "ABSOLUTE_PATH",
            "CASE_IDENTIFIER",
            "REFERENCE_FILENAME",
            "CASE_TECHNICAL_FACT",
            "CASE_PARAMETER_OR_RESULT",
            "VERBATIM_EXEMPLAR_SENTENCE",
        }
        if not required_prohibited.issubset(prohibited):
            errors.append("个案泄漏护栏不完整。")

    for location, text in _walk_strings(data):
        if WINDOWS_ABSOLUTE_PATH.search(text) or UNC_PATH.search(text):
            errors.append(f"{location} 含绝对或 UNC 路径，疑似个案泄漏。")
        if REFERENCE_FILENAME.search(text):
            errors.append(f"{location} 含参考文件名，疑似个案泄漏。")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验说明书抽象架构、领域适配器、少样本约束和防泄漏边界。"
    )
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=DEFAULT_TEMPLATE,
        help="架构 JSON；默认读取 templates/specification_architecture.json",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = parser.parse_args()

    try:
        data = json.loads(args.path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        result = {"status": "FAIL", "path": str(args.path), "errors": [str(exc)]}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"FAIL: {exc}", file=sys.stderr)
        return 2

    errors = validate_architecture(data)
    result = {
        "status": "PASS" if not errors else "FAIL",
        "path": str(args.path),
        "errors": errors,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors:
        print("FAIL")
        for error in errors:
            print(f"- {error}")
    else:
        print(f"PASS: {args.path}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
