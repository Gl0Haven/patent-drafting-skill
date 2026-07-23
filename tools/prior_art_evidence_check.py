#!/usr/bin/env python3
"""Validate patent full-text evidence and domain-writing transfer records."""

from __future__ import annotations

import argparse
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlparse


FULLTEXT_STATUSES = {
    "FULLTEXT_VERIFIED",
    "PARTIAL_TEXT",
    "METADATA_ONLY",
    "ACCESS_BLOCKED",
}
PURPOSES_REQUIRING_FULLTEXT = {"FINAL_PRIOR_ART", "WRITING_EXEMPLAR"}
ALL_RECORDED_SECTIONS = ("bibliographic", "abstract", "claims", "description", "drawings")
# `drawings` in this ledger means 说明书附图, not an abstract drawing or an
# arbitrary image.  The two entries below are a workflow quality gate requested
# for every verified package; they are not a statement that every invention
# publication is legally required to contain drawings.
WORKFLOW_HARD_REQUIRED_SECTIONS = {"description", "drawings"}
BEST_EFFORT_SECTIONS = {"bibliographic", "abstract", "claims"}
GENERIC_NOTES = {"已审阅", "已检查", "无问题", "正常", "通过", "checked", "ok", "pass"}
GENERIC_DRAFT_PHRASES = (
    "显著提高",
    "大大提高",
    "有效解决",
    "具有重要意义",
    "具有广泛的应用前景",
    "广泛应用前景",
    "综上所述",
)
CN_PUBLICATION_RE = re.compile(r"^CN\d{7,12}[A-Z]\d?$")
IPC_SUBCLASS_RE = re.compile(r"^[A-HY]\d{2}[A-Z]$")


TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "case_id": "replace-with-case-id",
    "template_notice": (
        "Schema scaffold only: replace every example URL, path, hash, page count, "
        "location, excerpt, observation, transfer sentence, and declaration with checked evidence."
    ),
    "current_case": {
        "language": "zh-CN",
        "ipc_subclasses": ["G06F"],
        "technical_problem_or_chain": "用中文概述本案真实技术问题、输入、处理关系和输出链。",
    },
    "documents": [
        {
            "id": "D1",
            "pub_number": "CN112345678A",
            "family_id": "FAMILY-1",
            "purposes": ["FINAL_PRIOR_ART", "WRITING_EXEMPLAR"],
            "jurisdiction": "CN",
            "language": "zh-CN",
            "source_authority": "CNIPA",
            "source_database": "CNIPA 专利公布公告系统",
            "source_url": "https://epub.cnipa.gov.cn/replace-with-official-record-url",
            "ipc_subclasses": ["G06F"],
            "technical_alignment": {
                "shared_ipc_subclasses": ["G06F"],
                "shared_problem_or_chain": "用中文说明与本案共同的技术问题或处理链，不得只写领域相同。",
                "excluded_facts": "用中文列出不得从该范例迁入本案的部件、数值、效果和因果关系。",
            },
            "retrieved_at": "2026-07-22T12:00:00+08:00",
            "fulltext_status": "FULLTEXT_VERIFIED",
            "artifact": {
                "path": "fulltext/CN112345678A.pdf",
                "file_role": "ORIGINAL_PUBLICATION",
                "media_type": "application/pdf",
                "bytes": 123456,
                "sha256": "replace-with-64-lowercase-hex-digits",
                "page_count": 3,
            },
            "identity": {
                "verified": True,
                "marker": "CN 112345678 A",
                "location": "p.1",
                "method": "VISUAL_ORIGINAL_PAGE",
            },
            "sections": {
                "bibliographic": {"status": "PRESENT", "locations": ["p.1"]},
                "abstract": {"status": "PRESENT", "locations": ["p.1"]},
                "claims": {"status": "PRESENT", "locations": ["p.2"]},
                "description": {"status": "PRESENT", "locations": ["p.2"]},
                "drawings": {
                    "status": "PRESENT",
                    "locations": ["p.3 图1"],
                },
            },
            "visual_review": {
                "status": "COMPLETE",
                "reviewer": "reviewer-id",
                "total_pages": 3,
                "page_records": [
                    {"page": 1, "notes": "著录页、公开号和摘要已与候选记录核对"},
                    {"page": 2, "notes": "权利要求和说明书正文边界已逐项核对"},
                    {"page": 3, "notes": "说明书附图、图号及正文引用关系已逐项核对"},
                ],
            },
            "citations": [
                {
                    "location": "claim 1; para. [0021]",
                    "proposition": "replace with the exact feature/teaching relied upon",
                }
            ],
        },
        {
            "id": "D2",
            "pub_number": "CN109876543A",
            "family_id": "FAMILY-2",
            "purposes": ["WRITING_EXEMPLAR"],
            "jurisdiction": "CN",
            "language": "zh-CN",
            "source_authority": "CNIPA",
            "source_database": "CNIPA 专利公布公告系统",
            "source_url": "https://epub.cnipa.gov.cn/replace-with-second-official-record-url",
            "ipc_subclasses": ["G06F"],
            "technical_alignment": {
                "shared_ipc_subclasses": ["G06F"],
                "shared_problem_or_chain": "用中文说明第二个独立专利族与本案共同的技术问题或依赖链。",
                "excluded_facts": "用中文说明该文献特有且不得迁入本案的技术事实。",
            },
            "retrieved_at": "2026-07-22T12:05:00+08:00",
            "fulltext_status": "FULLTEXT_VERIFIED",
            "artifact": {
                "path": "fulltext/CN109876543A.pdf",
                "file_role": "ORIGINAL_PUBLICATION",
                "media_type": "application/pdf",
                "bytes": 123456,
                "sha256": "replace-with-64-lowercase-hex-digits",
                "page_count": 3,
            },
            "identity": {
                "verified": True,
                "marker": "CN 109876543 A",
                "location": "p.1",
                "method": "VISUAL_ORIGINAL_PAGE",
            },
            "sections": {
                "bibliographic": {"status": "PRESENT", "locations": ["p.1"]},
                "abstract": {"status": "PRESENT", "locations": ["p.1"]},
                "claims": {"status": "PRESENT", "locations": ["p.2"]},
                "description": {"status": "PRESENT", "locations": ["p.2"]},
                "drawings": {
                    "status": "PRESENT",
                    "locations": ["p.3 图1"],
                },
            },
            "visual_review": {
                "status": "COMPLETE",
                "reviewer": "reviewer-id",
                "total_pages": 3,
                "page_records": [
                    {"page": 1, "notes": "著录页、公开号和摘要已与候选记录核对"},
                    {"page": 2, "notes": "权利要求和说明书正文边界已逐项核对"},
                    {"page": 3, "notes": "说明书附图、图号及正文引用关系已逐项核对"},
                ],
            },
        }
    ],
    "writing_patterns": [
        {
            "id": "WP1",
            "label": "先定义中间技术量，再说明约束与下游消费者",
            "classification": "FIELD_PATTERN",
            "source_evidence": [
                {
                    "document_id": "D1",
                    "location": "paras. [0020]-[0023]",
                    "observation": "该段按定义、生成条件和后续用途逐层展开中间量",
                    "source_excerpt": "先确定中间处理量，再依据约束关系生成后续处理所需的数据。",
                    "excerpt_check_method": "VISUAL_ORIGINAL_PAGE",
                    "excerpt_verified": True,
                },
                {
                    "document_id": "D2",
                    "location": "paras. [0031]-[0034]",
                    "observation": "独立专利族以相同依赖顺序组织定义、约束和消费者",
                    "source_excerpt": "所述中间结果满足预设条件时，将其提供给后续处理模块。",
                    "excerpt_check_method": "VISUAL_ORIGINAL_PAGE",
                    "excerpt_verified": True,
                },
            ],
            "abstract_pattern": "先界定中间产出的组成和边界，再写生成约束，最后连接其直接消费者。",
            "limits": "仅适用于本案确有中间产出且材料给出组成、约束和消费者的情形。",
            "allowed_terms": ["本案技术术语"],
            "case_transfer": {
                "draft": (
                    "本案材料将中间技术量定义为由输入参数与边界条件共同确定的数据对象。"
                    "该数据对象仅在满足材料所载约束时传递给后续处理模块。"
                ),
                "fit_reason": "用中文说明该组织顺序为何符合本案真实技术依赖链，而不是仅称表述更专业。",
                "sentence_evidence": [
                    {
                        "sentence": "本案材料将中间技术量定义为由输入参数与边界条件共同确定的数据对象。",
                        "source_ref": "material.pdf p.3",
                        "support_type": "MATERIAL",
                    },
                    {
                        "sentence": "该数据对象仅在满足材料所载约束时传递给后续处理模块。",
                        "source_ref": "material.pdf p.4",
                        "support_type": "MATERIAL",
                    },
                ],
                "no_imported_facts": True,
                "copy_check_completed": True,
                "template_review_completed": True,
            },
        }
    ],
    "declarations": {
        "no_access_control_bypass": True,
        "ocr_used_for_navigation_only": True,
        "fulltext_gate_complete": True,
        "writing_learning_gate_complete": True,
    },
}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normal(value: str) -> str:
    return "".join(ch.lower() for ch in value if ch.isalnum())


def _meaningful(value: Any, minimum: int = 8) -> bool:
    text = _text(value)
    return len(_normal(text)) >= minimum


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_time(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def _contains_han(value: Any) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", _text(value)))


def _is_official_cnipa_url(value: str) -> bool:
    parsed = urlparse(value)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return (
        parsed.scheme in {"http", "https"}
        and not parsed.username
        and not parsed.password
        and (hostname == "cnipa.gov.cn" or hostname.endswith(".cnipa.gov.cn"))
    )


def _validate_ipc_subclasses(value: Any, prefix: str, errors: list[str]) -> set[str]:
    if not isinstance(value, list) or not value:
        errors.append(f"{prefix} must be a non-empty list of IPC subclasses such as G06F")
        return set()
    normalized: set[str] = set()
    for index, item in enumerate(value):
        code = _text(item).upper().replace(" ", "")
        if not IPC_SUBCLASS_RE.fullmatch(code):
            errors.append(f"{prefix}[{index}] must be an IPC subclass such as G06F")
            continue
        normalized.add(code)
    return normalized


def _validate_current_case(data: dict[str, Any], errors: list[str]) -> set[str]:
    current = data.get("current_case")
    if not isinstance(current, dict):
        errors.append("current_case is required for Chinese writing-exemplar validation")
        return set()
    if current.get("language") != "zh-CN":
        errors.append("current_case.language must be zh-CN")
    ipc = _validate_ipc_subclasses(
        current.get("ipc_subclasses"), "current_case.ipc_subclasses", errors
    )
    problem = current.get("technical_problem_or_chain")
    if not _meaningful(problem, 20) or not _contains_han(problem):
        errors.append(
            "current_case.technical_problem_or_chain must substantively describe the case in Chinese"
        )
    return ipc


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？；!?;])\s+|\n+|(?<=[。！？；!?;])", text)
    return [item.strip() for item in parts if len(_normal(item)) >= 6]


def _remove_allowed(text: str, allowed_terms: list[str]) -> str:
    result = _normal(text)
    for term in allowed_terms:
        normalized = _normal(term)
        if normalized:
            result = result.replace(normalized, "")
    return result


def _longest_character_overlap(left: str, right: str) -> tuple[int, str]:
    match = SequenceMatcher(None, left, right, autojunk=False).find_longest_match(
        0, len(left), 0, len(right)
    )
    return match.size, left[match.a : match.a + match.size]


def _longest_token_overlap(left: str, right: str) -> int:
    left_tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", left.lower())
    right_tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", right.lower())
    match = SequenceMatcher(None, left_tokens, right_tokens, autojunk=False).find_longest_match(
        0, len(left_tokens), 0, len(right_tokens)
    )
    return match.size


def _inspect_pdf(path: Path) -> tuple[int | None, str | None]:
    try:
        with path.open("rb") as handle:
            head = handle.read(8192).lower()
    except OSError as exc:
        return None, f"cannot read artifact: {exc}"
    if not head.startswith(b"%pdf-"):
        if b"<html" in head or b"<!doctype html" in head or b"captcha" in head:
            return None, "artifact looks like an HTML/login/CAPTCHA page"
        return None, "artifact does not have a PDF signature"
    try:
        import fitz  # type: ignore
    except ImportError:
        return None, "PyMuPDF is unavailable; install tools/requirements.txt"
    try:
        with fitz.open(path) as document:
            if document.needs_pass:
                return None, "artifact PDF is password-protected"
            if document.page_count < 1:
                return None, "artifact PDF has no pages"
            for index in range(document.page_count):
                document.load_page(index)
            return document.page_count, None
    except Exception as exc:
        return None, f"artifact PDF cannot be parsed page by page: {exc}"


def _validate_fulltext_document(
    document: dict[str, Any],
    *,
    index: int,
    base_dir: Path,
    errors: list[str],
) -> None:
    prefix = f"documents[{index}]"
    artifact = document.get("artifact")
    if not isinstance(artifact, dict):
        errors.append(f"{prefix}.artifact is required for FULLTEXT_VERIFIED")
        return
    raw_path = _text(artifact.get("path"))
    if not raw_path:
        errors.append(f"{prefix}.artifact.path is required")
        return
    path = Path(raw_path)
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    if not path.is_file():
        errors.append(f"{prefix}.artifact.path does not exist: {path}")
        return
    if artifact.get("file_role") != "ORIGINAL_PUBLICATION":
        errors.append(f"{prefix}.artifact.file_role must be ORIGINAL_PUBLICATION")
    if artifact.get("media_type") != "application/pdf":
        errors.append(f"{prefix}.artifact.media_type must be application/pdf")
    expected_bytes = artifact.get("bytes")
    actual_bytes = path.stat().st_size
    if not isinstance(expected_bytes, int) or expected_bytes <= 0:
        errors.append(f"{prefix}.artifact.bytes must be a positive integer")
    elif expected_bytes != actual_bytes:
        errors.append(
            f"{prefix}.artifact.bytes mismatch: ledger={expected_bytes}, actual={actual_bytes}"
        )
    expected_hash = _text(artifact.get("sha256")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        errors.append(f"{prefix}.artifact.sha256 must be 64 lowercase hex digits")
    else:
        actual_hash = _sha256(path)
        if expected_hash != actual_hash:
            errors.append(f"{prefix}.artifact.sha256 mismatch")
    actual_pages, pdf_error = _inspect_pdf(path)
    if pdf_error:
        errors.append(f"{prefix}.artifact: {pdf_error}")
        return
    expected_pages = artifact.get("page_count")
    if not isinstance(expected_pages, int) or expected_pages < 1:
        errors.append(f"{prefix}.artifact.page_count must be a positive integer")
    elif expected_pages != actual_pages:
        errors.append(
            f"{prefix}.artifact.page_count mismatch: ledger={expected_pages}, actual={actual_pages}"
        )

    pub_number = _normal(_text(document.get("pub_number")))
    identity = document.get("identity")
    if not isinstance(identity, dict):
        errors.append(f"{prefix}.identity is required")
    else:
        if identity.get("verified") is not True:
            errors.append(f"{prefix}.identity.verified must be true")
        marker = _normal(_text(identity.get("marker")))
        if not pub_number or pub_number not in marker:
            errors.append(f"{prefix}.identity.marker must contain the normalized pub_number")
        if not _meaningful(identity.get("location"), 2):
            errors.append(f"{prefix}.identity.location must identify an original page")
        if identity.get("method") not in {"VISUAL_ORIGINAL_PAGE", "TEXT_AND_VISUAL"}:
            errors.append(
                f"{prefix}.identity.method must be VISUAL_ORIGINAL_PAGE or TEXT_AND_VISUAL"
            )

    sections = document.get("sections")
    if not isinstance(sections, dict):
        errors.append(f"{prefix}.sections is required")
    else:
        for name in ALL_RECORDED_SECTIONS:
            value = sections.get(name)
            section_prefix = f"{prefix}.sections.{name}"
            if not isinstance(value, dict):
                errors.append(f"{section_prefix} is required")
                continue
            status = value.get("status")
            if name in WORKFLOW_HARD_REQUIRED_SECTIONS:
                allowed = {"PRESENT"}
            elif name in BEST_EFFORT_SECTIONS:
                allowed = {"PRESENT", "NOT_ACQUIRED", "NOT_APPLICABLE"}
            else:  # Defensive guard if the recorded-section schema is extended.
                errors.append(f"{section_prefix} has no declared section policy")
                continue
            if status not in allowed:
                if name in WORKFLOW_HARD_REQUIRED_SECTIONS:
                    errors.append(
                        f"{section_prefix}.status must be PRESENT under the "
                        "description-plus-description-drawings workflow hard gate"
                    )
                else:
                    errors.append(f"{section_prefix}.status must be one of {sorted(allowed)}")
                continue
            if status == "PRESENT":
                locations = value.get("locations")
                if not isinstance(locations, list) or not locations or not all(
                    _meaningful(item, 2) for item in locations
                ):
                    errors.append(f"{section_prefix}.locations must contain exact positions")
            elif not _meaningful(value.get("reason"), 8):
                errors.append(f"{section_prefix}.reason is required for {status}")

    visual = document.get("visual_review")
    if not isinstance(visual, dict):
        errors.append(f"{prefix}.visual_review is required")
        return
    if visual.get("status") != "COMPLETE":
        errors.append(f"{prefix}.visual_review.status must be COMPLETE")
    if not _meaningful(visual.get("reviewer"), 3):
        errors.append(f"{prefix}.visual_review.reviewer is required")
    if visual.get("total_pages") != actual_pages:
        errors.append(f"{prefix}.visual_review.total_pages must equal parsed PDF page count")
    records = visual.get("page_records")
    if not isinstance(records, list):
        errors.append(f"{prefix}.visual_review.page_records must be a list")
        return
    pages: list[int] = []
    note_counts: dict[str, int] = {}
    for record_index, record in enumerate(records):
        record_prefix = f"{prefix}.visual_review.page_records[{record_index}]"
        if not isinstance(record, dict):
            errors.append(f"{record_prefix} must be an object")
            continue
        page = record.get("page")
        if not isinstance(page, int):
            errors.append(f"{record_prefix}.page must be an integer")
            continue
        pages.append(page)
        notes = _text(record.get("notes"))
        normalized_note = _normal(notes)
        if len(normalized_note) < 8 or normalized_note in {_normal(item) for item in GENERIC_NOTES}:
            errors.append(f"{record_prefix}.notes must record page-specific content")
        if normalized_note:
            note_counts[normalized_note] = note_counts.get(normalized_note, 0) + 1
    expected_page_set = set(range(1, (actual_pages or 0) + 1))
    if set(pages) != expected_page_set or len(pages) != len(expected_page_set):
        errors.append(
            f"{prefix}.visual_review.page_records must cover every page exactly once"
        )
    if actual_pages and actual_pages >= 4 and note_counts:
        repeated = max(note_counts.values())
        if repeated / actual_pages > 0.5:
            errors.append(
                f"{prefix}.visual_review uses the same note on more than half the pages"
            )

    if "FINAL_PRIOR_ART" in set(document.get("purposes", [])):
        citations = document.get("citations")
        if not isinstance(citations, list) or not citations:
            errors.append(f"{prefix}.citations is required for FINAL_PRIOR_ART")
        else:
            for citation_index, citation in enumerate(citations):
                citation_prefix = f"{prefix}.citations[{citation_index}]"
                if not isinstance(citation, dict):
                    errors.append(f"{citation_prefix} must be an object")
                    continue
                if not _meaningful(citation.get("location"), 3):
                    errors.append(f"{citation_prefix}.location must be exact")
                if not _meaningful(citation.get("proposition"), 12):
                    errors.append(f"{citation_prefix}.proposition must state the relied-on teaching")


def _validate_writing_exemplar_document(
    document: dict[str, Any],
    *,
    index: int,
    current_case_ipc: set[str],
    errors: list[str],
) -> None:
    """Ensure style-learning sources are Chinese CN patents aligned to this case."""
    prefix = f"documents[{index}]"
    pub_number = _text(document.get("pub_number")).upper().replace(" ", "")
    if not CN_PUBLICATION_RE.fullmatch(pub_number):
        errors.append(f"{prefix}.pub_number must be a Chinese CN publication number")
    if document.get("jurisdiction") != "CN":
        errors.append(f"{prefix}.jurisdiction must be CN for WRITING_EXEMPLAR")
    if document.get("language") != "zh-CN":
        errors.append(f"{prefix}.language must be zh-CN for WRITING_EXEMPLAR")
    if document.get("source_authority") != "CNIPA":
        errors.append(f"{prefix}.source_authority must be CNIPA for WRITING_EXEMPLAR")
    source_database = _text(document.get("source_database"))
    if "CNIPA" not in source_database.upper() and "国知局" not in source_database:
        errors.append(
            f"{prefix}.source_database must identify a CNIPA/国知局 official source"
        )
    if not _is_official_cnipa_url(_text(document.get("source_url"))):
        errors.append(f"{prefix}.source_url must be an official cnipa.gov.cn URL")

    document_ipc = _validate_ipc_subclasses(
        document.get("ipc_subclasses"), f"{prefix}.ipc_subclasses", errors
    )
    sections = document.get("sections")
    drawings = sections.get("drawings") if isinstance(sections, dict) else None
    if not isinstance(drawings, dict) or drawings.get("status") != "PRESENT":
        errors.append(
            f"{prefix}.sections.drawings.status must be PRESENT for WRITING_EXEMPLAR"
        )

    alignment = document.get("technical_alignment")
    if not isinstance(alignment, dict):
        errors.append(f"{prefix}.technical_alignment is required for WRITING_EXEMPLAR")
        return
    shared_ipc = _validate_ipc_subclasses(
        alignment.get("shared_ipc_subclasses"),
        f"{prefix}.technical_alignment.shared_ipc_subclasses",
        errors,
    )
    if shared_ipc and not shared_ipc.issubset(document_ipc):
        errors.append(
            f"{prefix}.technical_alignment.shared_ipc_subclasses must occur in the document"
        )
    if shared_ipc and not shared_ipc.issubset(current_case_ipc):
        errors.append(
            f"{prefix}.technical_alignment.shared_ipc_subclasses must occur in current_case"
        )
    if not _meaningful(alignment.get("shared_problem_or_chain"), 20) or not _contains_han(
        alignment.get("shared_problem_or_chain")
    ):
        errors.append(
            f"{prefix}.technical_alignment.shared_problem_or_chain must explain technical fit in Chinese"
        )
    if not _meaningful(alignment.get("excluded_facts"), 16) or not _contains_han(
        alignment.get("excluded_facts")
    ):
        errors.append(
            f"{prefix}.technical_alignment.excluded_facts must identify non-transferable facts in Chinese"
        )


def _validate_documents(
    data: dict[str, Any],
    base_dir: Path,
    errors: list[str],
    warnings: list[str],
    *,
    validate_writing_sources: bool,
    current_case_ipc: set[str],
) -> dict[str, dict[str, Any]]:
    documents = data.get("documents")
    if not isinstance(documents, list) or not documents:
        errors.append("documents must be a non-empty list")
        return {}
    by_id: dict[str, dict[str, Any]] = {}
    for index, document in enumerate(documents):
        prefix = f"documents[{index}]"
        if not isinstance(document, dict):
            errors.append(f"{prefix} must be an object")
            continue
        doc_id = _text(document.get("id"))
        if not doc_id:
            errors.append(f"{prefix}.id is required")
        elif doc_id in by_id:
            errors.append(f"{prefix}.id is duplicated: {doc_id}")
        else:
            by_id[doc_id] = document
        if not _meaningful(document.get("pub_number"), 4):
            errors.append(f"{prefix}.pub_number is required")
        if not _meaningful(document.get("family_id"), 3):
            errors.append(f"{prefix}.family_id is required")
        purposes = document.get("purposes")
        if not isinstance(purposes, list) or not purposes or not all(
            isinstance(item, str) and item.strip() for item in purposes
        ):
            errors.append(f"{prefix}.purposes must be a non-empty string list")
            purposes = []
        if not _meaningful(document.get("source_database"), 3):
            errors.append(f"{prefix}.source_database is required")
        source_url = _text(document.get("source_url"))
        if not _is_http_url(source_url):
            errors.append(f"{prefix}.source_url must be an HTTP(S) URL")
        retrieved = _text(document.get("retrieved_at"))
        if not retrieved or not _parse_time(retrieved):
            errors.append(f"{prefix}.retrieved_at must be timezone-aware ISO 8601")
        status = document.get("fulltext_status")
        if status not in FULLTEXT_STATUSES:
            errors.append(f"{prefix}.fulltext_status must be one of {sorted(FULLTEXT_STATUSES)}")
            continue
        if set(purposes) & PURPOSES_REQUIRING_FULLTEXT and status != "FULLTEXT_VERIFIED":
            errors.append(
                f"{prefix} purposes {sorted(set(purposes) & PURPOSES_REQUIRING_FULLTEXT)} "
                "require FULLTEXT_VERIFIED"
            )
        if status == "FULLTEXT_VERIFIED":
            _validate_fulltext_document(document, index=index, base_dir=base_dir, errors=errors)
        elif document.get("artifact") and not (set(purposes) & PURPOSES_REQUIRING_FULLTEXT):
            warnings.append(
                f"{prefix} has an artifact but remains {status}; do not cite it as verified full text"
            )
        if validate_writing_sources and "WRITING_EXEMPLAR" in set(purposes):
            _validate_writing_exemplar_document(
                document,
                index=index,
                current_case_ipc=current_case_ipc,
                errors=errors,
            )
    return by_id


def _validate_writing_patterns(
    data: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    base_dir: Path,
    errors: list[str],
) -> None:
    patterns = data.get("writing_patterns")
    if not isinstance(patterns, list) or not patterns:
        errors.append("writing_patterns must contain at least one transfer-tested strategy")
        return
    seen: set[str] = set()
    drafts: list[tuple[str, str]] = []
    field_pattern_count = 0
    extracted_text_cache: dict[str, str | None] = {}
    for index, pattern in enumerate(patterns):
        prefix = f"writing_patterns[{index}]"
        if not isinstance(pattern, dict):
            errors.append(f"{prefix} must be an object")
            continue
        pattern_id = _text(pattern.get("id"))
        if not pattern_id:
            errors.append(f"{prefix}.id is required")
        elif pattern_id in seen:
            errors.append(f"{prefix}.id is duplicated: {pattern_id}")
        else:
            seen.add(pattern_id)
        if not _meaningful(pattern.get("label"), 8):
            errors.append(f"{prefix}.label must describe a reusable writing decision")
        elif not _contains_han(pattern.get("label")):
            errors.append(f"{prefix}.label must be written in Chinese")
        classification = pattern.get("classification")
        if classification not in {"FIELD_PATTERN", "SINGLE_EXEMPLAR_OBSERVATION"}:
            errors.append(
                f"{prefix}.classification must be FIELD_PATTERN or SINGLE_EXEMPLAR_OBSERVATION"
            )
        elif classification == "FIELD_PATTERN":
            field_pattern_count += 1
        sources = pattern.get("source_evidence")
        family_ids: set[str] = set()
        excerpts: list[str] = []
        if not isinstance(sources, list) or not sources:
            errors.append(f"{prefix}.source_evidence must be non-empty")
            sources = []
        for source_index, source in enumerate(sources):
            source_prefix = f"{prefix}.source_evidence[{source_index}]"
            if not isinstance(source, dict):
                errors.append(f"{source_prefix} must be an object")
                continue
            document_id = _text(source.get("document_id"))
            document = by_id.get(document_id)
            if document is None:
                errors.append(f"{source_prefix}.document_id is unknown: {document_id!r}")
            else:
                if document.get("fulltext_status") != "FULLTEXT_VERIFIED":
                    errors.append(f"{source_prefix} must reference FULLTEXT_VERIFIED material")
                if "WRITING_EXEMPLAR" not in set(document.get("purposes", [])):
                    errors.append(f"{source_prefix} document lacks WRITING_EXEMPLAR purpose")
                family = _text(document.get("family_id"))
                if family:
                    family_ids.add(family)
            if not _meaningful(source.get("location"), 3):
                errors.append(f"{source_prefix}.location must be exact")
            if not _meaningful(source.get("observation"), 12):
                errors.append(f"{source_prefix}.observation must explain the writing move")
            elif not _contains_han(source.get("observation")):
                errors.append(f"{source_prefix}.observation must be written in Chinese")
            excerpt = _text(source.get("source_excerpt"))
            if not _meaningful(excerpt, 8):
                errors.append(f"{source_prefix}.source_excerpt must be a short exact excerpt")
            elif not _contains_han(excerpt):
                errors.append(
                    f"{source_prefix}.source_excerpt must quote the Chinese publication text"
                )
            elif len(excerpt) > 400:
                errors.append(f"{source_prefix}.source_excerpt must not exceed 400 characters")
            else:
                excerpts.append(excerpt)
                method = source.get("excerpt_check_method")
                if method not in {"PDF_TEXT", "VISUAL_ORIGINAL_PAGE"}:
                    errors.append(
                        f"{source_prefix}.excerpt_check_method must be PDF_TEXT or "
                        "VISUAL_ORIGINAL_PAGE"
                    )
                elif method == "VISUAL_ORIGINAL_PAGE":
                    if source.get("excerpt_verified") is not True:
                        errors.append(
                            f"{source_prefix}.excerpt_verified must be true for visual checking"
                        )
                elif document is not None:
                    artifact = document.get("artifact")
                    raw_path = _text(artifact.get("path")) if isinstance(artifact, dict) else ""
                    if not raw_path:
                        errors.append(
                            f"{source_prefix} cannot check excerpt because artifact.path is missing"
                        )
                    else:
                        artifact_path = Path(raw_path)
                        if not artifact_path.is_absolute():
                            artifact_path = (base_dir / artifact_path).resolve()
                        cache_key = str(artifact_path)
                        if cache_key not in extracted_text_cache:
                            try:
                                import fitz  # type: ignore

                                with fitz.open(artifact_path) as pdf:
                                    extracted_text_cache[cache_key] = "\n".join(
                                        pdf.load_page(page).get_text("text")
                                        for page in range(pdf.page_count)
                                    )
                            except Exception:
                                extracted_text_cache[cache_key] = None
                        extracted = extracted_text_cache[cache_key]
                        if not extracted:
                            errors.append(
                                f"{source_prefix} PDF_TEXT check found no extractable text; "
                                "use a truthful visual original-page check"
                            )
                        elif _normal(excerpt) not in _normal(extracted):
                            errors.append(
                                f"{source_prefix}.source_excerpt was not found in the PDF text"
                            )
        if classification == "FIELD_PATTERN" and len(family_ids) < 2:
            errors.append(f"{prefix} FIELD_PATTERN requires at least two independent patent families")
        if classification == "SINGLE_EXEMPLAR_OBSERVATION" and len(family_ids) != 1:
            errors.append(
                f"{prefix} SINGLE_EXEMPLAR_OBSERVATION must rely on exactly one patent family"
            )
        if not _meaningful(pattern.get("abstract_pattern"), 20):
            errors.append(f"{prefix}.abstract_pattern must state a case-independent structure")
        elif not _contains_han(pattern.get("abstract_pattern")):
            errors.append(f"{prefix}.abstract_pattern must be written in Chinese")
        if not _meaningful(pattern.get("limits"), 12):
            errors.append(f"{prefix}.limits must state applicability boundaries")
        elif not _contains_han(pattern.get("limits")):
            errors.append(f"{prefix}.limits must be written in Chinese")
        allowed_terms_raw = pattern.get("allowed_terms", [])
        if not isinstance(allowed_terms_raw, list) or not all(
            isinstance(item, str) and item.strip() for item in allowed_terms_raw
        ):
            errors.append(f"{prefix}.allowed_terms must be a string list")
            allowed_terms: list[str] = []
        else:
            allowed_terms = allowed_terms_raw
            if len(allowed_terms) > 20:
                errors.append(f"{prefix}.allowed_terms must contain no more than 20 terms")
            for term_index, term in enumerate(allowed_terms):
                if len(_normal(term)) > 40 or re.search(r"[。！？；!?;\n]", term):
                    errors.append(
                        f"{prefix}.allowed_terms[{term_index}] must be a short technical term, "
                        "not a sentence or copied passage"
                    )

        transfer = pattern.get("case_transfer")
        if not isinstance(transfer, dict):
            errors.append(f"{prefix}.case_transfer is required")
            continue
        draft = _text(transfer.get("draft"))
        draft_sentences = _split_sentences(draft)
        if len(_normal(draft)) < 40 or len(draft_sentences) < 2:
            errors.append(f"{prefix}.case_transfer.draft must be a substantive transfer passage")
        elif not _contains_han(draft):
            errors.append(f"{prefix}.case_transfer.draft must be written in Chinese")
        else:
            drafts.append((pattern_id or prefix, draft))
        if not _meaningful(transfer.get("fit_reason"), 20):
            errors.append(f"{prefix}.case_transfer.fit_reason must explain technical fit")
        elif not _contains_han(transfer.get("fit_reason")):
            errors.append(f"{prefix}.case_transfer.fit_reason must be written in Chinese")
        for key in ("no_imported_facts", "copy_check_completed", "template_review_completed"):
            if transfer.get(key) is not True:
                errors.append(f"{prefix}.case_transfer.{key} must be true")
        evidence = transfer.get("sentence_evidence")
        mapped_sentences: set[str] = set()
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{prefix}.case_transfer.sentence_evidence must be non-empty")
            evidence = []
        for evidence_index, item in enumerate(evidence):
            item_prefix = f"{prefix}.case_transfer.sentence_evidence[{evidence_index}]"
            if not isinstance(item, dict):
                errors.append(f"{item_prefix} must be an object")
                continue
            sentence = _text(item.get("sentence"))
            normalized_sentence = _normal(sentence)
            if not _meaningful(sentence, 6) or normalized_sentence not in {
                _normal(item) for item in draft_sentences
            }:
                errors.append(
                    f"{item_prefix}.sentence must exactly map one substantive draft sentence"
                )
            else:
                mapped_sentences.add(normalized_sentence)
            if not _meaningful(item.get("source_ref"), 5):
                errors.append(f"{item_prefix}.source_ref must point to current-case evidence")
            if item.get("support_type") not in {"MATERIAL", "INVENTOR_CONFIRMED"}:
                errors.append(
                    f"{item_prefix}.support_type must be MATERIAL or INVENTOR_CONFIRMED"
                )
        for sentence in draft_sentences:
            normalized = _normal(sentence)
            if normalized not in mapped_sentences:
                errors.append(
                    f"{prefix}.case_transfer has an unmapped substantive sentence: {sentence[:80]!r}"
                )
        for phrase in GENERIC_DRAFT_PHRASES:
            if phrase in draft:
                errors.append(
                    f"{prefix}.case_transfer.draft contains unsupported/template phrase {phrase!r}"
                )
        if all(marker in draft for marker in ("首先", "其次", "最后")):
            errors.append(f"{prefix}.case_transfer.draft uses a mechanical 首先-其次-最后 frame")
        normalized_draft = _remove_allowed(draft, allowed_terms)
        for source_index, excerpt in enumerate(excerpts):
            normalized_excerpt = _remove_allowed(excerpt, allowed_terms)
            overlap, overlap_text = _longest_character_overlap(
                normalized_draft, normalized_excerpt
            )
            token_overlap = _longest_token_overlap(draft, excerpt)
            if overlap >= 24 or token_overlap >= 10:
                errors.append(
                    f"{prefix}.case_transfer.draft overlaps source_evidence[{source_index}] "
                    f"too closely (character_run={overlap}, token_run={token_overlap}, "
                    f"sample={overlap_text[:32]!r})"
                )

    for left_index, (left_id, left_draft) in enumerate(drafts):
        for right_id, right_draft in drafts[left_index + 1 :]:
            if min(len(_normal(left_draft)), len(_normal(right_draft))) < 60:
                continue
            ratio = SequenceMatcher(
                None, _normal(left_draft), _normal(right_draft), autojunk=False
            ).ratio()
            if ratio >= 0.85:
                errors.append(
                    f"writing pattern transfers {left_id!r} and {right_id!r} are too template-similar "
                    f"(ratio={ratio:.2f})"
                )
    if field_pattern_count < 1:
        errors.append(
            "writing_learning_gate_complete requires at least one FIELD_PATTERN "
            "supported by two independent patent families"
        )


def validate_ledger(
    data: Any,
    base_dir: Path,
    *,
    scope: str = "all",
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if scope not in {"all", "fulltext", "writing"}:
        return [f"unsupported validation scope: {scope!r}"], warnings
    if not isinstance(data, dict):
        return ["ledger root must be an object"], warnings
    if data.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if not _meaningful(data.get("case_id"), 3):
        errors.append("case_id is required")
    validate_writing_sources = scope in {"all", "writing"}
    current_case_ipc = (
        _validate_current_case(data, errors) if validate_writing_sources else set()
    )
    by_id = _validate_documents(
        data,
        base_dir,
        errors,
        warnings,
        validate_writing_sources=validate_writing_sources,
        current_case_ipc=current_case_ipc,
    )
    if validate_writing_sources:
        _validate_writing_patterns(data, by_id, base_dir, errors)
    declarations = data.get("declarations")
    if not isinstance(declarations, dict):
        errors.append("declarations is required")
    else:
        required_declarations = [
            "no_access_control_bypass",
            "ocr_used_for_navigation_only",
            "fulltext_gate_complete",
        ]
        if scope in {"all", "writing"}:
            required_declarations.append("writing_learning_gate_complete")
        for key in required_declarations:
            if declarations.get(key) is not True:
                errors.append(f"declarations.{key} must be true")
    return errors, warnings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate patent full-text identity/completeness/review evidence and "
            "domain-writing transfer records."
        )
    )
    parser.add_argument("ledger", nargs="?", type=Path)
    parser.add_argument("--print-template", action="store_true")
    parser.add_argument(
        "--scope",
        choices=("all", "fulltext", "writing"),
        default="all",
        help=(
            "validation gate: fulltext verifies acquired publications independently; "
            "writing also requires cross-family strategy transfer; all is the default"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.print_template:
        print(json.dumps(TEMPLATE, ensure_ascii=False, indent=2))
        return 0
    if args.ledger is None:
        print("PRIOR_ART_EVIDENCE_CHECK: FAIL: ledger path is required", file=sys.stderr)
        return 2
    try:
        with args.ledger.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"PRIOR_ART_EVIDENCE_CHECK: FAIL: cannot read ledger: {exc}", file=sys.stderr)
        return 2
    errors, warnings = validate_ledger(
        data,
        args.ledger.resolve().parent,
        scope=args.scope,
    )
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    if errors:
        print(f"PRIOR_ART_EVIDENCE_CHECK: FAIL ({len(errors)} error(s))", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"PRIOR_ART_EVIDENCE_CHECK: PASS (scope={args.scope})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
