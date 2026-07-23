#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""受监督地逐篇接收并核验国知局官方专利公布文件。

本工具故意不实现无人值守抓取：它只打开一个全新的可见浏览器会话，随后由用户在
国知局页面上逐项完成检索、文献选择以及（如出现）登录/验证码。程序不读取或填写
账号、密码、短信码、验证码，不保存 Cookie，不构造隐藏接口，不自动重试，也不切换
代理/IP。每次运行只允许一个明确的中国公开号/公告号。

下载工件可以是 PDF 或 ZIP。取得文件后会执行公开号、页数、哈希、安全解包以及
“说明书/说明书附图”等结构证据检查。机器识别通过仍只表示“待逐页视觉复核”，绝不
自动宣称全文已核验，也不自动允许进入写作范例库。

本工具把“说明书正文 + 说明书附图”设为案件工作流硬门槛；这是一项保守的质量标准，
不是关于所有中国发明公布在法律上都必须带附图的概括性法律结论。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import time
from typing import Any, Iterable
from urllib.parse import urlparse, urlunparse
import uuid
import zipfile

from cnipa_access_policy import (
    CnipaAccessStopError,
    TERMINAL_BLANK_RESULT_GRACE_SECONDS,
    assert_page_access_allowed,
    detect_terminal_blank_result,
    install_response_monitor,
    is_cnipa_host,
    normalize_cn_publication_number,
)


PUBLICATION_PORTAL_URL = "http://epub.cnipa.gov.cn/"
PUBLICATION_ADVANCED_URL = "http://epub.cnipa.gov.cn/Advanced"
PSS_PORTAL_URL = "https://pss-system.cponline.cnipa.gov.cn/"
PSS_CONVENTIONAL_SEARCH_URL = (
    "https://pss-system.cponline.cnipa.gov.cn/conventionalSearch"
)
CNIPA_HOME_URL = "https://www.cnipa.gov.cn/"
IPDPS_URL = "https://ipdps.cnipa.gov.cn/#/Login"
DEFAULT_CAPTURE_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_BYTES = 500 * 1024 * 1024
DEFAULT_MAX_UNCOMPRESSED_BYTES = 750 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 500
MAX_TEXT_CHARS = 5_000_000

STRUCTURAL_COMPLETE_STATE = "CNIPA_PACKAGE_STRUCTURALLY_COMPLETE_PENDING_VISUAL_REVIEW"
MANUAL_REVIEW_STATE = "CNIPA_PACKAGE_ACQUIRED_PENDING_MANUAL_STRUCTURE_REVIEW"
INCOMPLETE_STATE = "CNIPA_PACKAGE_INCOMPLETE_MISSING_REQUIRED_COMPONENTS"
MANUAL_HANDOFF_STATE = "MANUAL_DOWNLOAD_REQUIRED"

REQUIRED_SECTIONS = ("description", "description_drawings")
OPTIONAL_SECTIONS = (
    "claims",
    "abstract",
    "abstract_drawing",
    "bibliographic_front_page",
    "correction_document",
)

SECTION_LABELS = {
    "description": "说明书正文",
    "description_drawings": "说明书附图",
    "claims": "权利要求书",
    "abstract": "说明书摘要",
    "abstract_drawing": "摘要附图",
    "bibliographic_front_page": "扉页/著录项目页",
    "correction_document": "更正文件",
}

WORKFLOW_GATE_NOTICE = (
    "说明书正文和说明书附图是本工作流的硬门槛；该门槛是保守质量标准，"
    "不表示所有中国发明公布在法律上当然必须包含附图。"
)

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".jp2"}
_TEXT_SUFFIXES = {".xml", ".txt", ".html", ".htm", ".xhtml", ".json"}


class DownloadError(RuntimeError):
    """表示获取工件或本地完整性检查失败。"""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _redact_url(url: str) -> str:
    """审计日志只保留 scheme/host/path，避免记录临时下载令牌。"""
    parsed = urlparse(url)
    if parsed.scheme == "blob":
        inner = urlparse(url[5:])
        return "blob:" + urlunparse((inner.scheme, inner.netloc, inner.path, "", "", ""))
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def _normal_text(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _decode_text(path: Path, limit: int = 8 * 1024 * 1024) -> str:
    raw = path.read_bytes()[:limit]
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _section_hits(text: str, *, source: str) -> dict[str, list[str]]:
    """从有限文本中提取章节存在证据，不保存原文。"""
    compact = re.sub(r"[\s\u3000]+", "", text)
    lines = [re.sub(r"[\s\u3000]+", "", line) for line in text.splitlines()]
    lowered = text.lower()
    hits: dict[str, list[str]] = {key: [] for key in (*REQUIRED_SECTIONS, *OPTIONAL_SECTIONS)}

    def mark(section: str, reason: str) -> None:
        entry = f"{source}: {reason}"
        if entry not in hits[section]:
            hits[section].append(entry)

    if "说明书附图" in compact or re.search(r"<(?:[\w.-]+:)?drawings(?:\s|>)", lowered):
        mark("description_drawings", "说明书附图标题或 drawings XML 元素")
    if any(re.fullmatch(r"(?:第?\d+页)?说明书", line) for line in lines):
        mark("description", "独立说明书标题")
    if "具体实施方式" in compact or ("技术领域" in compact and "背景技术" in compact):
        mark("description", "说明书主体章节组合")
    if re.search(r"<(?:[\w.-]+:)?description(?:\s|>)", lowered):
        mark("description", "description XML 元素")
    if "权利要求书" in compact or re.search(r"<(?:[\w.-]+:)?claims?(?:\s|>)", lowered):
        mark("claims", "权利要求书标题或 claims XML 元素")
    if "说明书摘要" in compact or re.search(r"<(?:[\w.-]+:)?abstract(?:\s|>)", lowered):
        mark("abstract", "说明书摘要标题或 abstract XML 元素")
    if "摘要附图" in compact:
        mark("abstract_drawing", "摘要附图标题")
    if "中华人民共和国国家知识产权局" in compact or "国家知识产权局" in compact:
        mark("bibliographic_front_page", "国知局文献页眉")
    if any(marker in compact for marker in ("专利文献更正", "更正启事", "更正文件")):
        mark("correction_document", "更正文献标题")
    return hits


def _filename_hits(path: Path) -> dict[str, list[str]]:
    name = re.sub(r"[\s_\-.]+", "", path.name).lower()
    hits: dict[str, list[str]] = {key: [] for key in (*REQUIRED_SECTIONS, *OPTIONAL_SECTIONS)}

    def mark(section: str, reason: str) -> None:
        hits[section].append(f"{path.as_posix()}: {reason}")

    if "说明书附图" in name or "descriptiondrawings" in name or name.startswith("drawings"):
        mark("description_drawings", "文件名指向说明书附图")
    if (
        ("说明书" in name and "摘要" not in name and "附图" not in name)
        or "specification" in name
        or name.startswith("description")
    ):
        mark("description", "文件名指向说明书正文")
    if "权利要求" in name or "claims" in name:
        mark("claims", "文件名指向权利要求书")
    if "摘要附图" in name or "abstractdrawing" in name:
        mark("abstract_drawing", "文件名指向摘要附图")
    if ("摘要" in name and "附图" not in name) or name.startswith("abstract"):
        mark("abstract", "文件名指向摘要")
    if "扉页" in name or "frontpage" in name or "bibliographic" in name:
        mark("bibliographic_front_page", "文件名指向扉页/著录页")
    if "更正" in name or "correction" in name or "corrigendum" in name:
        mark("correction_document", "文件名指向更正文件")
    return hits


def _merge_hits(target: dict[str, list[str]], incoming: dict[str, list[str]]) -> None:
    for section, evidence in incoming.items():
        for item in evidence:
            if item not in target[section]:
                target[section].append(item)


def _inspect_pdf(path: Path, publication_number: str) -> dict[str, Any]:
    """逐页审查 PDF；保留兼容入口供测试和其他工具复用。"""
    if path.stat().st_size < 5:
        raise DownloadError("downloaded file is empty")
    with path.open("rb") as handle:
        if not handle.read(5).startswith(b"%PDF-"):
            raise DownloadError("downloaded response is not a PDF")
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise DownloadError("PyMuPDF is required; install tools/requirements.txt") from exc

    all_text: list[str] = []
    section_evidence = {key: [] for key in (*REQUIRED_SECTIONS, *OPTIONAL_SECTIONS)}
    text_chars = 0
    image_occurrences = 0
    text_truncated = False
    try:
        with fitz.open(path) as document:
            if document.needs_pass:
                raise DownloadError("downloaded PDF is password-protected")
            if document.page_count < 1:
                raise DownloadError("downloaded PDF has no pages")
            for index in range(document.page_count):
                page = document.load_page(index)
                page_text = page.get_text("text")
                if text_chars < MAX_TEXT_CHARS:
                    remaining = MAX_TEXT_CHARS - text_chars
                    kept = page_text[:remaining]
                    all_text.append(kept)
                    text_chars += len(kept)
                    if len(kept) < len(page_text):
                        text_truncated = True
                elif page_text:
                    text_truncated = True
                image_occurrences += len(page.get_images(full=True))
                _merge_hits(
                    section_evidence,
                    _section_hits(page_text, source=f"{path.name}#page={index + 1}"),
                )
            page_count = document.page_count
    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError(f"downloaded PDF cannot be parsed page by page: {exc}") from exc

    combined = "\n".join(all_text)
    return {
        "path": path.name,
        "bytes": path.stat().st_size,
        "sha256": _sha256(path),
        "pages": page_count,
        "text_chars": text_chars,
        "text_truncated": text_truncated,
        "embedded_image_occurrences": image_occurrences,
        "publication_number_text_match": _normal_text(publication_number) in _normal_text(combined),
        "section_evidence": section_evidence,
    }


def _safe_archive_target(root: Path, member_name: str) -> Path:
    normalized = member_name.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise DownloadError(f"unsafe ZIP member path: {member_name!r}")
    if re.match(r"^[A-Za-z]:", pure.parts[0]):
        raise DownloadError(f"unsafe ZIP drive path: {member_name!r}")
    target = (root / Path(*pure.parts)).resolve()
    resolved_root = root.resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise DownloadError(f"ZIP member escapes extraction root: {member_name!r}")
    return target


def _safe_extract_zip(
    archive: Path,
    destination: Path,
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
) -> list[Path]:
    destination.mkdir(parents=True, exist_ok=False)
    extracted: list[Path] = []
    total = 0
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            if not members:
                raise DownloadError("downloaded ZIP is empty")
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise DownloadError(
                    f"ZIP contains {len(members)} members; limit is {MAX_ARCHIVE_MEMBERS}"
                )
            for info in members:
                target = _safe_archive_target(destination, info.filename)
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(unix_mode):
                    raise DownloadError(f"ZIP symbolic link is forbidden: {info.filename!r}")
                if info.flag_bits & 0x1:
                    raise DownloadError(f"encrypted ZIP member is unsupported: {info.filename!r}")
                total += info.file_size
                if total > max_uncompressed_bytes:
                    raise DownloadError(
                        f"ZIP uncompressed size exceeds {max_uncompressed_bytes} bytes"
                    )
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise DownloadError(f"duplicate ZIP output path: {info.filename!r}")
                with bundle.open(info, "r") as source, target.open("xb") as sink:
                    shutil.copyfileobj(source, sink, length=1024 * 1024)
                if target.stat().st_size != info.file_size:
                    raise DownloadError(f"ZIP member size mismatch: {info.filename!r}")
                extracted.append(target)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return extracted


def _artifact_kind(path: Path) -> str:
    with path.open("rb") as handle:
        magic = handle.read(8)
    if magic.startswith(b"%PDF-"):
        return "pdf"
    if magic.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    raise DownloadError("downloaded artifact is neither a PDF nor a ZIP package")


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _audit_artifact(
    artifact: Path,
    publication_number: str,
    *,
    suggested_filename: str,
    package_root: Path,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
) -> dict[str, Any]:
    kind = _artifact_kind(artifact)
    suffix = ".pdf" if kind == "pdf" else ".zip"
    original = package_root / f"original{suffix}"
    artifact.replace(original)

    files: list[Path]
    if kind == "zip":
        files = _safe_extract_zip(
            original,
            package_root / "extracted",
            max_uncompressed_bytes=max_uncompressed_bytes,
        )
    else:
        files = [original]

    section_evidence = {key: [] for key in (*REQUIRED_SECTIONS, *OPTIONAL_SECTIONS)}
    pdfs: list[dict[str, Any]] = []
    text_chars = 0
    image_files = 0
    identity_text_match = False
    inventory: list[dict[str, Any]] = []
    target_normalized = _normal_text(publication_number)

    for path in files:
        relative = _relative(path, package_root)
        suffix_lower = path.suffix.lower()
        entry = {
            "path": relative,
            "bytes": path.stat().st_size,
            "sha256": _sha256(path),
        }
        inventory.append(entry)
        _merge_hits(section_evidence, _filename_hits(Path(relative)))
        if suffix_lower == ".pdf":
            pdf_info = _inspect_pdf(path, publication_number)
            pdf_info["path"] = relative
            pdfs.append(pdf_info)
            text_chars += int(pdf_info["text_chars"])
            identity_text_match = identity_text_match or bool(
                pdf_info["publication_number_text_match"]
            )
            _merge_hits(section_evidence, pdf_info["section_evidence"])
        elif suffix_lower in _TEXT_SUFFIXES:
            text = _decode_text(path)
            text_chars += len(text)
            identity_text_match = identity_text_match or target_normalized in _normal_text(text)
            _merge_hits(section_evidence, _section_hits(text, source=relative))
        elif suffix_lower in _IMAGE_SUFFIXES:
            image_files += 1

    suggested_match = target_normalized in _normal_text(suggested_filename)
    archive_member_name_match = any(target_normalized in _normal_text(row["path"]) for row in inventory)
    filename_candidate_match = suggested_match or archive_member_name_match

    # A filename is caller-controlled for --local-artifact and can be renamed at
    # will.  It is useful for routing a candidate, but it cannot confirm that the
    # bytes inside are the requested publication.  Only a match extracted from
    # the artifact body is strong enough for the machine identity gate; visual
    # confirmation is still required afterwards.
    identity_match = identity_text_match
    detected = {section: bool(section_evidence[section]) for section in section_evidence}
    missing_required = [section for section in REQUIRED_SECTIONS if not detected[section]]
    optional_missing = [section for section in OPTIONAL_SECTIONS if not detected[section]]
    has_machine_readable_body = text_chars >= 50
    has_visual_material = image_files > 0 or any(
        int(pdf["embedded_image_occurrences"]) > 0 for pdf in pdfs
    )

    if not missing_required and identity_match:
        state = STRUCTURAL_COMPLETE_STATE
    elif has_machine_readable_body and missing_required:
        state = INCOMPLETE_STATE
    else:
        state = MANUAL_REVIEW_STATE

    warnings = ["机器结构检查不能替代逐页视觉复核，当前工件不得直接进入写作范例库。"]
    if not identity_match:
        if filename_candidate_match:
            warnings.append(
                "文件名或包内路径仅命中目标公开号候选，但正文未命中；"
                "文件名可被重命名，不能据此确认文献身份，需人工核对。"
            )
        else:
            warnings.append("未从正文确认目标公开号，需人工核对。")
    if missing_required:
        labels = "、".join(SECTION_LABELS[item] for item in missing_required)
        warnings.append(f"未机器确认必需组成：{labels}。")
    if has_visual_material and not detected["description_drawings"]:
        warnings.append("发现图像材料但未确认其属于说明书附图，不能据此判定附图齐全。")

    return {
        "artifact_kind": kind,
        "original_artifact": _relative(original, package_root),
        "artifact_bytes": original.stat().st_size,
        "artifact_sha256": _sha256(original),
        "suggested_filename": suggested_filename,
        "file_count": len(inventory),
        "files": inventory,
        "pdfs": pdfs,
        "text_chars_examined": text_chars,
        "image_file_count": image_files,
        "has_visual_material": has_visual_material,
        "identity": {
            "requested_publication_number": publication_number,
            "confirmed": identity_match,
            "confirmation_basis": "artifact_content_text" if identity_match else None,
            "filename_candidate_match": filename_candidate_match,
            "content_text_match": identity_text_match,
            "suggested_filename_match": suggested_match,
            "archive_member_name_match": archive_member_name_match,
        },
        "required_sections": {section: SECTION_LABELS[section] for section in REQUIRED_SECTIONS},
        "optional_sections": {section: SECTION_LABELS[section] for section in OPTIONAL_SECTIONS},
        "detected_sections": detected,
        "section_evidence": section_evidence,
        "missing_required_sections": missing_required,
        "optional_sections_not_detected": optional_missing,
        "state": state,
        "eligible_for_writing_exemplar": False,
        "required_next_step": (
            "逐页视觉核对公开号、说明书正文连续性、说明书附图完整性，并由"
            " prior_art_evidence_check.py 记录来源和结论。"
        ),
        "warnings": warnings,
    }


def _append_audit(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def _require_official_download_origin(url: str) -> str:
    parsed = urlparse(url)
    hostname = parsed.hostname
    if parsed.scheme == "blob":
        hostname = urlparse(url[5:]).hostname
    if not is_cnipa_host(hostname):
        raise CnipaAccessStopError(
            f"download came from outside cnipa.gov.cn: {_redact_url(url) or '<empty URL>'}"
        )
    return _redact_url(url)


def _response_looks_like_document(response) -> bool:
    try:
        headers = response.headers
        content_type = headers.get("content-type", "").lower()
        disposition = headers.get("content-disposition", "").lower()
        url = str(response.url).lower()
    except Exception:
        return False
    return (
        "application/pdf" in content_type
        or "application/zip" in content_type
        or "application/x-zip" in content_type
        or ".pdf" in disposition
        or ".zip" in disposition
        or url.endswith(".pdf")
        or url.endswith(".zip")
    )


def _save_response(response, destination: Path, max_bytes: int) -> tuple[str, str]:
    url = _require_official_download_origin(str(response.url))
    declared = response.headers.get("content-length", "")
    if declared:
        try:
            if int(declared) > max_bytes:
                raise DownloadError(f"declared download size exceeds {max_bytes} bytes")
        except ValueError:
            pass
    response.finished()
    body = response.body()
    if len(body) > max_bytes:
        raise DownloadError(f"download exceeds {max_bytes} bytes")
    with destination.open("xb") as handle:
        handle.write(body)
    disposition = response.headers.get("content-disposition", "")
    match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", disposition, re.I)
    suggested = match.group(1).strip() if match else Path(urlparse(str(response.url)).path).name
    return url, suggested or "official-response"


def _capture_one(
    *,
    publication_number: str,
    portal: str,
    destination: Path,
    timeout_seconds: float,
    max_bytes: int,
) -> dict[str, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise DownloadError(
            "install tools/requirements-cnipa.txt and Playwright Chromium"
        ) from exc

    entry_url = PUBLICATION_PORTAL_URL if portal == "publication" else PSS_PORTAL_URL
    allow_manual_authentication = portal == "pss"
    authentication_guidance = (
        "如出现登录、短信或验证码，请由你本人决定并手工完成；程序不会读取、识别或填写。\n"
        if allow_manual_authentication
        else "如出现验证码，请由你本人决定并手工完成；若公开系统异常转到登录页，程序会停止，"
        "不会代填账号、密码或短信码。\n"
    )
    print(
        "\n已打开国知局可见浏览器。请只检索这一件："
        f"{publication_number}\n"
        "在官方下载设置中优先勾选：摘要信息、全文文本、全文图像；或下载该件的公布/公告文件。\n"
        f"{authentication_guidance}"
        "如出现访问频繁、拒绝访问或限流，请停止操作，程序也会终止且不会自动重试。\n"
    )
    downloads: list[Any] = []
    responses: list[Any] = []
    monitors: dict[int, list[Any]] = {}
    blank_result_since: dict[int, float] = {}

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context(locale="zh-CN", accept_downloads=True)

        def attach(page) -> None:
            monitors[id(page)] = install_response_monitor(page)
            page.on("download", lambda download: downloads.append(download))
            page.on("response", lambda response: responses.append(response) if _response_looks_like_document(response) else None)

        context.on("page", attach)
        page = context.new_page()
        if id(page) not in monitors:
            attach(page)
        try:
            response = page.goto(entry_url, wait_until="domcontentloaded", timeout=60_000)
            if response is not None and response.status in {401, 403, 412, 429, 503}:
                raise CnipaAccessStopError(
                    f"CNIPA returned HTTP {response.status}; stopped without retry"
                )
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                if downloads:
                    download = downloads[0]
                    origin = _require_official_download_origin(str(download.url))
                    download.save_as(destination)
                    failure = download.failure()
                    if failure:
                        raise DownloadError(f"browser download failed: {failure}")
                    if destination.stat().st_size > max_bytes:
                        raise DownloadError(f"download exceeds {max_bytes} bytes")
                    return {
                        "capture_method": "playwright_download",
                        "download_url": origin,
                        "suggested_filename": download.suggested_filename,
                    }
                if responses:
                    response_candidate = responses.pop(0)
                    try:
                        origin, suggested = _save_response(
                            response_candidate, destination, max_bytes
                        )
                        return {
                            "capture_method": "browser_document_response",
                            "download_url": origin,
                            "suggested_filename": suggested,
                        }
                    except Exception:
                        if destination.exists():
                            destination.unlink()
                        raise

                pages = list(context.pages)
                if not pages:
                    raise DownloadError("browser was closed before an official document was downloaded")
                for current in pages:
                    assert_page_access_allowed(
                        current,
                        monitors.get(id(current), []),
                        allow_manual_captcha=True,
                        allow_manual_authentication=allow_manual_authentication,
                    )
                    current_url = str(getattr(current, "url", "") or "")
                    try:
                        ready_state = str(current.evaluate("document.readyState") or "")
                    except Exception:
                        ready_state = ""
                    try:
                        title = str(current.title() or "")
                    except Exception:
                        title = ""
                    try:
                        body_text = current.locator("body").inner_text(timeout=1_000)[:100_000]
                    except Exception:
                        body_text = ""

                    page_key = id(current)
                    blank_candidate = detect_terminal_blank_result(
                        current_url=current_url,
                        ready_state=ready_state,
                        title=title,
                        body_text=body_text,
                        persisted_seconds=TERMINAL_BLANK_RESULT_GRACE_SECONDS,
                    )
                    if blank_candidate:
                        now = time.monotonic()
                        started = blank_result_since.setdefault(page_key, now)
                        reason = detect_terminal_blank_result(
                            current_url=current_url,
                            ready_state=ready_state,
                            title=title,
                            body_text=body_text,
                            persisted_seconds=now - started,
                        )
                        if reason:
                            raise CnipaAccessStopError(
                                reason + "; stopped without reload, re-query, or automatic retry"
                            )
                    else:
                        blank_result_since.pop(page_key, None)
                pages[0].wait_for_timeout(500)
            raise DownloadError(
                f"no official PDF/ZIP download was received within {timeout_seconds:g} seconds; not retried"
            )
        finally:
            context.close()
            browser.close()


def _clean_handoff_reason(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())[:1000]


def _write_manual_handoff(
    *,
    output_dir: Path,
    publication_number: str,
    portal: str,
    reason: str,
    timestamp: str,
) -> dict[str, Any]:
    """生成单篇人工下载交接单；不访问网络，也不把交接误报为全文成功。"""
    clean_reason = _clean_handoff_reason(reason)
    if not clean_reason:
        raise ValueError("manual handoff reason must not be empty")

    handoff_dir = output_dir / "_manual_handoff" / publication_number
    handoff_dir.mkdir(parents=True, exist_ok=True)
    timestamp_stem = re.sub(r"[^0-9A-Za-z]+", "", timestamp)[:24] or "undated"
    stem = f"{timestamp_stem}-manual-download-required"
    counter = 1
    while (handoff_dir / f"{stem}.json").exists() or (handoff_dir / f"{stem}.md").exists():
        counter += 1
        stem = f"{timestamp_stem}-manual-download-required-{counter}"

    json_path = handoff_dir / f"{stem}.json"
    markdown_path = handoff_dir / f"{stem}.md"
    selected_entry = PUBLICATION_PORTAL_URL if portal == "publication" else PSS_CONVENTIONAL_SEARCH_URL
    quoted_output = str(output_dir).replace('"', '""')
    next_command = (
        "python tools/cnipa_publication_download.py "
        '--local-artifact "<downloaded.pdf-or.zip>" '
        f'--output-dir "{quoted_output}" {publication_number}'
    )
    safety_rules = [
        "每次只处理这一件专利，不批量、不并发。",
        "不循环刷新、自动重试或重复提交检索。",
        "不轮换代理、IP、账号或设备指纹规避访问限制。",
        "不读取、复用或持久化账号密码、Cookie、短信码或验证码。",
        "不调用隐藏接口，不自动识别或提交验证码。",
    ]
    payload: dict[str, Any] = {
        "schema_version": 1,
        "timestamp_utc": timestamp,
        "state": MANUAL_HANDOFF_STATE,
        "publication_number": publication_number,
        "reason": clean_reason,
        "retrieval_success": False,
        "fulltext_verified": False,
        "eligible_for_writing_exemplar": False,
        "one_document_per_run": True,
        "selected_portal": portal,
        "selected_entry_url": selected_entry,
        "official_manual_entry_points": [
            {"label": "国家知识产权局官网", "url": CNIPA_HOME_URL},
            {"label": "专利检索及分析系统常规检索", "url": PSS_CONVENTIONAL_SEARCH_URL},
            {"label": "专利公布公告系统高级查询", "url": PUBLICATION_ADVANCED_URL},
        ],
        "required_components": [SECTION_LABELS[item] for item in REQUIRED_SECTIONS],
        "best_effort_components": [SECTION_LABELS[item] for item in OPTIONAL_SECTIONS],
        "accepted_local_artifacts": ["PDF", "ZIP"],
        "next_command": next_command,
        "safety_rules": safety_rules,
        "post_import_gate": (
            "本地导入只做身份与结构初审；仍须逐页核对说明书、说明书附图、图文关系、"
            "公开号及精确引用位置，才能由证据账本升级为 FULLTEXT_VERIFIED。"
        ),
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown_lines = [
        f"# {publication_number} 人工下载交接单",
        "",
        f"- 状态：`{MANUAL_HANDOFF_STATE}`",
        f"- 生成时间（UTC）：`{timestamp}`",
        f"- 终止原因：{clean_reason}",
        "- 获取结果：未成功取得全文；不得记为 `FULLTEXT_VERIFIED` 或写作范例。",
        "",
        "## 只处理这一件",
        "",
        f"1. 从国知局官网进入检索系统，只检索 `{publication_number}`。",
        "2. 优先下载完整 PDF/ZIP；说明书正文和说明书附图必须包含。",
        "3. 权利要求书、说明书摘要、摘要附图、扉页/著录项目和更正文尽量一并下载。",
        "4. 不刷新重试受阻页面；若再次出现安全防护、验证码或空白结果页，停止本轮。",
        "",
        "## 官方人工入口",
        "",
        f"- 国家知识产权局官网：{CNIPA_HOME_URL}",
        f"- 专利检索及分析系统常规检索：{PSS_CONVENTIONAL_SEARCH_URL}",
        f"- 专利公布公告系统高级查询：{PUBLICATION_ADVANCED_URL}",
        "",
        "## 下载后导入",
        "",
        "```powershell",
        next_command,
        "```",
        "",
        "导入不会证明文件来自国知局，也不会自动成为写作范例；必须继续完成逐页视觉核验和证据账本检查。",
        "",
        "## 合规边界",
        "",
        *[f"- {item}" for item in safety_rules],
        "",
    ]
    markdown_path.write_text("\n".join(markdown_lines), encoding="utf-8")
    return {
        "state": MANUAL_HANDOFF_STATE,
        "handoff_json": str(json_path),
        "handoff_markdown": str(markdown_path),
        "next_command": next_command,
    }


def _write_manual_handoff_safely(**kwargs: Any) -> dict[str, Any]:
    try:
        return _write_manual_handoff(**kwargs)
    except Exception as exc:
        return {
            "state": MANUAL_HANDOFF_STATE,
            "handoff_write_error": f"{type(exc).__name__}: {str(exc)[:500]}",
        }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Supervised one-publication-at-a-time CNIPA PDF/ZIP acquisition and structure audit."
        )
    )
    parser.add_argument("publication_numbers", nargs="+")
    parser.add_argument(
        "--portal",
        choices=("publication", "pss"),
        default="publication",
        help="publication: 公布公告系统（默认）；pss: 专利检索及分析系统（仅手工登录）",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/cnipa_publications"))
    parser.add_argument("--audit-log", type=Path)
    parser.add_argument(
        "--capture-timeout-seconds",
        type=float,
        default=DEFAULT_CAPTURE_TIMEOUT_SECONDS,
    )
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument(
        "--max-uncompressed-bytes",
        type=int,
        default=DEFAULT_MAX_UNCOMPRESSED_BYTES,
    )
    offline_group = parser.add_mutually_exclusive_group()
    offline_group.add_argument(
        "--local-artifact",
        type=Path,
        help="import one user-downloaded PDF/ZIP without network access; origin remains unverified",
    )
    offline_group.add_argument(
        "--manual-handoff-reason",
        help="write an offline one-publication manual-download handoff and exit with code 3",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--accept-cnipa-site-terms",
        action="store_true",
        help="confirm lawful one-by-one use and agreement to obey current CNIPA notices/terms",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        numbers = [normalize_cn_publication_number(value) for value in args.publication_numbers]
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    numbers = list(dict.fromkeys(numbers))
    if len(numbers) != 1:
        print("ERROR: exactly one CN publication number is allowed per run", file=sys.stderr)
        return 2
    if not 60 <= args.capture_timeout_seconds <= 1800:
        print("ERROR: capture timeout must be between 60 and 1800 seconds", file=sys.stderr)
        return 2
    if not 1024 * 1024 <= args.max_bytes <= 500 * 1024 * 1024:
        print("ERROR: max-bytes must be between 1 MiB and 500 MiB", file=sys.stderr)
        return 2
    if not args.max_bytes <= args.max_uncompressed_bytes <= 2 * 1024 * 1024 * 1024:
        print(
            "ERROR: max-uncompressed-bytes must be >= max-bytes and <= 2 GiB",
            file=sys.stderr,
        )
        return 2

    publication_number = numbers[0]
    output_dir = args.output_dir.expanduser().resolve()
    audit_log = (
        args.audit_log.expanduser().resolve()
        if args.audit_log
        else output_dir / "cnipa_download_audit.jsonl"
    )
    timestamp = datetime.now(timezone.utc).isoformat()
    plan = {
        "publication_number": publication_number,
        "one_document_per_run": True,
        "portal": args.portal,
        "portal_url": PUBLICATION_PORTAL_URL if args.portal == "publication" else PSS_PORTAL_URL,
        "required_components": [SECTION_LABELS[item] for item in REQUIRED_SECTIONS],
        "best_effort_components": [SECTION_LABELS[item] for item in OPTIONAL_SECTIONS],
        "workflow_gate_notice": WORKFLOW_GATE_NOTICE,
        "output_dir": str(output_dir),
        "formal_data_route": IPDPS_URL,
        "visible_supervised_browser": True,
        "manual_handoff_on_stop": True,
        "offline_local_import_supported": True,
        "automatic_login_or_captcha": False,
        "automatic_retry": False,
        "eligible_for_writing_exemplar_after_download": False,
    }
    if args.dry_run and (args.local_artifact or args.manual_handoff_reason is not None):
        print(
            "ERROR: --dry-run cannot be combined with --local-artifact or --manual-handoff-reason",
            file=sys.stderr,
        )
        return 2
    if args.dry_run:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    if args.manual_handoff_reason is not None:
        try:
            handoff = _write_manual_handoff(
                output_dir=output_dir,
                publication_number=publication_number,
                portal=args.portal,
                reason=args.manual_handoff_reason,
                timestamp=timestamp,
            )
        except Exception as exc:
            print(f"MANUAL_HANDOFF_ERROR: {exc}", file=sys.stderr)
            return 1
        record = {
            "timestamp_utc": timestamp,
            "publication_number": publication_number,
            "state": MANUAL_HANDOFF_STATE,
            "reason": _clean_handoff_reason(args.manual_handoff_reason),
            **handoff,
        }
        _append_audit(audit_log, record)
        print(json.dumps({"ok": False, **record}, ensure_ascii=False, indent=2))
        return 3

    local_artifact: Path | None = None
    if args.local_artifact is not None:
        local_artifact = args.local_artifact.expanduser().resolve()
        if not local_artifact.is_file():
            print(f"ERROR: local artifact is not a file: {local_artifact}", file=sys.stderr)
            return 2
        if local_artifact.stat().st_size > args.max_bytes:
            print(f"ERROR: local artifact exceeds {args.max_bytes} bytes", file=sys.stderr)
            return 2
    elif not args.accept_cnipa_site_terms:
        print(
            "ERROR: add --accept-cnipa-site-terms after reviewing current CNIPA notices; "
            "this tool cannot guarantee that an account or IP will never be rate-limited",
            file=sys.stderr,
        )
        return 2

    package_dir = output_dir / publication_number
    if package_dir.exists():
        print(f"ERROR: refusing to overwrite existing package: {package_dir}", file=sys.stderr)
        return 2
    output_dir.mkdir(parents=True, exist_ok=True)
    staging = output_dir / f".{publication_number}.partial-{uuid.uuid4().hex}"
    staging.mkdir(parents=False, exist_ok=False)
    captured = staging / "captured.part"
    try:
        if local_artifact is not None:
            source_bytes = local_artifact.stat().st_size
            source_sha256 = _sha256(local_artifact)
            shutil.copyfile(local_artifact, captured)
            if captured.stat().st_size != source_bytes or _sha256(captured) != source_sha256:
                raise DownloadError("local artifact copy verification failed")
            capture = {
                "capture_method": "user_supplied_local_artifact",
                "suggested_filename": local_artifact.name,
            }
            source_manifest = {
                "authority": "USER_SUPPLIED_UNVERIFIED_ORIGIN",
                "origin_verified": False,
                "capture_method": capture["capture_method"],
                "source_filename": local_artifact.name,
                "source_bytes": source_bytes,
                "source_sha256": source_sha256,
                "source_path_persisted": False,
                "automatic_retry": False,
            }
        else:
            capture = _capture_one(
                publication_number=publication_number,
                portal=args.portal,
                destination=captured,
                timeout_seconds=args.capture_timeout_seconds,
                max_bytes=args.max_bytes,
            )
            source_manifest = {
                "authority": "CNIPA",
                "origin_verified": True,
                "portal": args.portal,
                "entry_url": plan["portal_url"],
                "download_url_redacted": capture["download_url"],
                "capture_method": capture["capture_method"],
                "credentials_or_cookies_persisted": False,
                "automatic_retry": False,
            }

        audit = _audit_artifact(
            captured,
            publication_number,
            suggested_filename=capture["suggested_filename"],
            package_root=staging,
            max_uncompressed_bytes=args.max_uncompressed_bytes,
        )
        if local_artifact is not None:
            audit["warnings"].insert(
                0,
                "本地导入文件的来源未经工具验证；结构检查通过也不能证明其来自国知局。",
            )
        manifest = {
            "schema_version": 1,
            "timestamp_utc": timestamp,
            "publication_number": publication_number,
            "source": source_manifest,
            **audit,
        }
        (staging / "acquisition-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        staging.replace(package_dir)
        result = {
            "timestamp_utc": timestamp,
            "publication_number": publication_number,
            "package_dir": str(package_dir),
            "manifest": str(package_dir / "acquisition-manifest.json"),
            "state": manifest["state"],
            "source_authority": source_manifest["authority"],
            "missing_required_sections": manifest["missing_required_sections"],
            "eligible_for_writing_exemplar": False,
        }
        _append_audit(audit_log, result)
        structurally_complete = manifest["state"] == STRUCTURAL_COMPLETE_STATE
        print(
            json.dumps(
                {"ok": structurally_complete, **result},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if structurally_complete else 4
    except CnipaAccessStopError as exc:
        handoff = _write_manual_handoff_safely(
            output_dir=output_dir,
            publication_number=publication_number,
            portal=args.portal,
            reason=str(exc),
            timestamp=timestamp,
        )
        record = {
            "timestamp_utc": timestamp,
            "publication_number": publication_number,
            "state": MANUAL_HANDOFF_STATE,
            "stop_state": "STOPPED_NO_RETRY",
            "error_type": type(exc).__name__,
            "error": str(exc)[:1000],
            **handoff,
        }
        _append_audit(audit_log, record)
        print(json.dumps({"ok": False, **record}, ensure_ascii=False, indent=2))
        print(f"CNIPA_ACCESS_STOP: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:
        handoff = _write_manual_handoff_safely(
            output_dir=output_dir,
            publication_number=publication_number,
            portal=args.portal,
            reason=f"{type(exc).__name__}: {str(exc)[:900]}",
            timestamp=timestamp,
        )
        record = {
            "timestamp_utc": timestamp,
            "publication_number": publication_number,
            **handoff,
            "state": "ACQUISITION_OR_AUDIT_ERROR_NO_RETRY",
            "fallback_state": handoff.get("state", MANUAL_HANDOFF_STATE),
            "error_type": type(exc).__name__,
            "error": str(exc)[:1000],
        }
        _append_audit(audit_log, record)
        print(json.dumps({"ok": False, **record}, ensure_ascii=False, indent=2))
        print(f"CNIPA_DOWNLOAD_ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
