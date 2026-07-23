#!/usr/bin/env python3
"""Apply and verify evidence-backed review records for material_intake output.

This tool never decides that material was reviewed. A human or agent must first
inspect each rendered visual item and each nonvisual source that requires content
review, then provide an explicit review ledger.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


REVIEWED_STATUSES = {"REVIEWED", "REVIEWED_WITH_ISSUES"}
KNOWN_STATUSES = REVIEWED_STATUSES | {"PENDING"}
FORMULA_PRESENCE_VALUES = {"NONE", "PRESENT", "UNCERTAIN"}
KNOWN_FORMULA_PRESENCE_VALUES = FORMULA_PRESENCE_VALUES | {"PENDING"}
SHALLOW_REVIEW_NOTES = {
    "ok", "pass", "passed", "checked", "已检查", "检查通过", "已看", "看过",
    "正常", "无问题", "符合", "同上", "完成", "已完成",
}
ANALYSIS_KEYS = ("pdf_analysis", "image_analysis")
FUTURE_TOLERANCE = timedelta(minutes=5)


class ReviewError(RuntimeError):
    """Expected review-ledger or manifest validation failure."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_utc(
    value: Any,
    label: str,
    *,
    default_now: bool = False,
    not_before: datetime | None = None,
) -> datetime:
    now = datetime.now(timezone.utc)
    if value is None or value == "":
        if default_now:
            parsed = now
        else:
            raise ReviewError(f"{label} 不能为空")
    else:
        if not isinstance(value, str):
            raise ReviewError(f"{label} 必须是带时区的 ISO-8601 字符串")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ReviewError(f"{label} 不是有效的 ISO-8601 时间: {value}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ReviewError(f"{label} 必须包含时区: {value}")
        parsed = parsed.astimezone(timezone.utc)
    if parsed > now + FUTURE_TOLERANCE:
        raise ReviewError(f"{label} 晚于当前时间超过 5 分钟: {value}")
    if not_before is not None and parsed < not_before:
        raise ReviewError(f"{label} 早于材料清单创建时间")
    return parsed


def normalize_utc(
    value: Any,
    label: str,
    *,
    default_now: bool = False,
    not_before: datetime | None = None,
) -> str:
    return parse_utc(
        value, label, default_now=default_now, not_before=not_before
    ).isoformat(timespec="seconds")


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReviewError(f"无法读取 JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReviewError(f"JSON 顶层必须是对象: {path}")
    return value


def atomic_write_bytes(path: Path, value: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(value)
        temporary.replace(path)
    except OSError as exc:
        raise ReviewError(f"无法原子写入 {path}: {exc}") from exc
    finally:
        if temporary.exists():
            temporary.unlink()


def atomic_write_json(path: Path, value: Any) -> None:
    payload = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(path, payload)


@contextmanager
def manifest_lock(manifest_path: Path) -> Iterator[None]:
    lock_path = manifest_path.with_name(f".{manifest_path.name}.material-review.lock")
    descriptor: int | None = None
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(descriptor, f"pid={os.getpid()} utc={utc_now()}\n".encode("utf-8"))
        yield
    except FileExistsError as exc:
        raise ReviewError(f"材料清单正被另一审阅进程占用: {lock_path}") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
            try:
                lock_path.unlink()
            except FileNotFoundError:
                pass


def resolve_within(base: Path, value: str, label: str) -> Path:
    base_resolved = base.resolve()
    candidate = (base_resolved / value).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise ReviewError(f"{label} 越出允许目录: {value}") from exc
    return candidate


def analysis_for_source(source: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    matches = [
        (key, source[key])
        for key in ANALYSIS_KEYS
        if isinstance(source.get(key), dict)
    ]
    if len(matches) > 1:
        raise ReviewError(f"来源 {source.get('source_id')} 同时包含多个视觉分析对象")
    return matches[0] if matches else None


def index_path(
    manifest_path: Path, source: dict[str, Any], analysis: dict[str, Any]
) -> Path:
    relative = analysis.get("page_index")
    if not isinstance(relative, str) or not relative:
        raise ReviewError(f"来源 {source.get('source_id')} 缺少 page_index")
    source_id = str(source["source_id"])
    materials_root = (manifest_path.parent / "materials").resolve()
    source_dir = resolve_within(materials_root, source_id, "source_id")
    return resolve_within(source_dir, relative, f"来源 {source_id} 的 page_index")


def load_page_indexes(
    manifest_path: Path, manifest: dict[str, Any]
) -> dict[str, tuple[Path, list[dict[str, Any]], str]]:
    indexes: dict[str, tuple[Path, list[dict[str, Any]], str]] = {}
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        raise ReviewError("manifest.sources 必须是数组")
    seen_source_ids: set[str] = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ReviewError("manifest.sources 含非对象条目")
        sid = str(source.get("source_id", ""))
        if not sid:
            raise ReviewError("manifest 中来源缺少 source_id")
        if sid in seen_source_ids:
            raise ReviewError(f"manifest 中 source_id 重复: {sid}")
        seen_source_ids.add(sid)
        selected = analysis_for_source(source)
        if selected is None:
            continue
        analysis_key, analysis = selected
        path = index_path(manifest_path, source, analysis)
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReviewError(f"无法读取页面索引 {path}: {exc}") from exc
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ReviewError(f"页面索引必须是对象数组: {path}")
        indexes[sid] = (path, rows, analysis_key)
    return indexes


def is_substantive_note(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    normalized = " ".join(value.strip().lower().split())
    return len(normalized) >= 8 and normalized not in SHALLOW_REVIEW_NOTES


def normalize_notes(value: Any, *, substantive: bool = False) -> list[str]:
    if isinstance(value, str):
        notes = [value.strip()]
    elif isinstance(value, list):
        notes = [str(item).strip() for item in value]
    else:
        notes = []
    notes = [note for note in notes if note]
    if not notes:
        raise ReviewError("每条已审阅记录至少需要一条非空 notes")
    if substantive and not any(is_substantive_note(note) for note in notes):
        raise ReviewError("schema 5 的 notes 必须记录可复核的观察，不能只写已检查、正常或无问题")
    return notes


def normalize_formula_triage(
    entry: dict[str, Any], *, label: str, expected_prefix: str
) -> tuple[str, list[str]]:
    presence = str(entry.get("formula_presence", ""))
    if presence not in FORMULA_PRESENCE_VALUES:
        raise ReviewError(
            f"{label} 的 formula_presence 必须为 NONE、PRESENT 或 UNCERTAIN"
        )
    raw_refs = entry.get("formula_refs")
    if not isinstance(raw_refs, list):
        raise ReviewError(f"{label} 的 formula_refs 必须是数组")
    refs: list[str] = []
    for index, value in enumerate(raw_refs):
        if not isinstance(value, str) or not value.strip():
            raise ReviewError(f"{label} 的 formula_refs[{index}] 必须是非空字符串")
        ref = value.strip()
        if not ref.startswith(expected_prefix) or len(ref) == len(expected_prefix):
            raise ReviewError(
                f"{label} 的公式定位必须以 {expected_prefix} 开头并包含局部公式标识: {ref}"
            )
        refs.append(ref)
    if len(refs) != len(set(refs)):
        raise ReviewError(f"{label} 的 formula_refs 不得重复")
    if presence == "PRESENT" and not refs:
        raise ReviewError(f"{label} 标为 PRESENT 时必须枚举至少一个 formula_refs")
    if presence == "NONE" and refs:
        raise ReviewError(f"{label} 标为 NONE 时 formula_refs 必须为空")
    return presence, refs


def verify_formula_triage(
    record: dict[str, Any],
    *,
    label: str,
    expected_prefix: str,
    review_status: Any,
    errors: list[str],
) -> tuple[bool, str | None, int]:
    presence = record.get("formula_presence")
    refs = record.get("formula_refs")
    valid = True
    if presence not in KNOWN_FORMULA_PRESENCE_VALUES:
        errors.append(f"未知公式存在性状态: {label}: {presence!r}")
        valid = False
    if not isinstance(refs, list):
        errors.append(f"公式定位必须是数组: {label}")
        refs = []
        valid = False
    normalized_refs: list[str] = []
    for index, value in enumerate(refs):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"公式定位为空: {label}/formula_refs[{index}]")
            valid = False
            continue
        ref = value.strip()
        if not ref.startswith(expected_prefix) or len(ref) == len(expected_prefix):
            errors.append(f"公式定位未绑定当前材料项: {label}: {ref}")
            valid = False
        normalized_refs.append(ref)
    if len(normalized_refs) != len(set(normalized_refs)):
        errors.append(f"公式定位重复: {label}")
        valid = False

    if review_status in REVIEWED_STATUSES:
        if presence not in FORMULA_PRESENCE_VALUES:
            errors.append(f"已审阅项尚未完成公式存在性判断: {label}")
            valid = False
        elif presence == "PRESENT" and not normalized_refs:
            errors.append(f"有公式项未枚举 formula_refs: {label}")
            valid = False
        elif presence == "NONE" and normalized_refs:
            errors.append(f"无公式项不应含 formula_refs: {label}")
            valid = False
        return valid, presence if presence in FORMULA_PRESENCE_VALUES else None, len(normalized_refs)

    if presence != "PENDING":
        errors.append(f"未审阅项的 formula_presence 必须保持 PENDING: {label}")
        valid = False
    if normalized_refs:
        errors.append(f"未审阅项的 formula_refs 必须为空: {label}")
        valid = False
    return False, None, 0


def source_map(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        raise ReviewError("manifest.sources 必须是数组")
    mapped: dict[str, dict[str, Any]] = {}
    for source in sources:
        if not isinstance(source, dict):
            raise ReviewError("manifest.sources 含非对象条目")
        sid = str(source.get("source_id", ""))
        if not sid or sid in mapped:
            raise ReviewError(f"manifest 中 source_id 缺失或重复: {sid!r}")
        mapped[sid] = source
    return mapped


def apply_entries(
    manifest: dict[str, Any],
    indexes: dict[str, tuple[Path, list[dict[str, Any]], str]],
    review: dict[str, Any],
    reviewer: str,
    replace_reviewed: bool,
) -> dict[str, Any]:
    reviewer = reviewer.strip()
    if not reviewer:
        raise ReviewError("reviewer 不能为空")
    created_at = parse_utc(manifest.get("created_utc"), "manifest.created_utc")
    formula_schema = isinstance(manifest.get("schema_version"), int) and manifest["schema_version"] >= 5
    visual_entries = review.get("reviews", [])
    content_entries = review.get("source_reviews", [])
    if not isinstance(visual_entries, list):
        raise ReviewError("reviews 必须是数组")
    if not isinstance(content_entries, list):
        raise ReviewError("source_reviews 必须是数组")
    if not visual_entries and not content_entries:
        raise ReviewError("审阅记录必须包含非空 reviews 或 source_reviews 数组")

    seen_visual: set[tuple[str, int]] = set()
    modified_visual_sources: set[str] = set()
    visual_applied = 0
    for entry in visual_entries:
        if not isinstance(entry, dict):
            raise ReviewError("reviews 中每一项必须是对象")
        sid = str(entry.get("source_id", ""))
        page = entry.get("page")
        status = str(entry.get("status", ""))
        if sid not in indexes:
            raise ReviewError(f"未知或无视觉索引的 source_id: {sid}")
        if not isinstance(page, int) or page < 1:
            raise ReviewError(f"无效页码: {page!r}")
        if status not in REVIEWED_STATUSES:
            raise ReviewError(f"页 {sid}/{page} 状态必须为 REVIEWED 或 REVIEWED_WITH_ISSUES")
        key = (sid, page)
        if key in seen_visual:
            raise ReviewError(f"重复审阅记录: {sid}/{page}")
        seen_visual.add(key)
        rows = indexes[sid][1]
        matches = [row for row in rows if row.get("page") == page]
        if len(matches) != 1:
            raise ReviewError(f"页面索引中找不到唯一页: {sid}/{page}")
        row = matches[0]
        if row.get("visual_review_status") in REVIEWED_STATUSES and not replace_reviewed:
            raise ReviewError(
                f"页面已有审阅记录: {sid}/{page}；如需更正请显式使用 --replace-reviewed"
            )
        row["visual_review_status"] = status
        row["review_notes"] = normalize_notes(entry.get("notes"), substantive=formula_schema)
        if formula_schema:
            presence, refs = normalize_formula_triage(
                entry, label=f"页 {sid}/{page}", expected_prefix=f"{sid}:p{page}:"
            )
            row["formula_presence"] = presence
            row["formula_refs"] = refs
        row["reviewed_by"] = reviewer
        row["reviewed_utc"] = normalize_utc(
            entry.get("reviewed_utc"),
            f"页 {sid}/{page} 的 reviewed_utc",
            default_now=True,
            not_before=created_at,
        )
        modified_visual_sources.add(sid)
        visual_applied += 1

    sources = source_map(manifest)
    seen_content: set[str] = set()
    content_applied = 0
    for entry in content_entries:
        if not isinstance(entry, dict):
            raise ReviewError("source_reviews 中每一项必须是对象")
        sid = str(entry.get("source_id", ""))
        status = str(entry.get("status", ""))
        if sid not in sources:
            raise ReviewError(f"未知 source_id: {sid}")
        if sid in seen_content:
            raise ReviewError(f"重复来源审阅记录: {sid}")
        seen_content.add(sid)
        source = sources[sid]
        if source.get("status") != "SUCCESS" or source.get("content_review_required") is not True:
            raise ReviewError(f"来源不接受独立内容审阅记录: {sid}")
        if status not in REVIEWED_STATUSES:
            raise ReviewError(f"来源 {sid} 状态必须为 REVIEWED 或 REVIEWED_WITH_ISSUES")
        if source.get("content_review_status") in REVIEWED_STATUSES and not replace_reviewed:
            raise ReviewError(
                f"来源已有内容审阅记录: {sid}；如需更正请显式使用 --replace-reviewed"
            )
        source["content_review_status"] = status
        source["content_review_notes"] = normalize_notes(
            entry.get("notes"), substantive=formula_schema
        )
        if formula_schema:
            presence, refs = normalize_formula_triage(
                entry, label=f"来源 {sid}", expected_prefix=f"{sid}:"
            )
            source["formula_presence"] = presence
            source["formula_refs"] = refs
        source["content_reviewed_by"] = reviewer
        source["content_reviewed_utc"] = normalize_utc(
            entry.get("reviewed_utc"),
            f"来源 {sid} 的 reviewed_utc",
            default_now=True,
            not_before=created_at,
        )
        content_applied += 1

    return {
        "visual_records": visual_applied,
        "source_records": content_applied,
        "total_records": visual_applied + content_applied,
        "modified_visual_sources": modified_visual_sources,
    }


def validate_review_timestamp(
    value: Any, label: str, created_at: datetime | None, errors: list[str]
) -> bool:
    try:
        parse_utc(value, label, not_before=created_at)
        return True
    except ReviewError as exc:
        errors.append(str(exc))
        return False


def verify(
    manifest_path: Path,
    manifest: dict[str, Any],
    indexes: dict[str, tuple[Path, list[dict[str, Any]], str]],
    *,
    check_stored_counts: bool,
    allow_incomplete: bool,
) -> tuple[dict[str, Any], list[str], dict[str, dict[str, Any]]]:
    errors: list[str] = []
    source_stats: dict[str, dict[str, Any]] = {}
    total_visual_items = 0
    reviewed_visual_items = 0
    total_pdf_pages = 0
    reviewed_pdf_pages = 0
    content_required_sources = 0
    content_reviewed_sources = 0
    formula_triage_items = 0
    formula_triaged_items = 0
    formula_present_items = 0
    formula_uncertain_items = 0
    formula_reference_count = 0

    schema_version = manifest.get("schema_version")
    if schema_version not in {2, 3, 4, 5}:
        errors.append(f"不支持的 manifest.schema_version: {schema_version!r}")
    hash_schema = isinstance(schema_version, int) and schema_version >= 3
    content_schema = isinstance(schema_version, int) and schema_version >= 4
    formula_schema = isinstance(schema_version, int) and schema_version >= 5
    try:
        created_at = parse_utc(manifest.get("created_utc"), "manifest.created_utc")
    except ReviewError as exc:
        errors.append(str(exc))
        created_at = None

    sources = manifest.get("sources", [])
    if not isinstance(sources, list):
        raise ReviewError("manifest.sources 必须是数组")
    actual_success_count = 0
    actual_error_count = 0
    for source in sources:
        if not isinstance(source, dict):
            errors.append("manifest.sources 含非对象条目")
            continue
        sid = str(source.get("source_id", ""))
        source_status = source.get("status")
        if source_status == "SUCCESS":
            actual_success_count += 1
        else:
            actual_error_count += 1
            errors.append(
                f"来源未成功接入，不能通过材料审阅门槛: {sid or '<missing>'}: "
                f"status={source_status!r}: {source.get('error', '')}"
            )

        source_path_value = source.get("source_path")
        expected_source_hash = source.get("source_sha256")
        if hash_schema and not (
            isinstance(source_path_value, str) and source_path_value.strip()
        ):
            errors.append(f"来源缺少 source_path: {sid}")
        if hash_schema and not (
            isinstance(expected_source_hash, str) and expected_source_hash
        ):
            errors.append(f"来源缺少 source_sha256: {sid}")
        if (
            isinstance(source_path_value, str)
            and source_path_value.strip()
            and isinstance(expected_source_hash, str)
            and expected_source_hash
        ):
            source_path = Path(source_path_value)
            if not source_path.is_file():
                errors.append(f"源文件不可访问: {sid}: {source_path}")
            else:
                try:
                    if sha256_file(source_path) != expected_source_hash:
                        errors.append(f"源文件哈希已变化: {sid}")
                except OSError as exc:
                    errors.append(f"源文件无法读取: {sid}: {exc}")

        source_formula_items = 0
        source_formula_triaged = 0
        source_formula_present = 0
        source_formula_uncertain = 0
        source_formula_refs = 0
        content_required = (
            source_status == "SUCCESS"
            and source.get("content_review_required") is True
        )
        content_reviewed = False
        if content_required:
            content_required_sources += 1
            status = source.get("content_review_status")
            triage_valid = False
            triage_presence: str | None = None
            triage_ref_count = 0
            if formula_schema:
                formula_triage_items += 1
                source_formula_items += 1
                triage_valid, triage_presence, triage_ref_count = verify_formula_triage(
                    source,
                    label=f"来源 {sid}",
                    expected_prefix=f"{sid}:",
                    review_status=status,
                    errors=errors,
                )
            if status not in KNOWN_STATUSES:
                errors.append(f"未知内容审阅状态: {sid}: {status!r}")
            elif status in REVIEWED_STATUSES:
                valid = True
                notes = source.get("content_review_notes")
                notes_valid = isinstance(notes, list) and any(
                    is_substantive_note(note) if formula_schema else bool(str(note).strip())
                    for note in notes
                )
                if not notes_valid:
                    errors.append(f"已内容审阅来源缺少 notes: {sid}")
                    valid = False
                if not str(source.get("content_reviewed_by", "")).strip():
                    errors.append(f"已内容审阅来源缺少 reviewed_by: {sid}")
                    valid = False
                if not validate_review_timestamp(
                    source.get("content_reviewed_utc"),
                    f"来源 {sid} 的 content_reviewed_utc",
                    created_at,
                    errors,
                ):
                    valid = False
                if formula_schema and not triage_valid:
                    valid = False
                if valid:
                    content_reviewed = True
                    content_reviewed_sources += 1
                    if formula_schema:
                        formula_triaged_items += 1
                        source_formula_triaged += 1
                        formula_reference_count += triage_ref_count
                        source_formula_refs += triage_ref_count
                        if triage_presence == "PRESENT":
                            formula_present_items += 1
                            source_formula_present += 1
                        elif triage_presence == "UNCERTAIN":
                            formula_uncertain_items += 1
                            source_formula_uncertain += 1

        selected = analysis_for_source(source)
        if content_schema and source_status == "SUCCESS" and selected is None and not content_required:
            errors.append(f"成功接入来源缺少可验证的视觉或内容审阅门槛: {sid}")
        stat: dict[str, Any] = {
            "analysis_key": None,
            "page_count": 0,
            "visually_reviewed_page_count": 0,
            "visual_review_complete": None,
            "content_review_required": content_required,
            "content_reviewed": content_reviewed,
            "formula_item_count": source_formula_items,
            "formula_triaged_item_count": source_formula_triaged,
            "formula_present_item_count": source_formula_present,
            "formula_uncertain_item_count": source_formula_uncertain,
            "formula_reference_count": source_formula_refs,
        }
        source_stats[sid] = stat
        if selected is None:
            continue

        analysis_key, analysis = selected
        stat["analysis_key"] = analysis_key
        if sid not in indexes:
            errors.append(f"缺少页面索引: {sid}")
            continue
        page_index_path, rows, indexed_analysis_key = indexes[sid]
        if indexed_analysis_key != analysis_key:
            errors.append(f"视觉分析类型不一致: {sid}")
        expected_index_hash = analysis.get("page_index_sha256")
        if hash_schema and not (isinstance(expected_index_hash, str) and expected_index_hash):
            errors.append(f"来源缺少 page_index_sha256: {sid}")
        elif isinstance(expected_index_hash, str) and expected_index_hash:
            try:
                if sha256_file(page_index_path) != expected_index_hash:
                    errors.append(f"页面索引哈希已变化: {sid}")
            except OSError as exc:
                errors.append(f"页面索引无法读取: {sid}: {exc}")
        expected_pages = analysis.get("page_count")
        if expected_pages != len(rows):
            errors.append(f"页数不一致: {sid}: manifest={expected_pages}, index={len(rows)}")
        page_numbers = [row.get("page") for row in rows]
        if page_numbers != list(range(1, len(rows) + 1)):
            errors.append(f"页码不连续: {sid}")

        current_reviewed = 0
        for row in rows:
            page = row.get("page")
            status = row.get("visual_review_status")
            triage_valid = False
            triage_presence: str | None = None
            triage_ref_count = 0
            if formula_schema:
                formula_triage_items += 1
                stat["formula_item_count"] += 1
                triage_valid, triage_presence, triage_ref_count = verify_formula_triage(
                    row,
                    label=f"页 {sid}/{page}",
                    expected_prefix=f"{sid}:p{page}:",
                    review_status=status,
                    errors=errors,
                )
            if status not in KNOWN_STATUSES:
                errors.append(f"未知审阅状态: {sid}/{page}: {status}")
            render = row.get("render")
            try:
                render_path = (
                    resolve_within(
                        page_index_path.parent,
                        render,
                        f"来源 {sid} 第 {page} 页的 render",
                    )
                    if isinstance(render, str) and render
                    else None
                )
            except ReviewError as exc:
                errors.append(str(exc))
                render_path = None
            if render_path is None or not render_path.is_file():
                errors.append(f"渲染页缺失: {sid}/{page}: {render}")
            else:
                expected_render_hash = row.get("render_sha256")
                if hash_schema and not (
                    isinstance(expected_render_hash, str) and expected_render_hash
                ):
                    errors.append(f"渲染页缺少 render_sha256: {sid}/{page}")
                elif isinstance(expected_render_hash, str) and expected_render_hash:
                    try:
                        if sha256_file(render_path) != expected_render_hash:
                            errors.append(f"渲染页哈希已变化: {sid}/{page}")
                    except OSError as exc:
                        errors.append(f"渲染页无法读取: {sid}/{page}: {exc}")
            if status in REVIEWED_STATUSES:
                valid_review = True
                notes = row.get("review_notes")
                notes_valid = isinstance(notes, list) and any(
                    is_substantive_note(note) if formula_schema else bool(str(note).strip())
                    for note in notes
                )
                if not notes_valid:
                    errors.append(f"已审阅页缺少 notes: {sid}/{page}")
                    valid_review = False
                if not str(row.get("reviewed_by", "")).strip():
                    errors.append(f"已审阅页缺少 reviewed_by: {sid}/{page}")
                    valid_review = False
                if not validate_review_timestamp(
                    row.get("reviewed_utc"),
                    f"页 {sid}/{page} 的 reviewed_utc",
                    created_at,
                    errors,
                ):
                    valid_review = False
                if formula_schema and not triage_valid:
                    valid_review = False
                if valid_review:
                    current_reviewed += 1
                    if formula_schema:
                        formula_triaged_items += 1
                        stat["formula_triaged_item_count"] += 1
                        formula_reference_count += triage_ref_count
                        stat["formula_reference_count"] += triage_ref_count
                        if triage_presence == "PRESENT":
                            formula_present_items += 1
                            stat["formula_present_item_count"] += 1
                        elif triage_presence == "UNCERTAIN":
                            formula_uncertain_items += 1
                            stat["formula_uncertain_item_count"] += 1

        if analysis_key == "pdf_analysis":
            conversion = source.get("conversion")
            if not isinstance(conversion, dict):
                conversion = {}
            pdf_path_value = conversion.get("pdf") or source.get("pdf")
            expected_pdf_hash = analysis.get("pdf_sha256")
            conversion_pdf_hash = conversion.get("pdf_sha256")
            if hash_schema and not (
                isinstance(pdf_path_value, str) and pdf_path_value.strip()
            ):
                errors.append(f"来源缺少 PDF 路径: {sid}")
            if hash_schema and not (
                isinstance(expected_pdf_hash, str) and expected_pdf_hash
            ):
                errors.append(f"来源缺少 pdf_sha256: {sid}")
            if conversion and hash_schema and not (
                isinstance(conversion_pdf_hash, str) and conversion_pdf_hash
            ):
                errors.append(f"转换记录缺少 pdf_sha256: {sid}")
            if (
                isinstance(conversion_pdf_hash, str)
                and conversion_pdf_hash
                and isinstance(expected_pdf_hash, str)
                and expected_pdf_hash
                and conversion_pdf_hash != expected_pdf_hash
            ):
                errors.append(f"转换记录与视觉分析的 PDF 哈希不一致: {sid}")
            if (
                isinstance(expected_pdf_hash, str)
                and expected_pdf_hash
                and isinstance(pdf_path_value, str)
                and pdf_path_value.strip()
            ):
                pdf_path = Path(pdf_path_value)
                if not pdf_path.is_file():
                    errors.append(f"PDF 不可访问: {sid}: {pdf_path}")
                else:
                    try:
                        if sha256_file(pdf_path) != expected_pdf_hash:
                            errors.append(f"PDF 哈希已变化: {sid}")
                    except OSError as exc:
                        errors.append(f"PDF 无法读取: {sid}: {exc}")

        stat.update({
            "page_count": len(rows),
            "visually_reviewed_page_count": current_reviewed,
            "visual_review_complete": current_reviewed == len(rows),
        })
        if check_stored_counts:
            if analysis.get("visually_reviewed_page_count") != current_reviewed:
                errors.append(f"来源审阅计数陈旧: {sid}")
            if analysis.get("visual_review_complete") != (current_reviewed == len(rows)):
                errors.append(f"来源完成标记陈旧: {sid}")
        total_visual_items += len(rows)
        reviewed_visual_items += current_reviewed
        if analysis_key == "pdf_analysis":
            total_pdf_pages += len(rows)
            reviewed_pdf_pages += current_reviewed

    visual_complete = (
        reviewed_visual_items == total_visual_items if total_visual_items else None
    )
    content_complete = (
        content_reviewed_sources == content_required_sources
        if content_required_sources
        else None
    )
    formula_triage_complete = (
        formula_triaged_items == formula_triage_items
        if formula_schema and formula_triage_items
        else None
    )
    if formula_schema and not formula_triage_items:
        formula_chain_review_required: bool | None = False
    elif formula_schema and formula_triage_complete:
        formula_chain_review_required = bool(
            formula_present_items or formula_uncertain_items
        )
    else:
        formula_chain_review_required = None
    material_complete = bool(sources) and actual_error_count == 0
    if total_visual_items:
        material_complete = material_complete and bool(visual_complete)
    if content_required_sources:
        material_complete = material_complete and bool(content_complete)
    if formula_schema and formula_triage_items:
        material_complete = material_complete and bool(formula_triage_complete)

    if not allow_incomplete:
        if total_visual_items and not visual_complete:
            errors.append(
                f"视觉审阅未完成: {reviewed_visual_items}/{total_visual_items}"
            )
        if content_required_sources and not content_complete:
            errors.append(
                f"非视觉来源内容审阅未完成: {content_reviewed_sources}/{content_required_sources}"
            )
        if formula_schema and formula_triage_items and not formula_triage_complete:
            errors.append(
                f"公式存在性逐项判断未完成: {formula_triaged_items}/{formula_triage_items}"
            )

    if check_stored_counts:
        if manifest.get("source_count") != len(sources):
            errors.append("manifest.source_count 陈旧")
        if manifest.get("successful_source_count") != actual_success_count:
            errors.append("manifest.successful_source_count 陈旧")
        if manifest.get("error_source_count") != actual_error_count:
            errors.append("manifest.error_source_count 陈旧")
        if manifest.get("pdf_page_count") != total_pdf_pages:
            errors.append("manifest.pdf_page_count 陈旧")
        if manifest.get("visually_reviewed_page_count") != reviewed_pdf_pages:
            errors.append("manifest.visually_reviewed_page_count 陈旧")
        if hash_schema:
            if manifest.get("visual_item_count") != total_visual_items:
                errors.append("manifest.visual_item_count 陈旧")
            if manifest.get("visually_reviewed_item_count") != reviewed_visual_items:
                errors.append("manifest.visually_reviewed_item_count 陈旧")
        if manifest.get("visual_review_complete") != visual_complete:
            errors.append("manifest.visual_review_complete 陈旧")
        if content_schema:
            if manifest.get("content_review_required_source_count") != content_required_sources:
                errors.append("manifest.content_review_required_source_count 陈旧")
            if manifest.get("content_reviewed_source_count") != content_reviewed_sources:
                errors.append("manifest.content_reviewed_source_count 陈旧")
            if manifest.get("content_review_complete") != content_complete:
                errors.append("manifest.content_review_complete 陈旧")
            if manifest.get("material_review_complete") != material_complete:
                errors.append("manifest.material_review_complete 陈旧")
        if formula_schema:
            stored_formula_counts = {
                "formula_triage_item_count": formula_triage_items,
                "formula_triaged_item_count": formula_triaged_items,
                "formula_present_item_count": formula_present_items,
                "formula_uncertain_item_count": formula_uncertain_items,
                "formula_reference_count": formula_reference_count,
                "formula_triage_complete": formula_triage_complete,
                "formula_chain_review_required": formula_chain_review_required,
            }
            for field, expected in stored_formula_counts.items():
                if manifest.get(field) != expected:
                    errors.append(f"manifest.{field} 陈旧")

        if reviewed_visual_items or content_reviewed_sources:
            validate_ledger(manifest, created_at, errors)

    summary = {
        "manifest": str(manifest_path),
        "source_errors": actual_error_count,
        "pdf_pages": total_pdf_pages,
        "visual_items": total_visual_items,
        "visually_reviewed_pages": reviewed_pdf_pages,
        "visually_reviewed_items": reviewed_visual_items,
        "visual_review_complete": visual_complete,
        "content_review_required_sources": content_required_sources,
        "content_reviewed_sources": content_reviewed_sources,
        "content_review_complete": content_complete,
        "formula_triage_items": formula_triage_items if formula_schema else None,
        "formula_triaged_items": formula_triaged_items if formula_schema else None,
        "formula_present_items": formula_present_items if formula_schema else None,
        "formula_uncertain_items": formula_uncertain_items if formula_schema else None,
        "formula_reference_count": formula_reference_count if formula_schema else None,
        "formula_triage_complete": formula_triage_complete,
        "formula_chain_review_required": formula_chain_review_required,
        "material_review_complete": material_complete,
        "allow_incomplete": allow_incomplete,
        "errors": errors,
    }
    return summary, errors, source_stats


def validate_ledger(
    manifest: dict[str, Any], created_at: datetime | None, errors: list[str]
) -> None:
    ledger = manifest.get("review_ledger")
    if not isinstance(ledger, dict):
        errors.append("已有审阅记录但缺少 manifest.review_ledger")
        return
    if not str(ledger.get("reviewer", "")).strip():
        errors.append("review_ledger.reviewer 为空")
    validate_review_timestamp(
        ledger.get("last_applied_utc"),
        "review_ledger.last_applied_utc",
        created_at,
        errors,
    )
    review_file_value = ledger.get("review_file")
    expected_review_hash = ledger.get("review_file_sha256")
    if not isinstance(review_file_value, str) or not review_file_value:
        errors.append("review_ledger.review_file 为空")
    elif not isinstance(expected_review_hash, str) or not expected_review_hash:
        errors.append("review_ledger.review_file_sha256 为空")
    else:
        review_file = Path(review_file_value)
        if not review_file.is_file():
            errors.append(f"审阅记录文件不可访问: {review_file}")
        else:
            try:
                if sha256_file(review_file) != expected_review_hash:
                    errors.append("审阅记录文件哈希已变化")
            except OSError as exc:
                errors.append(f"审阅记录文件无法读取: {exc}")

    history = ledger.get("history")
    if not isinstance(history, list) or not history:
        errors.append("review_ledger.history 缺失或为空")
        return
    previous_time: datetime | None = None
    for index, entry in enumerate(history, 1):
        if not isinstance(entry, dict):
            errors.append(f"review_ledger.history[{index}] 不是对象")
            continue
        try:
            entry_time = parse_utc(
                entry.get("last_applied_utc"),
                f"review_ledger.history[{index}].last_applied_utc",
                not_before=created_at,
            )
            if previous_time is not None and entry_time < previous_time:
                errors.append("review_ledger.history 时间顺序倒置")
            previous_time = entry_time
        except ReviewError as exc:
            errors.append(str(exc))
        if not str(entry.get("reviewer", "")).strip():
            errors.append(f"review_ledger.history[{index}].reviewer 为空")
        if not str(entry.get("review_file_sha256", "")).strip():
            errors.append(f"review_ledger.history[{index}].review_file_sha256 为空")
    current_projection = {key: value for key, value in ledger.items() if key != "history"}
    if history and isinstance(history[-1], dict) and history[-1] != current_projection:
        errors.append("review_ledger 当前记录与 history 最后一项不一致")


def update_counts(manifest: dict[str, Any], source_stats: dict[str, dict[str, Any]]) -> None:
    for source in manifest.get("sources", []):
        sid = str(source.get("source_id", ""))
        stat = source_stats.get(sid)
        if not stat or stat["analysis_key"] is None:
            continue
        source[stat["analysis_key"]].update({
            "page_count": stat["page_count"],
            "visually_reviewed_page_count": stat["visually_reviewed_page_count"],
            "visual_review_complete": stat["visual_review_complete"],
        })
    pdf_stats = [
        stat for stat in source_stats.values() if stat["analysis_key"] == "pdf_analysis"
    ]
    manifest["pdf_page_count"] = sum(stat["page_count"] for stat in pdf_stats)
    manifest["visually_reviewed_page_count"] = sum(
        stat["visually_reviewed_page_count"] for stat in pdf_stats
    )
    manifest["visual_item_count"] = sum(
        stat["page_count"] for stat in source_stats.values()
    )
    manifest["visually_reviewed_item_count"] = sum(
        stat["visually_reviewed_page_count"] for stat in source_stats.values()
    )
    manifest["visual_review_complete"] = (
        manifest["visually_reviewed_item_count"] == manifest["visual_item_count"]
        if manifest["visual_item_count"]
        else None
    )
    content_stats = [
        stat for stat in source_stats.values() if stat["content_review_required"]
    ]
    manifest["content_review_required_source_count"] = len(content_stats)
    manifest["content_reviewed_source_count"] = sum(
        stat["content_reviewed"] for stat in content_stats
    )
    manifest["content_review_complete"] = (
        manifest["content_reviewed_source_count"]
        == manifest["content_review_required_source_count"]
        if content_stats
        else None
    )
    formula_schema = (
        isinstance(manifest.get("schema_version"), int)
        and manifest["schema_version"] >= 5
    )
    if formula_schema:
        manifest["formula_triage_item_count"] = sum(
            stat["formula_item_count"] for stat in source_stats.values()
        )
        manifest["formula_triaged_item_count"] = sum(
            stat["formula_triaged_item_count"] for stat in source_stats.values()
        )
        manifest["formula_present_item_count"] = sum(
            stat["formula_present_item_count"] for stat in source_stats.values()
        )
        manifest["formula_uncertain_item_count"] = sum(
            stat["formula_uncertain_item_count"] for stat in source_stats.values()
        )
        manifest["formula_reference_count"] = sum(
            stat["formula_reference_count"] for stat in source_stats.values()
        )
        manifest["formula_triage_complete"] = (
            manifest["formula_triaged_item_count"]
            == manifest["formula_triage_item_count"]
            if manifest["formula_triage_item_count"]
            else None
        )
        if not manifest["formula_triage_item_count"]:
            manifest["formula_chain_review_required"] = False
        elif manifest["formula_triage_complete"]:
            manifest["formula_chain_review_required"] = bool(
                manifest["formula_present_item_count"]
                or manifest["formula_uncertain_item_count"]
            )
        else:
            manifest["formula_chain_review_required"] = None
    has_sources = bool(manifest.get("sources"))
    no_source_errors = not any(
        source.get("status") != "SUCCESS" for source in manifest.get("sources", [])
    )
    visual_ok = (
        bool(manifest["visual_review_complete"])
        if manifest["visual_item_count"]
        else True
    )
    content_ok = (
        bool(manifest["content_review_complete"])
        if content_stats
        else True
    )
    formula_ok = (
        bool(manifest["formula_triage_complete"])
        if formula_schema and manifest["formula_triage_item_count"]
        else True
    )
    manifest["material_review_complete"] = (
        has_sources and no_source_errors and visual_ok and content_ok and formula_ok
    )


def restore_snapshots(snapshots: dict[Path, bytes], original_error: Exception) -> None:
    failures: list[str] = []
    for path, payload in snapshots.items():
        try:
            atomic_write_bytes(path, payload)
        except ReviewError as exc:
            failures.append(str(exc))
    if failures:
        raise ReviewError(
            f"写入失败: {original_error}；回滚也未完全成功: {'；'.join(failures)}"
        ) from original_error


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="应用并校验 material_intake 的视觉与内容审阅记录。")
    subparsers = parser.add_subparsers(dest="command", required=True)
    apply_parser = subparsers.add_parser("apply", help="将人工/Agent 审阅记录应用到材料清单")
    apply_parser.add_argument("--manifest", required=True, type=Path)
    apply_parser.add_argument("--review-file", required=True, type=Path)
    apply_parser.add_argument("--reviewer", required=True, help="实际完成审阅的人员或 Agent 标识")
    apply_parser.add_argument(
        "--replace-reviewed", action="store_true",
        help="显式允许更正已有 REVIEWED 状态；默认拒绝覆盖审阅归属和笔记",
    )
    check_parser = subparsers.add_parser("check", help="校验哈希、证据文件、状态与覆盖率")
    check_parser.add_argument("--manifest", required=True, type=Path)
    check_parser.add_argument(
        "--allow-incomplete", action="store_true",
        help="仅作诊断：允许 PENDING 覆盖率返回成功；来源错误和完整性错误仍失败",
    )
    return parser.parse_args(argv)


def run_apply(args: argparse.Namespace, manifest_path: Path) -> dict[str, Any]:
    with manifest_lock(manifest_path):
        manifest = load_object(manifest_path)
        indexes = load_page_indexes(manifest_path, manifest)
        review_path = args.review_file.expanduser().resolve()
        review = load_object(review_path)
        applied = apply_entries(
            manifest,
            indexes,
            review,
            args.reviewer,
            replace_reviewed=args.replace_reviewed,
        )
        summary, errors, source_stats = verify(
            manifest_path,
            manifest,
            indexes,
            check_stored_counts=False,
            allow_incomplete=True,
        )
        if errors:
            raise ReviewError("；".join(errors))
        update_counts(manifest, source_stats)

        ledger_entry = {
            "last_applied_utc": utc_now(),
            "reviewer": args.reviewer.strip(),
            "review_file": str(review_path),
            "review_file_sha256": sha256_file(review_path),
            "applied_records": applied["total_records"],
            "applied_visual_records": applied["visual_records"],
            "applied_source_records": applied["source_records"],
        }
        prior_ledger = manifest.get("review_ledger")
        history = (
            list(prior_ledger.get("history", []))
            if isinstance(prior_ledger, dict) and isinstance(prior_ledger.get("history"), list)
            else []
        )
        if isinstance(prior_ledger, dict) and prior_ledger.get("last_applied_utc"):
            legacy_entry = {key: value for key, value in prior_ledger.items() if key != "history"}
            if legacy_entry and legacy_entry not in history:
                history.append(legacy_entry)
        history.append(ledger_entry)
        manifest["review_ledger"] = {**ledger_entry, "history": history}

        source_by_id = source_map(manifest)
        modified_paths = [
            indexes[sid][0] for sid in applied["modified_visual_sources"]
        ]
        snapshots = {path: path.read_bytes() for path in modified_paths}
        snapshots[manifest_path] = manifest_path.read_bytes()
        try:
            for sid in applied["modified_visual_sources"]:
                path, rows, analysis_key = indexes[sid]
                atomic_write_json(path, rows)
                source_by_id[sid][analysis_key]["page_index_sha256"] = sha256_file(path)
            atomic_write_json(manifest_path, manifest)
        except (ReviewError, OSError) as exc:
            restore_snapshots(snapshots, exc)
            raise

        summary.update({
            "applied_records": applied["total_records"],
            "applied_visual_records": applied["visual_records"],
            "applied_source_records": applied["source_records"],
            "visual_review_complete": manifest["visual_review_complete"],
            "content_review_complete": manifest["content_review_complete"],
            "formula_triage_complete": manifest.get("formula_triage_complete"),
            "formula_present_items": manifest.get("formula_present_item_count"),
            "formula_uncertain_items": manifest.get("formula_uncertain_item_count"),
            "formula_reference_count": manifest.get("formula_reference_count"),
            "formula_chain_review_required": manifest.get("formula_chain_review_required"),
            "material_review_complete": manifest["material_review_complete"],
        })
        return summary


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest_path = args.manifest.expanduser().resolve()
    try:
        if args.command == "apply":
            summary = run_apply(args, manifest_path)
            errors: list[str] = []
        else:
            manifest = load_object(manifest_path)
            indexes = load_page_indexes(manifest_path, manifest)
            summary, errors, _ = verify(
                manifest_path,
                manifest,
                indexes,
                check_stored_counts=True,
                allow_incomplete=args.allow_incomplete,
            )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1 if errors else 0
    except (ReviewError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
