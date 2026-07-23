#!/usr/bin/env python3
"""案件级编排器：用可验证的依赖图管理中国发明专利起草产物。

本工具不替代各专业校验器。它记录每个产物的内容哈希、上游依赖哈希和
人工/自动验证结果；上游变化后，下游会递归失效，避免沿用过期结论。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .evolution_effectiveness import (
        EffectivenessError,
        verify_report as verify_effectiveness_report,
    )
    from .legal_baseline import (
        LegalBaselineError,
        validate_manifest as validate_legal_manifest,
        verify_confirmation as verify_legal_confirmation,
        verify_snapshot as verify_legal_snapshot,
    )
    from .prior_art_candidate_check import (
        CandidateSearchError,
        verify_candidate_ledger,
    )
    from .template_profile import (
        TemplateProfileError,
        verify_resolved_profile,
    )
except ImportError:  # 兼容 `python tools/patent_case.py ...`
    from evolution_effectiveness import (  # type: ignore
        EffectivenessError,
        verify_report as verify_effectiveness_report,
    )
    from legal_baseline import (  # type: ignore
        LegalBaselineError,
        validate_manifest as validate_legal_manifest,
        verify_confirmation as verify_legal_confirmation,
        verify_snapshot as verify_legal_snapshot,
    )
    from prior_art_candidate_check import (  # type: ignore
        CandidateSearchError,
        verify_candidate_ledger,
    )
    from template_profile import (  # type: ignore
        TemplateProfileError,
        verify_resolved_profile,
    )


SCHEMA_VERSION = 1
MANIFEST_NAME = "case.json"
VALID_STATES = {
    "MISSING",
    "PRESENT_UNVERIFIED",
    "PASS",
    "FAIL",
    "STALE",
    "NOT_APPLICABLE",
}
SEMANTIC_RECHECK_VALIDATORS = {
    "legal_manifest",
    "legal_snapshot",
    "legal_confirmation",
    "resolved_profile",
    "evolution_effectiveness",
    "prior_art_candidates",
}


class CaseError(RuntimeError):
    """可向用户展示的案件编排错误。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_path(path: Path) -> str:
    """稳定散列文件或目录；目录中同时纳入相对路径、类型和内容。"""
    if path.is_symlink():
        raise CaseError(f"拒绝符号链接：{path}")
    if path.is_file():
        return sha256_file(path)
    if not path.is_dir():
        raise CaseError(f"路径不存在或类型不受支持：{path}")
    digest = hashlib.sha256()
    members = sorted(path.rglob("*"), key=lambda item: item.as_posix())
    for member in members:
        if member.is_symlink():
            raise CaseError(f"目录中含符号链接：{member}")
        relative = member.relative_to(path).as_posix()
        if member.is_dir():
            digest.update(f"D\0{relative}\0".encode("utf-8"))
        elif member.is_file():
            digest.update(f"F\0{relative}\0".encode("utf-8"))
            digest.update(sha256_file(member).encode("ascii"))
    return digest.hexdigest()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        Path(temp_name).replace(path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def safe_case_path(case_root: Path, relative: str) -> Path:
    candidate = (case_root / relative).resolve()
    root = case_root.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise CaseError(f"产物路径越出案件目录：{relative}") from exc
    return candidate


def _artifact(
    path: str,
    dependencies: list[str],
    validator: str,
    *,
    optional: bool = False,
    hard_gate: bool | None = None,
    description: str,
) -> dict[str, Any]:
    if hard_gate is None:
        hard_gate = validator not in {"nonempty", "manual"}
    return {
        "path": path,
        "dependencies": dependencies,
        "validator": validator,
        "optional": optional,
        "hard_gate": hard_gate,
        "description": description,
        "status": "MISSING",
        "digest": None,
        "observed_digest": None,
        "dependency_digests": {},
        "verified_at": None,
        "verified_by": None,
        "note": None,
        "applicability_reason": None,
    }


def full_artifacts() -> dict[str, dict[str, Any]]:
    return {
        "source_materials": _artifact(
            "inputs/current_case",
            [],
            "nonempty",
            description="当前案件原始材料；不得混入学习样本。",
        ),
        "material_manifest": _artifact(
            "evidence/material_manifest.json",
            ["source_materials"],
            "json",
            description="材料接入清单及文件/页面哈希。",
        ),
        "material_review": _artifact(
            "evidence/material_review_pass.json",
            ["material_manifest"],
            "json_pass",
            description="逐页视觉审阅门禁回执。",
        ),
        "formula_chain": _artifact(
            "evidence/formula_chain_pass.json",
            ["material_review"],
            "json_pass",
            optional=True,
            description="公式、约束或更新关系存在时的公式链门禁回执。",
        ),
        "prior_art_evidence": _artifact(
            "evidence/prior_art_evidence_pass.json",
            ["material_review", "prior_art_candidates"],
            "json_pass",
            description="承担查新/法律结论的全文证据门禁回执。",
        ),
        "specification_learning": _artifact(
            "evidence/specification_learning_pass.json",
            ["material_review"],
            "json_pass",
            description="说明书正文和说明书附图的学习门禁回执。",
        ),
        "legal_manifest": _artifact(
            "evidence/legal_baseline_manifest.json",
            [],
            "legal_manifest",
            description="复制到案件内并通过结构校验的中国发明专利法律基线清单。",
        ),
        "legal_snapshot": _artifact(
            "evidence/legal_snapshot.json",
            ["legal_manifest"],
            "legal_snapshot",
            description="顺序读取 CNIPA 公网页面形成的限时元数据/哈希快照。",
        ),
        "legal_baseline": _artifact(
            "evidence/legal_baseline_report.json",
            ["legal_manifest", "legal_snapshot"],
            "legal_confirmation",
            description="由可审计人员显式确认并绑定清单与快照的案件法律门禁。",
        ),
        "template_profile": _artifact(
            "evidence/template_profile_resolved.json",
            [],
            "resolved_profile",
            description="解析后的事务所/客户/默认模板配置。",
        ),
        "technical_map": _artifact(
            "work/technical_map.json",
            ["material_review", "formula_chain"],
            "json",
            description="事实、推断、未知及输入—处理—输出技术图谱。",
        ),
        "prior_art_candidates": _artifact(
            "work/prior_art_candidates.json",
            ["technical_map"],
            "prior_art_candidates",
            description="每个检索方向至少五件经同族去重的中文 CN 专利候选。",
        ),
        "material_adversarial_review": _artifact(
            "work/material_review_report.md",
            ["technical_map", "formula_chain", "prior_art_evidence"],
            "nonempty",
            description="独立或明确披露非独立限制的对抗性材料审查。",
        ),
        "novelty_alignment": _artifact(
            "approvals/novelty_alignment.json",
            ["material_adversarial_review", "prior_art_evidence"],
            "json_pass",
            description="发明人确认的创新性/创造性对齐卡。",
        ),
        "drafting_alignment": _artifact(
            "approvals/drafting_alignment.json",
            ["novelty_alignment"],
            "json_pass",
            description="发明人确认的起草范围与交付对齐卡。",
        ),
        "drafting_evidence": _artifact(
            "evidence/drafting_evidence_pass.json",
            ["drafting_alignment", "specification_learning"],
            "json_pass",
            description="本案事实、关系、参数和效果的起草证据门禁。",
        ),
        "specification": _artifact(
            "draft/specification.md",
            [
                "drafting_evidence",
                "formula_chain",
                "legal_baseline",
                "template_profile",
            ],
            "nonempty",
            description="说明书草稿。",
        ),
        "claims": _artifact(
            "draft/claims.md",
            ["specification"],
            "nonempty",
            description="权利要求书草稿。",
        ),
        "drawings": _artifact(
            "draft/drawings",
            ["specification"],
            "nonempty",
            description="说明书附图及可追踪源文件。",
        ),
        "evolution_effectiveness": _artifact(
            "evidence/evolution_effectiveness_report.json",
            ["specification"],
            "evolution_effectiveness",
            optional=True,
            description="采用候选学习规则时的纵向成对盲评与安全回归证据。",
        ),
        "final_audit": _artifact(
            "audit/final_audit.json",
            [
                "specification",
                "claims",
                "drawings",
                "drafting_evidence",
                "prior_art_evidence",
                "legal_baseline",
                "template_profile",
                "evolution_effectiveness",
            ],
            "json_pass",
            description="最终来源、支持、公式、图文、法律和视觉审计回执。",
        ),
    }


def learning_only_artifacts() -> dict[str, dict[str, Any]]:
    return {
        "learning_materials": _artifact(
            "inputs/learning_samples",
            [],
            "nonempty",
            description="用户合法提供的说明书正文和说明书附图。",
        ),
        "material_manifest": _artifact(
            "evidence/material_manifest.json",
            ["learning_materials"],
            "json",
            description="学习样本材料清单及哈希。",
        ),
        "material_review": _artifact(
            "evidence/material_review_pass.json",
            ["material_manifest"],
            "json_pass",
            description="学习样本逐页视觉审阅门禁回执。",
        ),
        "formula_chain": _artifact(
            "evidence/formula_chain_pass.json",
            ["material_review"],
            "json_pass",
            optional=True,
            description="样本含公式时的关系理解门禁回执。",
        ),
        "specification_learning": _artifact(
            "evidence/specification_learning_pass.json",
            ["material_review", "formula_chain"],
            "json_pass",
            description="说明书写法、内容、要求和逻辑学习门禁回执。",
        ),
        "learning_audit": _artifact(
            "audit/learning_audit.json",
            ["specification_learning", "formula_chain"],
            "json_pass",
            description="学习范围、证据定位、反抄袭和迁移边界终审。",
        ),
    }


def topological_order(artifacts: dict[str, dict[str, Any]]) -> list[str]:
    names = set(artifacts)
    indegree = {name: 0 for name in names}
    children = {name: [] for name in names}
    for name, artifact in artifacts.items():
        dependencies = artifact.get("dependencies")
        if not isinstance(dependencies, list):
            raise CaseError(f"{name}.dependencies 必须为数组")
        for dependency in dependencies:
            if dependency not in names:
                raise CaseError(f"{name} 引用了未知依赖：{dependency}")
            indegree[name] += 1
            children[dependency].append(name)
    queue = deque(sorted(name for name, degree in indegree.items() if degree == 0))
    order: list[str] = []
    while queue:
        name = queue.popleft()
        order.append(name)
        for child in sorted(children[name]):
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(order) != len(artifacts):
        raise CaseError("产物依赖图存在环")
    return order


def children_map(artifacts: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    result = {name: [] for name in artifacts}
    for name, artifact in artifacts.items():
        for dependency in artifact["dependencies"]:
            result[dependency].append(name)
    return result


def load_case(case_root: Path) -> tuple[Path, dict[str, Any]]:
    root = case_root.resolve()
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise CaseError(f"找不到案件清单：{manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CaseError(f"案件清单无法读取：{exc}") from exc
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise CaseError(
            f"不支持的案件 schema_version：{manifest.get('schema_version')!r}"
        )
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise CaseError("案件清单缺少 artifacts")
    for name, artifact in artifacts.items():
        if artifact.get("status") not in VALID_STATES:
            raise CaseError(f"{name} 的状态无效：{artifact.get('status')!r}")
        safe_case_path(root, artifact.get("path", ""))
    topological_order(artifacts)
    return root, manifest


def save_case(root: Path, manifest: dict[str, Any]) -> None:
    manifest["updated_at"] = utc_now()
    atomic_write_json(root / MANIFEST_NAME, manifest)


def observed_digest(root: Path, artifact: dict[str, Any]) -> str | None:
    path = safe_case_path(root, artifact["path"])
    if not path.exists():
        return None
    return sha256_path(path)


def _mark_descendants_stale(
    artifacts: dict[str, dict[str, Any]], start: str, reason: str
) -> None:
    children = children_map(artifacts)
    queue = deque(children[start])
    seen: set[str] = set()
    while queue:
        name = queue.popleft()
        if name in seen:
            continue
        seen.add(name)
        artifact = artifacts[name]
        if artifact["status"] != "NOT_APPLICABLE":
            artifact["status"] = "STALE"
            artifact["note"] = reason
            artifact["verified_at"] = None
            artifact["verified_by"] = None
        queue.extend(children[name])


def refresh_case(root: Path, manifest: dict[str, Any]) -> bool:
    """重算观察哈希，并把内容/依赖变化传播到所有下游。"""
    artifacts = manifest["artifacts"]
    changed = False
    for name in topological_order(artifacts):
        artifact = artifacts[name]
        if artifact["status"] == "NOT_APPLICABLE":
            continue
        current = observed_digest(root, artifact)
        if artifact.get("observed_digest") != current:
            artifact["observed_digest"] = current
            changed = True
        if artifact["status"] == "PASS":
            if current is None:
                artifact["status"] = "MISSING"
                artifact["note"] = "已验证产物已被删除。"
                artifact["verified_at"] = None
                artifact["verified_by"] = None
                _mark_descendants_stale(
                    artifacts, name, f"上游 {name} 已被删除，需重新验证。"
                )
                changed = True
                continue
            if artifact.get("digest") != current:
                artifact["status"] = "PRESENT_UNVERIFIED"
                artifact["note"] = "内容哈希已变化，原验证失效。"
                artifact["verified_at"] = None
                artifact["verified_by"] = None
                _mark_descendants_stale(
                    artifacts, name, f"上游 {name} 内容已变化，需重新验证。"
                )
                changed = True
                continue
            if artifact["validator"] in SEMANTIC_RECHECK_VALIDATORS:
                path = safe_case_path(root, artifact["path"])
                passed, detail = validate_artifact(
                    path, artifact["validator"], case_root=root
                )
                if not passed:
                    artifact["status"] = "FAIL"
                    artifact["note"] = f"定时/语义复核失败：{detail}"
                    artifact["verified_at"] = None
                    artifact["verified_by"] = None
                    _mark_descendants_stale(
                        artifacts,
                        name,
                        f"上游 {name} 的定时/语义复核失败：{detail}",
                    )
                    changed = True
                    continue
            expected = artifact.get("dependency_digests", {})
            for dependency in artifact["dependencies"]:
                dep = artifacts[dependency]
                dep_marker = (
                    "NOT_APPLICABLE"
                    if dep["status"] == "NOT_APPLICABLE"
                    else dep.get("digest")
                )
                if dep["status"] not in {"PASS", "NOT_APPLICABLE"} or expected.get(
                    dependency
                ) != dep_marker:
                    artifact["status"] = "STALE"
                    artifact["note"] = f"依赖 {dependency} 的状态或哈希已变化。"
                    artifact["verified_at"] = None
                    artifact["verified_by"] = None
                    _mark_descendants_stale(
                        artifacts, name, f"上游 {name} 已失效，需重新验证。"
                    )
                    changed = True
                    break
        elif current is None and artifact["status"] == "PRESENT_UNVERIFIED":
            artifact["status"] = "MISSING"
            artifact["note"] = "待验证产物已被删除。"
            changed = True
    return changed


def _read_json_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file() or path.stat().st_size == 0:
        return None, "JSON 产物不存在或为空"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"JSON 无法解析：{exc}"
    if not isinstance(payload, dict):
        return None, "JSON 顶层必须为对象"
    return payload, None


def validate_artifact(
    path: Path,
    validator: str,
    *,
    case_root: Path | None = None,
) -> tuple[bool, str]:
    if not path.exists():
        return False, "产物不存在"
    if path.is_symlink():
        return False, "拒绝符号链接"
    if validator == "nonempty":
        if path.is_file() and path.stat().st_size > 0:
            return True, "非空文件"
        if path.is_dir() and any(path.iterdir()):
            return True, "非空目录"
        return False, "产物为空"
    json_validators = {
        "json",
        "json_pass",
        "legal_manifest",
        "legal_snapshot",
        "legal_confirmation",
        "resolved_profile",
        "evolution_effectiveness",
        "prior_art_candidates",
    }
    if validator in json_validators:
        payload, error = _read_json_object(path)
        if error:
            return False, error
        assert payload is not None
        if validator == "json_pass" and payload.get("status") != "PASS":
            return False, "JSON 顶层 status 必须严格等于 PASS"
        if validator in {"json", "json_pass"}:
            return True, "JSON 结构可解析"
        try:
            if validator == "legal_manifest":
                result = validate_legal_manifest(payload)
                return True, (
                    f"法律基线清单通过：{result['baseline_id']}，"
                    f"{result['source_count']} 个来源"
                )
            if validator == "prior_art_candidates":
                result = verify_candidate_ledger(payload)
                return True, (
                    f"中文专利候选门禁通过：{result['direction_count']} 个方向，"
                    f"{result['recommended_candidate_count']} 个方向内推荐位，"
                    f"{result['global_unique_family_count']} 个全局去重专利族"
                )
            if case_root is None:
                return False, f"{validator} 校验缺少案件根目录"
            if validator in {"legal_snapshot", "legal_confirmation"}:
                manifest_path = safe_case_path(
                    case_root, "evidence/legal_baseline_manifest.json"
                )
                manifest, manifest_error = _read_json_object(manifest_path)
                if manifest_error:
                    return False, f"法律基线清单无效：{manifest_error}"
                assert manifest is not None
                if validator == "legal_snapshot":
                    result = verify_legal_snapshot(manifest, payload)
                    return True, (
                        f"法律快照通过：{result['baseline_id']}，"
                        f"年龄 {result['age_days']} 天"
                    )
                snapshot_path = safe_case_path(
                    case_root, "evidence/legal_snapshot.json"
                )
                snapshot, snapshot_error = _read_json_object(snapshot_path)
                if snapshot_error:
                    return False, f"法律快照无效：{snapshot_error}"
                assert snapshot is not None
                result = verify_legal_confirmation(manifest, snapshot, payload)
                return True, f"案件法律确认通过：{result['baseline_id']}"
            if validator == "resolved_profile":
                result = verify_resolved_profile(payload)
                return True, f"模板继承与锁定约束通过：{result['profile_id']}"
            if validator == "evolution_effectiveness":
                verify_effectiveness_report(payload)
                decision = payload["decision"]
                if decision != "IMPROVING":
                    return False, (
                        f"候选规则未证明改善：{decision}；"
                        "不得作为已进化规则进入正式交付"
                    )
                return True, "纵向成对评估通过：IMPROVING"
        except (
            CandidateSearchError,
            LegalBaselineError,
            TemplateProfileError,
            EffectivenessError,
        ) as exc:
            return False, str(exc)
    if validator == "manual":
        return False, "该产物只允许显式人工批准"
    return False, f"未知 validator：{validator}"


def dependency_snapshot(
    artifacts: dict[str, dict[str, Any]], artifact: dict[str, Any]
) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for dependency in artifact["dependencies"]:
        dep = artifacts[dependency]
        if dep["status"] not in {"PASS", "NOT_APPLICABLE"}:
            raise CaseError(f"依赖 {dependency} 尚未通过：{dep['status']}")
        marker = (
            "NOT_APPLICABLE"
            if dep["status"] == "NOT_APPLICABLE"
            else dep.get("digest")
        )
        if not marker:
            raise CaseError(f"依赖 {dependency} 缺少已验证哈希")
        snapshot[dependency] = marker
    return snapshot


def verify_one(
    root: Path, manifest: dict[str, Any], name: str, verifier: str
) -> tuple[bool, str]:
    artifacts = manifest["artifacts"]
    if name not in artifacts:
        raise CaseError(f"未知产物：{name}")
    artifact = artifacts[name]
    if artifact["status"] == "NOT_APPLICABLE":
        return True, "NOT_APPLICABLE"
    try:
        dependencies = dependency_snapshot(artifacts, artifact)
    except CaseError as exc:
        artifact["status"] = "STALE" if artifact.get("observed_digest") else "MISSING"
        artifact["note"] = str(exc)
        return False, str(exc)
    path = safe_case_path(root, artifact["path"])
    passed, detail = validate_artifact(
        path, artifact["validator"], case_root=root
    )
    artifact["observed_digest"] = observed_digest(root, artifact)
    if not passed:
        artifact["status"] = "FAIL" if path.exists() else "MISSING"
        artifact["note"] = detail
        artifact["verified_at"] = None
        artifact["verified_by"] = None
        _mark_descendants_stale(
            artifacts, name, f"上游 {name} 未通过验证：{detail}"
        )
        return False, detail
    artifact["status"] = "PASS"
    artifact["digest"] = artifact["observed_digest"]
    artifact["dependency_digests"] = dependencies
    artifact["verified_at"] = utc_now()
    artifact["verified_by"] = verifier
    artifact["note"] = detail
    return True, detail


def approve_one(
    root: Path,
    manifest: dict[str, Any],
    name: str,
    reviewer: str,
    reason: str,
) -> None:
    if len(reviewer.strip()) < 2:
        raise CaseError("reviewer 不能为空")
    if len(reason.strip()) < 8:
        raise CaseError("人工批准理由至少写 8 个字符")
    artifacts = manifest["artifacts"]
    if name not in artifacts:
        raise CaseError(f"未知产物：{name}")
    artifact = artifacts[name]
    if artifact.get("hard_gate"):
        raise CaseError(
            f"{name} 是不可人工绕过的结构化门禁；请修复产物并运行 verify"
        )
    if artifact["status"] == "NOT_APPLICABLE":
        raise CaseError("NOT_APPLICABLE 产物不能再人工批准，请先恢复适用")
    path = safe_case_path(root, artifact["path"])
    digest = observed_digest(root, artifact)
    if digest is None:
        raise CaseError(f"产物不存在：{path}")
    dependencies = dependency_snapshot(artifacts, artifact)
    artifact["status"] = "PASS"
    artifact["digest"] = digest
    artifact["observed_digest"] = digest
    artifact["dependency_digests"] = dependencies
    artifact["verified_at"] = utc_now()
    artifact["verified_by"] = reviewer.strip()
    artifact["note"] = f"人工批准：{reason.strip()}"


def attach_path(
    root: Path,
    manifest: dict[str, Any],
    name: str,
    source: Path,
    *,
    replace: bool,
) -> Path:
    artifacts = manifest["artifacts"]
    if name not in artifacts:
        raise CaseError(f"未知产物：{name}")
    source = source.resolve()
    if not source.exists():
        raise CaseError(f"来源不存在：{source}")
    if source.is_symlink():
        raise CaseError("拒绝导入符号链接")
    destination = safe_case_path(root, artifacts[name]["path"])
    if source == destination:
        raise CaseError("来源与目标相同；请直接运行 verify")
    if destination.exists() and not replace:
        raise CaseError(f"目标已存在；确认后使用 --replace：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".{destination.name}.staging"
    if staging.exists():
        raise CaseError(f"发现残留暂存路径，请先人工确认：{staging}")
    try:
        if source.is_dir():
            shutil.copytree(source, staging)
        elif source.is_file():
            shutil.copy2(source, staging)
        else:
            raise CaseError(f"不支持的来源类型：{source}")
        if destination.exists():
            if destination.is_dir():
                shutil.rmtree(destination)
            else:
                destination.unlink()
        staging.replace(destination)
    except Exception:
        if staging.exists():
            if staging.is_dir():
                shutil.rmtree(staging)
            else:
                staging.unlink()
        raise
    artifact = artifacts[name]
    artifact["status"] = "PRESENT_UNVERIFIED"
    artifact["digest"] = None
    artifact["observed_digest"] = observed_digest(root, artifact)
    artifact["dependency_digests"] = {}
    artifact["verified_at"] = None
    artifact["verified_by"] = None
    artifact["note"] = "已导入，尚未验证。"
    _mark_descendants_stale(artifacts, name, f"上游 {name} 已重新导入。")
    return destination


def set_applicability(
    root: Path,
    manifest: dict[str, Any],
    name: str,
    value: str,
    reviewer: str,
    reason: str,
) -> None:
    artifacts = manifest["artifacts"]
    if name not in artifacts:
        raise CaseError(f"未知产物：{name}")
    artifact = artifacts[name]
    if not artifact.get("optional"):
        raise CaseError(f"{name} 不是可选产物，不能设为 NOT_APPLICABLE")
    if len(reviewer.strip()) < 2 or len(reason.strip()) < 8:
        raise CaseError("必须提供 reviewer 和至少 8 个字符的适用性理由")
    if value == "not-applicable":
        artifact["status"] = "NOT_APPLICABLE"
        artifact["digest"] = None
        artifact["observed_digest"] = None
        artifact["dependency_digests"] = {}
        artifact["verified_at"] = utc_now()
        artifact["verified_by"] = reviewer.strip()
        artifact["applicability_reason"] = reason.strip()
        artifact["note"] = "已明确判定不适用。"
    elif value == "applicable":
        current = observed_digest(root, artifact)
        artifact["status"] = (
            "PRESENT_UNVERIFIED" if current is not None else "MISSING"
        )
        artifact["observed_digest"] = current
        artifact["verified_at"] = None
        artifact["verified_by"] = None
        artifact["applicability_reason"] = reason.strip()
        artifact["note"] = "已恢复适用，必须重新验证。"
    else:
        raise CaseError(f"未知适用性值：{value}")
    _mark_descendants_stale(artifacts, name, f"上游 {name} 的适用性已变化。")


def status_rows(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in topological_order(manifest["artifacts"]):
        artifact = manifest["artifacts"][name]
        blockers = [
            dependency
            for dependency in artifact["dependencies"]
            if manifest["artifacts"][dependency]["status"]
            not in {"PASS", "NOT_APPLICABLE"}
        ]
        rows.append(
            {
                "artifact": name,
                "status": artifact["status"],
                "optional": bool(artifact.get("optional")),
                "path": str(safe_case_path(root, artifact["path"])),
                "blockers": blockers,
                "note": artifact.get("note"),
            }
        )
    return rows


def package_case(
    root: Path,
    manifest: dict[str, Any],
    output: Path | None,
    *,
    include_inputs: bool,
    replace: bool,
) -> Path:
    artifacts = manifest["artifacts"]
    failures = [
        name
        for name, artifact in artifacts.items()
        if artifact["status"] not in {"PASS", "NOT_APPLICABLE"}
        and not (artifact.get("optional") and artifact["status"] == "NOT_APPLICABLE")
    ]
    if failures:
        raise CaseError("尚有未通过门禁：" + ", ".join(sorted(failures)))
    terminal = "final_audit" if manifest["mode"] == "full" else "learning_audit"
    if artifacts[terminal]["status"] != "PASS":
        raise CaseError(f"终审产物 {terminal} 尚未通过")
    destination = (
        output.resolve()
        if output
        else safe_case_path(root, f"delivery/{manifest['case_id']}.zip")
    )
    try:
        destination.relative_to(root)
    except ValueError as exc:
        raise CaseError("交付包必须写在案件目录内") from exc
    if destination.exists() and not replace:
        raise CaseError(f"交付包已存在；确认后使用 --replace：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    members: list[tuple[Path, str]] = [(root / MANIFEST_NAME, MANIFEST_NAME)]
    for name in topological_order(artifacts):
        if not include_inputs and name in {"source_materials", "learning_materials"}:
            continue
        artifact = artifacts[name]
        if artifact["status"] != "PASS":
            continue
        path = safe_case_path(root, artifact["path"])
        if path.is_symlink():
            raise CaseError(f"拒绝打包符号链接：{path}")
        if path.is_file():
            members.append((path, path.relative_to(root).as_posix()))
        else:
            for member in sorted(path.rglob("*"), key=lambda item: item.as_posix()):
                if member.is_symlink():
                    raise CaseError(f"拒绝打包符号链接：{member}")
                if member.is_file():
                    members.append((member, member.relative_to(root).as_posix()))
    staging = destination.with_suffix(destination.suffix + ".tmp")
    staging.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, arcname in members:
                archive.write(path, arcname)
        if destination.exists():
            destination.unlink()
        staging.replace(destination)
    except Exception:
        staging.unlink(missing_ok=True)
        raise
    return destination


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="案件级依赖编排、失效传播与门禁打包"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="初始化案件目录")
    init.add_argument("--case-dir", required=True)
    init.add_argument("--case-id", required=True)
    init.add_argument("--mode", choices=["full", "learning-only"], default="full")
    init.add_argument("--owner", required=True)

    status = subparsers.add_parser("status", help="刷新并显示全部产物状态")
    status.add_argument("--case-dir", required=True)
    status.add_argument("--json", action="store_true")

    next_parser = subparsers.add_parser("next", help="显示首个未通过产物及阻塞项")
    next_parser.add_argument("--case-dir", required=True)

    attach = subparsers.add_parser("attach", help="安全导入一个产物")
    attach.add_argument("--case-dir", required=True)
    attach.add_argument("--artifact", required=True)
    attach.add_argument("--source", required=True)
    attach.add_argument("--replace", action="store_true")

    verify = subparsers.add_parser("verify", help="自动验证一个或全部产物")
    verify.add_argument("--case-dir", required=True)
    group = verify.add_mutually_exclusive_group(required=True)
    group.add_argument("--artifact")
    group.add_argument("--all", action="store_true")
    verify.add_argument("--verifier", required=True)

    approve = subparsers.add_parser("approve", help="显式人工批准现有产物")
    approve.add_argument("--case-dir", required=True)
    approve.add_argument("--artifact", required=True)
    approve.add_argument("--reviewer", required=True)
    approve.add_argument("--reason", required=True)

    applicability = subparsers.add_parser(
        "set-applicability", help="设置可选产物适用性"
    )
    applicability.add_argument("--case-dir", required=True)
    applicability.add_argument("--artifact", required=True)
    applicability.add_argument(
        "--value", choices=["applicable", "not-applicable"], required=True
    )
    applicability.add_argument("--reviewer", required=True)
    applicability.add_argument("--reason", required=True)

    invalidate = subparsers.add_parser("invalidate", help="显式失效产物及下游")
    invalidate.add_argument("--case-dir", required=True)
    invalidate.add_argument("--artifact", required=True)
    invalidate.add_argument("--reason", required=True)

    package = subparsers.add_parser("package", help="仅在全部门禁通过后打包")
    package.add_argument("--case-dir", required=True)
    package.add_argument("--output")
    package.add_argument("--include-inputs", action="store_true")
    package.add_argument("--replace", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            root = Path(args.case_dir).resolve()
            if (root / MANIFEST_NAME).exists():
                raise CaseError(f"案件已初始化：{root / MANIFEST_NAME}")
            if root.exists() and any(root.iterdir()):
                raise CaseError("目标案件目录非空，拒绝覆盖")
            root.mkdir(parents=True, exist_ok=True)
            artifacts = (
                full_artifacts()
                if args.mode == "full"
                else learning_only_artifacts()
            )
            topological_order(artifacts)
            now = utc_now()
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "case_id": args.case_id.strip(),
                "mode": args.mode,
                "owner": args.owner.strip(),
                "created_at": now,
                "updated_at": now,
                "artifacts": artifacts,
            }
            if not manifest["case_id"] or not manifest["owner"]:
                raise CaseError("case-id 和 owner 不能为空")
            save_case(root, manifest)
            print(f"已初始化：{root}")
            return 0

        root, manifest = load_case(Path(args.case_dir))
        refreshed = refresh_case(root, manifest)

        if args.command == "status":
            if refreshed:
                save_case(root, manifest)
            rows = status_rows(root, manifest)
            if args.json:
                print(
                    json.dumps(
                        {
                            "case_id": manifest["case_id"],
                            "mode": manifest["mode"],
                            "artifacts": rows,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                for row in rows:
                    optional = " optional" if row["optional"] else ""
                    blockers = (
                        f" blockers={','.join(row['blockers'])}"
                        if row["blockers"]
                        else ""
                    )
                    print(
                        f"{row['artifact']}: {row['status']}{optional}{blockers}"
                    )
            return 0

        if args.command == "next":
            if refreshed:
                save_case(root, manifest)
            for row in status_rows(root, manifest):
                if row["status"] not in {"PASS", "NOT_APPLICABLE"}:
                    print(json.dumps(row, ensure_ascii=False, indent=2))
                    return 1
            print("全部门禁已通过")
            return 0

        if args.command == "attach":
            destination = attach_path(
                root,
                manifest,
                args.artifact,
                Path(args.source),
                replace=args.replace,
            )
            save_case(root, manifest)
            print(f"已导入：{destination}")
            return 0

        if args.command == "verify":
            names = (
                topological_order(manifest["artifacts"])
                if args.all
                else [args.artifact]
            )
            all_passed = True
            for name in names:
                passed, detail = verify_one(root, manifest, name, args.verifier)
                print(f"{name}: {'PASS' if passed else 'FAIL'} - {detail}")
                all_passed = all_passed and passed
            save_case(root, manifest)
            return 0 if all_passed else 1

        if args.command == "approve":
            approve_one(
                root,
                manifest,
                args.artifact,
                args.reviewer,
                args.reason,
            )
            save_case(root, manifest)
            print(f"{args.artifact}: PASS（人工批准）")
            return 0

        if args.command == "set-applicability":
            set_applicability(
                root,
                manifest,
                args.artifact,
                args.value,
                args.reviewer,
                args.reason,
            )
            save_case(root, manifest)
            print(f"{args.artifact}: {manifest['artifacts'][args.artifact]['status']}")
            return 0

        if args.command == "invalidate":
            if args.artifact not in manifest["artifacts"]:
                raise CaseError(f"未知产物：{args.artifact}")
            artifact = manifest["artifacts"][args.artifact]
            artifact["status"] = (
                "PRESENT_UNVERIFIED"
                if observed_digest(root, artifact) is not None
                else "MISSING"
            )
            artifact["verified_at"] = None
            artifact["verified_by"] = None
            artifact["note"] = f"显式失效：{args.reason}"
            _mark_descendants_stale(
                manifest["artifacts"],
                args.artifact,
                f"上游 {args.artifact} 已显式失效。",
            )
            save_case(root, manifest)
            print(f"已失效：{args.artifact} 及全部下游")
            return 0

        if args.command == "package":
            destination = package_case(
                root,
                manifest,
                Path(args.output) if args.output else None,
                include_inputs=args.include_inputs,
                replace=args.replace,
            )
            print(f"已写入交付包：{destination}")
            return 0

        parser.error("未知命令")
        return 2
    except (CaseError, OSError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
