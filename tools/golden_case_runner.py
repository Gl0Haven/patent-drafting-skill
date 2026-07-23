#!/usr/bin/env python3
"""真实专利黄金样本回归：区分机器证据、模型深读和人工批准。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / "evals" / "golden_cases.json"
WINDOWS_ABSOLUTE = re.compile(r"(?i)\b[A-Z]:[\\/]")
REVIEW_STATUSES = {
    "MODEL_VISUAL_AND_TEXT_REVIEWED",
    "HUMAN_VISUAL_AND_TEXT_APPROVED",
}
REQUIRED_QUALITY_DIMENSIONS = {
    "writing_style",
    "writing_content",
    "writing_requirements",
    "writing_logic",
}


class GoldenCaseError(RuntimeError):
    """可向用户显示的黄金回归错误。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GoldenCaseError(f"JSON 无法读取：{path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise GoldenCaseError(f"JSON 顶层必须为对象：{path}")
    return payload


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_catalog(path: Path) -> tuple[Path, dict[str, Any]]:
    path = path.resolve()
    catalog = read_json(path)
    errors = validate_catalog(catalog, path.parent)
    if errors:
        raise GoldenCaseError("黄金样本目录无效：" + "；".join(errors))
    return path, catalog


def _valid_page_range(value: Any, page_count: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(item, int) for item in value)
        and 1 <= value[0] <= value[1] <= page_count
    )


def validate_catalog(catalog: dict[str, Any], base_dir: Path) -> list[str]:
    errors: list[str] = []
    if catalog.get("schema_version") != 1:
        errors.append("schema_version 必须为 1")
    cases = catalog.get("cases")
    if not isinstance(cases, list) or not cases:
        return errors + ["cases 必须为非空数组"]
    seen: set[str] = set()
    for index, case in enumerate(cases):
        prefix = f"cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{prefix} 必须为对象")
            continue
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            errors.append(f"{prefix}.case_id 不能为空")
            continue
        if case_id in seen:
            errors.append(f"case_id 重复：{case_id}")
        seen.add(case_id)
        input_rule = case.get("input")
        if not isinstance(input_rule, dict):
            errors.append(f"{case_id}.input 缺失")
            continue
        sha256 = input_rule.get("sha256")
        if not isinstance(sha256, str) or not re.fullmatch(
            r"[0-9A-Fa-f]{64}", sha256
        ):
            errors.append(f"{case_id}.input.sha256 无效")
        page_count = input_rule.get("page_count")
        if not isinstance(page_count, int) or page_count < 2:
            errors.append(f"{case_id}.input.page_count 无效")
            continue
        sections = case.get("sections")
        if not isinstance(sections, dict):
            errors.append(f"{case_id}.sections 缺失")
        else:
            required = {
                "cover_and_abstract",
                "claims",
                "description",
                "description_drawings",
            }
            if set(sections) != required:
                errors.append(f"{case_id}.sections 必须严格包含 {sorted(required)}")
            ranges = []
            for name in required:
                value = sections.get(name)
                if not _valid_page_range(value, page_count):
                    errors.append(f"{case_id}.sections.{name} 页码范围无效")
                else:
                    ranges.extend(range(value[0], value[1] + 1))
            if ranges and sorted(ranges) != list(range(1, page_count + 1)):
                errors.append(f"{case_id}.sections 必须无重叠且完整覆盖全部页面")
        review_relative = case.get("review_file")
        if not isinstance(review_relative, str) or not review_relative:
            errors.append(f"{case_id}.review_file 缺失")
        else:
            review_path = (base_dir / review_relative).resolve()
            try:
                review_path.relative_to(base_dir.resolve())
            except ValueError:
                errors.append(f"{case_id}.review_file 越出 evals 目录")
            if not review_path.is_file():
                errors.append(f"{case_id}.review_file 不存在")
    return errors


def validate_review(
    review: dict[str, Any],
    case: dict[str, Any],
    *,
    require_human_approved: bool,
) -> list[str]:
    errors: list[str] = []
    if review.get("schema_version") != 1:
        errors.append("review.schema_version 必须为 1")
    if review.get("case_id") != case["case_id"]:
        errors.append("review.case_id 与目录不一致")
    if str(review.get("source_sha256", "")).upper() != case["input"][
        "sha256"
    ].upper():
        errors.append("review.source_sha256 与目录不一致")
    status = review.get("review_status")
    if status not in REVIEW_STATUSES:
        errors.append("review_status 无效")
    if require_human_approved and not (
        status == "HUMAN_VISUAL_AND_TEXT_APPROVED"
        and review.get("human_approved") is True
    ):
        errors.append("尚未由人工逐页批准")
    scope = review.get("review_scope")
    if not isinstance(scope, dict):
        errors.append("review_scope 缺失")
    else:
        if scope.get("description_pages") != case["sections"]["description"]:
            errors.append("说明书正文页范围与目录不一致")
        if (
            scope.get("description_drawing_pages")
            != case["sections"]["description_drawings"]
        ):
            errors.append("说明书附图页范围与目录不一致")
        if scope.get("all_scoped_pages_visually_checked") is not True:
            errors.append("未确认逐页视觉核验")
        if scope.get("text_layer_cross_checked") is not True:
            errors.append("未确认文字层交叉核验")
    dimensions = review.get("quality_dimensions")
    if not isinstance(dimensions, dict):
        errors.append("quality_dimensions 缺失")
    else:
        if set(dimensions) != REQUIRED_QUALITY_DIMENSIONS:
            errors.append("quality_dimensions 必须覆盖写法、内容、要求和逻辑")
        for name, values in dimensions.items():
            if not isinstance(values, list) or not values:
                errors.append(f"quality_dimensions.{name} 必须为非空数组")
    assertions = review.get("regression_assertions")
    if not isinstance(assertions, list) or len(assertions) < 4:
        errors.append("regression_assertions 至少 4 项")
    else:
        ids: set[str] = set()
        for item in assertions:
            if not isinstance(item, dict):
                errors.append("回归断言必须为对象")
                continue
            assertion_id = item.get("id")
            if not isinstance(assertion_id, str) or not assertion_id:
                errors.append("回归断言缺少 id")
            elif assertion_id in ids:
                errors.append(f"回归断言 id 重复：{assertion_id}")
            ids.add(str(assertion_id))
            if not isinstance(item.get("assertion"), str) or len(
                item.get("assertion", "")
            ) < 12:
                errors.append(f"回归断言内容过短：{assertion_id}")
    boundary = review.get("transfer_boundary")
    if not isinstance(boundary, dict):
        errors.append("transfer_boundary 缺失")
    else:
        for name in ("transferable", "forbidden"):
            if not isinstance(boundary.get(name), list) or not boundary[name]:
                errors.append(f"transfer_boundary.{name} 必须为非空数组")
    serialized = json.dumps(review, ensure_ascii=False)
    if WINDOWS_ABSOLUTE.search(serialized):
        errors.append("评审记录泄漏绝对 Windows 路径")
    if len(serialized) > 50000:
        errors.append("评审记录异常过大，可能混入原文")
    return errors


def inspect_pdf(path: Path, case: dict[str, Any]) -> dict[str, Any]:
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise GoldenCaseError(
            "缺少 PyMuPDF；请安装 tools/requirements.txt"
        ) from exc
    if not path.is_file():
        return {
            "status": "FAIL",
            "filename": path.name,
            "errors": ["文件不存在"],
        }
    if path.is_symlink():
        return {
            "status": "FAIL",
            "filename": path.name,
            "errors": ["拒绝符号链接"],
        }
    expected = case["input"]
    errors: list[str] = []
    digest = sha256_file(path)
    if digest != expected["sha256"].upper():
        errors.append("SHA-256 与冻结样本不一致")
    actual_bytes = path.stat().st_size
    if actual_bytes != expected["bytes"]:
        errors.append("文件字节数与冻结样本不一致")
    try:
        with fitz.open(path) as document:
            page_count = document.page_count
            encrypted = bool(document.needs_pass)
            page_texts = [page.get_text("text") for page in document]
            page_sizes = [
                [round(page.rect.width, 1), round(page.rect.height, 1)]
                for page in document
            ]
    except Exception as exc:
        return {
            "status": "FAIL",
            "filename": path.name,
            "sha256": digest,
            "errors": [f"PDF 无法解析：{exc}"],
        }
    if page_count != expected["page_count"]:
        errors.append(f"页数不符：实际 {page_count}")
    if encrypted != expected["encrypted"]:
        errors.append("加密状态不符")
    target_size = [float(item) for item in expected["page_size_points"]]
    non_a4_pages = [
        index + 1
        for index, size in enumerate(page_sizes)
        if any(abs(size[i] - target_size[i]) > 1.0 for i in (0, 1))
    ]
    if non_a4_pages:
        errors.append(f"页面尺寸异常：{non_a4_pages}")
    text_characters = len("".join(page_texts).strip())
    if text_characters < expected["minimum_text_characters"]:
        errors.append(
            f"文字层过少：{text_characters} < {expected['minimum_text_characters']}"
        )
    marker_results = []
    for check in case["text_marker_checks"]:
        pages = [
            index + 1
            for index, text in enumerate(page_texts)
            if check["marker"] in text
        ]
        allowed_start, allowed_end = check["allowed_pages"]
        allowed_hits = [
            page for page in pages if allowed_start <= page <= allowed_end
        ]
        marker_results.append(
            {
                "marker": check["marker"],
                "pages": pages,
                "allowed_range": check["allowed_pages"],
                "status": "PASS" if allowed_hits else "FAIL",
            }
        )
        if not allowed_hits:
            errors.append(f"文字标记未在预期页出现：{check['marker']}")
    return {
        "status": "PASS" if not errors else "FAIL",
        "filename": path.name,
        "sha256": digest,
        "bytes": actual_bytes,
        "page_count": page_count,
        "encrypted": encrypted,
        "text_characters": text_characters,
        "page_size_points": sorted({tuple(size) for size in page_sizes}),
        "marker_checks": marker_results,
        "errors": errors,
    }


def resolve_inputs(
    catalog: dict[str, Any],
    sample_dir: Path | None,
    overrides: list[str],
) -> dict[str, Path]:
    result: dict[str, Path] = {}
    if sample_dir is not None:
        sample_dir = sample_dir.resolve()
        for case in catalog["cases"]:
            result[case["case_id"]] = (
                sample_dir / case["input"]["preferred_filename"]
            )
    for raw in overrides:
        if "=" not in raw:
            raise GoldenCaseError("--case 必须使用 case_id=PDF路径")
        case_id, raw_path = raw.split("=", 1)
        result[case_id.strip()] = Path(raw_path.strip()).resolve()
    known = {case["case_id"] for case in catalog["cases"]}
    unknown = sorted(set(result) - known)
    if unknown:
        raise GoldenCaseError("未知 case_id：" + ", ".join(unknown))
    missing = sorted(known - set(result))
    if missing:
        raise GoldenCaseError(
            "缺少样本路径：" + ", ".join(missing) + "；使用 --sample-dir 或 --case"
        )
    return result


def run_suite(
    catalog_path: Path,
    catalog: dict[str, Any],
    inputs: dict[str, Path],
    *,
    require_human_approved: bool,
) -> dict[str, Any]:
    cases = []
    for case in catalog["cases"]:
        pdf_result = inspect_pdf(inputs[case["case_id"]], case)
        review_path = (catalog_path.parent / case["review_file"]).resolve()
        review = read_json(review_path)
        review_errors = validate_review(
            review,
            case,
            require_human_approved=require_human_approved,
        )
        review_result = {
            "status": "PASS" if not review_errors else "FAIL",
            "review_status": review.get("review_status"),
            "human_approved": review.get("human_approved") is True,
            "regression_assertion_count": len(
                review.get("regression_assertions", [])
            ),
            "errors": review_errors,
        }
        case_status = (
            "PASS"
            if pdf_result["status"] == "PASS"
            and review_result["status"] == "PASS"
            else "FAIL"
        )
        cases.append(
            {
                "case_id": case["case_id"],
                "title": case["title"],
                "domains": case["domains"],
                "learning_role": case["learning_role"],
                "status": case_status,
                "pdf": pdf_result,
                "curated_review": review_result,
            }
        )
    return {
        "schema_version": 1,
        "generated_at": utc_now(),
        "catalog_sha256": sha256_file(catalog_path),
        "require_human_approved": require_human_approved,
        "status": "PASS"
        if all(case["status"] == "PASS" for case in cases)
        else "FAIL",
        "privacy": {
            "absolute_input_paths_written": False,
            "raw_patent_text_written": False,
        },
        "cases": cases,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="校验真实专利黄金样本和抽象写作逻辑回归基准"
    )
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list", help="列出黄金样本及期望文件名")
    subparsers.add_parser("validate", help="只校验目录和抽象评审记录")

    run = subparsers.add_parser("run", help="对真实 PDF 运行完整黄金回归")
    run.add_argument("--sample-dir")
    run.add_argument(
        "--case",
        action="append",
        default=[],
        help="覆盖单个输入，格式 case_id=PDF路径；可重复",
    )
    run.add_argument("--output")
    run.add_argument("--require-human-approved", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        catalog_path, catalog = load_catalog(Path(args.catalog))
        if args.command == "list":
            for case in catalog["cases"]:
                print(
                    f"{case['case_id']}: {case['input']['preferred_filename']} "
                    f"({case['learning_role']})"
                )
            return 0
        if args.command == "validate":
            errors = []
            for case in catalog["cases"]:
                review_path = (catalog_path.parent / case["review_file"]).resolve()
                errors.extend(
                    f"{case['case_id']}: {error}"
                    for error in validate_review(
                        read_json(review_path),
                        case,
                        require_human_approved=False,
                    )
                )
            if errors:
                raise GoldenCaseError("；".join(errors))
            print(f"PASS：目录与 {len(catalog['cases'])} 份抽象评审记录有效")
            return 0
        if args.command == "run":
            sample_dir = Path(args.sample_dir) if args.sample_dir else None
            inputs = resolve_inputs(catalog, sample_dir, args.case)
            report = run_suite(
                catalog_path,
                catalog,
                inputs,
                require_human_approved=args.require_human_approved,
            )
            if args.output:
                write_json(Path(args.output).resolve(), report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["status"] == "PASS" else 1
        return 2
    except (GoldenCaseError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
