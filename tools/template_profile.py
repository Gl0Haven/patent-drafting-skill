#!/usr/bin/env python3
"""Resolve inheritable patent drafting/render profiles safely.

Profiles may change presentation and named writing preferences.  They cannot
disable source grounding, formula-chain review, non-transfer, current-law
confirmation, or final authorized human review.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1
RESOLVED_SCHEMA_VERSION = 1
MAX_PROFILE_BYTES = 512 * 1024
MAX_INHERITANCE_DEPTH = 12
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")

LOCKED_CONSTRAINTS = {
    "source_grounding_required",
    "unsupported_content_forbidden",
    "unknowns_must_be_disclosed",
    "reference_facts_nontransferable",
    "distinctive_reference_phrases_nontransferable",
    "formula_chain_review_required_when_applicable",
    "formula_free_overview_before_formula_detail",
    "formula_symbols_explained_at_first_use",
    "claims_supported_by_description",
    "description_drawing_crosscheck_required",
    "current_law_human_confirmation_required",
    "final_authorized_human_review_required",
}
TOP_LEVEL_FIELDS = {
    "schema_version",
    "profile_id",
    "extends",
    "description",
    "locked_constraints",
    "formatting",
    "style_preferences",
    "delivery",
}
PAGE_FIELDS = {
    "size",
    "orientation",
    "margin_top_cm",
    "margin_bottom_cm",
    "margin_left_cm",
    "margin_right_cm",
}
BODY_FIELDS = {
    "east_asia_font",
    "latin_font",
    "size_pt",
    "line_spacing",
    "space_before_pt",
    "space_after_pt",
}
HEADING_FIELDS = {
    "east_asia_font",
    "latin_font",
    "size_pt",
    "bold",
    "space_before_pt",
    "space_after_pt",
}
IMAGE_FIELDS = {"max_width_inches", "max_height_inches"}
FORMAT_FIELDS = {"page", "body", "headings", "images"}
STYLE_FIELDS = {
    "description_architecture",
    "step_heading_style",
    "formula_reference_style",
    "symbol_explanation_style",
    "embodiment_style",
    "title_preferred_max_characters",
}
DELIVERY_FIELDS = {
    "language",
    "markdown_encoding",
    "output_basename",
    "include_change_log",
}
STYLE_ENUMS = {
    "description_architecture": {
        "overview_then_relations_then_detail_then_effect",
        "problem_solution_effect_then_detail",
    },
    "step_heading_style": {
        "inline_step_without_extra_subheading",
        "numbered_step_with_concise_heading",
    },
    "formula_reference_style": {
        "semantic_name_first_optional_number",
        "semantic_name_only_in_steps_number_in_detail",
    },
    "symbol_explanation_style": {
        "explain_once_at_first_use",
        "explain_locally_when_context_changes",
    },
    "embodiment_style": {
        "repeat_logic_with_material_supported_parameters",
        "scenario_first_then_supported_parameters",
    },
}


class TemplateProfileError(RuntimeError):
    """A template profile is invalid, unsafe, or unverifiable."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink():
            raise TemplateProfileError(f"拒绝符号链接配置：{path.name}")
        if path.stat().st_size > MAX_PROFILE_BYTES:
            raise TemplateProfileError(f"配置超过 {MAX_PROFILE_BYTES} 字节上限。")
        value = json.loads(path.read_text(encoding="utf-8"))
    except TemplateProfileError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TemplateProfileError(f"无法读取配置 {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise TemplateProfileError("配置顶层必须为对象。")
    return value


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _require_keys(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise TemplateProfileError(f"{label} 含未知字段：{sorted(unknown)}")


def _number(
    value: Any,
    label: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TemplateProfileError(f"{label} 必须为数值。")
    result = float(value)
    if not minimum <= result <= maximum:
        raise TemplateProfileError(f"{label} 必须在 {minimum}–{maximum} 之间。")
    return result


def _validate_font_fields(value: dict[str, Any], label: str) -> None:
    for key in ("east_asia_font", "latin_font"):
        if key in value and (
            not isinstance(value[key], str)
            or not value[key].strip()
            or len(value[key]) > 80
        ):
            raise TemplateProfileError(f"{label}.{key} 必须为 1–80 位字体名。")
    if "size_pt" in value:
        _number(value["size_pt"], f"{label}.size_pt", minimum=6, maximum=72)
    for key in ("space_before_pt", "space_after_pt"):
        if key in value:
            _number(value[key], f"{label}.{key}", minimum=0, maximum=72)
    if "bold" in value and not isinstance(value["bold"], bool):
        raise TemplateProfileError(f"{label}.bold 必须为布尔值。")


def validate_profile(payload: dict[str, Any], *, require_base_complete: bool = False) -> None:
    _require_keys(payload, TOP_LEVEL_FIELDS, "profile")
    for required in (
        "schema_version",
        "profile_id",
        "extends",
        "description",
        "locked_constraints",
        "formatting",
        "style_preferences",
        "delivery",
    ):
        if required not in payload:
            raise TemplateProfileError(f"profile 缺少字段：{required}")
    if payload["schema_version"] != SCHEMA_VERSION:
        raise TemplateProfileError("不支持的 profile schema_version。")
    profile_id = payload["profile_id"]
    if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id):
        raise TemplateProfileError(f"非法 profile_id：{profile_id!r}")
    parent = payload["extends"]
    if parent is not None and (
        not isinstance(parent, str)
        or not PROFILE_ID_RE.fullmatch(parent)
        or parent == profile_id
    ):
        raise TemplateProfileError("extends 必须为空或合法且不同的 profile_id。")
    if not isinstance(payload["description"], str) or not payload["description"].strip():
        raise TemplateProfileError("description 不能为空。")

    locked = payload["locked_constraints"]
    if not isinstance(locked, dict) or set(locked) != LOCKED_CONSTRAINTS:
        raise TemplateProfileError("locked_constraints 必须完整列出全部不可放宽约束。")
    disabled = sorted(key for key, value in locked.items() if value is not True)
    if disabled:
        raise TemplateProfileError(f"不可放宽约束必须全部为 true：{disabled}")

    formatting = payload["formatting"]
    if not isinstance(formatting, dict):
        raise TemplateProfileError("formatting 必须为对象。")
    _require_keys(formatting, FORMAT_FIELDS, "formatting")
    if require_base_complete and set(formatting) != FORMAT_FIELDS:
        raise TemplateProfileError("根配置必须完整定义 page/body/headings/images。")
    if "page" in formatting:
        page = formatting["page"]
        if not isinstance(page, dict):
            raise TemplateProfileError("formatting.page 必须为对象。")
        _require_keys(page, PAGE_FIELDS, "formatting.page")
        if require_base_complete and set(page) != PAGE_FIELDS:
            raise TemplateProfileError("根配置 page 字段不完整。")
        if "size" in page and page["size"] != "A4":
            raise TemplateProfileError("当前只支持 A4。")
        if "orientation" in page and page["orientation"] not in {
            "portrait",
            "landscape",
        }:
            raise TemplateProfileError("orientation 只能为 portrait/landscape。")
        for key in PAGE_FIELDS - {"size", "orientation"}:
            if key in page:
                _number(page[key], f"formatting.page.{key}", minimum=0.5, maximum=8)
    if "body" in formatting:
        body = formatting["body"]
        if not isinstance(body, dict):
            raise TemplateProfileError("formatting.body 必须为对象。")
        _require_keys(body, BODY_FIELDS, "formatting.body")
        if require_base_complete and set(body) != BODY_FIELDS:
            raise TemplateProfileError("根配置 body 字段不完整。")
        _validate_font_fields(body, "formatting.body")
        if "line_spacing" in body:
            _number(
                body["line_spacing"],
                "formatting.body.line_spacing",
                minimum=0.8,
                maximum=3,
            )
    if "headings" in formatting:
        headings = formatting["headings"]
        if not isinstance(headings, dict) or any(
            not re.fullmatch(r"[1-6]", str(level)) for level in headings
        ):
            raise TemplateProfileError("headings 键必须为字符串 1–6。")
        if require_base_complete and not {"1", "2", "3"} <= set(headings):
            raise TemplateProfileError("根配置至少需要 1–3 级标题。")
        for level, settings in headings.items():
            if not isinstance(settings, dict):
                raise TemplateProfileError(f"headings.{level} 必须为对象。")
            _require_keys(settings, HEADING_FIELDS, f"headings.{level}")
            _validate_font_fields(settings, f"headings.{level}")
    if "images" in formatting:
        images = formatting["images"]
        if not isinstance(images, dict):
            raise TemplateProfileError("formatting.images 必须为对象。")
        _require_keys(images, IMAGE_FIELDS, "formatting.images")
        if require_base_complete and set(images) != IMAGE_FIELDS:
            raise TemplateProfileError("根配置 images 字段不完整。")
        for key in IMAGE_FIELDS:
            if key in images:
                _number(images[key], f"formatting.images.{key}", minimum=0.5, maximum=20)

    preferences = payload["style_preferences"]
    if not isinstance(preferences, dict):
        raise TemplateProfileError("style_preferences 必须为对象。")
    _require_keys(preferences, STYLE_FIELDS, "style_preferences")
    if require_base_complete and set(preferences) != STYLE_FIELDS:
        raise TemplateProfileError("根配置 style_preferences 字段不完整。")
    for key, allowed in STYLE_ENUMS.items():
        if key in preferences and preferences[key] not in allowed:
            raise TemplateProfileError(f"{key} 取值不受支持。")
    if "title_preferred_max_characters" in preferences:
        title_limit = preferences["title_preferred_max_characters"]
        if title_limit is not None and (
            isinstance(title_limit, bool)
            or not isinstance(title_limit, int)
            or not 10 <= title_limit <= 60
        ):
            raise TemplateProfileError(
                "title_preferred_max_characters 必须为空或 10–60 的整数。"
            )

    delivery = payload["delivery"]
    if not isinstance(delivery, dict):
        raise TemplateProfileError("delivery 必须为对象。")
    _require_keys(delivery, DELIVERY_FIELDS, "delivery")
    if require_base_complete and set(delivery) != DELIVERY_FIELDS:
        raise TemplateProfileError("根配置 delivery 字段不完整。")
    for key in ("language", "markdown_encoding", "output_basename"):
        if key in delivery and (
            not isinstance(delivery[key], str)
            or not delivery[key].strip()
            or len(delivery[key]) > 128
        ):
            raise TemplateProfileError(f"delivery.{key} 必须为 1–128 位字符串。")
    if "include_change_log" in delivery and not isinstance(
        delivery["include_change_log"], bool
    ):
        raise TemplateProfileError("delivery.include_change_log 必须为布尔值。")


def deep_merge(parent: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(parent)
    for key, value in child.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _profile_path(profiles_dir: Path, profile_id: str) -> Path:
    if not PROFILE_ID_RE.fullmatch(profile_id):
        raise TemplateProfileError(f"非法 profile_id：{profile_id!r}")
    root = profiles_dir.resolve()
    candidate = (root / f"{profile_id}.json").resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise TemplateProfileError("配置路径越出 profiles_dir。") from exc
    if candidate.is_symlink():
        raise TemplateProfileError("拒绝符号链接配置。")
    if not candidate.is_file():
        raise TemplateProfileError(f"找不到配置：{profile_id}")
    return candidate


def resolve_profile(profile_id: str, profiles_dir: Path) -> dict[str, Any]:
    chain_payloads: list[dict[str, Any]] = []
    seen: set[str] = set()
    current = profile_id
    while current is not None:
        if current in seen:
            raise TemplateProfileError(f"检测到继承循环：{current}")
        if len(chain_payloads) >= MAX_INHERITANCE_DEPTH:
            raise TemplateProfileError("继承深度超过安全上限。")
        seen.add(current)
        payload = read_json(_profile_path(profiles_dir, current))
        validate_profile(payload, require_base_complete=payload["extends"] is None)
        if payload["profile_id"] != current:
            raise TemplateProfileError(
                f"文件名与 profile_id 不一致：{current}/{payload['profile_id']}"
            )
        chain_payloads.append(payload)
        current = payload["extends"]

    chain_payloads.reverse()
    merged = {
        "locked_constraints": copy.deepcopy(chain_payloads[0]["locked_constraints"]),
        "formatting": {},
        "style_preferences": {},
        "delivery": {},
    }
    for payload in chain_payloads:
        if payload["locked_constraints"] != merged["locked_constraints"]:
            raise TemplateProfileError("子配置试图改变不可放宽约束。")
        for section in ("formatting", "style_preferences", "delivery"):
            merged[section] = deep_merge(merged[section], payload[section])

    # Re-run the complete schema against the merged effective profile.
    effective = {
        "schema_version": SCHEMA_VERSION,
        "profile_id": profile_id,
        "extends": None,
        "description": chain_payloads[-1]["description"],
        **merged,
    }
    validate_profile(effective, require_base_complete=True)

    result: dict[str, Any] = {
        "schema_version": RESOLVED_SCHEMA_VERSION,
        "status": "PASS",
        "profile_id": profile_id,
        "description": chain_payloads[-1]["description"],
        "inheritance_chain": [
            {
                "profile_id": payload["profile_id"],
                "sha256": sha256_json(payload),
            }
            for payload in chain_payloads
        ],
        **merged,
        "warnings": [
            "配置仅控制版式与表达偏好；不得替代材料审阅、公式审查、法律确认或最终人工复核。"
        ],
    }
    result["resolved_sha256"] = sha256_json(result)
    return result


def verify_resolved_profile(payload: dict[str, Any]) -> dict[str, Any]:
    expected_fields = {
        "schema_version",
        "status",
        "profile_id",
        "description",
        "inheritance_chain",
        "locked_constraints",
        "formatting",
        "style_preferences",
        "delivery",
        "warnings",
        "resolved_sha256",
    }
    if set(payload) != expected_fields:
        raise TemplateProfileError("resolved profile 字段不匹配。")
    expected = sha256_json({key: value for key, value in payload.items() if key != "resolved_sha256"})
    if payload.get("resolved_sha256") != expected:
        raise TemplateProfileError("resolved profile 哈希不匹配。")
    if payload.get("status") != "PASS":
        raise TemplateProfileError("resolved profile 状态不是 PASS。")
    effective = {
        "schema_version": SCHEMA_VERSION,
        "profile_id": payload["profile_id"],
        "extends": None,
        "description": payload["description"],
        "locked_constraints": payload["locked_constraints"],
        "formatting": payload["formatting"],
        "style_preferences": payload["style_preferences"],
        "delivery": payload["delivery"],
    }
    validate_profile(effective, require_base_complete=True)
    chain = payload["inheritance_chain"]
    if (
        not isinstance(chain, list)
        or not chain
        or chain[-1].get("profile_id") != payload["profile_id"]
        or any(
            not isinstance(item, dict)
            or set(item) != {"profile_id", "sha256"}
            or not PROFILE_ID_RE.fullmatch(str(item["profile_id"]))
            or not re.fullmatch(r"[0-9a-f]{64}", str(item["sha256"]))
            for item in chain
        )
    ):
        raise TemplateProfileError("inheritance_chain 无效。")
    return {
        "status": "PASS",
        "profile_id": payload["profile_id"],
        "resolved_sha256": expected,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="专利起草事务所/模板配置校验与安全继承")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="校验单个源配置")
    validate.add_argument("--profile", required=True)
    validate.add_argument("--require-base-complete", action="store_true")

    resolve = sub.add_parser("resolve", help="按 profile_id 解析完整继承链")
    resolve.add_argument("--profile-id", required=True)
    resolve.add_argument("--profiles-dir", required=True)
    resolve.add_argument("--output", required=True)

    verify = sub.add_parser("verify-resolved", help="复核已解析配置完整性")
    verify.add_argument("--profile", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "validate":
            payload = read_json(Path(args.profile))
            validate_profile(payload, require_base_complete=args.require_base_complete)
            result = {
                "status": "PASS",
                "profile_id": payload["profile_id"],
                "profile_sha256": sha256_json(payload),
            }
        elif args.command == "resolve":
            result = resolve_profile(args.profile_id, Path(args.profiles_dir))
            write_json(Path(args.output), result)
        else:
            result = verify_resolved_profile(read_json(Path(args.profile)))
    except TemplateProfileError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
