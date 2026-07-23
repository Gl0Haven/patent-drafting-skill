#!/usr/bin/env python3
"""Validate evidence-backed learning from Chinese patent descriptions and drawings.

This validator checks provenance, traceability, coverage, and the declared scope of
the learning record.  It deliberately does not claim that a model's technical or
legal interpretation is true; that still requires page-by-page semantic review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable


BASE_SCOPE = {"DESCRIPTION", "DESCRIPTION_DRAWINGS"}
OPTIONAL_COMPONENTS = {
    "CLAIMS",
    "ABSTRACT",
    "ABSTRACT_DRAWING",
    "BIBLIOGRAPHIC_DATA",
}
ALLOWED_COMPONENTS = BASE_SCOPE | OPTIONAL_COMPONENTS
ALLOWED_SOURCE_STATUSES = {
    "USER_SUPPLIED_LEARNING_ONLY",
    "OFFICIAL_FULLTEXT_VERIFIED",
}
REQUIRED_SECTIONS = {
    "TECHNICAL_FIELD",
    "BACKGROUND",
    "INVENTION_CONTENT",
    "DRAWING_EXPLANATION",
    "EMBODIMENTS",
}
REQUIRED_CATEGORIES = {"STYLE", "CONTENT", "REQUIREMENT", "LOGIC"}
REQUIRED_COUNTERFACTUAL_DIMENSIONS = {
    "LOGIC_RELATION",
    "DRAWING_TEXT_RELATION",
    "DISCLOSURE_COMPLETENESS",
}
REQUIRED_REQUIREMENTS = {
    "CLEAR_COMPLETE_ENABLEMENT",
    "PROBLEM_SOLUTION_EFFECT",
    "SECTION_FUNCTION",
    "DRAWING_TEXT_CONSISTENCY",
    "WORDING_CLARITY",
}
CLASSIFICATIONS = {"SINGLE_EXEMPLAR_OBSERVATION", "FIELD_PATTERN"}
DOMAIN_ROLES = {"PRIMARY", "SECONDARY", "ENABLING"}
TRANSFER_SCOPES = {
    "CASE_ONLY",
    "SAME_ROUTE",
    "SAME_DOMAIN",
    "COMPOSITE_DOMAIN",
    "CROSS_DOMAIN_GENERAL",
}
DOMAIN_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
ROUTE_TARGET_RE = re.compile(
    r"^(?P<domain>[a-z0-9][a-z0-9._-]{2,127})::"
    r"(?P<route>[a-z0-9][a-z0-9._-]{2,127})$"
)
GENERIC_LEARNING_TEXT = {
    "语言严谨",
    "语言规范",
    "逻辑清晰",
    "内容完整",
    "先背景后方案",
    "符合专利写作要求",
    "值得学习",
    "可以借鉴",
}


TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "case_id": "replace-with-case-id",
    "learning_scope": ["DESCRIPTION", "DESCRIPTION_DRAWINGS"],
    "excluded_components": [
        "CLAIMS",
        "ABSTRACT",
        "ABSTRACT_DRAWING",
        "BIBLIOGRAPHIC_DATA",
    ],
    "material_manifest": "intake/material_manifest.json",
    "material_manifest_sha256": "replace-with-64-lowercase-hex-digits",
    "samples": [
        {
            "sample_id": "S1",
            "family_id": None,
            "publication_number": None,
            "title": "用户提供的中文专利说明书题名",
            "language": "zh-CN",
            "source_status": "USER_SUPPLIED_LEARNING_ONLY",
            "legal_evidence_eligible": False,
            "domain_profile": {
                "domains": [
                    {
                        "domain_key": "communications.signal-processing",
                        "role": "PRIMARY",
                        "route_key": "model-assisted-channel-estimation",
                        "evidence_refs": [],
                    },
                    {
                        "domain_key": "artificial-intelligence.deep-learning",
                        "role": "ENABLING",
                        "route_key": "supervised-end-to-end",
                        "evidence_refs": [],
                    },
                ],
                "integration_links": [
                    {
                        "from_domain": "artificial-intelligence.deep-learning",
                        "to_domain": "communications.signal-processing",
                        "relation_key": "model-assisted-channel-estimation",
                        "evidence_refs": [],
                    }
                ],
            },
            "components": {
                "DESCRIPTION": {
                    "source_id": "material-manifest-source-id",
                    "sha256": "replace-with-64-lowercase-hex-digits",
                    "page_count": 1,
                },
                "DESCRIPTION_DRAWINGS": {
                    "source_id": "material-manifest-source-id",
                    "sha256": "replace-with-64-lowercase-hex-digits",
                    "page_count": 1,
                },
            },
        }
    ],
    "section_function_map": [
        {
            "sample_id": "S1",
            "section": "TECHNICAL_FIELD",
            "purpose": "说明本节在该样本中限定了何种技术对象和应用边界。",
            "information_order": ["先定位技术领域", "再限定具体处理对象"],
            "source_refs": [
                {
                    "sample_id": "S1",
                    "component": "DESCRIPTION",
                    "page": 1,
                    "anchor": "技术领域第一段",
                }
            ],
        }
    ],
    "content_disclosure_map": [
        {
            "sample_id": "S1",
            "technical_object": "具体技术对象",
            "indispensable_means": ["必要技术手段及其关系"],
            "disclosure_granularity": "说明一般方案、细化实现和实施例分别公开到什么程度。",
            "evidence_boundary": "说明哪些事实未被样本支持或不能迁移。",
            "source_refs": [],
        }
    ],
    "logic_chains": [
        {
            "sample_id": "S1",
            "technical_problem": "可由背景技术直接推出的机制性问题",
            "technical_means": ["为解决该问题设置的必要处理关系"],
            "technical_effect": "由上述手段直接产生且有文本依据的效果",
            "input": "技术输入",
            "process": ["中间处理一", "中间处理二"],
            "output": "最终技术输出",
            "embodiment_support": "具体实施方式如何把一般方案落实为可实施细节。",
            "source_refs": [],
        }
    ],
    "inverse_reconstructions": [
        {
            "sample_id": "S1",
            "target_output": "从最终输出开始逆推",
            "preceding_state": "产生最终输出前必须存在的中间状态",
            "operations": ["按依赖顺序逆向列出的必要操作"],
            "required_conditions": ["边界、参数、结构或数据条件"],
            "uncertainties": ["原文仍未闭合的问题；没有时写 NONE 并说明核验依据"],
            "source_refs": [],
        }
    ],
    "drawing_text_map": [
        {
            "sample_id": "S1",
            "figure": "图1",
            "role": "该图承担的结构、流程或结果证明功能",
            "drawing_ref": {
                "sample_id": "S1",
                "component": "DESCRIPTION_DRAWINGS",
                "page": 1,
                "figure": "图1",
                "anchor": "图1整体",
            },
            "body_refs": [],
        }
    ],
    "sample_quality_assessments": [
        {
            "sample_id": "S1",
            "usable_writing_moves": [
                "说明该样本中哪些组织动作确实有助于清楚、完整地公开技术方案。"
            ],
            "defects_not_to_copy": [
                "指出公式、术语、图文关系、边界或效果论证中的具体缺陷；没有时写 NONE 并给出核验依据。"
            ],
            "unresolved_ambiguities": [
                "列出仅凭当前说明书仍不能确定的关系；没有时写 NONE 并给出核验依据。"
            ],
            "source_refs": [],
        }
    ],
    "counterfactual_checks": [
        {
            "sample_id": "S1",
            "dimension": "LOGIC_RELATION",
            "target_relation": "需要确认已经理解的因果或依赖关系",
            "hypothetical_change": "假设删去、调换或改变其中一个关键环节",
            "expected_break": "说明将导致哪个输入输出、条件继承或技术效果失去支撑",
            "reasoning": "基于原文位置解释为什么发生该断裂，而不是只说逻辑不清。",
            "source_refs": [],
        }
    ],
    "requirements_checklist": [
        {
            "sample_id": "S1",
            "requirement": "CLEAR_COMPLETE_ENABLEMENT",
            "status": "PASS",
            "analysis": "用具体事实说明样本如何满足或未满足该要求。",
            "source_refs": [],
        }
    ],
    "learning_findings": [
        {
            "finding_id": "F1",
            "category": "STYLE",
            "classification": "SINGLE_EXEMPLAR_OBSERVATION",
            "observation": "说明样本采用的具体写作动作及其所解决的披露问题。",
            "writing_action": "抽象为不携带他案技术事实、可供本案选择的写作动作。",
            "limits": "说明不适用条件和不能由单篇样本推出的结论。",
            "source_refs": [],
        }
    ],
    "transfer_plan": [
        {
            "finding_id": "F1",
            "action": "仅在本案材料支持相同技术关系时采用该组织动作。",
            "current_case_evidence_required": True,
            "copy_source_facts": False,
            "copy_distinctive_phrase": False,
            "transfer_scope": "CASE_ONLY",
            "target_domain_keys": [],
            "target_route_keys": [],
        }
    ],
    "declarations": {
        "learning_only_not_legal_evidence": True,
        "semantic_findings_manually_reviewed": True,
        "no_source_facts_or_distinctive_phrases_transferred": True,
    },
    "learning_complete": False,
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def nonempty_text(value: Any, minimum: int = 4) -> bool:
    return isinstance(value, str) and len(value.strip()) >= minimum


def nonempty_text_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(nonempty_text(item) for item in value)


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def string_set(
    value: Any,
    where: str,
    errors: list[str],
    *,
    require_nonempty: bool = False,
) -> set[str]:
    """Return a normalized string set without raising on malformed JSON arrays."""
    if not isinstance(value, list):
        errors.append(f"{where} 必须是数组。")
        return set()
    if require_nonempty and not value:
        errors.append(f"{where} 必须是非空数组。")
    result: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{where}[{index}] 必须是非空字符串。")
            continue
        normalized = item.strip()
        if normalized in result:
            errors.append(f"{where} 不得包含重复项：{normalized}。")
            continue
        result.add(normalized)
    return result


def stable_key(value: Any, where: str, errors: list[str]) -> str | None:
    """Validate a stable, language-neutral domain or route identifier."""
    if not isinstance(value, str) or not DOMAIN_KEY_RE.fullmatch(value.strip()):
        errors.append(
            f"{where} 必须是 3-128 位小写稳定标识，仅可含 a-z、0-9、点、下划线和连字符。"
        )
        return None
    return value.strip()


def connected_domain_graph(
    domain_keys: set[str], edges: set[frozenset[str]]
) -> bool:
    """Return whether the declared domains form one evidence-backed component."""
    if len(domain_keys) < 2:
        return False
    adjacency = {domain_key: set() for domain_key in domain_keys}
    for edge in edges:
        endpoints = list(edge)
        if len(endpoints) != 2 or not set(endpoints) <= domain_keys:
            continue
        left, right = endpoints
        adjacency[left].add(right)
        adjacency[right].add(left)
    visited: set[str] = set()
    pending = [next(iter(domain_keys))]
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        pending.extend(adjacency[current] - visited)
    return visited == domain_keys


def validate_ledger(data: Any, ledger_path: Path) -> tuple[list[str], list[str], dict[str, int]]:
    errors: list[str] = []
    warnings: list[str] = []
    counts = {
        "samples": 0,
        "domain_profiles": 0,
        "integration_links": 0,
        "source_refs": 0,
        "findings": 0,
        "logic_chains": 0,
        "drawing_links": 0,
        "sample_quality_assessments": 0,
        "counterfactual_checks": 0,
    }

    if not isinstance(data, dict):
        return ["账本根节点必须是 JSON 对象。"], warnings, counts
    if data.get("schema_version") != 1:
        errors.append("schema_version 必须为 1。")
    if not nonempty_text(data.get("case_id")):
        errors.append("case_id 缺失或为空。")

    scope = string_set(
        data.get("learning_scope"),
        "learning_scope",
        errors,
        require_nonempty=True,
    )
    unknown_scope = scope - ALLOWED_COMPONENTS
    if unknown_scope:
        errors.append(f"learning_scope 包含未知组成部分：{sorted(unknown_scope)}。")
    missing_base = BASE_SCOPE - scope
    if missing_base:
        errors.append(f"默认学习必须同时包含说明书正文和说明书附图，缺少：{sorted(missing_base)}。")

    extras = scope & OPTIONAL_COMPONENTS
    authorization = data.get("scope_authorization")
    if extras:
        if not isinstance(authorization, dict) or authorization.get("explicit_user_request") is not True:
            errors.append("学习权利要求书、摘要等额外组成部分前，scope_authorization.explicit_user_request 必须为 true。")
        provided = (
            string_set(
                authorization.get("provided_components"),
                "scope_authorization.provided_components",
                errors,
                require_nonempty=True,
            )
            if isinstance(authorization, dict)
            else set()
        )
        if extras - provided:
            errors.append(f"用户明确提供的额外组成部分记录不完整：{sorted(extras - provided)}。")
        unrequested = provided - extras
        if unrequested:
            errors.append(f"scope_authorization.provided_components 含未纳入范围的组成部分：{sorted(unrequested)}。")

    excluded = string_set(data.get("excluded_components"), "excluded_components", errors)
    expected_excluded = OPTIONAL_COMPONENTS - scope
    if excluded != expected_excluded:
        errors.append(
            "excluded_components 必须精确列出当前未学习的可选组成部分："
            f"{sorted(expected_excluded)}。"
        )

    manifest: dict[str, Any] | None = None
    manifest_sources: dict[str, dict[str, Any]] = {}
    manifest_path: Path | None = None
    manifest_value = data.get("material_manifest")
    if not nonempty_text(manifest_value):
        errors.append("material_manifest 缺失；学习样本必须绑定材料接入清单。")
    else:
        manifest_path = (ledger_path.parent / manifest_value).resolve()
        if not manifest_path.is_file():
            errors.append(f"material_manifest 不存在：{manifest_path}。")
        else:
            expected_hash = data.get("material_manifest_sha256")
            actual_hash = sha256_file(manifest_path)
            if expected_hash != actual_hash:
                errors.append("material_manifest_sha256 与当前材料清单不一致。")
            try:
                loaded = load_json(manifest_path)
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"material_manifest 无法解析：{exc}。")
            else:
                if not isinstance(loaded, dict):
                    errors.append("material_manifest 根节点必须是 JSON 对象。")
                else:
                    manifest = loaded
                    for source in _list(manifest.get("sources")):
                        if isinstance(source, dict) and nonempty_text(source.get("source_id")):
                            source_id = source["source_id"]
                            if source_id in manifest_sources:
                                errors.append(f"material_manifest 中 source_id 重复：{source_id}。")
                            else:
                                manifest_sources[source_id] = source

    samples = data.get("samples")
    if not isinstance(samples, list) or not samples:
        errors.append("samples 必须至少包含一个中文专利说明书样本。")
        samples = []
    counts["samples"] = len(samples)
    sample_map: dict[str, dict[str, Any]] = {}
    page_limits: dict[tuple[str, str], int] = {}
    source_families: dict[str, str | None] = {}
    source_publications: dict[str, str | None] = {}
    sample_artifact_fingerprints: dict[str, tuple[tuple[str, str], ...]] = {}
    sample_domain_keys: dict[str, set[str]] = {}
    sample_domain_routes: dict[str, set[tuple[str, str]]] = {}
    sample_domain_edges: dict[str, set[frozenset[str]]] = {}

    for index, sample in enumerate(samples):
        label = f"samples[{index}]"
        if not isinstance(sample, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        sample_id = sample.get("sample_id")
        if not nonempty_text(sample_id, 2):
            errors.append(f"{label}.sample_id 缺失。")
            continue
        if sample_id in sample_map:
            errors.append(f"sample_id 重复：{sample_id}。")
            continue
        sample_map[sample_id] = sample
        family_id = sample.get("family_id")
        source_families[sample_id] = family_id.strip() if nonempty_text(family_id, 2) else None
        publication_number = sample.get("publication_number")
        source_publications[sample_id] = (
            publication_number.strip().upper()
            if nonempty_text(publication_number, 5)
            else None
        )
        if sample.get("language") != "zh-CN":
            errors.append(f"{label}.language 必须为 zh-CN；当前流程只学习中文专利写法。")
        status = sample.get("source_status")
        if status not in ALLOWED_SOURCE_STATUSES:
            errors.append(f"{label}.source_status 非法：{status!r}。")
        if status == "USER_SUPPLIED_LEARNING_ONLY" and sample.get("legal_evidence_eligible") is not False:
            errors.append(f"{label} 是用户提供的学习样本，legal_evidence_eligible 必须为 false。")
        components = sample.get("components")
        if not isinstance(components, dict):
            errors.append(f"{label}.components 必须是对象。")
            continue
        if set(components) != scope:
            errors.append(f"{label}.components 必须与 learning_scope 精确一致。")
        component_source_ids: set[str] = set()
        for component_name in scope:
            component = components.get(component_name)
            component_label = f"{label}.components.{component_name}"
            if not isinstance(component, dict):
                errors.append(f"{component_label} 缺失。")
                continue
            source_id = component.get("source_id")
            if not nonempty_text(source_id, 2):
                errors.append(f"{component_label}.source_id 缺失。")
                continue
            if source_id in component_source_ids:
                errors.append(f"{label}.components 不得让多个组成部分复用同一 source_id：{source_id}。")
            component_source_ids.add(source_id)
            source = manifest_sources.get(source_id)
            if source is None:
                errors.append(f"{component_label}.source_id 未出现在 material_manifest 中。")
                continue
            if source.get("status") != "SUCCESS":
                errors.append(f"{component_label} 对应的材料接入状态不是 SUCCESS。")
            expected_sha = component.get("sha256")
            manifest_sha = source.get("source_sha256")
            if expected_sha != manifest_sha:
                errors.append(f"{component_label}.sha256 与 material_manifest 不一致。")
            pdf_analysis = source.get("pdf_analysis")
            if not isinstance(pdf_analysis, dict):
                errors.append(f"{component_label} 缺少 PDF 逐页审阅信息。")
                continue
            page_count = pdf_analysis.get("page_count")
            declared_pages = component.get("page_count")
            if not isinstance(page_count, int) or page_count < 1 or declared_pages != page_count:
                errors.append(f"{component_label}.page_count 与 material_manifest 不一致或非法。")
            else:
                page_limits[(sample_id, component_name)] = page_count
            if pdf_analysis.get("visual_review_complete") is not True:
                errors.append(f"{component_label} 尚未完成逐页视觉审阅。")
            if pdf_analysis.get("visually_reviewed_page_count") != page_count:
                errors.append(f"{component_label} 的已视觉审阅页数不等于总页数。")
            source_path_value = source.get("source_path")
            if not nonempty_text(source_path_value):
                errors.append(f"{component_label} 对应的 material_manifest.source_path 缺失。")
            else:
                source_path = Path(source_path_value)
                if not source_path.is_absolute() and manifest_path is not None:
                    source_path = (manifest_path.parent / source_path).resolve()
                if not source_path.is_file():
                    errors.append(f"{component_label} 的源文件不存在：{source_path}。")
                elif expected_sha != sha256_file(source_path):
                    errors.append(f"{component_label} 的源文件哈希已变化。")
        fingerprint_parts: list[tuple[str, str]] = []
        for component_name in sorted(scope):
            component = components.get(component_name)
            if isinstance(component, dict) and nonempty_text(component.get("sha256"), 64):
                fingerprint_parts.append((component_name, component["sha256"].strip().lower()))
        if len(fingerprint_parts) == len(scope):
            sample_artifact_fingerprints[sample_id] = tuple(fingerprint_parts)

    def check_ref(ref: Any, where: str) -> str | None:
        counts["source_refs"] += 1
        if not isinstance(ref, dict):
            errors.append(f"{where} 必须是来源定位对象。")
            return None
        sample_id = ref.get("sample_id")
        component = ref.get("component")
        page = ref.get("page")
        if sample_id not in sample_map:
            errors.append(f"{where}.sample_id 未指向已登记样本。")
            return None
        if component not in scope:
            errors.append(f"{where}.component 不在当前学习范围内：{component!r}。")
        if component in excluded:
            errors.append(f"{where} 引用了已排除组成部分：{component}。")
        page_limit = page_limits.get((sample_id, component))
        if not isinstance(page, int) or page < 1 or (page_limit is not None and page > page_limit):
            errors.append(f"{where}.page 超出该组成部分页码范围。")
        if not nonempty_text(ref.get("anchor")):
            errors.append(f"{where}.anchor 必须给出段落、标题、公式附近文字或图内区域。")
        if component == "DESCRIPTION_DRAWINGS" and not nonempty_text(ref.get("figure"), 2):
            errors.append(f"{where} 指向说明书附图时必须填写 figure。")
        return sample_id if isinstance(sample_id, str) else None

    def check_refs(value: Any, where: str, minimum: int = 1) -> list[str]:
        refs = value if isinstance(value, list) else []
        if len(refs) < minimum:
            errors.append(f"{where} 至少需要 {minimum} 条精确来源定位。")
        sample_ids: list[str] = []
        seen_refs: set[str] = set()
        for ref_index, ref in enumerate(refs):
            if isinstance(ref, dict):
                ref_key = json.dumps(ref, ensure_ascii=False, sort_keys=True)
                if ref_key in seen_refs:
                    errors.append(f"{where} 不得用重复定位凑足证据数量。")
                seen_refs.add(ref_key)
            sample_id = check_ref(ref, f"{where}[{ref_index}]")
            if sample_id:
                sample_ids.append(sample_id)
        return sample_ids

    # Domain profiles are optional for legacy ledgers.  Once declared, every
    # domain/route/link must be bound to the same sample's page-level evidence.
    for sample_id, sample in sample_map.items():
        profile = sample.get("domain_profile")
        if profile is None:
            continue
        label = f"samples[{sample_id!r}].domain_profile"
        counts["domain_profiles"] += 1
        if not isinstance(profile, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        domains = profile.get("domains")
        if not isinstance(domains, list) or not domains:
            errors.append(f"{label}.domains 必须是非空数组。")
            domains = []
        elif len(domains) > 8:
            errors.append(f"{label}.domains 最多登记 8 个领域实现条目。")

        domain_keys: set[str] = set()
        routes: set[tuple[str, str]] = set()
        roles_by_domain: dict[str, str] = {}
        has_primary = False
        for domain_index, domain in enumerate(domains):
            domain_label = f"{label}.domains[{domain_index}]"
            if not isinstance(domain, dict):
                errors.append(f"{domain_label} 必须是对象。")
                continue
            domain_key = stable_key(domain.get("domain_key"), f"{domain_label}.domain_key", errors)
            route_key = stable_key(domain.get("route_key"), f"{domain_label}.route_key", errors)
            role = domain.get("role")
            if role not in DOMAIN_ROLES:
                errors.append(f"{domain_label}.role 必须是 {sorted(DOMAIN_ROLES)} 之一。")
            elif role == "PRIMARY":
                has_primary = True
            ref_sample_ids = check_refs(
                domain.get("evidence_refs"), f"{domain_label}.evidence_refs"
            )
            foreign_samples = sorted(set(ref_sample_ids) - {sample_id})
            if foreign_samples:
                errors.append(
                    f"{domain_label} 的证据混入其他样本 {foreign_samples}；领域归属必须逐篇确认。"
                )
            if domain_key is None or route_key is None:
                continue
            pair = (domain_key, route_key)
            if pair in routes:
                errors.append(f"{domain_label} 重复登记领域/实现路线：{domain_key}::{route_key}。")
            routes.add(pair)
            domain_keys.add(domain_key)
            if domain_key in roles_by_domain and role != roles_by_domain[domain_key]:
                errors.append(f"{domain_label} 对同一领域声明了互相冲突的角色。")
            elif isinstance(role, str):
                roles_by_domain[domain_key] = role
        if domains and not has_primary:
            errors.append(f"{label}.domains 至少需要一个 PRIMARY 领域。")

        links = profile.get("integration_links", [])
        if not isinstance(links, list):
            errors.append(f"{label}.integration_links 必须是数组。")
            links = []
        edges: set[frozenset[str]] = set()
        seen_links: set[tuple[str, str, str]] = set()
        for link_index, link in enumerate(links):
            link_label = f"{label}.integration_links[{link_index}]"
            if not isinstance(link, dict):
                errors.append(f"{link_label} 必须是对象。")
                continue
            left = stable_key(link.get("from_domain"), f"{link_label}.from_domain", errors)
            right = stable_key(link.get("to_domain"), f"{link_label}.to_domain", errors)
            relation = stable_key(link.get("relation_key"), f"{link_label}.relation_key", errors)
            ref_sample_ids = check_refs(
                link.get("evidence_refs"), f"{link_label}.evidence_refs"
            )
            foreign_samples = sorted(set(ref_sample_ids) - {sample_id})
            if foreign_samples:
                errors.append(
                    f"{link_label} 的证据混入其他样本 {foreign_samples}；跨域耦合关系必须逐篇确认。"
                )
            if left is None or right is None or relation is None:
                continue
            if left == right:
                errors.append(f"{link_label} 的两个领域不得相同。")
            if left not in domain_keys or right not in domain_keys:
                errors.append(f"{link_label} 必须连接本样本已登记的两个领域。")
            canonical = tuple(sorted((left, right))) + (relation,)
            if canonical in seen_links:
                errors.append(f"{link_label} 重复登记同一跨域耦合关系。")
            seen_links.add(canonical)
            edges.add(frozenset((left, right)))
        counts["integration_links"] += len(links)
        sample_domain_keys[sample_id] = domain_keys
        sample_domain_routes[sample_id] = routes
        sample_domain_edges[sample_id] = edges

    def bind_item_to_sample(item: dict[str, Any], where: str, ref_sample_ids: list[str]) -> str | None:
        """Require a per-sample analysis item and all its evidence to target that sample."""
        sample_id = item.get("sample_id")
        if sample_id not in sample_map:
            errors.append(f"{where}.sample_id 未指向已登记样本。")
            return None
        foreign_samples = sorted({ref_id for ref_id in ref_sample_ids if ref_id != sample_id})
        if foreign_samples:
            errors.append(
                f"{where} 的来源定位混入其他样本 {foreign_samples}；逐篇分析不得互相代替。"
            )
        return sample_id

    section_items = data.get("section_function_map")
    if not isinstance(section_items, list):
        errors.append("section_function_map 必须是数组。")
        section_items = []
    seen_sections: set[tuple[str, str]] = set()
    for index, item in enumerate(section_items):
        label = f"section_function_map[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        section = item.get("section")
        if section not in REQUIRED_SECTIONS:
            errors.append(f"{label}.section 非法：{section!r}。")
        if not nonempty_text(item.get("purpose"), 12):
            errors.append(f"{label}.purpose 必须解释该章节承担的披露功能。")
        if not nonempty_text_list(item.get("information_order")):
            errors.append(f"{label}.information_order 必须重建信息展开顺序。")
        ref_sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs")
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None and isinstance(section, str):
            key = (sample_id, section)
            if key in seen_sections:
                errors.append(f"section_function_map 中样本 {sample_id} 的章节重复：{section}。")
            seen_sections.add(key)
    expected_sections = {
        (sample_id, section) for sample_id in sample_map for section in REQUIRED_SECTIONS
    }
    missing_sections = expected_sections - seen_sections
    if missing_sections:
        errors.append(
            "section_function_map 缺少逐篇章节功能："
            f"{[f'{sample_id}:{section}' for sample_id, section in sorted(missing_sections)]}。"
        )

    content_items = data.get("content_disclosure_map")
    if not isinstance(content_items, list) or not content_items:
        errors.append("content_disclosure_map 至少需要一条内容公开分析。")
        content_items = []
    content_samples: set[str] = set()
    for index, item in enumerate(content_items):
        label = f"content_disclosure_map[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        for field in ("technical_object", "disclosure_granularity", "evidence_boundary"):
            if not nonempty_text(item.get(field), 12):
                errors.append(f"{label}.{field} 必须给出具体分析。")
        if not nonempty_text_list(item.get("indispensable_means")):
            errors.append(f"{label}.indispensable_means 必须列出必要技术手段及关系。")
        ref_sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs", minimum=2)
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None:
            content_samples.add(sample_id)
    missing_content_samples = set(sample_map) - content_samples
    if missing_content_samples:
        errors.append(f"以下样本缺少内容公开分析：{sorted(missing_content_samples)}。")

    logic_items = data.get("logic_chains")
    if not isinstance(logic_items, list) or not logic_items:
        errors.append("logic_chains 至少需要一条问题—手段—效果与输入—处理—输出闭环。")
        logic_items = []
    counts["logic_chains"] = len(logic_items)
    logic_samples: set[str] = set()
    for index, item in enumerate(logic_items):
        label = f"logic_chains[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        for field in ("technical_problem", "technical_effect", "input", "output", "embodiment_support"):
            if not nonempty_text(item.get(field), 12):
                errors.append(f"{label}.{field} 必须给出具体技术关系。")
        for field in ("technical_means", "process"):
            if not nonempty_text_list(item.get(field)):
                errors.append(f"{label}.{field} 必须是非空的具体步骤数组。")
        refs = item.get("source_refs")
        ref_sample_ids = check_refs(refs, f"{label}.source_refs", minimum=3)
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None:
            logic_samples.add(sample_id)
        description_pages = {
            ref.get("page") for ref in _list(refs)
            if isinstance(ref, dict) and ref.get("component") == "DESCRIPTION"
        }
        if len(description_pages) < 2:
            errors.append(f"{label} 必须跨至少两个说明书正文页面重建问题、方案和实施例承接。")
    missing_logic_samples = set(sample_map) - logic_samples
    if missing_logic_samples:
        errors.append(f"以下样本缺少独立逻辑链重建：{sorted(missing_logic_samples)}。")

    inverse_items = data.get("inverse_reconstructions")
    if not isinstance(inverse_items, list) or not inverse_items:
        errors.append("inverse_reconstructions 至少需要一条从输出逆推输入和条件的独立重建。")
        inverse_items = []
    inverse_samples: set[str] = set()
    for index, item in enumerate(inverse_items):
        label = f"inverse_reconstructions[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        for field in ("target_output", "preceding_state"):
            if not nonempty_text(item.get(field), 12):
                errors.append(f"{label}.{field} 必须给出具体状态。")
        for field in ("operations", "required_conditions", "uncertainties"):
            if not nonempty_text_list(item.get(field)):
                errors.append(f"{label}.{field} 必须是非空数组；没有未决项时也要写明 NONE 及依据。")
        ref_sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs", minimum=2)
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None:
            inverse_samples.add(sample_id)
    missing_inverse_samples = set(sample_map) - inverse_samples
    if missing_inverse_samples:
        errors.append(f"以下样本缺少独立逆向重建：{sorted(missing_inverse_samples)}。")

    drawing_items = data.get("drawing_text_map")
    if not isinstance(drawing_items, list) or not drawing_items:
        errors.append("drawing_text_map 至少需要一条说明书正文与说明书附图对应关系。")
        drawing_items = []
    counts["drawing_links"] = len(drawing_items)
    drawing_samples: set[str] = set()
    for index, item in enumerate(drawing_items):
        label = f"drawing_text_map[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        if not nonempty_text(item.get("figure"), 2) or not nonempty_text(item.get("role"), 12):
            errors.append(f"{label} 必须说明图号和该图承担的具体披露功能。")
        drawing_ref = item.get("drawing_ref")
        drawing_sample_id = check_ref(drawing_ref, f"{label}.drawing_ref")
        if isinstance(drawing_ref, dict) and drawing_ref.get("component") != "DESCRIPTION_DRAWINGS":
            errors.append(f"{label}.drawing_ref 必须指向 DESCRIPTION_DRAWINGS。")
        body_refs = item.get("body_refs")
        body_sample_ids = check_refs(body_refs, f"{label}.body_refs")
        ref_sample_ids = body_sample_ids + ([drawing_sample_id] if drawing_sample_id else [])
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None:
            drawing_samples.add(sample_id)
        for body_ref in _list(body_refs):
            if isinstance(body_ref, dict) and body_ref.get("component") != "DESCRIPTION":
                errors.append(f"{label}.body_refs 必须指向 DESCRIPTION。")
    missing_drawing_samples = set(sample_map) - drawing_samples
    if missing_drawing_samples:
        errors.append(f"以下样本缺少正文—附图映射：{sorted(missing_drawing_samples)}。")

    quality_items = data.get("sample_quality_assessments")
    if not isinstance(quality_items, list) or not quality_items:
        errors.append("sample_quality_assessments 必须逐篇记录可学习动作、不可复制缺陷和未决歧义。")
        quality_items = []
    counts["sample_quality_assessments"] = len(quality_items)
    assessed_samples: set[str] = set()
    for index, item in enumerate(quality_items):
        label = f"sample_quality_assessments[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        sample_id = item.get("sample_id")
        if sample_id not in sample_map:
            errors.append(f"{label}.sample_id 未指向已登记样本。")
        elif sample_id in assessed_samples:
            errors.append(f"{label}.sample_id 重复。")
        else:
            assessed_samples.add(sample_id)
        for field in ("usable_writing_moves", "defects_not_to_copy", "unresolved_ambiguities"):
            if not nonempty_text_list(item.get(field)):
                errors.append(f"{label}.{field} 必须是非空的具体分析数组；没有时也要写明 NONE 及核验依据。")
        ref_sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs", minimum=2)
        bind_item_to_sample(item, label, ref_sample_ids)
    unassessed_samples = set(sample_map) - assessed_samples
    if unassessed_samples:
        errors.append(f"以下样本缺少质量与缺陷审阅：{sorted(unassessed_samples)}。")

    counterfactual_items = data.get("counterfactual_checks")
    if not isinstance(counterfactual_items, list) or not counterfactual_items:
        errors.append("counterfactual_checks 必须包含逻辑、图文和公开完整性的反事实检查。")
        counterfactual_items = []
    counts["counterfactual_checks"] = len(counterfactual_items)
    seen_dimensions: set[tuple[str, str]] = set()
    for index, item in enumerate(counterfactual_items):
        label = f"counterfactual_checks[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        dimension = item.get("dimension")
        if dimension not in REQUIRED_COUNTERFACTUAL_DIMENSIONS:
            errors.append(
                f"{label}.dimension 必须是 {sorted(REQUIRED_COUNTERFACTUAL_DIMENSIONS)} 之一。"
            )
        for field in ("target_relation", "hypothetical_change", "expected_break", "reasoning"):
            if not nonempty_text(item.get(field), 20):
                errors.append(f"{label}.{field} 必须具体说明被检验的关系及其断裂原因。")
        refs = item.get("source_refs")
        ref_sample_ids = check_refs(refs, f"{label}.source_refs", minimum=2)
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None and isinstance(dimension, str):
            key = (sample_id, dimension)
            if key in seen_dimensions:
                errors.append(f"counterfactual_checks 中样本 {sample_id} 的维度重复：{dimension}。")
            seen_dimensions.add(key)
        components = {
            ref.get("component") for ref in _list(refs) if isinstance(ref, dict)
        }
        if dimension == "DRAWING_TEXT_RELATION" and not BASE_SCOPE.issubset(components):
            errors.append(f"{label} 必须同时引用说明书正文和说明书附图。")
        if dimension in {"LOGIC_RELATION", "DISCLOSURE_COMPLETENESS"} and "DESCRIPTION" not in components:
            errors.append(f"{label} 必须引用说明书正文。")
    expected_dimensions = {
        (sample_id, dimension)
        for sample_id in sample_map
        for dimension in REQUIRED_COUNTERFACTUAL_DIMENSIONS
    }
    missing_dimensions = expected_dimensions - seen_dimensions
    if missing_dimensions:
        errors.append(
            "counterfactual_checks 缺少逐篇检查："
            f"{[f'{sample_id}:{dimension}' for sample_id, dimension in sorted(missing_dimensions)]}。"
        )

    requirement_items = data.get("requirements_checklist")
    if not isinstance(requirement_items, list):
        errors.append("requirements_checklist 必须是数组。")
        requirement_items = []
    seen_requirements: set[tuple[str, str]] = set()
    for index, item in enumerate(requirement_items):
        label = f"requirements_checklist[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        requirement = item.get("requirement")
        if requirement not in REQUIRED_REQUIREMENTS:
            errors.append(f"{label}.requirement 非法：{requirement!r}。")
        if item.get("status") not in {"PASS", "ISSUE", "UNKNOWN"}:
            errors.append(f"{label}.status 必须是 PASS、ISSUE 或 UNKNOWN。")
        if not nonempty_text(item.get("analysis"), 16):
            errors.append(f"{label}.analysis 必须说明判断依据，不能只写通过/无问题。")
        ref_sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs")
        sample_id = bind_item_to_sample(item, label, ref_sample_ids)
        if sample_id is not None and isinstance(requirement, str):
            key = (sample_id, requirement)
            if key in seen_requirements:
                errors.append(f"requirements_checklist 中样本 {sample_id} 的要求重复：{requirement}。")
            seen_requirements.add(key)
    expected_requirements = {
        (sample_id, requirement)
        for sample_id in sample_map
        for requirement in REQUIRED_REQUIREMENTS
    }
    missing_requirements = expected_requirements - seen_requirements
    if missing_requirements:
        errors.append(
            "requirements_checklist 缺少逐篇要求分析："
            f"{[f'{sample_id}:{requirement}' for sample_id, requirement in sorted(missing_requirements)]}。"
        )

    findings = data.get("learning_findings")
    if not isinstance(findings, list) or not findings:
        errors.append("learning_findings 必须包含可追溯的学习结论。")
        findings = []
    counts["findings"] = len(findings)
    finding_ids: set[str] = set()
    finding_categories: set[str] = set()
    finding_by_id: dict[str, dict[str, Any]] = {}
    finding_samples: dict[str, set[str]] = {}
    for index, item in enumerate(findings):
        label = f"learning_findings[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        finding_id = item.get("finding_id")
        if not nonempty_text(finding_id, 2) or finding_id in finding_ids:
            errors.append(f"{label}.finding_id 缺失或重复。")
        else:
            finding_ids.add(finding_id)
            finding_by_id[finding_id] = item
        category = item.get("category")
        if category not in REQUIRED_CATEGORIES:
            errors.append(f"{label}.category 必须是 {sorted(REQUIRED_CATEGORIES)} 之一。")
        else:
            finding_categories.add(category)
        classification = item.get("classification")
        if classification not in CLASSIFICATIONS:
            errors.append(f"{label}.classification 非法。")
        for field in ("observation", "writing_action", "limits"):
            value = item.get(field)
            if not nonempty_text(value, 20):
                errors.append(f"{label}.{field} 必须是具体且有边界的分析。")
            elif value.strip() in GENERIC_LEARNING_TEXT:
                errors.append(f"{label}.{field} 只是泛化评价，未证明实际学习。")
        sample_ids = check_refs(item.get("source_refs"), f"{label}.source_refs")
        if isinstance(finding_id, str) and finding_id in finding_by_id:
            finding_samples[finding_id] = set(sample_ids)
        if classification == "FIELD_PATTERN":
            distinct_sample_ids = set(sample_ids)
            family_ids = {
                source_families.get(sample_id)
                for sample_id in distinct_sample_ids
                if source_families.get(sample_id)
            }
            if len(family_ids) < 2:
                errors.append(f"{label} 标为 FIELD_PATTERN，但来源不足两个独立专利族。")
            publication_numbers = {
                source_publications.get(sample_id)
                for sample_id in distinct_sample_ids
                if source_publications.get(sample_id)
            }
            if len(publication_numbers) < 2:
                errors.append(f"{label} 标为 FIELD_PATTERN，但缺少两个不同的公开（公告）号。")
            artifact_fingerprints = {
                sample_artifact_fingerprints.get(sample_id)
                for sample_id in distinct_sample_ids
                if sample_artifact_fingerprints.get(sample_id)
            }
            if len(artifact_fingerprints) < 2:
                errors.append(f"{label} 标为 FIELD_PATTERN，但没有两个不同的样本文档指纹。")
    missing_categories = REQUIRED_CATEGORIES - finding_categories
    if missing_categories:
        errors.append(f"learning_findings 未覆盖：{sorted(missing_categories)}。")

    transfer_items = data.get("transfer_plan")
    if not isinstance(transfer_items, list):
        errors.append("transfer_plan 必须是数组。")
        transfer_items = []
    transferred_ids: set[str] = set()
    legacy_transfer_count = 0
    for index, item in enumerate(transfer_items):
        label = f"transfer_plan[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label} 必须是对象。")
            continue
        finding_id = item.get("finding_id")
        if finding_id not in finding_ids:
            errors.append(f"{label}.finding_id 未指向学习结论。")
        elif finding_id in transferred_ids:
            errors.append(f"{label}.finding_id 重复。")
        else:
            transferred_ids.add(finding_id)
        if not nonempty_text(item.get("action"), 16):
            errors.append(f"{label}.action 必须说明如何以本案技术关系驱动写作。")
        if item.get("current_case_evidence_required") is not True:
            errors.append(f"{label}.current_case_evidence_required 必须为 true。")
        if item.get("copy_source_facts") is not False:
            errors.append(f"{label}.copy_source_facts 必须为 false。")
        if item.get("copy_distinctive_phrase") is not False:
            errors.append(f"{label}.copy_distinctive_phrase 必须为 false。")

        domain_fields = {
            "transfer_scope",
            "target_domain_keys",
            "target_route_keys",
        }
        present_domain_fields = domain_fields & set(item)
        if not present_domain_fields:
            legacy_transfer_count += 1
            continue
        if present_domain_fields != domain_fields:
            errors.append(
                f"{label} 一旦声明领域迁移，必须同时提供 transfer_scope、"
                "target_domain_keys 和 target_route_keys。"
            )
            continue

        transfer_scope = item.get("transfer_scope")
        if transfer_scope not in TRANSFER_SCOPES:
            errors.append(f"{label}.transfer_scope 必须是 {sorted(TRANSFER_SCOPES)} 之一。")
            continue
        target_domains = string_set(
            item.get("target_domain_keys"), f"{label}.target_domain_keys", errors
        )
        target_routes = string_set(
            item.get("target_route_keys"), f"{label}.target_route_keys", errors
        )
        for domain_key in target_domains:
            stable_key(domain_key, f"{label}.target_domain_keys", errors)
        parsed_routes: set[tuple[str, str]] = set()
        for route_target in target_routes:
            match = ROUTE_TARGET_RE.fullmatch(route_target)
            if match is None:
                errors.append(
                    f"{label}.target_route_keys 的值必须采用 domain_key::route_key：{route_target!r}。"
                )
                continue
            pair = (match.group("domain"), match.group("route"))
            parsed_routes.add(pair)
            if pair[0] not in target_domains:
                errors.append(
                    f"{label}.target_route_keys 的领域 {pair[0]!r} 未列入 target_domain_keys。"
                )

        finding = finding_by_id.get(finding_id) if isinstance(finding_id, str) else None
        classification = finding.get("classification") if isinstance(finding, dict) else None
        category = finding.get("category") if isinstance(finding, dict) else None
        source_sample_ids = finding_samples.get(finding_id, set()) if isinstance(finding_id, str) else set()
        missing_profiles = sorted(source_sample_ids - set(sample_domain_keys))

        if transfer_scope == "CASE_ONLY":
            if classification != "SINGLE_EXEMPLAR_OBSERVATION":
                errors.append(f"{label} 的 CASE_ONLY 只能用于单例观察。")
            if target_domains or target_routes:
                errors.append(f"{label} 的 CASE_ONLY 不得声明目标领域或目标路线。")
            continue

        if classification != "FIELD_PATTERN":
            errors.append(f"{label} 的 {transfer_scope} 必须由 FIELD_PATTERN 支持。")
        if missing_profiles:
            errors.append(
                f"{label} 的来源样本缺少 domain_profile：{missing_profiles}；不得推断领域迁移。"
            )
            continue

        if transfer_scope == "SAME_ROUTE":
            if len(target_domains) != 1 or len(parsed_routes) != 1 or len(target_routes) != 1:
                errors.append(f"{label} 的 SAME_ROUTE 必须精确声明一个领域和一条实现路线。")
            elif any(
                next(iter(parsed_routes)) not in sample_domain_routes.get(sample_id, set())
                for sample_id in source_sample_ids
            ):
                errors.append(f"{label} 的 SAME_ROUTE 未被每个来源样本的领域/路线证据共同支持。")

        elif transfer_scope == "SAME_DOMAIN":
            if len(target_domains) != 1 or target_routes:
                errors.append(f"{label} 的 SAME_DOMAIN 必须声明一个领域且不得锁定具体路线。")
            elif source_sample_ids:
                target_domain = next(iter(target_domains))
                if any(
                    target_domain not in sample_domain_keys.get(sample_id, set())
                    for sample_id in source_sample_ids
                ):
                    errors.append(f"{label} 的目标领域并非每个来源样本都具有。")
                observed_routes = {
                    route
                    for sample_id in source_sample_ids
                    for domain, route in sample_domain_routes.get(sample_id, set())
                    if domain == target_domain
                }
                if len(observed_routes) < 2:
                    errors.append(
                        f"{label} 的 SAME_DOMAIN 至少需要两条不同实现路线，"
                        "否则只能晋级为 SAME_ROUTE。"
                    )

        elif transfer_scope == "COMPOSITE_DOMAIN":
            if len(target_domains) < 2:
                errors.append(f"{label} 的 COMPOSITE_DOMAIN 至少需要两个目标领域。")
            for sample_id in sorted(source_sample_ids):
                if not target_domains <= sample_domain_keys.get(sample_id, set()):
                    errors.append(
                        f"{label} 的样本 {sample_id} 未同时包含全部目标领域；"
                        "分属不同单领域专利不能证明组合方案。"
                    )
                    continue
                if not connected_domain_graph(
                    target_domains, sample_domain_edges.get(sample_id, set())
                ):
                    errors.append(
                        f"{label} 的样本 {sample_id} 缺少使全部目标领域连通的跨域耦合证据。"
                    )
            if parsed_routes and any(
                not parsed_routes <= sample_domain_routes.get(sample_id, set())
                for sample_id in source_sample_ids
            ):
                errors.append(f"{label} 声明的组合实现路线未被每个来源样本共同支持。")

        elif transfer_scope == "CROSS_DOMAIN_GENERAL":
            if target_domains or target_routes:
                errors.append(
                    f"{label} 的 CROSS_DOMAIN_GENERAL 只能提炼通用写作逻辑，不得锁定目标领域或路线。"
                )
            if category == "CONTENT":
                errors.append(
                    f"{label} 的 CONTENT 不得跨领域泛化；技术内容只能按本案材料和受支持领域关系选择。"
                )
            domain_union = {
                domain
                for sample_id in source_sample_ids
                for domain in sample_domain_keys.get(sample_id, set())
            }
            signatures = {
                frozenset(sample_domain_routes.get(sample_id, set()))
                for sample_id in source_sample_ids
            }
            if len(domain_union) < 3 or len(signatures) < 2:
                errors.append(
                    f"{label} 的 CROSS_DOMAIN_GENERAL 至少需要覆盖三个领域和两种不同领域/路线画像。"
                )
    missing_transfers = finding_ids - transferred_ids
    if missing_transfers:
        errors.append(f"以下学习结论没有对应迁移动作：{sorted(missing_transfers)}。")
    if legacy_transfer_count:
        warnings.append(
            f"有 {legacy_transfer_count} 条旧版迁移动作未声明领域范围；"
            "它们保持兼容，但不得据此声称已完成跨领域或组合领域学习。"
        )

    declarations = data.get("declarations")
    required_declarations = {
        "learning_only_not_legal_evidence",
        "semantic_findings_manually_reviewed",
        "no_source_facts_or_distinctive_phrases_transferred",
    }
    if not isinstance(declarations, dict):
        errors.append("declarations 必须是对象。")
    else:
        for declaration in required_declarations:
            if declarations.get(declaration) is not True:
                errors.append(f"declarations.{declaration} 必须明确为 true。")

    if len(samples) == 1 and any(
        isinstance(item, dict) and item.get("classification") == "FIELD_PATTERN"
        for item in findings
    ):
        errors.append("只有一个样本时不得产生 FIELD_PATTERN。")
    elif len(samples) == 1:
        warnings.append("当前只有一个样本；全部结论只能作为单例观察，不能称为领域共性。")

    if data.get("learning_complete") is not True:
        errors.append("learning_complete 必须在人工语义审阅完成后明确设为 true。")

    return errors, warnings, counts


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="校验中文专利说明书正文与说明书附图的写作学习账本。"
    )
    parser.add_argument("ledger", nargs="?", type=Path, help="specification_learning_ledger.json")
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
        data = load_json(ledger_path)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: 无法读取账本：{exc}", file=sys.stderr)
        return 2
    errors, warnings, counts = validate_ledger(data, ledger_path)
    for warning in warnings:
        print(f"WARNING: {warning}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(
            "FAIL: 说明书学习门禁未通过；不得声称已经学会该样本的写作风格、内容、要求或逻辑。",
            file=sys.stderr,
        )
        return 1
    print(
        "PASS: 每篇样本的范围、来源、页级定位、章节功能、内容公开、逻辑链、"
        "逆向重建、图文对应、要求分析和迁移动作均完整。"
    )
    print(
        "NOTE: 此 PASS 证明可审计的学习过程与结构一致性，不自动证明技术解释、"
        "法律评价或领域规律为真；语义结论仍以逐页人工审阅和专家确认为准。"
    )
    print(json.dumps(counts, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
