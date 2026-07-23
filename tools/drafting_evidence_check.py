#!/usr/bin/env python3
"""Validate that patent drafting content is supported by the current case.

This gate intentionally separates two evidence planes:

* learned patent examples may support a writing move; and
* technical content must come from the current-case material or an explicit
  user/inventor confirmation recorded for this case.

The checker is deterministic.  It does not decide whether a technical
statement is scientifically true; it verifies that every adopted statement is
bound to an auditable source and that missing or conflicting material is not
silently completed from learned examples.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable


SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 8 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{1,127}$")

TECHNICAL_CONTENT_KINDS = {
    "TECHNICAL_FACT",
    "PARAMETER",
    "FORMULA_RELATION",
    "STRUCTURE_RELATION",
    "TECHNICAL_EFFECT",
    "FIGURE_RELATION",
}
CONTENT_KINDS = TECHNICAL_CONTENT_KINDS | {"WRITING_MOVE"}
SUPPORT_STATUSES = {
    "MATERIAL_EXPLICIT",
    "USER_CONFIRMED",
    "MISSING",
    "CONFLICTING",
    "NOT_APPLICABLE_WRITING_MOVE",
}
DISPOSITIONS = {"ADOPT", "HOLD", "OMIT", "ASK_USER"}
SECTIONS = {
    "TECHNICAL_FIELD",
    "BACKGROUND",
    "INVENTION_CONTENT",
    "DRAWING_EXPLANATION",
    "EMBODIMENTS",
    "OTHER",
}
UNIT_KEYS = {
    "unit_id",
    "section",
    "content_kind",
    "statement",
    "support_status",
    "disposition",
    "source_refs",
    "confirmation_ref",
    "learned_rule_ids",
    "gap_note",
}
REF_KEYS = {"source_id", "page", "anchor"}
DECLARATION_KEYS = {
    "current_case_sources_separated_from_learning_samples",
    "learned_rules_not_used_as_technical_evidence",
    "missing_material_reported_without_invention",
    "all_adopted_technical_units_bound_to_case_evidence",
}


TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "case_id": "replace-with-current-case-id",
    "template_notice": (
        "Schema scaffold only: replace paths, hashes, source ids, pages, anchors, "
        "statements, confirmations, rule ids, and gap notes with checked case evidence."
    ),
    "material_manifest": "intake/material_manifest.json",
    "material_manifest_sha256": "replace-with-64-lowercase-hex-digits",
    "current_case_source_ids": ["replace-with-current-case-source-id"],
    "units": [
        {
            "unit_id": "U-TECH-001",
            "section": "EMBODIMENTS",
            "content_kind": "FORMULA_RELATION",
            "statement": "用本案材料中的真实公式关系替换本句。",
            "support_status": "MATERIAL_EXPLICIT",
            "disposition": "ADOPT",
            "source_refs": [
                {
                    "source_id": "replace-with-current-case-source-id",
                    "page": 3,
                    "anchor": "公式(2)及其后对变量关系的说明",
                }
            ],
            "confirmation_ref": None,
            "learned_rule_ids": [],
            "gap_note": None,
        },
        {
            "unit_id": "U-GAP-001",
            "section": "EMBODIMENTS",
            "content_kind": "PARAMETER",
            "statement": "材料未给出的训练轮数或阈值。",
            "support_status": "MISSING",
            "disposition": "ASK_USER",
            "source_refs": [],
            "confirmation_ref": None,
            "learned_rule_ids": [],
            "gap_note": "当前材料没有给出该参数，须向用户确认后才能写入。",
        },
        {
            "unit_id": "U-WRITE-001",
            "section": "INVENTION_CONTENT",
            "content_kind": "WRITING_MOVE",
            "statement": "按问题、必要手段和直接效果组织本案已有内容。",
            "support_status": "NOT_APPLICABLE_WRITING_MOVE",
            "disposition": "ADOPT",
            "source_refs": [],
            "confirmation_ref": None,
            "learned_rule_ids": ["rule-replace-with-reviewed-id"],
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _meaningful(value: Any, minimum: int = 1) -> bool:
    return isinstance(value, str) and len(value.strip()) >= minimum


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _load_json(path: Path) -> Any:
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError(f"JSON 文件超过 {MAX_INPUT_BYTES} 字节上限")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _resolve_manifest(ledger_path: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = ledger_path.parent / path
    return path.resolve()


def _manifest_sources(
    data: dict[str, Any], ledger_path: Path, errors: list[str]
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    manifest_value = data.get("material_manifest")
    if not _meaningful(manifest_value):
        errors.append("material_manifest 缺失；技术内容必须绑定本案材料清单。")
        return {}, set()
    manifest_path = _resolve_manifest(ledger_path, manifest_value)
    if not manifest_path.is_file():
        errors.append(f"material_manifest 不存在：{manifest_path}。")
        return {}, set()
    expected_hash = data.get("material_manifest_sha256")
    actual_hash = _sha256_file(manifest_path)
    if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
        errors.append("material_manifest_sha256 必须是 64 位小写 SHA-256。")
    elif expected_hash != actual_hash:
        errors.append("material_manifest_sha256 与当前材料清单不一致。")
    try:
        manifest = _load_json(manifest_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"material_manifest 无法解析：{exc}。")
        return {}, set()
    if not isinstance(manifest, dict):
        errors.append("material_manifest 根节点必须是 JSON 对象。")
        return {}, set()

    sources: dict[str, dict[str, Any]] = {}
    for index, source in enumerate(_list(manifest.get("sources"))):
        label = f"material_manifest.sources[{index}]"
        if not isinstance(source, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        source_id = source.get("source_id")
        if not _meaningful(source_id, 2):
            errors.append(f"{label}.source_id 缺失。")
            continue
        if source_id in sources:
            errors.append(f"material_manifest 中 source_id 重复：{source_id}。")
            continue
        sources[source_id] = source

    raw_current = data.get("current_case_source_ids")
    if not isinstance(raw_current, list) or not raw_current:
        errors.append("current_case_source_ids 必须至少列出一个本案材料来源。")
        raw_current = []
    current_ids: set[str] = set()
    for index, source_id in enumerate(raw_current):
        if not _meaningful(source_id, 2):
            errors.append(f"current_case_source_ids[{index}] 非法。")
            continue
        if source_id in current_ids:
            errors.append(f"current_case_source_ids 重复：{source_id}。")
            continue
        current_ids.add(source_id)
        source = sources.get(source_id)
        if source is None:
            errors.append(f"本案来源未出现在 material_manifest：{source_id}。")
            continue
        if source.get("status") != "SUCCESS":
            errors.append(f"本案来源接入状态不是 SUCCESS：{source_id}。")
        expected_source_hash = source.get("source_sha256")
        if not isinstance(expected_source_hash, str) or not SHA256_RE.fullmatch(
            expected_source_hash
        ):
            errors.append(f"本案来源缺少有效 source_sha256：{source_id}。")
            continue
        source_path_value = source.get("source_path")
        if not _meaningful(source_path_value):
            errors.append(f"本案来源缺少 source_path：{source_id}。")
            continue
        source_path = Path(source_path_value)
        if not source_path.is_absolute():
            source_path = (manifest_path.parent / source_path).resolve()
        if not source_path.is_file():
            errors.append(f"本案源文件不存在：{source_path}。")
        elif _sha256_file(source_path) != expected_source_hash:
            errors.append(f"本案源文件哈希已变化：{source_id}。")
    return sources, current_ids


def _validate_ref(
    ref: Any,
    where: str,
    sources: dict[str, dict[str, Any]],
    current_ids: set[str],
    errors: list[str],
) -> tuple[str, int | None, str] | None:
    if not isinstance(ref, dict):
        errors.append(f"{where} 必须是来源定位对象。")
        return None
    if set(ref) != REF_KEYS:
        errors.append(f"{where} 字段必须精确为 {sorted(REF_KEYS)}。")
    source_id = ref.get("source_id")
    page = ref.get("page")
    anchor = ref.get("anchor")
    if not _meaningful(source_id, 2):
        errors.append(f"{where}.source_id 缺失。")
        return None
    if source_id not in current_ids:
        errors.append(
            f"{where}.source_id 不是本案来源：{source_id}；学习样本不得充当技术事实证据。"
        )
    source = sources.get(source_id)
    if source is None:
        errors.append(f"{where}.source_id 未出现在 material_manifest：{source_id}。")
    if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
        errors.append(f"{where}.page 必须为 null 或正整数。")
    if source is not None and isinstance(source.get("pdf_analysis"), dict):
        page_count = source["pdf_analysis"].get("page_count")
        if page is None:
            errors.append(f"{where}.page 对分页材料不得为空。")
        elif isinstance(page_count, int) and page > page_count:
            errors.append(f"{where}.page 超出来源 {source_id} 的页数 {page_count}。")
    if not _meaningful(anchor, 4):
        errors.append(f"{where}.anchor 过短，必须能回到具体段落、公式、图号或代码位置。")
        return None
    return source_id, page, anchor.strip()


def validate_ledger(
    data: Any, ledger_path: Path
) -> tuple[list[str], list[str], dict[str, int]]:
    errors: list[str] = []
    warnings: list[str] = []
    counts = {
        "units": 0,
        "technical_units": 0,
        "writing_moves": 0,
        "adopted_technical_units": 0,
        "reported_gaps": 0,
        "source_refs": 0,
    }
    if not isinstance(data, dict):
        return ["账本根节点必须是 JSON 对象。"], warnings, counts
    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version 必须为 {SCHEMA_VERSION}。")
    if not _meaningful(data.get("case_id"), 3):
        errors.append("case_id 缺失。")

    sources, current_ids = _manifest_sources(data, ledger_path, errors)
    units = data.get("units")
    if not isinstance(units, list) or not units:
        errors.append("units 必须至少包含一个待写入内容单元。")
        units = []
    counts["units"] = len(units)
    seen_unit_ids: set[str] = set()

    for index, unit in enumerate(units):
        label = f"units[{index}]"
        if not isinstance(unit, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        if set(unit) != UNIT_KEYS:
            errors.append(f"{label} 字段必须精确为 {sorted(UNIT_KEYS)}。")
        unit_id = unit.get("unit_id")
        if not isinstance(unit_id, str) or not ID_RE.fullmatch(unit_id):
            errors.append(f"{label}.unit_id 非法。")
        elif unit_id in seen_unit_ids:
            errors.append(f"unit_id 重复：{unit_id}。")
        else:
            seen_unit_ids.add(unit_id)
        if unit.get("section") not in SECTIONS:
            errors.append(f"{label}.section 非法：{unit.get('section')!r}。")
        kind = unit.get("content_kind")
        if kind not in CONTENT_KINDS:
            errors.append(f"{label}.content_kind 非法：{kind!r}。")
        if not _meaningful(unit.get("statement"), 6):
            errors.append(f"{label}.statement 过短或缺失。")
        status = unit.get("support_status")
        if status not in SUPPORT_STATUSES:
            errors.append(f"{label}.support_status 非法：{status!r}。")
        disposition = unit.get("disposition")
        if disposition not in DISPOSITIONS:
            errors.append(f"{label}.disposition 非法：{disposition!r}。")

        refs = unit.get("source_refs")
        if not isinstance(refs, list):
            errors.append(f"{label}.source_refs 必须是数组。")
            refs = []
        normalized_refs: set[tuple[str, int | None, str]] = set()
        for ref_index, ref in enumerate(refs):
            normalized = _validate_ref(
                ref,
                f"{label}.source_refs[{ref_index}]",
                sources,
                current_ids,
                errors,
            )
            if normalized is not None:
                if normalized in normalized_refs:
                    errors.append(f"{label}.source_refs 存在重复定位。")
                normalized_refs.add(normalized)
        counts["source_refs"] += len(normalized_refs)

        learned_rules = unit.get("learned_rule_ids")
        if not isinstance(learned_rules, list):
            errors.append(f"{label}.learned_rule_ids 必须是数组。")
            learned_rules = []
        seen_rules: set[str] = set()
        for rule_index, rule_id in enumerate(learned_rules):
            if not isinstance(rule_id, str) or not ID_RE.fullmatch(rule_id):
                errors.append(f"{label}.learned_rule_ids[{rule_index}] 非法。")
            elif rule_id in seen_rules:
                errors.append(f"{label}.learned_rule_ids 重复：{rule_id}。")
            else:
                seen_rules.add(rule_id)

        confirmation_ref = unit.get("confirmation_ref")
        gap_note = unit.get("gap_note")
        if kind == "WRITING_MOVE":
            counts["writing_moves"] += 1
            if status != "NOT_APPLICABLE_WRITING_MOVE":
                errors.append(
                    f"{label} 是 WRITING_MOVE，support_status 必须为 NOT_APPLICABLE_WRITING_MOVE。"
                )
            if confirmation_ref is not None:
                errors.append(f"{label} 是 WRITING_MOVE，不得设置 confirmation_ref。")
            if disposition == "ASK_USER":
                errors.append(f"{label} 是 WRITING_MOVE，不应把写法规则伪装成技术缺口询问。")
            continue

        if kind in TECHNICAL_CONTENT_KINDS:
            counts["technical_units"] += 1
        if status == "NOT_APPLICABLE_WRITING_MOVE":
            errors.append(f"{label} 是技术内容，不得使用写法规则专用 support_status。")
        if disposition == "ADOPT":
            counts["adopted_technical_units"] += 1
            if status == "MATERIAL_EXPLICIT":
                if not normalized_refs:
                    errors.append(f"{label} 要写入技术内容，但没有本案材料定位。")
                if confirmation_ref is not None:
                    errors.append(f"{label} 已由材料支持，不应同时设置 confirmation_ref。")
            elif status == "USER_CONFIRMED":
                if not _meaningful(confirmation_ref, 8):
                    errors.append(
                        f"{label} 声称 USER_CONFIRMED，但缺少可回查的 confirmation_ref。"
                    )
            else:
                errors.append(
                    f"{label} 的技术内容证据状态为 {status!r}，不得 disposition=ADOPT。"
                )
        elif status in {"MATERIAL_EXPLICIT", "USER_CONFIRMED"} and disposition == "ASK_USER":
            warnings.append(f"{label} 已有支持却仍 ASK_USER，请确认是否存在未记录的冲突或缺口。")

        if status == "MATERIAL_EXPLICIT" and not normalized_refs:
            errors.append(f"{label} 声称 MATERIAL_EXPLICIT，但 source_refs 为空。")
        if status == "USER_CONFIRMED" and not _meaningful(confirmation_ref, 8):
            errors.append(f"{label} 声称 USER_CONFIRMED，但 confirmation_ref 不可回查。")
        if status in {"MISSING", "CONFLICTING"}:
            counts["reported_gaps"] += 1
            if disposition == "ADOPT":
                errors.append(f"{label} 存在缺失或冲突，不得写入草稿。")
            if disposition not in {"HOLD", "OMIT", "ASK_USER"}:
                errors.append(f"{label} 存在缺失或冲突，处置必须为 HOLD、OMIT 或 ASK_USER。")
            if not _meaningful(gap_note, 10):
                errors.append(f"{label}.gap_note 必须客观说明缺什么或冲突在哪里。")
        elif gap_note is not None and not _meaningful(gap_note, 4):
            errors.append(f"{label}.gap_note 为空泛。")

    declarations = data.get("declarations")
    if not isinstance(declarations, dict):
        errors.append("declarations 缺失。")
    else:
        if set(declarations) != DECLARATION_KEYS:
            errors.append(f"declarations 字段必须精确为 {sorted(DECLARATION_KEYS)}。")
        for key in sorted(DECLARATION_KEYS):
            if declarations.get(key) is not True:
                errors.append(f"declarations.{key} 必须为 true。")
    if data.get("audit_complete") is not True:
        errors.append("audit_complete 必须在逐项复核完成后设为 true。")

    return errors, warnings, counts


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="校验专利草稿中的技术内容是否逐项绑定本案材料或明确用户确认。"
    )
    parser.add_argument("ledger", nargs="?", type=Path, help="drafting_evidence_ledger.json")
    parser.add_argument("--print-template", action="store_true", help="输出 schema 1 模板")
    return parser.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_template:
        print(json.dumps(TEMPLATE, ensure_ascii=False, indent=2))
        return 0
    if args.ledger is None:
        print("ERROR: 必须提供账本路径，或使用 --print-template。", file=sys.stderr)
        return 2
    ledger_path = args.ledger.resolve()
    try:
        data = _load_json(ledger_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: 无法读取账本：{exc}", file=sys.stderr)
        return 2
    errors, warnings, counts = validate_ledger(data, ledger_path)
    for warning in warnings:
        print(f"WARNING: {warning}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(
            "FAIL: 本案证据门禁未通过；不得把缺失、冲突或仅来自学习样本的技术内容写入草稿。",
            file=sys.stderr,
        )
        return 1
    print("PASS: 所有拟写入技术内容均已绑定本案材料或明确用户确认；缺失和冲突项均未被静默补写。")
    print(
        "NOTE: 此 PASS 验证来源绑定和处置一致性，不替代对技术含义、公式正确性、法律效果或用户确认真实性的人工复核。"
    )
    print(json.dumps(counts, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
