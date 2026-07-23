#!/usr/bin/env python3
"""Validate the evidence structure of a patent formula-chain review.

This checker deliberately does not try to prove arbitrary mathematics.  It
checks whether the reviewer left a closed, inspectable dependency ledger that
another reviewer can challenge.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


RELATION_TYPES = {
    "definition",
    "identity",
    "approximation",
    "constraint",
    "objective",
    "update",
    "normalization",
    "boundary",
    "empirical",
    "mapping",
}
FORMULA_ORIGIN_TYPES = {
    "source_explicit",
    "source_derived",
    "code_inferred",
    "author_confirmed",
    "reviewer_hypothesis",
}
CHECK_NAMES = (
    "transcription",
    "symbols",
    "units_dimensions",
    "shape_indices",
    "domain_boundary",
    "algebra_relation",
    "technical_semantics",
    "source_code_alignment",
)
CHECK_STATUSES = {"PASS", "FAIL", "NA"}
NA_ALLOWED_CHECKS = {"source_code_alignment"}
SEMANTIC_DIMENSIONS = (
    "coordinate_index_conventions",
    "temporal_sampling_discretization",
    "statistical_semantics",
    "optimization_semantics",
    "branch_piecewise_semantics",
    "parameter_provenance",
    "numerical_semantics",
    "implementation_order",
)
SEMANTIC_STATUSES = {"VERIFIED", "NOT_APPLICABLE", "UNKNOWN", "CONFLICT"}
ISSUE_SEVERITIES = {"P0", "P1", "P2", "P3"}
ISSUE_STATUSES = {"OPEN", "CONFIRM_REQUIRED", "RESOLVED"}
ADVERSARIAL_TYPES = {
    "boundary",
    "dimension_shape",
    "numeric_spot",
    "derivation",
    "counterfactual",
    "symbol_scope",
    "code_trace",
    "coordinate_convention",
    "temporal_discretization",
    "statistical_assumption",
    "optimization_behavior",
    "branch_coverage",
    "parameter_sensitivity",
    "numeric_stability",
    "execution_order",
}
SEMANTIC_COMPATIBLE_TEST_TYPES = {
    "coordinate_index_conventions": {
        "coordinate_convention",
        "dimension_shape",
        "symbol_scope",
    },
    "temporal_sampling_discretization": {
        "temporal_discretization",
        "execution_order",
        "boundary",
    },
    "statistical_semantics": {
        "statistical_assumption",
        "numeric_spot",
        "counterfactual",
    },
    "optimization_semantics": {
        "optimization_behavior",
        "derivation",
        "counterfactual",
    },
    "branch_piecewise_semantics": {
        "branch_coverage",
        "boundary",
        "counterfactual",
    },
    "parameter_provenance": {
        "parameter_sensitivity",
        "code_trace",
        "derivation",
    },
    "numerical_semantics": {
        "numeric_stability",
        "numeric_spot",
        "boundary",
    },
    "implementation_order": {
        "execution_order",
        "code_trace",
    },
}
ORIGIN_REQUIRED_TEST_TYPES = {
    "source_derived": {"derivation"},
    "code_inferred": {"code_trace"},
}
RELATION_REQUIRED_SEMANTICS = {
    "objective": {"optimization_semantics"},
    "update": {"implementation_order"},
    "normalization": {"numerical_semantics"},
    "empirical": {"parameter_provenance"},
}
RELATION_REQUIRED_TEST_TYPES = {
    "objective": {"optimization_behavior"},
    "update": {"execution_order"},
    "normalization": {"numeric_stability"},
    "empirical": {"parameter_sensitivity"},
}
SHALLOW_TEXT = {
    "ok",
    "pass",
    "passed",
    "checked",
    "已检查",
    "检查通过",
    "正常",
    "无问题",
    "符合",
    "同上",
    "见公式",
}
UNKNOWN_TEXT = {"unknown", "未知", "待定", "tbd", "n/a?"}


def template() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "case_id": "example-case",
        "material_manifest_sha256": "0" * 64,
        "symbols": [
            {
                "symbol": "x",
                "meaning": "由传感器取得的待处理标量观测值",
                "kind": "raw_input",
                "unit": "V",
                "shape": "scalar",
                "domain": "real",
                "scope": "inference",
                "source_refs": ["source-A:p1"],
            },
            {
                "symbol": "y",
                "meaning": "经比例映射得到的控制输入量",
                "kind": "final_output",
                "unit": "V",
                "shape": "scalar",
                "domain": "real",
                "scope": "inference",
                "source_refs": ["source-A:p1:eq1"],
            },
        ],
        "raw_inputs": ["x"],
        "formulas": [
            {
                "id": "F1",
                "source_refs": ["source-A:p1:eq1"],
                "expression": "y = 2x",
                "relation_type": "mapping",
                "meaning": "将传感器观测值按固定比例转换为控制输入量",
                "scope": "inference",
                "inputs": ["x"],
                "outputs": ["y"],
                "assumptions": [],
                "output_conditions": [],
                "origin": {
                    "type": "source_explicit",
                    "evidence": "公式由 source-A 第1页公式1直接给出，未作静默修正或补写",
                    "source_refs": ["source-A:p1:eq1"],
                },
                "semantic_profile": {
                    "coordinate_index_conventions": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "该式仅处理两个标量，不含坐标系、轴顺序、方向约定或自由与哑指标",
                        "source_refs": [],
                    },
                    "temporal_sampling_discretization": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "该式为静态比例映射，不含时间状态、采样率、差分、积分或求解步长",
                        "source_refs": [],
                    },
                    "statistical_semantics": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "该式为确定性标量映射，不含随机变量、样本统计量、分布、条件概率或期望",
                        "source_refs": [],
                    },
                    "optimization_semantics": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "该式不是目标函数或优化更新，不涉及决策变量、约束集合、梯度或停止准则",
                        "source_refs": [],
                    },
                    "branch_piecewise_semantics": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "该式只有一个无条件表达式，不含分段条件、分支优先级、并列边界或合并规则",
                        "source_refs": [],
                    },
                    "parameter_provenance": {
                        "status": "VERIFIED",
                        "evidence": "系数2是来源公式明确给出的固定无量纲常数，不是训练、标定或猜测所得参数",
                        "source_refs": ["source-A:p1:eq1"],
                    },
                    "numerical_semantics": {
                        "status": "VERIFIED",
                        "evidence": "按实数标量乘法解释，零输入与代表值代入均不会触发除零、溢出或截断分支",
                        "source_refs": ["source-A:p1:eq1"],
                    },
                    "implementation_order": {
                        "status": "NOT_APPLICABLE",
                        "evidence": "材料没有代码实现或可变状态，该单式不存在执行顺序、原地更新或并发先后语义",
                        "source_refs": [],
                    },
                },
                "checks": {
                    name: ("NA" if name == "source_code_alignment" else "PASS")
                    for name in CHECK_NAMES
                },
                "check_notes": {
                    "transcription": "已对照 source-A 第1页公式1核对等号、系数2及变量 x、y",
                    "symbols": "x 与 y 均已登记含义、状态、作用域及精确来源位置",
                    "units_dimensions": "比例常数无量纲，x 与 y 的单位均为 V，量纲一致",
                    "shape_indices": "x 与 y 均为标量，不存在广播、转置或索引歧义",
                    "domain_boundary": "定义域为实数；已检查零输入与典型正值输入的边界行为",
                    "algebra_relation": "该式为确定性比例映射，不是近似式、约束式或经验拟合式",
                    "technical_semantics": "该映射把传感器观测值转换为执行器接口所需控制输入量",
                    "source_code_alignment": "本示例无代码实现，已按 NA 边界说明记录为人工代入核对",
                },
            }
        ],
        "edges": [],
        "terminal_outputs": [
            {
                "formula_id": "F1",
                "symbol": "y",
                "technical_use": "作为执行器控制接口的输入量",
                "source_refs": ["source-A:p1:eq1"],
            }
        ],
        "unused_outputs": [],
        "feedback_loops": [],
        "adversarial_checks": [
            {
                "id": "T1",
                "type": "boundary",
                "case": "令输入 x 为零，检查映射的零输入行为",
                "expected": "输出 y 为零且不触发未声明分支",
                "observed": "代入后 y 等于零，与预期一致",
                "status": "PASS",
                "affected_formulas": ["F1"],
                "semantic_dimensions": [],
            },
            {
                "id": "T2",
                "type": "dimension_shape",
                "case": "检查比例常数无量纲且输入输出均为标量",
                "expected": "y 与 x 单位相同且运算形状相容",
                "observed": "两者单位均为 V，形状均为 scalar",
                "status": "PASS",
                "affected_formulas": ["F1"],
                "semantic_dimensions": [],
            },
            {
                "id": "T3",
                "type": "numeric_spot",
                "case": "取 x 等于 3 进行简单数值代入",
                "expected": "按 y=2x 应得到 y 等于 6",
                "observed": "手工代入得到 y 等于 6",
                "status": "PASS",
                "affected_formulas": ["F1"],
                "semantic_dimensions": ["numerical_semantics"],
            },
            {
                "id": "T4",
                "type": "parameter_sensitivity",
                "case": "把固定比例系数由材料给出的2替换为未获来源支持的3，比较参数来源和输出变化",
                "expected": "系数3应被判为无来源替换，不能据此改写原式；原式在 x=3 时仍输出 y=6",
                "observed": "来源仅支持系数2；替换为3会得到 y=9，说明参数身份和技术结果均发生变化",
                "status": "PASS",
                "affected_formulas": ["F1"],
                "semantic_dimensions": ["parameter_provenance"],
            },
        ],
        "issues": [],
        "independent_reconstruction": {
            "reviewer": "independent-reviewer-name",
            "reviewed_at": "2026-01-01T00:00:00+08:00",
            "formula_ids": ["F1"],
            "edge_ids": [],
            "reconstructed_paths": [
                {
                    "id": "P1",
                    "formula_ids": ["F1"],
                    "edge_ids": [],
                    "narrative": "原始观测量 x 经 F1 的固定比例映射产生 y，随后直接作为执行器控制接口输入",
                }
            ],
            "disagreements": [],
            "conclusion": "AGREED",
        },
        "review_conclusion": {
            "formula_chain_understood": "YES",
            "reviewer": "reviewer-name",
            "reviewed_at": "2026-01-01T00:00:00+08:00",
            "limitations": [
                "该结论基于当前材料与人工复核证据；结构校验器本身不自动证明任意数学表达式的真伪"
            ],
        },
    }


def is_nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_substantive_text(value: Any) -> bool:
    if not is_nonempty_text(value):
        return False
    normalized = " ".join(value.strip().lower().split())
    return len(normalized) >= 8 and normalized not in SHALLOW_TEXT


def require_text(
    obj: dict[str, Any], key: str, path: str, errors: list[str], substantive: bool = False
) -> str:
    value = obj.get(key)
    valid = is_substantive_text(value) if substantive else is_nonempty_text(value)
    if not valid:
        qualifier = "具体说明" if substantive else "非空字符串"
        errors.append(f"{path}.{key} 必须是{qualifier}")
        return ""
    return value.strip()


def require_list(obj: dict[str, Any], key: str, path: str, errors: list[str]) -> list[Any]:
    value = obj.get(key)
    if not isinstance(value, list):
        errors.append(f"{path}.{key} 必须是数组")
        return []
    return value


def text_list(
    obj: dict[str, Any], key: str, path: str, errors: list[str], *, allow_empty: bool = True
) -> list[str]:
    values = require_list(obj, key, path, errors)
    result: list[str] = []
    for index, value in enumerate(values):
        if not is_nonempty_text(value):
            errors.append(f"{path}.{key}[{index}] 必须是非空字符串")
        else:
            result.append(value.strip())
    if not allow_empty and not result:
        errors.append(f"{path}.{key} 不能为空")
    duplicates = [item for item, count in Counter(result).items() if count > 1]
    if duplicates:
        errors.append(f"{path}.{key} 存在重复值: {', '.join(duplicates)}")
    return result


def has_matching_issue(
    issues: list[dict[str, Any]], formula_id: str, *, unresolved_only: bool = False
) -> bool:
    for issue in issues:
        affected = issue.get("affected_formulas", [])
        if formula_id not in affected:
            continue
        if unresolved_only and issue.get("status") == "RESOLVED":
            continue
        return True
    return False


def validate_timestamp(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return False
    return parsed.astimezone(timezone.utc) <= datetime.now(timezone.utc) + timedelta(
        minutes=5
    )


def is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and value == value.lower()
        and all(character in "0123456789abcdef" for character in value)
    )


def validate(data: Any) -> tuple[list[str], list[str], dict[str, int]]:
    errors: list[str] = []
    warnings: list[str] = []
    counts = {"symbols": 0, "formulas": 0, "edges": 0, "tests": 0, "issues": 0}

    if not isinstance(data, dict):
        return ["账本根节点必须是 JSON 对象"], warnings, counts
    if data.get("schema_version") != 2:
        errors.append("schema_version 必须为 2；旧账本需按当前语义审阅要求重建")
    require_text(data, "case_id", "$", errors)
    manifest_hash = data.get("material_manifest_sha256")
    if not is_sha256(manifest_hash):
        errors.append("$.material_manifest_sha256 必须是 64 位小写 SHA-256")

    raw_issue_items = require_list(data, "issues", "$", errors)
    issues = [item for item in raw_issue_items if isinstance(item, dict)]
    for index, item in enumerate(raw_issue_items):
        if not isinstance(item, dict):
            errors.append(f"$.issues[{index}] 必须是对象")
    counts["issues"] = len(issues)

    issue_ids: set[str] = set()
    unresolved_high = 0
    for index, issue in enumerate(issues):
        path = f"$.issues[{index}]"
        issue_id = require_text(issue, "id", path, errors)
        if issue_id in issue_ids:
            errors.append(f"{path}.id 重复: {issue_id}")
        issue_ids.add(issue_id)
        severity = require_text(issue, "severity", path, errors)
        status = require_text(issue, "status", path, errors)
        if severity and severity not in ISSUE_SEVERITIES:
            errors.append(f"{path}.severity 非法: {severity}")
        if status and status not in ISSUE_STATUSES:
            errors.append(f"{path}.status 非法: {status}")
        require_text(issue, "description", path, errors, substantive=True)
        require_text(issue, "required_action", path, errors, substantive=True)
        text_list(issue, "affected_formulas", path, errors, allow_empty=False)
        text_list(issue, "source_refs", path, errors, allow_empty=False)
        if severity in {"P0", "P1"} and status in {"OPEN", "CONFIRM_REQUIRED"}:
            unresolved_high += 1
            errors.append(f"{path} 存在未关闭的 {severity} 缺口")
        elif severity in {"P2", "P3"} and status in {"OPEN", "CONFIRM_REQUIRED"}:
            warnings.append(f"{path} 存在未关闭的 {severity} 缺口")

    raw_symbols = require_list(data, "symbols", "$", errors)
    symbols: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw_symbols):
        path = f"$.symbols[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        symbol = require_text(item, "symbol", path, errors)
        if not symbol:
            continue
        if symbol in symbols:
            errors.append(f"{path}.symbol 重复: {symbol}")
            continue
        symbols[symbol] = item
        require_text(item, "meaning", path, errors, substantive=True)
        require_text(item, "kind", path, errors)
        for field in ("unit", "shape", "domain", "scope"):
            value = require_text(item, field, path, errors)
            if value.lower() in UNKNOWN_TEXT:
                errors.append(f"{path}.{field} 仍为 UNKNOWN，需形成并关闭相应缺口")
        text_list(item, "source_refs", path, errors, allow_empty=False)
    counts["symbols"] = len(symbols)

    raw_inputs = text_list(data, "raw_inputs", "$", errors)
    for symbol in raw_inputs:
        if symbol not in symbols:
            errors.append(f"$.raw_inputs 引用了未登记符号: {symbol}")

    raw_formulas = require_list(data, "formulas", "$", errors)
    formulas: dict[str, dict[str, Any]] = {}
    producer_by_symbol: dict[str, str] = {}
    formula_inputs: dict[str, list[str]] = {}
    formula_outputs: dict[str, list[str]] = {}
    formula_conditions: dict[str, list[str]] = {}
    formula_semantic_statuses: dict[str, dict[str, str]] = {}
    formula_source_refs_by_id: dict[str, set[str]] = {}
    formula_origin_types: dict[str, str] = {}
    formula_relation_types: dict[str, str] = {}
    failed_formula_ids: set[str] = set()
    for index, item in enumerate(raw_formulas):
        path = f"$.formulas[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        formula_id = require_text(item, "id", path, errors)
        if not formula_id:
            continue
        if formula_id in formulas:
            errors.append(f"{path}.id 重复: {formula_id}")
            continue
        formulas[formula_id] = item
        formula_source_refs = text_list(item, "source_refs", path, errors, allow_empty=False)
        formula_source_refs_by_id[formula_id] = set(formula_source_refs)
        require_text(item, "expression", path, errors)
        relation_type = require_text(item, "relation_type", path, errors)
        formula_relation_types[formula_id] = relation_type
        if relation_type and relation_type not in RELATION_TYPES:
            errors.append(f"{path}.relation_type 非法: {relation_type}")
        require_text(item, "meaning", path, errors, substantive=True)
        require_text(item, "scope", path, errors)
        inputs = text_list(item, "inputs", path, errors)
        outputs = text_list(item, "outputs", path, errors, allow_empty=False)
        assumptions = text_list(item, "assumptions", path, errors)
        output_conditions = text_list(item, "output_conditions", path, errors)
        origin = item.get("origin")
        origin_type = ""
        if not isinstance(origin, dict):
            errors.append(f"{path}.origin 必须是对象")
        else:
            origin_type = require_text(origin, "type", f"{path}.origin", errors)
            if origin_type and origin_type not in FORMULA_ORIGIN_TYPES:
                errors.append(f"{path}.origin.type 非法: {origin_type}")
            require_text(origin, "evidence", f"{path}.origin", errors, substantive=True)
            origin_refs = text_list(
                origin, "source_refs", f"{path}.origin", errors, allow_empty=False
            )
            if origin_refs and not set(origin_refs).intersection(formula_source_refs):
                errors.append(
                    f"{path}.origin.source_refs 至少一项须与公式 source_refs 相交"
                )
            if origin_type == "reviewer_hypothesis":
                errors.append(
                    f"{path}.origin.type 仍为 reviewer_hypothesis；须取得来源或作者确认后再放行"
                )
        formula_origin_types[formula_id] = origin_type

        semantic_profile = item.get("semantic_profile")
        semantic_statuses: dict[str, str] = {}
        if not isinstance(semantic_profile, dict):
            errors.append(f"{path}.semantic_profile 必须是对象")
            semantic_profile = {}
        evidence_seen: dict[str, str] = {}
        for dimension in SEMANTIC_DIMENSIONS:
            dimension_path = f"{path}.semantic_profile.{dimension}"
            entry = semantic_profile.get(dimension)
            if not isinstance(entry, dict):
                errors.append(f"{dimension_path} 必须是对象")
                continue
            status = require_text(entry, "status", dimension_path, errors)
            if status and status not in SEMANTIC_STATUSES:
                errors.append(f"{dimension_path}.status 非法: {status}")
            semantic_statuses[dimension] = status
            evidence = require_text(
                entry, "evidence", dimension_path, errors, substantive=True
            )
            normalized_evidence = " ".join(evidence.lower().split()) if evidence else ""
            if normalized_evidence:
                if normalized_evidence in evidence_seen:
                    errors.append(
                        f"{dimension_path}.evidence 与 {evidence_seen[normalized_evidence]} "
                        "完全重复；须分别说明各语义维度"
                    )
                else:
                    evidence_seen[normalized_evidence] = dimension_path
            semantic_refs = text_list(entry, "source_refs", dimension_path, errors)
            if status == "VERIFIED" and not semantic_refs:
                errors.append(f"{dimension_path}.source_refs 在 VERIFIED 时不能为空")
            if (
                status == "VERIFIED"
                and semantic_refs
                and not set(semantic_refs).intersection(formula_source_refs)
            ):
                errors.append(
                    f"{dimension_path}.source_refs 至少一项须与本公式 source_refs 相交"
                )
            if status in {"UNKNOWN", "CONFLICT"}:
                errors.append(
                    f"{dimension_path}.status={status}，核心语义尚未关闭，不能放行"
                )
                if not has_matching_issue(issues, formula_id, unresolved_only=True):
                    errors.append(
                        f"{dimension_path} 为 {status}，但没有对应的未关闭 issue"
                    )
        extra_dimensions = sorted(set(semantic_profile) - set(SEMANTIC_DIMENSIONS))
        if extra_dimensions:
            errors.append(
                f"{path}.semantic_profile 含未知维度: {', '.join(extra_dimensions)}"
            )
        formula_semantic_statuses[formula_id] = semantic_statuses
        formula_inputs[formula_id] = inputs
        formula_outputs[formula_id] = outputs
        # Downstream use must inherit both the assumptions under which the
        # upstream formula is valid and any conditions attached to its output.
        formula_conditions[formula_id] = list(
            dict.fromkeys(assumptions + output_conditions)
        )
        for symbol in inputs + outputs:
            if symbol not in symbols:
                errors.append(f"{path} 引用了未登记符号: {symbol}")
        for output in outputs:
            if output in producer_by_symbol:
                errors.append(
                    f"{path}.outputs 的 {output} 已由 {producer_by_symbol[output]} 产生；"
                    "状态变化须使用不同规范化符号"
                )
            else:
                producer_by_symbol[output] = formula_id
        checks = item.get("checks")
        if not isinstance(checks, dict):
            errors.append(f"{path}.checks 必须是对象")
            checks = {}
        notes = item.get("check_notes", {})
        if not isinstance(notes, dict):
            errors.append(f"{path}.check_notes 必须是对象")
            notes = {}
        for name in CHECK_NAMES:
            status = checks.get(name)
            if status not in CHECK_STATUSES:
                errors.append(f"{path}.checks.{name} 必须为 PASS、FAIL 或 NA")
                continue
            if status == "NA" and name not in NA_ALLOWED_CHECKS:
                errors.append(
                    f"{path}.checks.{name} 不允许为 NA；即使对象为无量纲、标量或"
                    "逻辑关系，也必须给出适用性判断和 PASS 证据"
                )
            if not is_substantive_text(notes.get(name)):
                errors.append(
                    f"{path}.check_notes.{name} 必须给出可复核证据，不能只写状态或笼统结论"
                )
            if status == "FAIL":
                failed_formula_ids.add(formula_id)
        if origin_type == "code_inferred" and checks.get("source_code_alignment") != "PASS":
            errors.append(
                f"{path}.origin.type=code_inferred 时 source_code_alignment 必须为 PASS"
            )
        if assumptions and not is_substantive_text("; ".join(assumptions)):
            errors.append(f"{path}.assumptions 说明过于笼统")
    counts["formulas"] = len(formulas)
    if not formulas:
        errors.append("$.formulas 不能为空；无公式案件不应建立公式链账本")

    raw_edges = require_list(data, "edges", "$", errors)
    edges: dict[str, dict[str, Any]] = {}
    incoming: dict[tuple[str, str], list[str]] = defaultdict(list)
    for index, item in enumerate(raw_edges):
        path = f"$.edges[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        edge_id = require_text(item, "id", path, errors)
        if not edge_id:
            continue
        if edge_id in edges:
            errors.append(f"{path}.id 重复: {edge_id}")
            continue
        edges[edge_id] = item
        from_formula = require_text(item, "from_formula", path, errors)
        output = require_text(item, "output", path, errors)
        to_formula = require_text(item, "to_formula", path, errors)
        input_symbol = require_text(item, "input", path, errors)
        require_text(item, "transformation", path, errors)
        require_text(item, "meaning", path, errors, substantive=True)
        require_text(item, "compatibility_note", path, errors, substantive=True)
        edge_refs = text_list(item, "source_refs", path, errors, allow_empty=False)
        carried = text_list(item, "carried_conditions", path, errors)
        if from_formula not in formulas:
            errors.append(f"{path}.from_formula 不存在: {from_formula}")
        elif output not in formula_outputs.get(from_formula, []):
            errors.append(f"{path}.output 不是 {from_formula} 的输出: {output}")
        if to_formula not in formulas:
            errors.append(f"{path}.to_formula 不存在: {to_formula}")
        elif input_symbol not in formula_inputs.get(to_formula, []):
            errors.append(f"{path}.input 不是 {to_formula} 的输入: {input_symbol}")
        endpoint_refs = formula_source_refs_by_id.get(from_formula, set()) | formula_source_refs_by_id.get(
            to_formula, set()
        )
        if edge_refs and endpoint_refs and not set(edge_refs).intersection(endpoint_refs):
            errors.append(
                f"{path}.source_refs 至少一项须与上游或下游公式 source_refs 相交"
            )
        expected_conditions = set(formula_conditions.get(from_formula, []))
        missing_conditions = expected_conditions - set(carried)
        if missing_conditions:
            errors.append(
                f"{path}.carried_conditions 未继承 {from_formula} 的条件: "
                + ", ".join(sorted(missing_conditions))
            )
        incoming[(to_formula, input_symbol)].append(edge_id)
    counts["edges"] = len(edges)

    raw_terminal = require_list(data, "terminal_outputs", "$", errors)
    terminal: set[tuple[str, str]] = set()
    for index, item in enumerate(raw_terminal):
        path = f"$.terminal_outputs[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        formula_id = require_text(item, "formula_id", path, errors)
        symbol = require_text(item, "symbol", path, errors)
        require_text(item, "technical_use", path, errors, substantive=True)
        terminal_refs = text_list(item, "source_refs", path, errors, allow_empty=False)
        if (
            terminal_refs
            and formula_id in formula_source_refs_by_id
            and not set(terminal_refs).intersection(formula_source_refs_by_id[formula_id])
        ):
            errors.append(f"{path}.source_refs 至少一项须与终端公式 source_refs 相交")
        if formula_id not in formulas or symbol not in formula_outputs.get(formula_id, []):
            errors.append(f"{path} 未引用有效的公式输出: {formula_id}.{symbol}")
        terminal.add((formula_id, symbol))

    raw_unused = require_list(data, "unused_outputs", "$", errors)
    unused: set[tuple[str, str]] = set()
    for index, item in enumerate(raw_unused):
        path = f"$.unused_outputs[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        formula_id = require_text(item, "formula_id", path, errors)
        symbol = require_text(item, "symbol", path, errors)
        require_text(item, "reason", path, errors, substantive=True)
        if formula_id not in formulas or symbol not in formula_outputs.get(formula_id, []):
            errors.append(f"{path} 未引用有效的公式输出: {formula_id}.{symbol}")
        unused.add((formula_id, symbol))

    for formula_id, inputs in formula_inputs.items():
        for input_symbol in inputs:
            links = incoming.get((formula_id, input_symbol), [])
            if input_symbol in raw_inputs:
                if links:
                    errors.append(
                        f"{formula_id} 的原始输入 {input_symbol} 同时声明了上游边: {', '.join(links)}"
                    )
                continue
            if len(links) != 1:
                errors.append(
                    f"{formula_id} 的非原始输入 {input_symbol} 必须恰有一条上游边，当前为 {len(links)}"
                )
    for formula_id, outputs in formula_outputs.items():
        for output in outputs:
            key = (formula_id, output)
            destinations = sum(
                1
                for edge in edges.values()
                if edge.get("from_formula") == formula_id and edge.get("output") == output
            )
            if not destinations and key not in terminal and key not in unused:
                errors.append(f"{formula_id} 的输出 {output} 既未被消费，也未声明为最终/未使用输出")

    raw_loops = require_list(data, "feedback_loops", "$", errors)
    removed_feedback_edges: set[str] = set()
    feedback_edge_owner: dict[str, str] = {}
    loop_ids: set[str] = set()
    for index, item in enumerate(raw_loops):
        path = f"$.feedback_loops[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        loop_id = require_text(item, "id", path, errors)
        if loop_id in loop_ids:
            errors.append(f"{path}.id 重复: {loop_id}")
        loop_ids.add(loop_id)
        edge_ids = text_list(item, "edge_ids", path, errors, allow_empty=False)
        for edge_id in edge_ids:
            if edge_id not in edges:
                errors.append(f"{path}.edge_ids 引用了不存在的边: {edge_id}")
            if edge_id in feedback_edge_owner:
                errors.append(
                    f"{path}.edge_ids 的 {edge_id} 已属于反馈环 {feedback_edge_owner[edge_id]}"
                )
            feedback_edge_owner[edge_id] = loop_id
            removed_feedback_edges.add(edge_id)
        for field in ("initialization", "update_order", "termination", "final_output"):
            require_text(item, field, path, errors, substantive=True)
        for field in ("fixed_quantities", "updated_quantities", "loop_invariants"):
            text_list(item, field, path, errors, allow_empty=False)
        require_text(item, "max_iterations", path, errors, substantive=True)

    graph: dict[str, set[str]] = {formula_id: set() for formula_id in formulas}
    indegree = {formula_id: 0 for formula_id in formulas}
    for edge_id, edge in edges.items():
        if edge_id in removed_feedback_edges:
            continue
        source = edge.get("from_formula")
        target = edge.get("to_formula")
        if source not in graph or target not in graph or target in graph[source]:
            continue
        graph[source].add(target)
        indegree[target] += 1

    def path_exists(start: str, target: str) -> bool:
        if start == target:
            return True
        seen = {start}
        pending = [start]
        while pending:
            node = pending.pop()
            for successor in graph.get(node, set()):
                if successor == target:
                    return True
                if successor not in seen:
                    seen.add(successor)
                    pending.append(successor)
        return False

    for edge_id in sorted(removed_feedback_edges):
        edge = edges.get(edge_id)
        if not edge:
            continue
        source = edge.get("from_formula")
        target = edge.get("to_formula")
        if source in graph and target in graph and not path_exists(target, source):
            errors.append(
                f"反馈边 {edge_id} 删除后不存在 {target}->{source} 的正向依赖路径；"
                "该边未实际闭合反馈循环"
            )
    queue = deque(node for node, degree in indegree.items() if degree == 0)
    visited = 0
    while queue:
        node = queue.popleft()
        visited += 1
        for target in graph[node]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(formulas):
        cyclic = sorted(node for node, degree in indegree.items() if degree > 0)
        errors.append("存在未由 feedback_loops 声明的公式循环: " + ", ".join(cyclic))

    for formula_id in failed_formula_ids:
        if not has_matching_issue(issues, formula_id, unresolved_only=True):
            errors.append(f"{formula_id} 含 FAIL 检查，但没有对应的未关闭 issue")

    raw_tests = require_list(data, "adversarial_checks", "$", errors)
    test_types: set[str] = set()
    passed_test_types_by_formula: dict[str, set[str]] = defaultdict(set)
    passed_semantic_dimensions_by_formula: dict[str, set[str]] = defaultdict(set)
    failed_test_ids: set[str] = set()
    test_ids: set[str] = set()
    for index, item in enumerate(raw_tests):
        path = f"$.adversarial_checks[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path} 必须是对象")
            continue
        test_id = require_text(item, "id", path, errors)
        if test_id in test_ids:
            errors.append(f"{path}.id 重复: {test_id}")
        test_ids.add(test_id)
        test_type = require_text(item, "type", path, errors)
        if test_type and test_type not in ADVERSARIAL_TYPES:
            errors.append(f"{path}.type 非法: {test_type}")
        test_types.add(test_type)
        for field in ("case", "expected", "observed"):
            require_text(item, field, path, errors, substantive=True)
        status = require_text(item, "status", path, errors)
        if status not in {"PASS", "FAIL"}:
            errors.append(f"{path}.status 必须为 PASS 或 FAIL")
        affected = text_list(item, "affected_formulas", path, errors, allow_empty=False)
        semantic_dimensions = text_list(item, "semantic_dimensions", path, errors)
        for dimension in semantic_dimensions:
            if dimension not in SEMANTIC_DIMENSIONS:
                errors.append(f"{path}.semantic_dimensions 含未知维度: {dimension}")
        for formula_id in affected:
            if formula_id not in formulas:
                errors.append(f"{path}.affected_formulas 引用了不存在的公式: {formula_id}")
                continue
            if status == "PASS" and test_type in ADVERSARIAL_TYPES:
                passed_test_types_by_formula[formula_id].add(test_type)
                for dimension in semantic_dimensions:
                    if dimension not in SEMANTIC_DIMENSIONS:
                        continue
                    dimension_status = formula_semantic_statuses.get(formula_id, {}).get(
                        dimension
                    )
                    if dimension_status != "VERIFIED":
                        errors.append(
                            f"{path} 声称覆盖 {formula_id}.{dimension}，但该维度状态为 "
                            f"{dimension_status or '<missing>'}"
                        )
                    elif test_type not in SEMANTIC_COMPATIBLE_TEST_TYPES[dimension]:
                        errors.append(
                            f"{path}.type={test_type} 不能证明语义维度 {dimension}；"
                            "须使用与该语义相匹配的对抗检查类型"
                        )
                    else:
                        passed_semantic_dimensions_by_formula[formula_id].add(dimension)
            if status == "FAIL":
                failed_test_ids.add(test_id or path)
                if not has_matching_issue(issues, formula_id, unresolved_only=True):
                    errors.append(f"{path} 为 FAIL，但 {formula_id} 没有对应的未关闭 issue")
        if status == "FAIL":
            errors.append(f"{path} 当前为 FAIL，必须修正并复测为 PASS 后才能通过门禁")
    counts["tests"] = len(raw_tests)
    if len(raw_tests) < 3:
        errors.append("$.adversarial_checks 至少需要三项")
    for required_type in ("boundary", "dimension_shape"):
        if required_type not in test_types:
            errors.append(f"$.adversarial_checks 缺少必需类型: {required_type}")
    if not test_types.intersection({"numeric_spot", "derivation", "counterfactual"}):
        errors.append("$.adversarial_checks 还需 numeric_spot、derivation 或 counterfactual 至少一类")
    for formula_id in sorted(formulas):
        passed_types = passed_test_types_by_formula.get(formula_id, set())
        for required_type in ("boundary", "dimension_shape"):
            if required_type not in passed_types:
                errors.append(
                    f"{formula_id} 缺少状态为 PASS 的逐式对抗检查类型: {required_type}"
                )
        if not passed_types.intersection(
            {"numeric_spot", "derivation", "counterfactual"}
        ):
            errors.append(
                f"{formula_id} 还需状态为 PASS 的 numeric_spot、derivation 或 "
                "counterfactual 至少一类"
            )
        verified_dimensions = {
            dimension
            for dimension, status in formula_semantic_statuses.get(formula_id, {}).items()
            if status == "VERIFIED"
        }
        missing_semantic_coverage = verified_dimensions - passed_semantic_dimensions_by_formula.get(
            formula_id, set()
        )
        if missing_semantic_coverage:
            errors.append(
                f"{formula_id} 的 VERIFIED 语义维度缺少 PASS 对抗测试覆盖: "
                + ", ".join(sorted(missing_semantic_coverage))
            )
        origin_type = formula_origin_types.get(formula_id, "")
        missing_origin_tests = ORIGIN_REQUIRED_TEST_TYPES.get(origin_type, set()) - passed_types
        if missing_origin_tests:
            errors.append(
                f"{formula_id} 的来源性质 {origin_type} 缺少专项 PASS 检查: "
                + ", ".join(sorted(missing_origin_tests))
            )
        relation_type = formula_relation_types.get(formula_id, "")
        required_semantics = RELATION_REQUIRED_SEMANTICS.get(relation_type, set())
        for dimension in sorted(required_semantics):
            if formula_semantic_statuses.get(formula_id, {}).get(dimension) != "VERIFIED":
                errors.append(
                    f"{formula_id} 的关系类型 {relation_type} 要求语义维度 {dimension}=VERIFIED"
                )
        missing_relation_tests = RELATION_REQUIRED_TEST_TYPES.get(relation_type, set()) - passed_types
        if missing_relation_tests:
            errors.append(
                f"{formula_id} 的关系类型 {relation_type} 缺少专项 PASS 检查: "
                + ", ".join(sorted(missing_relation_tests))
            )

    independent_reviewer = ""
    independent = data.get("independent_reconstruction")
    if not isinstance(independent, dict):
        errors.append("$.independent_reconstruction 必须是对象")
    else:
        independent_reviewer = require_text(
            independent, "reviewer", "$.independent_reconstruction", errors
        )
        reconstructed_at = require_text(
            independent, "reviewed_at", "$.independent_reconstruction", errors
        )
        if reconstructed_at and not validate_timestamp(reconstructed_at):
            errors.append(
                "$.independent_reconstruction.reviewed_at 必须是含时区且不得为未来时间的 ISO 8601 时间"
            )
        reconstructed_formula_ids = set(
            text_list(
                independent,
                "formula_ids",
                "$.independent_reconstruction",
                errors,
                allow_empty=False,
            )
        )
        reconstructed_edge_ids = set(
            text_list(
                independent,
                "edge_ids",
                "$.independent_reconstruction",
                errors,
            )
        )
        raw_paths = require_list(
            independent,
            "reconstructed_paths",
            "$.independent_reconstruction",
            errors,
        )
        if not raw_paths:
            errors.append("$.independent_reconstruction.reconstructed_paths 不能为空")
        reconstruction_path_ids: set[str] = set()
        path_formula_coverage: set[str] = set()
        path_edge_coverage: set[str] = set()
        for index, path_item in enumerate(raw_paths):
            path = f"$.independent_reconstruction.reconstructed_paths[{index}]"
            if not isinstance(path_item, dict):
                errors.append(f"{path} 必须是对象，不得只写结论性路径摘要")
                continue
            reconstruction_path_id = require_text(path_item, "id", path, errors)
            if reconstruction_path_id in reconstruction_path_ids:
                errors.append(f"{path}.id 重复: {reconstruction_path_id}")
            reconstruction_path_ids.add(reconstruction_path_id)
            path_formula_ids = text_list(
                path_item, "formula_ids", path, errors, allow_empty=False
            )
            path_edge_ids = text_list(path_item, "edge_ids", path, errors)
            require_text(path_item, "narrative", path, errors, substantive=True)
            path_formula_coverage.update(path_formula_ids)
            path_edge_coverage.update(path_edge_ids)
            formula_positions = {
                formula_id: position
                for position, formula_id in enumerate(path_formula_ids)
            }
            for formula_id in path_formula_ids:
                if formula_id not in formulas:
                    errors.append(f"{path}.formula_ids 引用了不存在的公式: {formula_id}")
            adjacent_pairs: set[tuple[str, str]] = set()
            for edge_id in path_edge_ids:
                edge = edges.get(edge_id)
                if edge is None:
                    errors.append(f"{path}.edge_ids 引用了不存在的边: {edge_id}")
                    continue
                source = edge.get("from_formula")
                target = edge.get("to_formula")
                if source not in formula_positions or target not in formula_positions:
                    errors.append(
                        f"{path}.edge_ids 的 {edge_id} 两端未同时列入该路径 formula_ids"
                    )
                    continue
                source_position = formula_positions[source]
                target_position = formula_positions[target]
                if edge_id in removed_feedback_edges:
                    if target_position >= source_position:
                        errors.append(
                            f"{path}.edge_ids 的反馈边 {edge_id} 应从后续状态回到较早节点"
                        )
                elif target_position != source_position + 1:
                    errors.append(
                        f"{path}.edge_ids 的 {edge_id} 未按 formula_ids 相邻顺序连接"
                    )
                else:
                    adjacent_pairs.add((source, target))
            for source, target in zip(path_formula_ids, path_formula_ids[1:]):
                if (source, target) not in adjacent_pairs:
                    errors.append(
                        f"{path} 缺少连接相邻公式 {source}->{target} 的非反馈依赖边"
                    )
        disagreements = text_list(
            independent, "disagreements", "$.independent_reconstruction", errors
        )
        independent_conclusion = require_text(
            independent, "conclusion", "$.independent_reconstruction", errors
        )
        if reconstructed_formula_ids != set(formulas):
            errors.append(
                "$.independent_reconstruction.formula_ids 必须与公式节点集合完全一致"
            )
        if reconstructed_edge_ids != set(edges):
            errors.append(
                "$.independent_reconstruction.edge_ids 必须与依赖边集合完全一致"
            )
        if path_formula_coverage != set(formulas):
            errors.append(
                "$.independent_reconstruction.reconstructed_paths 必须覆盖全部公式节点"
            )
        if path_edge_coverage != set(edges):
            errors.append(
                "$.independent_reconstruction.reconstructed_paths 必须覆盖全部依赖边"
            )
        if disagreements:
            errors.append("独立重建仍有分歧，须形成 issue 并关闭后重新重建")
        if independent_conclusion != "AGREED":
            errors.append("$.independent_reconstruction.conclusion 必须为 AGREED")

    conclusion = data.get("review_conclusion")
    if not isinstance(conclusion, dict):
        errors.append("$.review_conclusion 必须是对象")
    else:
        understood = require_text(conclusion, "formula_chain_understood", "$.review_conclusion", errors)
        if understood not in {"YES", "NO"}:
            errors.append("$.review_conclusion.formula_chain_understood 必须为 YES 或 NO")
        elif understood != "YES":
            errors.append("公式链结论尚未达到 YES，门禁不能通过")
        require_text(conclusion, "reviewer", "$.review_conclusion", errors)
        main_reviewer = conclusion.get("reviewer")
        if (
            independent_reviewer
            and isinstance(main_reviewer, str)
            and independent_reviewer.strip().casefold() == main_reviewer.strip().casefold()
        ):
            errors.append("独立重建 reviewer 必须与主审 reviewer 不同")
        reviewed_at = require_text(conclusion, "reviewed_at", "$.review_conclusion", errors)
        if reviewed_at and not validate_timestamp(reviewed_at):
            errors.append(
                "$.review_conclusion.reviewed_at 必须是含时区且不得为未来时间的 ISO 8601 时间"
            )
        limitations = text_list(
            conclusion, "limitations", "$.review_conclusion", errors, allow_empty=False
        )
        for index, limitation in enumerate(limitations):
            if not is_substantive_text(limitation):
                errors.append(
                    f"$.review_conclusion.limitations[{index}] 必须具体说明剩余边界"
                )
        if understood == "YES" and (
            failed_formula_ids or failed_test_ids or unresolved_high
        ):
            errors.append(
                "存在公式检查 FAIL、对抗检查 FAIL 或未关闭 P0/P1 时不得声明 "
                "formula_chain_understood=YES"
            )

    issue_formula_refs = {
        formula_id
        for issue in issues
        for formula_id in issue.get("affected_formulas", [])
        if isinstance(formula_id, str)
    }
    for formula_id in sorted(issue_formula_refs - set(formulas)):
        errors.append(f"issue 引用了不存在的公式: {formula_id}")

    return errors, warnings, counts


def bind_to_manifest(
    data: Any, manifest_path: Path
) -> tuple[list[str], list[str], dict[str, int]]:
    """Bind a structurally valid ledger to one fully reviewed material manifest.

    This closes the gap where an unrelated but well-formed formula ledger could
    otherwise pass structural validation.  Formula nodes must cover every
    formula reference recorded during material review, and may not invent
    locations absent from that review.
    """

    errors: list[str] = []
    warnings: list[str] = []
    counts = {
        "manifest_formula_refs": 0,
        "covered_formula_refs": 0,
        "ledger_formula_refs": 0,
        "bound_evidence_refs": 0,
    }
    if not isinstance(data, dict):
        return ["账本根节点必须是 JSON 对象，无法绑定材料清单"], warnings, counts

    try:
        import material_review  # Local companion tool, no external dependency.
    except ImportError as exc:
        return [f"无法导入材料审阅校验器: {exc}"], warnings, counts
    try:
        resolved_manifest = manifest_path.expanduser().resolve()
        manifest = material_review.load_object(resolved_manifest)
        indexes = material_review.load_page_indexes(resolved_manifest, manifest)
        _, review_errors, _ = material_review.verify(
            resolved_manifest,
            manifest,
            indexes,
            check_stored_counts=True,
            allow_incomplete=False,
        )
        actual_hash = material_review.sha256_file(resolved_manifest)
    except (OSError, material_review.ReviewError) as exc:
        return [f"无法校验材料清单: {exc}"], warnings, counts

    if review_errors:
        errors.append("材料审阅门禁未通过: " + "；".join(review_errors))
    if manifest.get("schema_version") != 5:
        errors.append("材料清单必须使用 schema_version 5 才能绑定公式逐项标注")

    ledger_hash = data.get("material_manifest_sha256")
    if not is_sha256(ledger_hash) or ledger_hash != actual_hash:
        errors.append(
            "账本 material_manifest_sha256 与本次材料清单不一致: "
            f"ledger={ledger_hash!r}, actual={actual_hash}"
        )

    if manifest.get("material_review_complete") is not True:
        errors.append("材料清单尚未达到 material_review_complete=true")
    if manifest.get("formula_triage_complete") is not True:
        errors.append("材料清单尚未逐项完成公式存在性判断")
    if manifest.get("formula_uncertain_item_count") != 0:
        errors.append("材料清单仍含 UNCERTAIN 公式项，必须先确认是否存在公式")
    if manifest.get("formula_present_item_count", 0) < 1:
        errors.append("材料清单没有 PRESENT 公式项，不应建立公式链账本")
    if manifest.get("formula_chain_review_required") is not True:
        errors.append("材料清单未声明 formula_chain_review_required=true")

    source_ids = {
        str(source.get("source_id", ""))
        for source in manifest.get("sources", [])
        if isinstance(source, dict) and str(source.get("source_id", ""))
    }
    manifest_refs: list[str] = []
    for source in manifest.get("sources", []):
        if not isinstance(source, dict):
            continue
        if (
            source.get("content_review_required") is True
            and source.get("formula_presence") == "PRESENT"
        ):
            manifest_refs.extend(
                ref for ref in source.get("formula_refs", []) if isinstance(ref, str)
            )
        source_id = str(source.get("source_id", ""))
        if source_id not in indexes:
            continue
        for row in indexes[source_id][1]:
            if row.get("formula_presence") == "PRESENT":
                manifest_refs.extend(
                    ref for ref in row.get("formula_refs", []) if isinstance(ref, str)
                )

    duplicate_manifest_refs = sorted(
        ref for ref, count in Counter(manifest_refs).items() if count > 1
    )
    if duplicate_manifest_refs:
        errors.append(
            "材料清单的 formula_refs 全局重复，定位不唯一: "
            + ", ".join(duplicate_manifest_refs)
        )
    manifest_ref_set = set(manifest_refs)
    counts["manifest_formula_refs"] = len(manifest_ref_set)

    ledger_refs: list[str] = []
    for formula in data.get("formulas", []):
        if not isinstance(formula, dict):
            continue
        for ref in formula.get("source_refs", []):
            if not isinstance(ref, str) or not ref.strip():
                continue
            normalized = ref.strip()
            ledger_refs.append(normalized)
            source_id = normalized.split(":", 1)[0]
            if source_id not in source_ids:
                errors.append(
                    f"公式 {formula.get('id', '<missing>')} 引用了本次材料清单之外的来源: "
                    f"{normalized}"
                )

    ledger_ref_set = set(ledger_refs)
    duplicate_ledger_refs = sorted(
        ref for ref, count in Counter(ledger_refs).items() if count > 1
    )
    if duplicate_ledger_refs:
        errors.append(
            "公式账本的 source_refs 被多个公式节点重复占用，定位不唯一: "
            + ", ".join(duplicate_ledger_refs)
        )
    counts["ledger_formula_refs"] = len(ledger_ref_set)
    invented = sorted(ledger_ref_set - manifest_ref_set)
    if invented:
        errors.append("公式节点含材料审阅未登记的公式定位: " + ", ".join(invented))
    missing = sorted(manifest_ref_set - ledger_ref_set)
    if missing:
        errors.append("材料中已登记公式未进入公式关系账本: " + ", ".join(missing))
    counts["covered_formula_refs"] = len(manifest_ref_set & ledger_ref_set)

    evidence_refs: list[tuple[str, str]] = []

    def collect_refs(owner: str, value: Any) -> None:
        if not isinstance(value, list):
            return
        for ref in value:
            if isinstance(ref, str) and ref.strip():
                evidence_refs.append((owner, ref.strip()))

    for index, symbol in enumerate(data.get("symbols", [])):
        if isinstance(symbol, dict):
            collect_refs(f"symbols[{index}]", symbol.get("source_refs"))
    for index, formula in enumerate(data.get("formulas", [])):
        if not isinstance(formula, dict):
            continue
        origin = formula.get("origin")
        if isinstance(origin, dict):
            collect_refs(f"formulas[{index}].origin", origin.get("source_refs"))
        semantic_profile = formula.get("semantic_profile")
        if isinstance(semantic_profile, dict):
            for dimension, entry in semantic_profile.items():
                if isinstance(entry, dict):
                    collect_refs(
                        f"formulas[{index}].semantic_profile.{dimension}",
                        entry.get("source_refs"),
                    )
    for index, edge in enumerate(data.get("edges", [])):
        if isinstance(edge, dict):
            collect_refs(f"edges[{index}]", edge.get("source_refs"))
    for index, terminal in enumerate(data.get("terminal_outputs", [])):
        if isinstance(terminal, dict):
            collect_refs(f"terminal_outputs[{index}]", terminal.get("source_refs"))
    for index, issue in enumerate(data.get("issues", [])):
        if isinstance(issue, dict):
            collect_refs(f"issues[{index}]", issue.get("source_refs"))

    counts["bound_evidence_refs"] = len(evidence_refs)
    for owner, ref in evidence_refs:
        evidence_source_id = ref.split(":", 1)[0]
        if evidence_source_id not in source_ids:
            errors.append(f"{owner} 引用了本次材料清单之外的证据来源: {ref}")

    expected_ref_count = manifest.get("formula_reference_count")
    if expected_ref_count != len(manifest_refs):
        errors.append(
            "manifest.formula_reference_count 与实际公式定位数不一致: "
            f"stored={expected_ref_count!r}, actual={len(manifest_refs)}"
        )
    return errors, warnings, counts


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate a formula-chain review ledger; this does not prove mathematical truth."
    )
    parser.add_argument("ledger", nargs="?", type=Path, help="formula_chain_ledger.json")
    parser.add_argument(
        "--print-template",
        action="store_true",
        help="print a minimal valid JSON template and exit",
    )
    binding = parser.add_mutually_exclusive_group()
    binding.add_argument(
        "--manifest",
        type=Path,
        help="已完成审阅的 schema 5 material_manifest.json；正式门禁必须提供",
    )
    binding.add_argument(
        "--allow-unbound",
        action="store_true",
        help="仅诊断账本结构，不证明账本属于本次材料",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.print_template:
        print(json.dumps(template(), ensure_ascii=False, indent=2))
        return 0
    if args.ledger is None:
        print("ERROR: 必须提供账本路径，或使用 --print-template", file=sys.stderr)
        return 2
    try:
        data = json.loads(args.ledger.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"ERROR: 文件不存在: {args.ledger}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: 无法读取 JSON: {exc}", file=sys.stderr)
        return 2

    errors, warnings, counts = validate(data)
    if args.manifest is not None:
        binding_errors, binding_warnings, binding_counts = bind_to_manifest(
            data, args.manifest
        )
        errors.extend(binding_errors)
        warnings.extend(binding_warnings)
        counts.update(binding_counts)
    elif args.allow_unbound:
        warnings.append("当前仅校验账本结构，未绑定材料清单，不能作为正式公式理解门禁")
    else:
        print("ERROR: 正式校验必须提供 --manifest；仅诊断结构时显式使用 --allow-unbound", file=sys.stderr)
        return 2
    print(
        "formula-chain summary: "
        + ", ".join(f"{name}={value}" for name, value in counts.items())
    )
    for warning in warnings:
        print(f"WARNING: {warning}")
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        print(f"FAIL: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"PASS: 0 error(s), {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
