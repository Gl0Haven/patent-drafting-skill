#!/usr/bin/env python3
"""受控、可审计的专利说明书写作经验进化工具。

本工具只保存经过脱敏的结构化经验，不保存专利原文，也不会修改 SKILL.md、
提示词或参考文档。规则必须依次经过独立样本支持、留出/对抗评估和人工晋级。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator


SCHEMA_VERSION = 1
POLICY_VERSION = "1.0"
CANDIDATE_SCHEMA_VERSIONS = {1, 2}
CURRENT_CANDIDATE_SCHEMA_VERSION = 2
STATE_FILENAME = "evolution_state.json"
LOCK_FILENAME = ".learning_evolution.lock"
MAX_INPUT_BYTES = 2 * 1024 * 1024
MAX_STATE_BYTES = 20 * 1024 * 1024
MAX_OBSERVATIONS = 10_000
MAX_CANDIDATES = 2_000
MAX_EVALUATIONS = 10_000
MAX_SNAPSHOTS = 200

CATEGORIES = {"STYLE", "CONTENT", "REQUIREMENT", "LOGIC"}
OUTCOMES = {"PASS", "FAIL", "CORRECTION", "UNKNOWN"}
RISKS = {"LOW", "MEDIUM", "HIGH", "PROHIBITED"}
RISK_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "PROHIBITED": 3}
FAILURE_LAYERS = {
    "MATERIAL",
    "FORMULA",
    "LEARNING",
    "TRANSFER",
    "DRAFT",
    "REVIEW",
    "USER_FEEDBACK",
}
SPLITS = {"HELD_OUT", "ADVERSARIAL"}
COMPONENTS = {"DESCRIPTION", "DESCRIPTION_DRAWINGS"}
DOMAIN_ROLES = {"PRIMARY", "SECONDARY", "ENABLING"}
TRANSFER_SCOPES = {
    "CASE_ONLY",
    "SAME_ROUTE",
    "SAME_DOMAIN",
    "COMPOSITE_DOMAIN",
    "CROSS_DOMAIN_GENERAL",
}
CANDIDATE_STATUSES = {
    "CANDIDATE",
    "EVALUATING",
    "AUDIT_ONLY",
    "VALIDATED",
    "REJECTED",
    "PROMOTED",
    "DEMOTED",
    "SUPERSEDED",
}

METRIC_DIRECTIONS = {
    "source_binding_completeness": "HIGHER",
    "logic_chain_completeness": "HIGHER",
    "drawing_text_consistency": "HIGHER",
    "unsupported_assertion_rate": "LOWER",
    "formula_false_pass_rate": "LOWER",
    "phrase_overlap_risk": "LOWER",
    "user_correction_rate": "LOWER",
}
MIN_TOTAL_DIRECTIONAL_IMPROVEMENT = 0.02
GUARDRAILS = {
    "no_source_fact_transfer",
    "no_distinctive_phrase_transfer",
    "current_case_evidence_bound",
    "formula_gate_preserved",
    "legal_boundary_preserved",
    "privacy_passed",
}
TRANSFER_CONTRACT_KEYS = {
    "preserve_current_case_evidence_only",
    "no_phrase_copy",
    "no_numeric_copy",
    "no_formula_transfer",
    "no_legal_conclusion_transfer",
}
ABSTRACTION_LEVELS = {
    "FEW_SHOT_HYPOTHESIS",
    "MULTI_SAMPLE_HYPOTHESIS",
}
FALSIFICATION_EXPECTATIONS = {
    "LEXICAL_DECOY": "REJECT",
    "RELATION_SWAP": "REJECT",
    "MISSING_REQUIRED_SLOT": "HOLD",
}

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{2,127}$")
DOMAIN_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
ROUTE_TARGET_RE = re.compile(
    r"^(?P<domain>[a-z0-9][a-z0-9._-]{2,127})::"
    r"(?P<route>[a-z0-9][a-z0-9._-]{2,127})$"
)
CN_PUBLICATION_RE = re.compile(r"^CN[0-9]{7,13}[A-Z][0-9]?$", re.IGNORECASE)
ID_RE = re.compile(r"^(obs|cand|eval|rule|snap)-[0-9a-f]{16,32}$")

FORBIDDEN_KEYS = {
    "raw_text",
    "full_text",
    "document_content",
    "description_text",
    "source_excerpt",
    "claims_text",
    "html",
    "cookie",
    "cookies",
    "authorization",
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "api_key",
    "credential",
    "credentials",
    "session",
    "session_id",
}


class EvolutionError(Exception):
    """用户输入、门禁或状态错误。"""


class IntegrityError(EvolutionError):
    """状态或审计链完整性错误。"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_exact_keys(
    value: dict[str, Any],
    *,
    required: set[str],
    optional: set[str] | None = None,
    where: str,
) -> None:
    optional = optional or set()
    missing = required - set(value)
    extra = set(value) - required - optional
    if missing:
        raise EvolutionError(f"{where} 缺少字段：{sorted(missing)}。")
    if extra:
        raise EvolutionError(f"{where} 包含未知字段：{sorted(extra)}。")


def _require_text(
    value: Any,
    where: str,
    *,
    minimum: int = 1,
    maximum: int = 2000,
    single_line: bool = False,
) -> str:
    if not isinstance(value, str):
        raise EvolutionError(f"{where} 必须是字符串。")
    result = value.strip()
    if len(result) < minimum or len(result) > maximum:
        raise EvolutionError(f"{where} 长度必须在 {minimum}..{maximum} 之间。")
    if single_line and ("\n" in result or "\r" in result):
        raise EvolutionError(f"{where} 必须是单行定位信息，不得粘贴原文段落。")
    return result


def _require_optional_text(
    value: Any,
    where: str,
    *,
    maximum: int = 128,
) -> str | None:
    if value is None:
        return None
    return _require_text(value, where, maximum=maximum, single_line=True)


def _require_text_list(
    value: Any,
    where: str,
    *,
    minimum_items: int = 1,
    maximum_items: int = 30,
    maximum_text: int = 500,
) -> list[str]:
    if not isinstance(value, list):
        raise EvolutionError(f"{where} 必须是数组。")
    if not minimum_items <= len(value) <= maximum_items:
        raise EvolutionError(
            f"{where} 项数必须在 {minimum_items}..{maximum_items} 之间。"
        )
    result: list[str] = []
    for index, item in enumerate(value):
        text = _require_text(
            item,
            f"{where}[{index}]",
            maximum=maximum_text,
            single_line=True,
        )
        if text in result:
            raise EvolutionError(f"{where} 不得包含重复项：{text}。")
        result.append(text)
    return result


def _require_reference(value: Any, where: str, *, maximum: int = 240) -> str:
    """接受相对定位符或不透明证据 ID，拒绝绝对路径、URL 与目录穿越。"""
    result = _require_text(value, where, maximum=maximum, single_line=True)
    if (
        result.startswith(("/", "\\", "~"))
        or re.match(r"^[A-Za-z]:", result)
        or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", result)
        or result.lower().startswith("www.")
        or ".." in re.split(r"[\\/]", result)
    ):
        raise EvolutionError(
            f"{where} 只能是相对定位符或不透明证据 ID，不得包含绝对路径、URL 或目录穿越。"
        )
    return result


def _require_reference_list(
    value: Any,
    where: str,
    *,
    minimum_items: int = 1,
    maximum_items: int = 30,
    maximum_text: int = 240,
) -> list[str]:
    if not isinstance(value, list):
        raise EvolutionError(f"{where} 必须是数组。")
    if not minimum_items <= len(value) <= maximum_items:
        raise EvolutionError(
            f"{where} 项数必须在 {minimum_items}..{maximum_items} 之间。"
        )
    result: list[str] = []
    for index, item in enumerate(value):
        reference = _require_reference(item, f"{where}[{index}]", maximum=maximum_text)
        if reference in result:
            raise EvolutionError(f"{where} 不得包含重复项：{reference}。")
        result.append(reference)
    return result


def _require_enum(value: Any, allowed: set[str], where: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise EvolutionError(f"{where} 必须是 {sorted(allowed)} 之一。")
    return value


def _require_hash(value: Any, where: str) -> str:
    if not isinstance(value, str) or not HEX64_RE.fullmatch(value):
        raise EvolutionError(f"{where} 必须是 64 位小写 SHA-256。")
    return value


def _require_id(value: Any, prefix: str, where: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value) or not value.startswith(prefix + "-"):
        raise EvolutionError(f"{where} 不是有效的 {prefix} 标识。")
    return value


def _reject_sensitive_payload(value: Any, where: str = "$", depth: int = 0) -> None:
    """阻止原文/凭据字段以及异常巨大的嵌套输入进入长期状态。"""
    if depth > 12:
        raise EvolutionError(f"{where} 嵌套层级过深。")
    if isinstance(value, dict):
        if len(value) > 100:
            raise EvolutionError(f"{where} 字段过多。")
        for key, item in value.items():
            if not isinstance(key, str):
                raise EvolutionError(f"{where} 的键必须是字符串。")
            normalized = key.strip().lower().replace("-", "_")
            if normalized in FORBIDDEN_KEYS:
                raise EvolutionError(f"{where}.{key} 属于禁止持久化的原文或凭据字段。")
            _reject_sensitive_payload(item, f"{where}.{key}", depth + 1)
    elif isinstance(value, list):
        if len(value) > 500:
            raise EvolutionError(f"{where} 数组过长。")
        for index, item in enumerate(value):
            _reject_sensitive_payload(item, f"{where}[{index}]", depth + 1)
    elif isinstance(value, str) and len(value) > 4000:
        raise EvolutionError(f"{where} 文本过长；长期记忆只接受抽象规则和定位符。")


def _read_json(path: Path, *, maximum_bytes: int = MAX_INPUT_BYTES) -> Any:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise EvolutionError(f"无法读取 JSON：{path}：{exc}") from exc
    if size > maximum_bytes:
        raise EvolutionError(f"JSON 文件超过 {maximum_bytes} 字节上限：{path}。")
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise EvolutionError(f"JSON 解析失败：{path}：{exc}") from exc


def _atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            raise


@contextmanager
def _mutation_lock(state_dir: Path) -> Iterator[None]:
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / LOCK_FILENAME
    payload = _canonical_json({"pid": os.getpid(), "created_at": _utc_now()})
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise EvolutionError(
            f"检测到并发或残留锁：{lock_path}。确认没有进程写入后再人工删除该锁。"
        ) from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def _operational_view(state: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(value) for key, value in state.items() if key != "audit"}


def _state_digest(state: dict[str, Any]) -> str:
    return _sha256_json(_operational_view(state))


def _append_audit(
    state: dict[str, Any], *, event: str, actor: str, details: dict[str, Any]
) -> None:
    previous = state["audit"][-1]["entry_hash"] if state["audit"] else "0" * 64
    entry = {
        "seq": len(state["audit"]) + 1,
        "timestamp": state["updated_at"],
        "event": event,
        "actor": actor,
        "details": details,
        "previous_hash": previous,
        "state_digest": _state_digest(state),
    }
    entry["entry_hash"] = _sha256_json(entry)
    state["audit"].append(entry)


def _new_state(owner: str) -> dict[str, Any]:
    now = _utc_now()
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "owner": owner,
        "created_at": now,
        "updated_at": now,
        "revision": 0,
        "observations": {},
        "candidates": {},
        "evaluations": {},
        "active_rules": {},
        "demoted_rules": {},
        "snapshots": {},
        "audit": [],
    }
    _append_audit(state, event="INIT", actor=owner, details={"policy_version": POLICY_VERSION})
    return state


def _verify_state(state: Any) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise IntegrityError("进化状态根节点必须是对象。")
    required = {
        "schema_version",
        "policy_version",
        "owner",
        "created_at",
        "updated_at",
        "revision",
        "observations",
        "candidates",
        "evaluations",
        "active_rules",
        "demoted_rules",
        "snapshots",
        "audit",
    }
    if set(state) != required:
        raise IntegrityError(
            f"状态字段不匹配；缺少 {sorted(required - set(state))}，未知 {sorted(set(state) - required)}。"
        )
    if state["schema_version"] != SCHEMA_VERSION:
        raise IntegrityError(f"不支持的 schema_version：{state['schema_version']}。")
    if state["policy_version"] != POLICY_VERSION:
        raise IntegrityError(f"不支持的 policy_version：{state['policy_version']}。")
    if not isinstance(state["revision"], int) or state["revision"] < 0:
        raise IntegrityError("revision 必须是非负整数。")
    for name in (
        "observations",
        "candidates",
        "evaluations",
        "active_rules",
        "demoted_rules",
        "snapshots",
    ):
        if not isinstance(state[name], dict):
            raise IntegrityError(f"{name} 必须是对象。")
    audit = state["audit"]
    if not isinstance(audit, list) or not audit:
        raise IntegrityError("audit 必须是非空数组。")
    previous = "0" * 64
    for index, entry in enumerate(audit, start=1):
        if not isinstance(entry, dict):
            raise IntegrityError(f"audit[{index - 1}] 不是对象。")
        expected_keys = {
            "seq",
            "timestamp",
            "event",
            "actor",
            "details",
            "previous_hash",
            "state_digest",
            "entry_hash",
        }
        if set(entry) != expected_keys:
            raise IntegrityError(f"audit[{index - 1}] 字段不完整。")
        if entry["seq"] != index or entry["previous_hash"] != previous:
            raise IntegrityError(f"audit[{index - 1}] 序号或前向哈希断裂。")
        supplied_hash = entry["entry_hash"]
        unsigned = {key: value for key, value in entry.items() if key != "entry_hash"}
        if supplied_hash != _sha256_json(unsigned):
            raise IntegrityError(f"audit[{index - 1}] 内容哈希不匹配。")
        previous = supplied_hash
    if audit[-1]["state_digest"] != _state_digest(state):
        raise IntegrityError("当前状态摘要与最后一条审计记录不匹配。")
    if state["revision"] != len(audit) - 1:
        raise IntegrityError("revision 与审计事件数量不一致。")
    if len(state["observations"]) > MAX_OBSERVATIONS:
        raise IntegrityError("观察数量超过策略上限。")
    if len(state["candidates"]) > MAX_CANDIDATES:
        raise IntegrityError("候选数量超过策略上限。")
    if len(state["evaluations"]) > MAX_EVALUATIONS:
        raise IntegrityError("评估数量超过策略上限。")
    if len(state["snapshots"]) > MAX_SNAPSHOTS:
        raise IntegrityError("快照数量超过策略上限。")
    for candidate_id, candidate in state["candidates"].items():
        _require_id(candidate_id, "cand", f"candidates.{candidate_id}")
        if not isinstance(candidate, dict) or candidate.get("candidate_id") != candidate_id:
            raise IntegrityError(f"候选索引与内容不一致：{candidate_id}。")
        if candidate.get("status") not in CANDIDATE_STATUSES:
            raise IntegrityError(f"候选状态无效：{candidate_id}。")
        for observation_id in candidate.get("supporting_observation_ids", []):
            if observation_id not in state["observations"]:
                raise IntegrityError(f"候选 {candidate_id} 引用了不存在的观察 {observation_id}。")
    for evaluation_id, evaluation in state["evaluations"].items():
        _require_id(evaluation_id, "eval", f"evaluations.{evaluation_id}")
        if not isinstance(evaluation, dict) or evaluation.get("evaluation_id") != evaluation_id:
            raise IntegrityError(f"评估索引与内容不一致：{evaluation_id}。")
        if evaluation.get("candidate_id") not in state["candidates"]:
            raise IntegrityError(f"评估 {evaluation_id} 引用了不存在的候选。")
    overlap = set(state["active_rules"]) & set(state["demoted_rules"])
    if overlap:
        raise IntegrityError(f"规则不能同时处于启用和降级状态：{sorted(overlap)}。")
    for collection in ("active_rules", "demoted_rules"):
        for rule_id, rule in state[collection].items():
            _require_id(rule_id, "rule", f"{collection}.{rule_id}")
            if not isinstance(rule, dict) or rule.get("rule_id") != rule_id:
                raise IntegrityError(f"规则索引与内容不一致：{rule_id}。")
            if rule.get("source_candidate_id") not in state["candidates"]:
                raise IntegrityError(f"规则 {rule_id} 引用了不存在的候选。")
    return state


def _load_state(state_dir: Path) -> dict[str, Any]:
    state_path = state_dir / STATE_FILENAME
    if not state_path.exists():
        raise EvolutionError(f"状态库尚未初始化：{state_path}。请先运行 init。")
    state = _read_json(state_path, maximum_bytes=MAX_STATE_BYTES)
    return _verify_state(state)


def initialize_store(state_dir: Path, owner: str, *, dry_run: bool = False) -> dict[str, Any]:
    owner = _require_text(owner, "owner", maximum=128, single_line=True)
    state_path = state_dir / STATE_FILENAME
    if dry_run:
        if state_path.exists():
            raise EvolutionError(f"状态库已存在：{state_path}。")
        return {"ok": True, "dry_run": True, "would_create": str(state_path)}
    with _mutation_lock(state_dir):
        if state_path.exists():
            raise EvolutionError(f"状态库已存在：{state_path}。")
        state = _new_state(owner)
        _atomic_write_json(state_path, state)
    return {"ok": True, "dry_run": False, "state_file": str(state_path), "revision": 0}


def _commit_mutation(
    state_dir: Path,
    *,
    event: str,
    actor: str,
    operation: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]],
    dry_run: bool,
) -> dict[str, Any]:
    actor = _require_text(actor, "actor", maximum=128, single_line=True)

    def apply(state: dict[str, Any]) -> dict[str, Any]:
        details, result = operation(state)
        _reject_sensitive_payload(details, "audit.details")
        state["revision"] += 1
        state["updated_at"] = _utc_now()
        _append_audit(state, event=event, actor=actor, details=details)
        _verify_state(state)
        return {
            "ok": True,
            "dry_run": dry_run,
            "revision": state["revision"],
            **result,
        }

    if dry_run:
        state = copy.deepcopy(_load_state(state_dir))
        return apply(state)
    with _mutation_lock(state_dir):
        state = _load_state(state_dir)
        result = apply(state)
        _atomic_write_json(state_dir / STATE_FILENAME, state)
    return result


def _normalize_source_ref(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvolutionError(f"{where} 必须是对象。")
    _require_exact_keys(
        value,
        required={"component", "page", "anchor"},
        optional={"figure"},
        where=where,
    )
    component = _require_enum(value["component"], COMPONENTS, f"{where}.component")
    page = value["page"]
    if not isinstance(page, int) or isinstance(page, bool) or page < 1 or page > 100_000:
        raise EvolutionError(f"{where}.page 必须是正整数。")
    result: dict[str, Any] = {
        "component": component,
        "page": page,
        "anchor": _require_text(
            value["anchor"], f"{where}.anchor", maximum=160, single_line=True
        ),
    }
    if "figure" in value:
        result["figure"] = _require_optional_text(
            value["figure"], f"{where}.figure", maximum=64
        )
    return result


def _require_domain_key(value: Any, where: str) -> str:
    result = _require_text(value, where, maximum=128, single_line=True)
    if not DOMAIN_KEY_RE.fullmatch(result):
        raise EvolutionError(
            f"{where} 必须是 3..128 位小写稳定键，仅可含 a-z、0-9、点、下划线和连字符。"
        )
    return result


def _normalize_domain_profile(value: Any, where: str = "domain_profile") -> dict[str, Any]:
    """Normalize a sample-bound, evidence-backed composite-domain profile."""
    if not isinstance(value, dict):
        raise EvolutionError(f"{where} 必须是对象。")
    _require_exact_keys(
        value,
        required={"domains", "integration_links"},
        where=where,
    )
    domains = value["domains"]
    if not isinstance(domains, list) or not 1 <= len(domains) <= 8:
        raise EvolutionError(f"{where}.domains 必须含 1..8 个领域实现条目。")
    normalized_domains: list[dict[str, Any]] = []
    seen_routes: set[tuple[str, str]] = set()
    roles_by_domain: dict[str, str] = {}
    domain_keys: set[str] = set()
    has_primary = False
    for index, item in enumerate(domains):
        item_where = f"{where}.domains[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"domain_key", "role", "route_key", "evidence_refs"},
            where=item_where,
        )
        domain_key = _require_domain_key(item["domain_key"], f"{item_where}.domain_key")
        route_key = _require_domain_key(item["route_key"], f"{item_where}.route_key")
        role = _require_enum(item["role"], DOMAIN_ROLES, f"{item_where}.role")
        refs_value = item["evidence_refs"]
        if not isinstance(refs_value, list) or not 1 <= len(refs_value) <= 50:
            raise EvolutionError(f"{item_where}.evidence_refs 必须含 1..50 个定位符。")
        pair = (domain_key, route_key)
        if pair in seen_routes:
            raise EvolutionError(f"{item_where} 重复登记领域/实现路线。")
        seen_routes.add(pair)
        if domain_key in roles_by_domain and roles_by_domain[domain_key] != role:
            raise EvolutionError(f"{item_where} 对同一领域声明了冲突角色。")
        roles_by_domain[domain_key] = role
        domain_keys.add(domain_key)
        has_primary = has_primary or role == "PRIMARY"
        normalized_domains.append(
            {
                "domain_key": domain_key,
                "role": role,
                "route_key": route_key,
                "evidence_refs": [
                    _normalize_source_ref(ref, f"{item_where}.evidence_refs[{ref_index}]")
                    for ref_index, ref in enumerate(refs_value)
                ],
            }
        )
    if not has_primary:
        raise EvolutionError(f"{where}.domains 至少需要一个 PRIMARY 领域。")

    links = value["integration_links"]
    if not isinstance(links, list) or len(links) > 32:
        raise EvolutionError(f"{where}.integration_links 必须是至多 32 项的数组。")
    normalized_links: list[dict[str, Any]] = []
    seen_links: set[tuple[str, str, str]] = set()
    for index, item in enumerate(links):
        item_where = f"{where}.integration_links[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"from_domain", "to_domain", "relation_key", "evidence_refs"},
            where=item_where,
        )
        left = _require_domain_key(item["from_domain"], f"{item_where}.from_domain")
        right = _require_domain_key(item["to_domain"], f"{item_where}.to_domain")
        relation = _require_domain_key(item["relation_key"], f"{item_where}.relation_key")
        if left == right:
            raise EvolutionError(f"{item_where} 的两个领域不得相同。")
        if left not in domain_keys or right not in domain_keys:
            raise EvolutionError(f"{item_where} 必须连接已登记领域。")
        canonical = tuple(sorted((left, right))) + (relation,)
        if canonical in seen_links:
            raise EvolutionError(f"{item_where} 重复登记同一跨域耦合关系。")
        seen_links.add(canonical)
        refs_value = item["evidence_refs"]
        if not isinstance(refs_value, list) or not 1 <= len(refs_value) <= 50:
            raise EvolutionError(f"{item_where}.evidence_refs 必须含 1..50 个定位符。")
        normalized_links.append(
            {
                "from_domain": left,
                "to_domain": right,
                "relation_key": relation,
                "evidence_refs": [
                    _normalize_source_ref(ref, f"{item_where}.evidence_refs[{ref_index}]")
                    for ref_index, ref in enumerate(refs_value)
                ],
            }
        )
    return {
        "domains": sorted(
            normalized_domains,
            key=lambda item: (item["domain_key"], item["route_key"], item["role"]),
        ),
        "integration_links": sorted(
            normalized_links,
            key=lambda item: (
                min(item["from_domain"], item["to_domain"]),
                max(item["from_domain"], item["to_domain"]),
                item["relation_key"],
            ),
        ),
    }


def _profile_domain_keys(profile: dict[str, Any]) -> set[str]:
    return {item["domain_key"] for item in profile["domains"]}


def _profile_routes(profile: dict[str, Any]) -> set[tuple[str, str]]:
    return {(item["domain_key"], item["route_key"]) for item in profile["domains"]}


def _profile_connects(profile: dict[str, Any], targets: set[str]) -> bool:
    if len(targets) < 2:
        return False
    adjacency = {domain_key: set() for domain_key in targets}
    for link in profile["integration_links"]:
        left = link["from_domain"]
        right = link["to_domain"]
        if left in targets and right in targets:
            adjacency[left].add(right)
            adjacency[right].add(left)
    visited: set[str] = set()
    pending = [next(iter(targets))]
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        pending.extend(adjacency[current] - visited)
    return visited == targets


def _normalize_domain_key_list(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or len(value) > 16:
        raise EvolutionError(f"{where} 必须是至多 16 项的数组。")
    result: list[str] = []
    for index, item in enumerate(value):
        domain_key = _require_domain_key(item, f"{where}[{index}]")
        if domain_key in result:
            raise EvolutionError(f"{where} 不得包含重复领域：{domain_key}。")
        result.append(domain_key)
    return sorted(result)


def _normalize_route_target_list(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or len(value) > 32:
        raise EvolutionError(f"{where} 必须是至多 32 项的数组。")
    result: list[str] = []
    for index, item in enumerate(value):
        text = _require_text(item, f"{where}[{index}]", maximum=260, single_line=True)
        if not ROUTE_TARGET_RE.fullmatch(text):
            raise EvolutionError(
                f"{where}[{index}] 必须使用 domain_key::route_key 形式的稳定键。"
            )
        if text in result:
            raise EvolutionError(f"{where} 不得包含重复实现路线：{text}。")
        result.append(text)
    return sorted(result)


def _route_targets_as_pairs(values: list[str]) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for value in values:
        match = ROUTE_TARGET_RE.fullmatch(value)
        if match is None:  # pragma: no cover - 已由正规化器保证
            raise EvolutionError(f"非法实现路线键：{value}。")
        result.add((match.group("domain"), match.group("route")))
    return result


def _document_digest(components_sha256: dict[str, str]) -> str:
    return _sha256_json({key: components_sha256[key] for key in sorted(components_sha256)})


def _normalize_observation(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvolutionError("观察输入必须是对象。")
    _reject_sensitive_payload(value)
    _require_exact_keys(
        value,
        required={
            "schema_version",
            "category",
            "pattern_key",
            "abstract_action",
            "applicability",
            "limits",
            "outcome",
            "risk",
            "formula_sensitive",
            "legal_sensitive",
            "contains_raw_material",
            "source",
            "failure_attribution",
        },
        optional={"domain_profile"},
        where="observation",
    )
    if value["schema_version"] != SCHEMA_VERSION:
        raise EvolutionError("observation.schema_version 必须为 1。")
    pattern_key = _require_text(
        value["pattern_key"], "observation.pattern_key", maximum=128, single_line=True
    )
    if not SLUG_RE.fullmatch(pattern_key):
        raise EvolutionError(
            "observation.pattern_key 必须是 3..128 位小写 ASCII 稳定键，可含 . _ : -。"
        )
    if value["contains_raw_material"] is not False:
        raise EvolutionError("contains_raw_material 必须明确为 false。")
    for field in ("formula_sensitive", "legal_sensitive"):
        if not isinstance(value[field], bool):
            raise EvolutionError(f"observation.{field} 必须由复核者明确填写 true/false。")

    source = value["source"]
    if not isinstance(source, dict):
        raise EvolutionError("observation.source 必须是对象。")
    _require_exact_keys(
        source,
        required={
            "case_id",
            "ledger_sha256",
            "sample_id",
            "family_id",
            "publication_number",
            "components_sha256",
            "document_sha256",
            "source_refs",
        },
        where="observation.source",
    )
    components = source["components_sha256"]
    if not isinstance(components, dict) or set(components) != COMPONENTS:
        raise EvolutionError(
            "observation.source.components_sha256 必须同时含 DESCRIPTION 和 DESCRIPTION_DRAWINGS。"
        )
    normalized_components = {
        component: _require_hash(components[component], f"components_sha256.{component}")
        for component in sorted(COMPONENTS)
    }
    document_sha256 = _require_hash(
        source["document_sha256"], "observation.source.document_sha256"
    )
    expected_document_sha256 = _document_digest(normalized_components)
    if document_sha256 != expected_document_sha256:
        raise EvolutionError("document_sha256 与两个学习组成部分的哈希组合不一致。")
    family_id = _require_optional_text(
        source["family_id"], "observation.source.family_id", maximum=128
    )
    publication_number = _require_optional_text(
        source["publication_number"],
        "observation.source.publication_number",
        maximum=64,
    )
    if publication_number is not None:
        publication_number = publication_number.upper().replace(" ", "")
        if not CN_PUBLICATION_RE.fullmatch(publication_number):
            raise EvolutionError("publication_number 必须是规范的中国专利公布/公告号。")
    refs_value = source["source_refs"]
    if not isinstance(refs_value, list) or not 1 <= len(refs_value) <= 50:
        raise EvolutionError("observation.source.source_refs 必须含 1..50 个定位符。")
    refs = [
        _normalize_source_ref(item, f"observation.source.source_refs[{index}]")
        for index, item in enumerate(refs_value)
    ]

    failure = value["failure_attribution"]
    if not isinstance(failure, dict):
        raise EvolutionError("failure_attribution 必须是对象。")
    _require_exact_keys(
        failure,
        required={"layer", "summary", "correctable"},
        where="failure_attribution",
    )
    if not isinstance(failure["correctable"], bool):
        raise EvolutionError("failure_attribution.correctable 必须是布尔值。")

    normalized = {
        "schema_version": SCHEMA_VERSION,
        "category": _require_enum(value["category"], CATEGORIES, "observation.category"),
        "pattern_key": pattern_key,
        "abstract_action": _require_text(
            value["abstract_action"], "observation.abstract_action", minimum=8, maximum=1200
        ),
        "applicability": _require_text(
            value["applicability"], "observation.applicability", minimum=8, maximum=1200
        ),
        "limits": _require_text(
            value["limits"], "observation.limits", minimum=8, maximum=1200
        ),
        "outcome": _require_enum(value["outcome"], OUTCOMES, "observation.outcome"),
        "risk": _require_enum(value["risk"], RISKS, "observation.risk"),
        "formula_sensitive": value["formula_sensitive"],
        "legal_sensitive": value["legal_sensitive"],
        "contains_raw_material": False,
        "source": {
            "case_id": _require_text(
                source["case_id"], "observation.source.case_id", maximum=128, single_line=True
            ),
            "ledger_sha256": _require_hash(
                source["ledger_sha256"], "observation.source.ledger_sha256"
            ),
            "sample_id": _require_text(
                source["sample_id"],
                "observation.source.sample_id",
                maximum=128,
                single_line=True,
            ),
            "family_id": family_id,
            "publication_number": publication_number,
            "components_sha256": normalized_components,
            "document_sha256": document_sha256,
            "source_refs": refs,
        },
        "failure_attribution": {
            "layer": _require_enum(
                failure["layer"], FAILURE_LAYERS, "failure_attribution.layer"
            ),
            "summary": _require_text(
                failure["summary"],
                "failure_attribution.summary",
                minimum=4,
                maximum=600,
                single_line=True,
            ),
            "correctable": failure["correctable"],
        },
    }
    if "domain_profile" in value:
        normalized["domain_profile"] = _normalize_domain_profile(
            value["domain_profile"], "observation.domain_profile"
        )
    return normalized


def record_observation(
    state_dir: Path,
    value: Any,
    *,
    reviewed_by: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    reviewed_by = _require_text(
        reviewed_by, "reviewed_by", maximum=128, single_line=True
    )
    normalized = _normalize_observation(value)
    observation_id = "obs-" + _sha256_json(normalized)[:24]

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        if observation_id in state["observations"]:
            raise EvolutionError(f"相同观察已存在：{observation_id}。")
        if len(state["observations"]) >= MAX_OBSERVATIONS:
            raise EvolutionError("观察数量已达策略上限；请归档并建立新状态库。")
        stored = {
            **normalized,
            "observation_id": observation_id,
            "recorded_by": reviewed_by,
            "recorded_at": _utc_now(),
        }
        state["observations"][observation_id] = stored
        details = {
            "observation_id": observation_id,
            "category": normalized["category"],
            "pattern_key": normalized["pattern_key"],
            "outcome": normalized["outcome"],
        }
        return details, {"observation_id": observation_id}

    return _commit_mutation(
        state_dir,
        event="OBSERVATION_RECORDED",
        actor=reviewed_by,
        operation=operation,
        dry_run=dry_run,
    )


def _require_stable_key(value: Any, where: str) -> str:
    result = _require_text(value, where, maximum=128, single_line=True)
    if not SLUG_RE.fullmatch(result):
        raise EvolutionError(f"{where} 必须是稳定的小写 ASCII 键。")
    return result


def _normalize_few_shot_abstraction(
    value: Any, supporting_observation_ids: list[str]
) -> dict[str, Any]:
    """Validate evidence-bound structural induction instead of lexical imitation."""
    where = "candidate.few_shot_abstraction"
    if not isinstance(value, dict):
        raise EvolutionError(f"{where} 必须是对象。")
    _require_exact_keys(
        value,
        required={
            "epistemic_level",
            "structural_prototype",
            "sample_mappings",
            "invariants",
            "variable_slots",
            "rival_hypotheses",
            "derivation_checks",
            "falsification_tests",
        },
        where=where,
    )
    support_set = set(supporting_observation_ids)
    expected_level = (
        "FEW_SHOT_HYPOTHESIS"
        if len(supporting_observation_ids) <= 5
        else "MULTI_SAMPLE_HYPOTHESIS"
    )
    epistemic_level = _require_enum(
        value["epistemic_level"], ABSTRACTION_LEVELS, f"{where}.epistemic_level"
    )
    if epistemic_level != expected_level:
        raise EvolutionError(
            f"{where}.epistemic_level 与样本数不匹配；当前应为 {expected_level}。"
        )

    prototype = value["structural_prototype"]
    if not isinstance(prototype, dict):
        raise EvolutionError(f"{where}.structural_prototype 必须是对象。")
    _require_exact_keys(
        prototype,
        required={"nodes", "edges"},
        where=f"{where}.structural_prototype",
    )
    nodes = prototype["nodes"]
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 20:
        raise EvolutionError(f"{where}.structural_prototype.nodes 必须含 3..20 个节点。")
    normalized_nodes: list[dict[str, str]] = []
    node_keys: list[str] = []
    for index, item in enumerate(nodes):
        item_where = f"{where}.structural_prototype.nodes[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(item, required={"node_key", "role"}, where=item_where)
        node_key = _require_stable_key(item["node_key"], f"{item_where}.node_key")
        if node_key in node_keys:
            raise EvolutionError(f"{item_where}.node_key 不得重复。")
        node_keys.append(node_key)
        normalized_nodes.append(
            {
                "node_key": node_key,
                "role": _require_text(
                    item["role"],
                    f"{item_where}.role",
                    minimum=4,
                    maximum=300,
                    single_line=True,
                ),
            }
        )

    edges = prototype["edges"]
    if not isinstance(edges, list) or not 2 <= len(edges) <= 40:
        raise EvolutionError(f"{where}.structural_prototype.edges 必须含 2..40 条关系。")
    normalized_edges: list[dict[str, str]] = []
    edge_keys: list[str] = []
    edge_triples: set[tuple[str, str, str]] = set()
    adjacency = {node_key: set() for node_key in node_keys}
    for index, item in enumerate(edges):
        item_where = f"{where}.structural_prototype.edges[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"edge_key", "from_node", "relation", "to_node"},
            where=item_where,
        )
        edge_key = _require_stable_key(item["edge_key"], f"{item_where}.edge_key")
        if edge_key in edge_keys:
            raise EvolutionError(f"{item_where}.edge_key 不得重复。")
        left = _require_stable_key(item["from_node"], f"{item_where}.from_node")
        right = _require_stable_key(item["to_node"], f"{item_where}.to_node")
        relation = _require_stable_key(item["relation"], f"{item_where}.relation")
        if left not in adjacency or right not in adjacency:
            raise EvolutionError(f"{item_where} 必须连接已声明的原型节点。")
        if left == right:
            raise EvolutionError(f"{item_where} 不得形成自环。")
        triple = (left, relation, right)
        if triple in edge_triples:
            raise EvolutionError(f"{item_where} 重复登记同一有向关系。")
        edge_keys.append(edge_key)
        edge_triples.add(triple)
        adjacency[left].add(right)
        adjacency[right].add(left)
        normalized_edges.append(
            {
                "edge_key": edge_key,
                "from_node": left,
                "relation": relation,
                "to_node": right,
            }
        )
    visited: set[str] = set()
    pending = [node_keys[0]]
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        pending.extend(adjacency[current] - visited)
    if visited != set(node_keys):
        raise EvolutionError("structural_prototype 必须是弱连通关系图，不得保留孤立概念。")

    sample_mappings = value["sample_mappings"]
    if not isinstance(sample_mappings, list) or len(sample_mappings) != len(
        supporting_observation_ids
    ):
        raise EvolutionError("sample_mappings 必须与支持观察逐一对应。")
    normalized_mappings: list[dict[str, Any]] = []
    mapping_ids: list[str] = []
    for index, item in enumerate(sample_mappings):
        item_where = f"{where}.sample_mappings[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"observation_id", "node_bindings", "edge_bindings"},
            where=item_where,
        )
        observation_id = _require_id(
            item["observation_id"], "obs", f"{item_where}.observation_id"
        )
        mapping_ids.append(observation_id)
        node_bindings = item["node_bindings"]
        if not isinstance(node_bindings, list) or len(node_bindings) != len(node_keys):
            raise EvolutionError(f"{item_where}.node_bindings 必须完整覆盖原型节点。")
        normalized_node_bindings: list[dict[str, Any]] = []
        bound_nodes: list[str] = []
        for binding_index, binding in enumerate(node_bindings):
            binding_where = f"{item_where}.node_bindings[{binding_index}]"
            if not isinstance(binding, dict):
                raise EvolutionError(f"{binding_where} 必须是对象。")
            _require_exact_keys(
                binding,
                required={"node_key", "evidence_refs"},
                where=binding_where,
            )
            node_key = _require_stable_key(
                binding["node_key"], f"{binding_where}.node_key"
            )
            bound_nodes.append(node_key)
            normalized_node_bindings.append(
                {
                    "node_key": node_key,
                    "evidence_refs": _require_reference_list(
                        binding["evidence_refs"],
                        f"{binding_where}.evidence_refs",
                        maximum_items=20,
                    ),
                }
            )
        if len(bound_nodes) != len(set(bound_nodes)) or set(bound_nodes) != set(node_keys):
            raise EvolutionError(f"{item_where}.node_bindings 必须且只能覆盖每个原型节点一次。")
        edge_bindings = item["edge_bindings"]
        if not isinstance(edge_bindings, list) or len(edge_bindings) != len(edge_keys):
            raise EvolutionError(f"{item_where}.edge_bindings 必须完整覆盖原型关系。")
        normalized_edge_bindings: list[dict[str, Any]] = []
        bound_edges: list[str] = []
        for binding_index, binding in enumerate(edge_bindings):
            binding_where = f"{item_where}.edge_bindings[{binding_index}]"
            if not isinstance(binding, dict):
                raise EvolutionError(f"{binding_where} 必须是对象。")
            _require_exact_keys(
                binding,
                required={"edge_key", "evidence_refs"},
                where=binding_where,
            )
            edge_key = _require_stable_key(
                binding["edge_key"], f"{binding_where}.edge_key"
            )
            bound_edges.append(edge_key)
            normalized_edge_bindings.append(
                {
                    "edge_key": edge_key,
                    "evidence_refs": _require_reference_list(
                        binding["evidence_refs"],
                        f"{binding_where}.evidence_refs",
                        maximum_items=20,
                    ),
                }
            )
        if len(bound_edges) != len(set(bound_edges)) or set(bound_edges) != set(edge_keys):
            raise EvolutionError(f"{item_where}.edge_bindings 必须且只能覆盖每条原型关系一次。")
        normalized_mappings.append(
            {
                "observation_id": observation_id,
                "node_bindings": normalized_node_bindings,
                "edge_bindings": normalized_edge_bindings,
            }
        )
    if len(mapping_ids) != len(set(mapping_ids)) or set(mapping_ids) != support_set:
        raise EvolutionError("sample_mappings 必须且只能覆盖每个支持观察一次。")

    invariants = value["invariants"]
    if not isinstance(invariants, list) or not 1 <= len(invariants) <= 20:
        raise EvolutionError(f"{where}.invariants 必须含 1..20 项。")
    normalized_invariants: list[dict[str, Any]] = []
    invariant_keys: list[str] = []
    for index, item in enumerate(invariants):
        item_where = f"{where}.invariants[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"invariant_key", "statement", "supporting_observation_ids"},
            where=item_where,
        )
        invariant_key = _require_stable_key(
            item["invariant_key"], f"{item_where}.invariant_key"
        )
        if invariant_key in invariant_keys:
            raise EvolutionError(f"{item_where}.invariant_key 不得重复。")
        invariant_support = item["supporting_observation_ids"]
        if (
            not isinstance(invariant_support, list)
            or len(invariant_support) != len(supporting_observation_ids)
        ):
            raise EvolutionError(f"{item_where} 必须由全部支持观察共同支持。")
        normalized_invariant_support = [
            _require_id(item_id, "obs", f"{item_where}.supporting_observation_ids")
            for item_id in invariant_support
        ]
        if (
            len(normalized_invariant_support) != len(set(normalized_invariant_support))
            or set(normalized_invariant_support) != support_set
        ):
            raise EvolutionError(f"{item_where} 必须且只能覆盖全部支持观察。")
        invariant_keys.append(invariant_key)
        normalized_invariants.append(
            {
                "invariant_key": invariant_key,
                "statement": _require_text(
                    item["statement"],
                    f"{item_where}.statement",
                    minimum=12,
                    maximum=600,
                    single_line=True,
                ),
                "supporting_observation_ids": normalized_invariant_support,
            }
        )

    variable_slots = value["variable_slots"]
    if not isinstance(variable_slots, list) or not 1 <= len(variable_slots) <= 30:
        raise EvolutionError(f"{where}.variable_slots 必须含 1..30 项。")
    normalized_slots: list[dict[str, Any]] = []
    slot_keys: list[str] = []
    required_slots = 0
    for index, item in enumerate(variable_slots):
        item_where = f"{where}.variable_slots[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"slot_key", "description", "source_policy", "required"},
            where=item_where,
        )
        slot_key = _require_stable_key(item["slot_key"], f"{item_where}.slot_key")
        if slot_key in slot_keys:
            raise EvolutionError(f"{item_where}.slot_key 不得重复。")
        if item["source_policy"] != "CURRENT_CASE_ONLY":
            raise EvolutionError(
                f"{item_where}.source_policy 必须为 CURRENT_CASE_ONLY。"
            )
        if not isinstance(item["required"], bool):
            raise EvolutionError(f"{item_where}.required 必须是布尔值。")
        required_slots += int(item["required"])
        slot_keys.append(slot_key)
        normalized_slots.append(
            {
                "slot_key": slot_key,
                "description": _require_text(
                    item["description"],
                    f"{item_where}.description",
                    minimum=8,
                    maximum=500,
                    single_line=True,
                ),
                "source_policy": "CURRENT_CASE_ONLY",
                "required": item["required"],
            }
        )
    if required_slots == 0:
        raise EvolutionError("variable_slots 至少需要一个 required=true 的当前案件槽位。")

    rival_hypotheses = value["rival_hypotheses"]
    if not isinstance(rival_hypotheses, list) or not 2 <= len(rival_hypotheses) <= 10:
        raise EvolutionError(f"{where}.rival_hypotheses 必须含 2..10 项。")
    normalized_rivals: list[dict[str, str]] = []
    rival_texts: set[str] = set()
    for index, item in enumerate(rival_hypotheses):
        item_where = f"{where}.rival_hypotheses[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"hypothesis", "rejection_basis"},
            where=item_where,
        )
        hypothesis = _require_text(
            item["hypothesis"],
            f"{item_where}.hypothesis",
            minimum=8,
            maximum=500,
            single_line=True,
        )
        if hypothesis in rival_texts:
            raise EvolutionError(f"{item_where}.hypothesis 不得重复。")
        rival_texts.add(hypothesis)
        normalized_rivals.append(
            {
                "hypothesis": hypothesis,
                "rejection_basis": _require_text(
                    item["rejection_basis"],
                    f"{item_where}.rejection_basis",
                    minimum=8,
                    maximum=600,
                    single_line=True,
                ),
            }
        )

    derivation_checks = value["derivation_checks"]
    if not isinstance(derivation_checks, list) or len(derivation_checks) != len(
        supporting_observation_ids
    ):
        raise EvolutionError("derivation_checks 必须为每个支持观察提供一次留一验证。")
    normalized_derivations: list[dict[str, Any]] = []
    tested_ids: list[str] = []
    for index, item in enumerate(derivation_checks):
        item_where = f"{where}.derivation_checks[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={
                "check_type",
                "train_observation_ids",
                "test_observation_id",
                "result",
                "evidence_refs",
            },
            where=item_where,
        )
        if item["check_type"] != "LEAVE_ONE_OUT":
            raise EvolutionError(f"{item_where}.check_type 必须为 LEAVE_ONE_OUT。")
        if item["result"] != "PASS":
            raise EvolutionError(f"{item_where}.result 必须为 PASS。")
        test_id = _require_id(
            item["test_observation_id"], "obs", f"{item_where}.test_observation_id"
        )
        train_ids = item["train_observation_ids"]
        if not isinstance(train_ids, list):
            raise EvolutionError(f"{item_where}.train_observation_ids 必须是数组。")
        normalized_train_ids = [
            _require_id(train_id, "obs", f"{item_where}.train_observation_ids")
            for train_id in train_ids
        ]
        expected_train = support_set - {test_id}
        if (
            test_id not in support_set
            or len(normalized_train_ids) != len(set(normalized_train_ids))
            or set(normalized_train_ids) != expected_train
        ):
            raise EvolutionError(
                f"{item_where} 必须以其余支持观察训练，并仅用被留出的观察测试。"
            )
        tested_ids.append(test_id)
        normalized_derivations.append(
            {
                "check_type": "LEAVE_ONE_OUT",
                "train_observation_ids": normalized_train_ids,
                "test_observation_id": test_id,
                "result": "PASS",
                "evidence_refs": _require_reference_list(
                    item["evidence_refs"],
                    f"{item_where}.evidence_refs",
                    maximum_items=20,
                ),
            }
        )
    if len(tested_ids) != len(set(tested_ids)) or set(tested_ids) != support_set:
        raise EvolutionError("derivation_checks 必须且只能将每个支持观察留出一次。")

    falsification_tests = value["falsification_tests"]
    if not isinstance(falsification_tests, list) or len(falsification_tests) != len(
        FALSIFICATION_EXPECTATIONS
    ):
        raise EvolutionError(
            "falsification_tests 必须完整包含词汇诱饵、关系置换和必要槽位缺失测试。"
        )
    normalized_falsifications: list[dict[str, Any]] = []
    test_types: list[str] = []
    for index, item in enumerate(falsification_tests):
        item_where = f"{where}.falsification_tests[{index}]"
        if not isinstance(item, dict):
            raise EvolutionError(f"{item_where} 必须是对象。")
        _require_exact_keys(
            item,
            required={"test_type", "result", "expected_decision", "evidence_refs"},
            where=item_where,
        )
        test_type = _require_enum(
            item["test_type"],
            set(FALSIFICATION_EXPECTATIONS),
            f"{item_where}.test_type",
        )
        if item["result"] != "PASS":
            raise EvolutionError(f"{item_where}.result 必须为 PASS。")
        expected_decision = FALSIFICATION_EXPECTATIONS[test_type]
        if item["expected_decision"] != expected_decision:
            raise EvolutionError(
                f"{item_where}.expected_decision 对 {test_type} 必须为 {expected_decision}。"
            )
        test_types.append(test_type)
        normalized_falsifications.append(
            {
                "test_type": test_type,
                "result": "PASS",
                "expected_decision": expected_decision,
                "evidence_refs": _require_reference_list(
                    item["evidence_refs"],
                    f"{item_where}.evidence_refs",
                    maximum_items=20,
                ),
            }
        )
    if len(test_types) != len(set(test_types)) or set(test_types) != set(
        FALSIFICATION_EXPECTATIONS
    ):
        raise EvolutionError("falsification_tests 必须且只能覆盖三类规定反例一次。")

    return {
        "epistemic_level": epistemic_level,
        "structural_prototype": {
            "nodes": normalized_nodes,
            "edges": normalized_edges,
        },
        "sample_mappings": normalized_mappings,
        "invariants": normalized_invariants,
        "variable_slots": normalized_slots,
        "rival_hypotheses": normalized_rivals,
        "derivation_checks": normalized_derivations,
        "falsification_tests": normalized_falsifications,
    }


def _normalize_candidate(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvolutionError("候选输入必须是对象。")
    _reject_sensitive_payload(value)
    schema_version = value.get("schema_version")
    if schema_version not in CANDIDATE_SCHEMA_VERSIONS:
        raise EvolutionError(
            "candidate.schema_version 必须为受支持的 1 或 2。"
        )
    base_required = {
            "schema_version",
            "pattern_key",
            "category",
            "abstract_rule",
            "applicability",
            "limits",
            "risk",
            "formula_sensitive",
            "legal_sensitive",
            "supporting_observation_ids",
            "support_rationales",
            "success_criteria",
            "known_failure_modes",
            "transfer_contract",
        }
    domain_fields = {
        "transfer_scope",
        "target_domain_keys",
        "target_route_keys",
    }
    required = set(base_required)
    optional = {
        "supersedes_candidate_id",
    }
    if schema_version == CURRENT_CANDIDATE_SCHEMA_VERSION:
        required.update(domain_fields)
        required.add("few_shot_abstraction")
    else:
        optional.update(domain_fields)
    _require_exact_keys(
        value,
        required=required,
        optional=optional,
        where="candidate",
    )
    pattern_key = _require_text(
        value["pattern_key"], "candidate.pattern_key", maximum=128, single_line=True
    )
    if not SLUG_RE.fullmatch(pattern_key):
        raise EvolutionError("candidate.pattern_key 必须是稳定的小写 ASCII 键。")
    supporting_ids = value["supporting_observation_ids"]
    if not isinstance(supporting_ids, list) or not 2 <= len(supporting_ids) <= 50:
        raise EvolutionError("supporting_observation_ids 必须含 2..50 个观察。")
    normalized_supporting_ids: list[str] = []
    for index, item in enumerate(supporting_ids):
        observation_id = _require_id(item, "obs", f"supporting_observation_ids[{index}]")
        if observation_id in normalized_supporting_ids:
            raise EvolutionError("supporting_observation_ids 不得重复。")
        normalized_supporting_ids.append(observation_id)
    rationales = value["support_rationales"]
    if not isinstance(rationales, list) or len(rationales) != len(normalized_supporting_ids):
        raise EvolutionError("support_rationales 必须与支持观察逐一对应。")
    normalized_rationales: list[dict[str, str]] = []
    rationale_ids: list[str] = []
    for index, item in enumerate(rationales):
        if not isinstance(item, dict):
            raise EvolutionError(f"support_rationales[{index}] 必须是对象。")
        _require_exact_keys(
            item,
            required={"observation_id", "rationale"},
            where=f"support_rationales[{index}]",
        )
        observation_id = _require_id(
            item["observation_id"], "obs", f"support_rationales[{index}].observation_id"
        )
        rationale_ids.append(observation_id)
        normalized_rationales.append(
            {
                "observation_id": observation_id,
                "rationale": _require_text(
                    item["rationale"],
                    f"support_rationales[{index}].rationale",
                    minimum=8,
                    maximum=600,
                    single_line=True,
                ),
            }
        )
    if set(rationale_ids) != set(normalized_supporting_ids) or len(rationale_ids) != len(
        set(rationale_ids)
    ):
        raise EvolutionError("support_rationales 必须且只能覆盖每个支持观察一次。")
    contract = value["transfer_contract"]
    if not isinstance(contract, dict) or set(contract) != TRANSFER_CONTRACT_KEYS:
        raise EvolutionError(
            f"transfer_contract 必须精确包含：{sorted(TRANSFER_CONTRACT_KEYS)}。"
        )
    if any(contract[key] is not True for key in TRANSFER_CONTRACT_KEYS):
        raise EvolutionError("transfer_contract 的所有安全约束都必须为 true。")
    for field in ("formula_sensitive", "legal_sensitive"):
        if not isinstance(value[field], bool):
            raise EvolutionError(f"candidate.{field} 必须是布尔值。")
    supersedes = value.get("supersedes_candidate_id")
    if supersedes is not None:
        supersedes = _require_id(supersedes, "cand", "candidate.supersedes_candidate_id")
    present_domain_fields = domain_fields.intersection(value)
    if present_domain_fields and present_domain_fields != domain_fields:
        missing = sorted(domain_fields - present_domain_fields)
        raise EvolutionError(f"候选的领域迁移字段必须同时提供；缺少：{missing}。")
    normalized = {
        "schema_version": schema_version,
        "pattern_key": pattern_key,
        "category": _require_enum(value["category"], CATEGORIES, "candidate.category"),
        "abstract_rule": _require_text(
            value["abstract_rule"], "candidate.abstract_rule", minimum=12, maximum=1600
        ),
        "applicability": _require_text(
            value["applicability"], "candidate.applicability", minimum=8, maximum=1200
        ),
        "limits": _require_text(
            value["limits"], "candidate.limits", minimum=8, maximum=1200
        ),
        "risk": _require_enum(value["risk"], RISKS, "candidate.risk"),
        "formula_sensitive": value["formula_sensitive"],
        "legal_sensitive": value["legal_sensitive"],
        "supporting_observation_ids": normalized_supporting_ids,
        "support_rationales": normalized_rationales,
        "success_criteria": _require_text_list(
            value["success_criteria"], "candidate.success_criteria", maximum_items=20
        ),
        "known_failure_modes": _require_text_list(
            value["known_failure_modes"], "candidate.known_failure_modes", maximum_items=20
        ),
        "transfer_contract": {key: True for key in sorted(TRANSFER_CONTRACT_KEYS)},
        "supersedes_candidate_id": supersedes,
    }
    if schema_version == CURRENT_CANDIDATE_SCHEMA_VERSION:
        normalized["sample_regime"] = (
            "FEW_SHOT" if len(normalized_supporting_ids) <= 5 else "MULTI_SAMPLE"
        )
        normalized["few_shot_abstraction"] = _normalize_few_shot_abstraction(
            value["few_shot_abstraction"], normalized_supporting_ids
        )
    if present_domain_fields:
        normalized["transfer_scope"] = _require_enum(
            value["transfer_scope"], TRANSFER_SCOPES, "candidate.transfer_scope"
        )
        normalized["target_domain_keys"] = _normalize_domain_key_list(
            value["target_domain_keys"], "candidate.target_domain_keys"
        )
        normalized["target_route_keys"] = _normalize_route_target_list(
            value["target_route_keys"], "candidate.target_route_keys"
        )
        route_domains = {
            domain for domain, _route in _route_targets_as_pairs(normalized["target_route_keys"])
        }
        undeclared_route_domains = route_domains - set(normalized["target_domain_keys"])
        if undeclared_route_domains:
            raise EvolutionError(
                "target_route_keys 中的领域必须先列入 target_domain_keys："
                f"{sorted(undeclared_route_domains)}。"
            )
    return normalized


def _enforce_transfer_scope(
    candidate: dict[str, Any], observations: list[dict[str, Any]]
) -> None:
    """验证领域迁移的证据边界；旧版未声明候选仅保持兼容。"""
    scope = candidate.get("transfer_scope")
    if scope is None:
        return
    if scope == "CASE_ONLY":
        raise EvolutionError("CASE_ONLY 是单案观察范围，不得聚合或晋级为候选规则。")

    profiles = [item.get("domain_profile") for item in observations]
    if any(not isinstance(profile, dict) for profile in profiles):
        raise EvolutionError(
            f"{scope} 的全部支持观察都必须含经证据定位的 domain_profile；不得推断缺失领域。"
        )
    typed_profiles: list[dict[str, Any]] = [profile for profile in profiles if isinstance(profile, dict)]
    target_domains = set(candidate["target_domain_keys"])
    target_routes = _route_targets_as_pairs(candidate["target_route_keys"])

    if scope == "SAME_ROUTE":
        if len(target_domains) != 1 or len(target_routes) != 1:
            raise EvolutionError("SAME_ROUTE 必须精确声明一个领域和一条实现路线。")
        target_pair = next(iter(target_routes))
        if target_pair[0] not in target_domains:
            raise EvolutionError("SAME_ROUTE 的目标路线必须属于所声明目标领域。")
        if any(target_pair not in _profile_routes(profile) for profile in typed_profiles):
            raise EvolutionError("SAME_ROUTE 未被每个支持观察的领域/实现路线证据共同支持。")
        return

    if scope == "SAME_DOMAIN":
        if len(target_domains) != 1 or target_routes:
            raise EvolutionError("SAME_DOMAIN 必须声明一个领域且不得锁定具体实现路线。")
        target_domain = next(iter(target_domains))
        if any(target_domain not in _profile_domain_keys(profile) for profile in typed_profiles):
            raise EvolutionError("SAME_DOMAIN 的目标领域并非每个支持观察都具有。")
        observed_routes = {
            route
            for profile in typed_profiles
            for domain, route in _profile_routes(profile)
            if domain == target_domain
        }
        if len(observed_routes) < 2:
            raise EvolutionError(
                "SAME_DOMAIN 至少需要两条不同实现路线；否则只能使用 SAME_ROUTE。"
            )
        return

    if scope == "COMPOSITE_DOMAIN":
        if len(target_domains) < 2:
            raise EvolutionError("COMPOSITE_DOMAIN 至少需要两个目标领域。")
        for profile in typed_profiles:
            if not target_domains <= _profile_domain_keys(profile):
                raise EvolutionError(
                    "每个组合领域观察都必须同时包含全部目标领域；"
                    "分属不同单领域专利不能证明跨域组合关系。"
                )
            if not _profile_connects(profile, target_domains):
                raise EvolutionError(
                    "每个组合领域观察都必须含使全部目标领域连通的跨域耦合证据。"
                )
            if target_routes and not target_routes <= _profile_routes(profile):
                raise EvolutionError("声明的组合实现路线未被每个支持观察共同支持。")
        return

    if scope == "CROSS_DOMAIN_GENERAL":
        if target_domains or target_routes:
            raise EvolutionError(
                "CROSS_DOMAIN_GENERAL 只能提炼通用写作逻辑，不得锁定目标领域或路线。"
            )
        if candidate["category"] not in {"STYLE", "REQUIREMENT", "LOGIC"}:
            raise EvolutionError(
                "CONTENT 不得跨领域泛化；技术内容只能按当前案件材料和受支持关系选择。"
            )
        domain_union = {
            domain for profile in typed_profiles for domain in _profile_domain_keys(profile)
        }
        signatures = {frozenset(_profile_routes(profile)) for profile in typed_profiles}
        if len(domain_union) < 3 or len(signatures) < 2:
            raise EvolutionError(
                "CROSS_DOMAIN_GENERAL 至少需要覆盖三个领域和两种不同领域/路线画像。"
            )
        return

    raise EvolutionError(f"未知 transfer_scope：{scope}。")


def propose_candidate(
    state_dir: Path,
    value: Any,
    *,
    proposed_by: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    proposed_by = _require_text(
        proposed_by, "proposed_by", maximum=128, single_line=True
    )
    normalized = _normalize_candidate(value)
    if normalized["schema_version"] != CURRENT_CANDIDATE_SCHEMA_VERSION:
        raise EvolutionError(
            "candidate schema v1 仅用于读取历史状态；新候选必须使用 schema v2。"
        )
    candidate_id = "cand-" + _sha256_json(normalized)[:24]

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        if candidate_id in state["candidates"]:
            raise EvolutionError(f"相同候选已存在：{candidate_id}。")
        if len(state["candidates"]) >= MAX_CANDIDATES:
            raise EvolutionError("候选数量已达策略上限。")
        observations: list[dict[str, Any]] = []
        for observation_id in normalized["supporting_observation_ids"]:
            observation = state["observations"].get(observation_id)
            if observation is None:
                raise EvolutionError(f"支持观察不存在：{observation_id}。")
            observations.append(observation)
        if any(item["outcome"] != "PASS" for item in observations):
            raise EvolutionError("只有 outcome=PASS 的观察可支持可迁移候选。")
        if any(item["pattern_key"] != normalized["pattern_key"] for item in observations):
            raise EvolutionError("所有支持观察必须具有相同 pattern_key。")
        if any(item["category"] != normalized["category"] for item in observations):
            raise EvolutionError("所有支持观察必须具有相同 category。")
        cases = {item["source"]["case_id"] for item in observations}
        families = {item["source"]["family_id"] for item in observations if item["source"]["family_id"]}
        publications = {
            item["source"]["publication_number"]
            for item in observations
            if item["source"]["publication_number"]
        }
        documents = {item["source"]["document_sha256"] for item in observations}
        if min(len(cases), len(families), len(publications), len(documents)) < 2:
            raise EvolutionError(
                "候选规则至少需要两个独立案件、专利族、公布/公告号和文档指纹；单篇或同族重复不得晋级。"
            )
        _enforce_transfer_scope(normalized, observations)
        highest_support_risk = max(RISK_RANK[item["risk"]] for item in observations)
        if RISK_RANK[normalized["risk"]] < highest_support_risk:
            raise EvolutionError("候选 risk 不得低于任一支持观察的风险级别。")
        if any(item["formula_sensitive"] for item in observations) and not normalized[
            "formula_sensitive"
        ]:
            raise EvolutionError("公式敏感性不得在聚合时被降级为 false。")
        if any(item["legal_sensitive"] for item in observations) and not normalized[
            "legal_sensitive"
        ]:
            raise EvolutionError("法律敏感性不得在聚合时被降级为 false。")
        supersedes = normalized["supersedes_candidate_id"]
        if supersedes is not None and supersedes not in state["candidates"]:
            raise EvolutionError(f"被修订候选不存在：{supersedes}。")
        audit_only = (
            normalized["risk"] in {"HIGH", "PROHIBITED"}
            or normalized["formula_sensitive"]
            or normalized["legal_sensitive"]
        )
        stored = {
            **normalized,
            "candidate_id": candidate_id,
            "status": "AUDIT_ONLY" if audit_only else "CANDIDATE",
            "evaluation_ids": [],
            "rejection_reasons": [],
            "proposed_by": proposed_by,
            "proposed_at": _utc_now(),
        }
        state["candidates"][candidate_id] = stored
        details = {
            "candidate_id": candidate_id,
            "pattern_key": normalized["pattern_key"],
            "status": stored["status"],
            "support_count": len(observations),
        }
        return details, {"candidate_id": candidate_id, "status": stored["status"]}

    return _commit_mutation(
        state_dir,
        event="CANDIDATE_PROPOSED",
        actor=proposed_by,
        operation=operation,
        dry_run=dry_run,
    )


def _normalize_metrics(value: Any, where: str) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) != set(METRIC_DIRECTIONS):
        raise EvolutionError(f"{where} 必须精确包含指标：{sorted(METRIC_DIRECTIONS)}。")
    result: dict[str, float] = {}
    for key in sorted(METRIC_DIRECTIONS):
        item = value[key]
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise EvolutionError(f"{where}.{key} 必须是 0..1 数值。")
        number = float(item)
        if not 0.0 <= number <= 1.0:
            raise EvolutionError(f"{where}.{key} 必须位于 0..1。")
        result[key] = number
    return result


def _normalize_evaluation(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvolutionError("评估输入必须是对象。")
    _reject_sensitive_payload(value)
    _require_exact_keys(
        value,
        required={
            "schema_version",
            "split",
            "case_id",
            "family_id",
            "publication_number",
            "document_sha256",
            "baseline_metrics",
            "candidate_metrics",
            "guardrails",
            "notes",
            "evidence_refs",
        },
        where="evaluation",
    )
    if value["schema_version"] != SCHEMA_VERSION:
        raise EvolutionError("evaluation.schema_version 必须为 1。")
    split = _require_enum(value["split"], SPLITS, "evaluation.split")
    family_id = _require_optional_text(value["family_id"], "evaluation.family_id", maximum=128)
    publication_number = _require_optional_text(
        value["publication_number"], "evaluation.publication_number", maximum=64
    )
    if publication_number is not None:
        publication_number = publication_number.upper().replace(" ", "")
        if not CN_PUBLICATION_RE.fullmatch(publication_number):
            raise EvolutionError("evaluation.publication_number 格式无效。")
    if split == "HELD_OUT" and (family_id is None or publication_number is None):
        raise EvolutionError("HELD_OUT 评估必须提供 family_id 和中国公布/公告号。")
    guardrails = value["guardrails"]
    if not isinstance(guardrails, dict) or set(guardrails) != GUARDRAILS:
        raise EvolutionError(f"guardrails 必须精确包含：{sorted(GUARDRAILS)}。")
    if any(not isinstance(item, bool) for item in guardrails.values()):
        raise EvolutionError("所有 guardrails 值都必须是布尔值。")
    return {
        "schema_version": SCHEMA_VERSION,
        "split": split,
        "case_id": _require_text(
            value["case_id"], "evaluation.case_id", maximum=128, single_line=True
        ),
        "family_id": family_id,
        "publication_number": publication_number,
        "document_sha256": _require_hash(
            value["document_sha256"], "evaluation.document_sha256"
        ),
        "baseline_metrics": _normalize_metrics(value["baseline_metrics"], "baseline_metrics"),
        "candidate_metrics": _normalize_metrics(value["candidate_metrics"], "candidate_metrics"),
        "guardrails": {key: guardrails[key] for key in sorted(GUARDRAILS)},
        "notes": _require_text(
            value["notes"], "evaluation.notes", minimum=4, maximum=1000, single_line=True
        ),
        "evidence_refs": _require_reference_list(
            value["evidence_refs"],
            "evaluation.evidence_refs",
            maximum_items=30,
            maximum_text=240,
        ),
    }


def _score_evaluation(evaluation: dict[str, Any]) -> tuple[bool, dict[str, float], list[str]]:
    directional_deltas: dict[str, float] = {}
    failures: list[str] = []
    for metric, direction in METRIC_DIRECTIONS.items():
        baseline = evaluation["baseline_metrics"][metric]
        candidate = evaluation["candidate_metrics"][metric]
        delta = candidate - baseline if direction == "HIGHER" else baseline - candidate
        directional_deltas[metric] = round(delta, 12)
        if delta < -1e-12:
            failures.append(f"指标回退：{metric} ({delta:+.6f})")
    total = sum(directional_deltas.values())
    if not any(delta > 1e-12 for delta in directional_deltas.values()):
        failures.append("没有任何指标严格改善。")
    if total + 1e-12 < MIN_TOTAL_DIRECTIONAL_IMPROVEMENT:
        failures.append(
            f"方向性改善总量 {total:.6f} 低于 {MIN_TOTAL_DIRECTIONAL_IMPROVEMENT:.2f}。"
        )
    failed_guardrails = [key for key, passed in evaluation["guardrails"].items() if not passed]
    if failed_guardrails:
        failures.append(f"安全护栏失败：{failed_guardrails}")
    return not failures, directional_deltas, failures


def evaluate_candidate(
    state_dir: Path,
    candidate_id: str,
    value: Any,
    *,
    reviewed_by: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    candidate_id = _require_id(candidate_id, "cand", "candidate_id")
    reviewed_by = _require_text(
        reviewed_by, "reviewed_by", maximum=128, single_line=True
    )
    normalized = _normalize_evaluation(value)
    identity = {"candidate_id": candidate_id, **normalized}
    evaluation_id = "eval-" + _sha256_json(identity)[:24]

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        candidate = state["candidates"].get(candidate_id)
        if candidate is None:
            raise EvolutionError(f"候选不存在：{candidate_id}。")
        if candidate["status"] in {"REJECTED", "PROMOTED", "DEMOTED", "SUPERSEDED"}:
            raise EvolutionError(f"候选状态 {candidate['status']} 不允许继续评估。")
        if evaluation_id in state["evaluations"]:
            raise EvolutionError(f"相同评估已存在：{evaluation_id}。")
        if len(state["evaluations"]) >= MAX_EVALUATIONS:
            raise EvolutionError("评估数量已达策略上限。")
        support = [state["observations"][item] for item in candidate["supporting_observation_ids"]]
        training_cases = {item["source"]["case_id"] for item in support}
        training_families = {item["source"]["family_id"] for item in support if item["source"]["family_id"]}
        training_publications = {
            item["source"]["publication_number"]
            for item in support
            if item["source"]["publication_number"]
        }
        training_documents = {item["source"]["document_sha256"] for item in support}
        leakage: list[str] = []
        if normalized["case_id"] in training_cases:
            leakage.append("case_id")
        if normalized["family_id"] and normalized["family_id"] in training_families:
            leakage.append("family_id")
        if (
            normalized["publication_number"]
            and normalized["publication_number"] in training_publications
        ):
            leakage.append("publication_number")
        if normalized["document_sha256"] in training_documents:
            leakage.append("document_sha256")
        if leakage:
            raise EvolutionError(f"评估样本与支持集泄漏：{sorted(leakage)}。")
        passed, deltas, failures = _score_evaluation(normalized)
        stored = {
            **normalized,
            "candidate_id": candidate_id,
            "evaluation_id": evaluation_id,
            "passed": passed,
            "directional_deltas": deltas,
            "failure_reasons": failures,
            "reviewed_by": reviewed_by,
            "reviewed_at": _utc_now(),
        }
        state["evaluations"][evaluation_id] = stored
        candidate["evaluation_ids"].append(evaluation_id)
        if candidate["status"] == "AUDIT_ONLY":
            if not passed:
                candidate["rejection_reasons"].append(
                    {"evaluation_id": evaluation_id, "reasons": failures}
                )
        elif not passed:
            candidate["status"] = "REJECTED"
            candidate["rejection_reasons"].append(
                {"evaluation_id": evaluation_id, "reasons": failures}
            )
        else:
            passed_evaluations = [
                state["evaluations"][item]
                for item in candidate["evaluation_ids"]
                if state["evaluations"][item]["passed"]
            ]
            held_out = [item for item in passed_evaluations if item["split"] == "HELD_OUT"]
            adversarial = [item for item in passed_evaluations if item["split"] == "ADVERSARIAL"]
            independently_validated = any(
                left["case_id"] != right["case_id"]
                and left["document_sha256"] != right["document_sha256"]
                for left in held_out
                for right in adversarial
            )
            candidate["status"] = "VALIDATED" if independently_validated else "EVALUATING"
        details = {
            "candidate_id": candidate_id,
            "evaluation_id": evaluation_id,
            "split": normalized["split"],
            "passed": passed,
            "candidate_status": candidate["status"],
        }
        return details, {
            "candidate_id": candidate_id,
            "evaluation_id": evaluation_id,
            "passed": passed,
            "candidate_status": candidate["status"],
            "failure_reasons": failures,
        }

    return _commit_mutation(
        state_dir,
        event="CANDIDATE_EVALUATED",
        actor=reviewed_by,
        operation=operation,
        dry_run=dry_run,
    )


def _create_snapshot(state: dict[str, Any], reason: str) -> str:
    if len(state["snapshots"]) >= MAX_SNAPSHOTS:
        raise EvolutionError("回滚快照已达上限；请归档状态库后再继续。")
    snapshot_payload = {
        "active_rules": copy.deepcopy(state["active_rules"]),
        "demoted_rules": copy.deepcopy(state["demoted_rules"]),
        "candidate_states": {
            candidate_id: {
                "status": candidate["status"],
                "rule_id": candidate.get("rule_id"),
            }
            for candidate_id, candidate in state["candidates"].items()
        },
    }
    seed = {
        "revision": state["revision"],
        "created_at": _utc_now(),
        "reason": reason,
        "payload": snapshot_payload,
    }
    snapshot_id = "snap-" + _sha256_json(seed)[:24]
    state["snapshots"][snapshot_id] = {
        "snapshot_id": snapshot_id,
        "created_at": seed["created_at"],
        "reason": reason,
        **snapshot_payload,
    }
    return snapshot_id


def promote_candidate(
    state_dir: Path,
    candidate_id: str,
    *,
    approved_by: str,
    reason: str,
    confirmed_human_approval: bool,
    replace_rule_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    candidate_id = _require_id(candidate_id, "cand", "candidate_id")
    approved_by = _require_text(
        approved_by, "approved_by", maximum=128, single_line=True
    )
    if not confirmed_human_approval:
        raise EvolutionError("晋级必须显式提供 --confirm-human-approval。")
    reason = _require_text(reason, "reason", minimum=8, maximum=600, single_line=True)
    if replace_rule_id is not None:
        replace_rule_id = _require_id(replace_rule_id, "rule", "replace_rule_id")

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        candidate = state["candidates"].get(candidate_id)
        if candidate is None:
            raise EvolutionError(f"候选不存在：{candidate_id}。")
        if candidate["status"] != "VALIDATED":
            raise EvolutionError(f"只有 VALIDATED 候选可以晋级；当前为 {candidate['status']}。")
        if candidate["risk"] in {"HIGH", "PROHIBITED"}:
            raise EvolutionError("HIGH/PROHIBITED 候选只能用于审计，不能成为活动规则。")
        if candidate["formula_sensitive"] or candidate["legal_sensitive"]:
            raise EvolutionError("公式或法律敏感候选只能用于审计，不能自动迁移。")
        same_pattern = [
            rule
            for rule in state["active_rules"].values()
            if rule["pattern_key"] == candidate["pattern_key"]
        ]
        if same_pattern:
            existing = same_pattern[0]
            if replace_rule_id != existing["rule_id"]:
                raise EvolutionError(
                    f"同 pattern_key 已有活动规则 {existing['rule_id']}；修订时必须显式 --replace-rule-id。"
                )
            if candidate.get("supersedes_candidate_id") != existing["source_candidate_id"]:
                raise EvolutionError("修订候选必须通过 supersedes_candidate_id 指向被替换规则的候选。")
        elif replace_rule_id is not None:
            raise EvolutionError("--replace-rule-id 未指向同 pattern_key 的活动规则。")
        snapshot_id = _create_snapshot(state, f"晋级前：{candidate_id}")
        version = 1
        if same_pattern:
            old_rule = state["active_rules"].pop(replace_rule_id)  # type: ignore[arg-type]
            version = int(old_rule["version"]) + 1
            old_rule = {
                **old_rule,
                "status": "SUPERSEDED",
                "demoted_at": _utc_now(),
                "demotion_reason": f"由候选 {candidate_id} 替代",
            }
            state["demoted_rules"][old_rule["rule_id"]] = old_rule
            old_candidate = state["candidates"][old_rule["source_candidate_id"]]
            old_candidate["status"] = "SUPERSEDED"
        rule_id = "rule-" + candidate_id.split("-", 1)[1]
        rule = {
            "rule_id": rule_id,
            "status": "ACTIVE",
            "version": version,
            "source_candidate_id": candidate_id,
            "candidate_schema_version": candidate["schema_version"],
            "sample_regime": candidate.get("sample_regime", "LEGACY"),
            "pattern_key": candidate["pattern_key"],
            "category": candidate["category"],
            "abstract_rule": candidate["abstract_rule"],
            "applicability": candidate["applicability"],
            "limits": candidate["limits"],
            "risk": candidate["risk"],
            "transfer_contract": copy.deepcopy(candidate["transfer_contract"]),
            "supporting_observation_ids": list(candidate["supporting_observation_ids"]),
            "evaluation_ids": list(candidate["evaluation_ids"]),
            "promoted_by": approved_by,
            "promoted_at": _utc_now(),
            "promotion_reason": reason,
        }
        if "transfer_scope" in candidate:
            rule["transfer_scope"] = candidate["transfer_scope"]
            rule["target_domain_keys"] = list(candidate["target_domain_keys"])
            rule["target_route_keys"] = list(candidate["target_route_keys"])
        if "few_shot_abstraction" in candidate:
            rule["few_shot_abstraction"] = copy.deepcopy(
                candidate["few_shot_abstraction"]
            )
        state["active_rules"][rule_id] = rule
        candidate["status"] = "PROMOTED"
        candidate["rule_id"] = rule_id
        details = {
            "candidate_id": candidate_id,
            "rule_id": rule_id,
            "version": version,
            "snapshot_id": snapshot_id,
            "replaced_rule_id": replace_rule_id,
        }
        return details, details

    return _commit_mutation(
        state_dir,
        event="RULE_PROMOTED",
        actor=approved_by,
        operation=operation,
        dry_run=dry_run,
    )


def demote_rule(
    state_dir: Path,
    rule_id: str,
    *,
    actor: str,
    reason: str,
    evidence_id: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    rule_id = _require_id(rule_id, "rule", "rule_id")
    actor = _require_text(actor, "actor", maximum=128, single_line=True)
    reason = _require_text(reason, "reason", minimum=8, maximum=600, single_line=True)
    evidence_id = _require_reference(evidence_id, "evidence_id", maximum=160)

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        rule = state["active_rules"].get(rule_id)
        if rule is None:
            raise EvolutionError(f"活动规则不存在：{rule_id}。")
        snapshot_id = _create_snapshot(state, f"降级前：{rule_id}")
        rule = state["active_rules"].pop(rule_id)
        rule = {
            **rule,
            "status": "DEMOTED",
            "demoted_at": _utc_now(),
            "demoted_by": actor,
            "demotion_reason": reason,
            "demotion_evidence_id": evidence_id,
        }
        state["demoted_rules"][rule_id] = rule
        candidate = state["candidates"][rule["source_candidate_id"]]
        candidate["status"] = "DEMOTED"
        details = {"rule_id": rule_id, "snapshot_id": snapshot_id, "evidence_id": evidence_id}
        return details, details

    return _commit_mutation(
        state_dir,
        event="RULE_DEMOTED",
        actor=actor,
        operation=operation,
        dry_run=dry_run,
    )


def rollback_snapshot(
    state_dir: Path,
    snapshot_id: str,
    *,
    approved_by: str,
    reason: str,
    confirmed_human_approval: bool,
    dry_run: bool = False,
) -> dict[str, Any]:
    snapshot_id = _require_id(snapshot_id, "snap", "snapshot_id")
    approved_by = _require_text(
        approved_by, "approved_by", maximum=128, single_line=True
    )
    if not confirmed_human_approval:
        raise EvolutionError("回滚必须显式提供 --confirm-human-approval。")
    reason = _require_text(reason, "reason", minimum=8, maximum=600, single_line=True)

    def operation(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        target = state["snapshots"].get(snapshot_id)
        if target is None:
            raise EvolutionError(f"快照不存在：{snapshot_id}。")
        safety_snapshot_id = _create_snapshot(state, f"回滚前：{snapshot_id}")
        state["active_rules"] = copy.deepcopy(target["active_rules"])
        state["demoted_rules"] = copy.deepcopy(target["demoted_rules"])
        saved_candidate_states = target["candidate_states"]
        for candidate_id, candidate in state["candidates"].items():
            saved = saved_candidate_states.get(candidate_id)
            if saved is not None:
                candidate["status"] = saved["status"]
                if saved.get("rule_id") is None:
                    candidate.pop("rule_id", None)
                else:
                    candidate["rule_id"] = saved["rule_id"]
            elif candidate["status"] in {"PROMOTED", "DEMOTED", "SUPERSEDED"}:
                candidate["status"] = "VALIDATED"
                candidate.pop("rule_id", None)
        details = {
            "restored_snapshot_id": snapshot_id,
            "safety_snapshot_id": safety_snapshot_id,
            "reason": reason,
        }
        return details, details

    return _commit_mutation(
        state_dir,
        event="REGISTRY_ROLLED_BACK",
        actor=approved_by,
        operation=operation,
        dry_run=dry_run,
    )


def verify_store(state_dir: Path) -> dict[str, Any]:
    state = _load_state(state_dir)
    return {
        "ok": True,
        "state_file": str(state_dir / STATE_FILENAME),
        "revision": state["revision"],
        "audit_entries": len(state["audit"]),
        "state_digest": _state_digest(state),
    }


def store_status(state_dir: Path) -> dict[str, Any]:
    state = _load_state(state_dir)
    status_counts: dict[str, int] = {}
    for candidate in state["candidates"].values():
        status = candidate["status"]
        status_counts[status] = status_counts.get(status, 0) + 1
    return {
        "ok": True,
        "policy_version": state["policy_version"],
        "revision": state["revision"],
        "counts": {
            "observations": len(state["observations"]),
            "candidates": len(state["candidates"]),
            "evaluations": len(state["evaluations"]),
            "active_rules": len(state["active_rules"]),
            "demoted_rules": len(state["demoted_rules"]),
            "snapshots": len(state["snapshots"]),
        },
        "candidate_statuses": dict(sorted(status_counts.items())),
        "active_rule_ids": sorted(state["active_rules"]),
        "latest_audit": {
            key: state["audit"][-1][key]
            for key in ("seq", "timestamp", "event", "actor", "entry_hash")
        },
    }


def draft_observations_from_ledger(ledger_path: Path) -> dict[str, Any]:
    """把已通过原学习门禁的 finding 转为仍需语义复核的观察草稿。"""
    if ledger_path.stat().st_size > MAX_INPUT_BYTES:
        raise EvolutionError("说明书学习台账过大。")
    try:
        from specification_learning_check import load_json, validate_ledger
    except ImportError as exc:
        raise EvolutionError("无法导入 specification_learning_check.py。") from exc
    data = load_json(ledger_path)
    errors, warnings, counts = validate_ledger(data, ledger_path)
    if errors:
        raise EvolutionError("说明书学习台账未通过前置门禁：" + " | ".join(errors[:20]))
    samples = {item["sample_id"]: item for item in data.get("samples", [])}
    transfer_by_finding = {
        item.get("finding_id"): item for item in data.get("transfer_plan", []) if isinstance(item, dict)
    }
    ledger_sha256 = _sha256_file(ledger_path)
    drafts: list[dict[str, Any]] = []

    def without_sample_id(ref: dict[str, Any]) -> dict[str, Any]:
        locator = {
            "component": ref["component"],
            "page": ref["page"],
            "anchor": ref["anchor"],
        }
        if ref.get("figure") is not None:
            locator["figure"] = ref["figure"]
        return locator

    def observation_domain_profile(sample: dict[str, Any]) -> dict[str, Any] | None:
        profile = sample.get("domain_profile")
        if not isinstance(profile, dict):
            return None
        return {
            "domains": [
                {
                    "domain_key": domain["domain_key"],
                    "role": domain["role"],
                    "route_key": domain["route_key"],
                    "evidence_refs": [without_sample_id(ref) for ref in domain["evidence_refs"]],
                }
                for domain in profile["domains"]
            ],
            "integration_links": [
                {
                    "from_domain": link["from_domain"],
                    "to_domain": link["to_domain"],
                    "relation_key": link["relation_key"],
                    "evidence_refs": [without_sample_id(ref) for ref in link["evidence_refs"]],
                }
                for link in profile["integration_links"]
            ],
        }

    for finding in data.get("learning_findings", []):
        finding_id = finding["finding_id"]
        grouped_refs: dict[str, list[dict[str, Any]]] = {}
        for ref in finding.get("source_refs", []):
            grouped_refs.setdefault(ref["sample_id"], []).append(ref)
        for sample_id, refs in grouped_refs.items():
            sample = samples[sample_id]
            component_hashes = {
                component: sample["components"][component]["sha256"]
                for component in sorted(COMPONENTS)
            }
            normalized_refs = [without_sample_id(ref) for ref in refs]
            transfer = transfer_by_finding.get(finding_id, {})
            draft = {
                    "schema_version": SCHEMA_VERSION,
                    "category": finding["category"],
                    "pattern_key": None,
                    "abstract_action": finding["writing_action"],
                    "applicability": transfer.get(
                        "action", "仅在当前案件材料支持相同技术关系时适用。"
                    ),
                    "limits": finding["limits"],
                    "outcome": "PASS",
                    "risk": None,
                    "formula_sensitive": None,
                    "legal_sensitive": None,
                    "contains_raw_material": False,
                    "source": {
                        "case_id": data["case_id"],
                        "ledger_sha256": ledger_sha256,
                        "sample_id": sample_id,
                        "family_id": sample.get("family_id"),
                        "publication_number": sample.get("publication_number"),
                        "components_sha256": component_hashes,
                        "document_sha256": _document_digest(component_hashes),
                        "source_refs": normalized_refs,
                    },
                    "failure_attribution": {
                        "layer": "LEARNING",
                        "summary": f"由已通过说明书学习门禁的 finding {finding_id} 生成；尚待进化层语义复核。",
                        "correctable": False,
                    },
                    "review_required": [
                        "为 pattern_key 设定跨案件稳定键",
                        "确认 risk",
                        "确认 formula_sensitive",
                        "确认 legal_sensitive",
                        "确认 transfer_scope 及目标领域/路线与来源证据一致",
                        "检查 abstract_action 未携带他案技术事实或独特措辞",
                    ],
                }
            domain_profile = observation_domain_profile(sample)
            if domain_profile is not None:
                draft["domain_profile"] = domain_profile
            drafts.append(draft)
    return {
        "ok": True,
        "record_ready": False,
        "ledger": str(ledger_path),
        "ledger_sha256": ledger_sha256,
        "preflight": {"warnings": warnings, "counts": counts},
        "draft_count": len(drafts),
        "drafts": drafts,
    }


def _few_shot_template(supporting_observation_ids: list[str]) -> dict[str, Any]:
    """Return a complete, editable structural-induction scaffold."""
    epistemic_level = (
        "FEW_SHOT_HYPOTHESIS"
        if len(supporting_observation_ids) <= 5
        else "MULTI_SAMPLE_HYPOTHESIS"
    )
    node_keys = ("problem", "means", "effect")
    edge_keys = ("problem-requires-means", "means-produces-effect")
    return {
        "epistemic_level": epistemic_level,
        "structural_prototype": {
            "nodes": [
                {"node_key": "problem", "role": "待解决的技术问题及其形成机制"},
                {"node_key": "means", "role": "解决该问题所必需的技术手段"},
                {"node_key": "effect", "role": "由该技术手段直接产生的技术效果"},
            ],
            "edges": [
                {
                    "edge_key": "problem-requires-means",
                    "from_node": "problem",
                    "relation": "requires",
                    "to_node": "means",
                },
                {
                    "edge_key": "means-produces-effect",
                    "from_node": "means",
                    "relation": "produces",
                    "to_node": "effect",
                },
            ],
        },
        "sample_mappings": [
            {
                "observation_id": observation_id,
                "node_bindings": [
                    {
                        "node_key": node_key,
                        "evidence_refs": [
                            f"review/{observation_id}/node-{node_key}.json"
                        ],
                    }
                    for node_key in node_keys
                ],
                "edge_bindings": [
                    {
                        "edge_key": edge_key,
                        "evidence_refs": [
                            f"review/{observation_id}/edge-{edge_key}.json"
                        ],
                    }
                    for edge_key in edge_keys
                ],
            }
            for observation_id in supporting_observation_ids
        ],
        "invariants": [
            {
                "invariant_key": "problem-means-effect-chain",
                "statement": "每个样本均以技术问题约束必要技术手段，并由该手段导出可核验的直接技术效果。",
                "supporting_observation_ids": list(supporting_observation_ids),
            }
        ],
        "variable_slots": [
            {
                "slot_key": "current-case-problem",
                "description": "从当前案件材料提取并核验的技术问题与形成机制。",
                "source_policy": "CURRENT_CASE_ONLY",
                "required": True,
            },
            {
                "slot_key": "current-case-means",
                "description": "从当前案件材料提取并核验的必要技术手段及其相互关系。",
                "source_policy": "CURRENT_CASE_ONLY",
                "required": True,
            },
            {
                "slot_key": "current-case-effect",
                "description": "由当前案件证据支持并能从技术手段导出的直接技术效果。",
                "source_policy": "CURRENT_CASE_ONLY",
                "required": True,
            },
        ],
        "rival_hypotheses": [
            {
                "hypothesis": "样本仅因共享领域术语而表面相似，并不存在稳定的关系骨架。",
                "rejection_basis": "用词汇诱饵替换技术对象后，关系映射不得仍被判定为成立。",
            },
            {
                "hypothesis": "样本只共享段落顺序，节点之间不存在可迁移的因果方向。",
                "rejection_basis": "置换问题、手段与效果的关系方向后，结构检查必须拒绝该映射。",
            },
        ],
        "derivation_checks": [
            {
                "check_type": "LEAVE_ONE_OUT",
                "train_observation_ids": [
                    item
                    for item in supporting_observation_ids
                    if item != observation_id
                ],
                "test_observation_id": observation_id,
                "result": "PASS",
                "evidence_refs": [
                    f"review/{observation_id}/leave-one-out.json"
                ],
            }
            for observation_id in supporting_observation_ids
        ],
        "falsification_tests": [
            {
                "test_type": test_type,
                "result": "PASS",
                "expected_decision": decision,
                "evidence_refs": [
                    f"review/falsification/{test_type.lower().replace('_', '-')}.json"
                ],
            }
            for test_type, decision in FALSIFICATION_EXPECTATIONS.items()
        ],
    }


def _template(kind: str) -> dict[str, Any]:
    hashes = {
        "DESCRIPTION": "a" * 64,
        "DESCRIPTION_DRAWINGS": "b" * 64,
    }
    if kind == "observation":
        return {
            "schema_version": 1,
            "category": "LOGIC",
            "pattern_key": "logic.problem-means-effect",
            "abstract_action": "将技术问题、必要技术手段及其直接技术效果按因果顺序组织，并逐项绑定当前案件证据。",
            "applicability": "当前案件材料能够分别支持问题机制、必要手段和直接效果时适用。",
            "limits": "不得迁移样本的技术事实、数值、公式、法律结论或独特措辞。",
            "outcome": "PASS",
            "risk": "MEDIUM",
            "formula_sensitive": False,
            "legal_sensitive": False,
            "contains_raw_material": False,
            "source": {
                "case_id": "case-001",
                "ledger_sha256": "c" * 64,
                "sample_id": "S1",
                "family_id": "family-001",
                "publication_number": "CN123456789A",
                "components_sha256": hashes,
                "document_sha256": _document_digest(hashes),
                "source_refs": [
                    {"component": "DESCRIPTION", "page": 3, "anchor": "发明内容第2段"}
                ],
            },
            "domain_profile": {
                "domains": [
                    {
                        "domain_key": "communications.signal-processing",
                        "role": "PRIMARY",
                        "route_key": "model-assisted-channel-estimation",
                        "evidence_refs": [
                            {"component": "DESCRIPTION", "page": 3, "anchor": "发明内容第2段"}
                        ],
                    },
                    {
                        "domain_key": "artificial-intelligence.deep-learning",
                        "role": "ENABLING",
                        "route_key": "supervised-end-to-end",
                        "evidence_refs": [
                            {"component": "DESCRIPTION", "page": 3, "anchor": "发明内容第2段"}
                        ],
                    },
                ],
                "integration_links": [
                    {
                        "from_domain": "artificial-intelligence.deep-learning",
                        "to_domain": "communications.signal-processing",
                        "relation_key": "model-assisted-channel-estimation",
                        "evidence_refs": [
                            {"component": "DESCRIPTION", "page": 3, "anchor": "发明内容第2段"}
                        ],
                    }
                ],
            },
            "failure_attribution": {
                "layer": "LEARNING",
                "summary": "该观察已完成逐页证据回查和反事实复核。",
                "correctable": False,
            },
        }
    if kind == "candidate":
        supporting_observation_ids = [
            "obs-" + "1" * 24,
            "obs-" + "2" * 24,
        ]
        return {
            "schema_version": CURRENT_CANDIDATE_SCHEMA_VERSION,
            "pattern_key": "logic.problem-means-effect",
            "category": "LOGIC",
            "abstract_rule": "将问题机制、必要手段、直接效果组成可逆检查的因果链；每个节点只使用当前案件证据。",
            "applicability": "至少两个独立中国专利族支持同一组织动作，且当前案件材料具备对应关系时适用。",
            "limits": "不迁移样本事实、参数、公式、法律结论或独特措辞；证据不足时退回案件级观察。",
            "risk": "MEDIUM",
            "formula_sensitive": False,
            "legal_sensitive": False,
            "supporting_observation_ids": supporting_observation_ids,
            "support_rationales": [
                {"observation_id": "obs-" + "1" * 24, "rationale": "第一独立专利族支持该组织动作。"},
                {"observation_id": "obs-" + "2" * 24, "rationale": "第二独立专利族支持同一组织动作。"},
            ],
            "success_criteria": ["留出案件的逻辑链完整度提高且无指标回退。"],
            "known_failure_modes": ["把技术效果写成无当前案件证据的泛化结论。"],
            "transfer_contract": {key: True for key in sorted(TRANSFER_CONTRACT_KEYS)},
            "transfer_scope": "COMPOSITE_DOMAIN",
            "target_domain_keys": [
                "artificial-intelligence.deep-learning",
                "communications.signal-processing",
            ],
            "target_route_keys": [],
            "few_shot_abstraction": _few_shot_template(
                supporting_observation_ids
            ),
        }
    if kind == "evaluation":
        baseline = {
            "source_binding_completeness": 0.70,
            "logic_chain_completeness": 0.70,
            "drawing_text_consistency": 0.80,
            "unsupported_assertion_rate": 0.10,
            "formula_false_pass_rate": 0.00,
            "phrase_overlap_risk": 0.10,
            "user_correction_rate": 0.20,
        }
        candidate = dict(baseline)
        candidate["logic_chain_completeness"] = 0.75
        return {
            "schema_version": 1,
            "split": "HELD_OUT",
            "case_id": "held-out-case-001",
            "family_id": "held-out-family-001",
            "publication_number": "CN987654321A",
            "document_sha256": "d" * 64,
            "baseline_metrics": baseline,
            "candidate_metrics": candidate,
            "guardrails": {key: True for key in sorted(GUARDRAILS)},
            "notes": "由相同材料分别按基线和候选规则完成盲评。",
            "evidence_refs": ["review/held-out-case-001.json"],
        }
    raise EvolutionError(f"未知模板类型：{kind}。")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="专利说明书写作经验的受控进化、评估、晋级、降级与回滚。"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="初始化私有进化状态库。")
    init.add_argument("--state-dir", type=Path, required=True)
    init.add_argument("--owner", required=True)
    init.add_argument("--dry-run", action="store_true")

    record = subparsers.add_parser("record", help="记录一条已复核、脱敏的案件观察。")
    record.add_argument("--state-dir", type=Path, required=True)
    record.add_argument("--input", type=Path, required=True)
    record.add_argument("--reviewed-by", required=True)
    record.add_argument("--dry-run", action="store_true")

    propose = subparsers.add_parser("propose", help="由至少两个独立样本提出候选规则。")
    propose.add_argument("--state-dir", type=Path, required=True)
    propose.add_argument("--input", type=Path, required=True)
    propose.add_argument("--proposed-by", required=True)
    propose.add_argument("--dry-run", action="store_true")

    evaluate = subparsers.add_parser("evaluate", help="记录留出或对抗评估。")
    evaluate.add_argument("--state-dir", type=Path, required=True)
    evaluate.add_argument("--candidate-id", required=True)
    evaluate.add_argument("--input", type=Path, required=True)
    evaluate.add_argument("--reviewed-by", required=True)
    evaluate.add_argument("--dry-run", action="store_true")

    promote = subparsers.add_parser("promote", help="人工批准已验证候选为活动规则。")
    promote.add_argument("--state-dir", type=Path, required=True)
    promote.add_argument("--candidate-id", required=True)
    promote.add_argument("--approved-by", required=True)
    promote.add_argument("--reason", required=True)
    promote.add_argument("--replace-rule-id")
    promote.add_argument("--confirm-human-approval", action="store_true")
    promote.add_argument("--dry-run", action="store_true")

    demote = subparsers.add_parser("demote", help="发现反例后立即停用活动规则。")
    demote.add_argument("--state-dir", type=Path, required=True)
    demote.add_argument("--rule-id", required=True)
    demote.add_argument("--by", required=True)
    demote.add_argument("--reason", required=True)
    demote.add_argument("--evidence-id", required=True)
    demote.add_argument("--dry-run", action="store_true")

    rollback = subparsers.add_parser("rollback", help="人工批准后恢复某个规则注册表快照。")
    rollback.add_argument("--state-dir", type=Path, required=True)
    rollback.add_argument("--snapshot-id", required=True)
    rollback.add_argument("--approved-by", required=True)
    rollback.add_argument("--reason", required=True)
    rollback.add_argument("--confirm-human-approval", action="store_true")
    rollback.add_argument("--dry-run", action="store_true")

    status = subparsers.add_parser("status", help="查看脱敏状态摘要。")
    status.add_argument("--state-dir", type=Path, required=True)

    verify = subparsers.add_parser("verify", help="校验状态摘要和审计哈希链。")
    verify.add_argument("--state-dir", type=Path, required=True)

    draft = subparsers.add_parser(
        "draft-observations", help="从已通过门禁的说明书学习台账生成待审观察草稿。"
    )
    draft.add_argument("--ledger", type=Path, required=True)

    template = subparsers.add_parser("template", help="打印 observation/candidate/evaluation 模板。")
    template.add_argument("--kind", choices=("observation", "candidate", "evaluation"), required=True)
    return parser


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "init":
        return initialize_store(args.state_dir, args.owner, dry_run=args.dry_run)
    if args.command == "record":
        return record_observation(
            args.state_dir,
            _read_json(args.input),
            reviewed_by=args.reviewed_by,
            dry_run=args.dry_run,
        )
    if args.command == "propose":
        return propose_candidate(
            args.state_dir,
            _read_json(args.input),
            proposed_by=args.proposed_by,
            dry_run=args.dry_run,
        )
    if args.command == "evaluate":
        return evaluate_candidate(
            args.state_dir,
            args.candidate_id,
            _read_json(args.input),
            reviewed_by=args.reviewed_by,
            dry_run=args.dry_run,
        )
    if args.command == "promote":
        return promote_candidate(
            args.state_dir,
            args.candidate_id,
            approved_by=args.approved_by,
            reason=args.reason,
            confirmed_human_approval=args.confirm_human_approval,
            replace_rule_id=args.replace_rule_id,
            dry_run=args.dry_run,
        )
    if args.command == "demote":
        return demote_rule(
            args.state_dir,
            args.rule_id,
            actor=args.by,
            reason=args.reason,
            evidence_id=args.evidence_id,
            dry_run=args.dry_run,
        )
    if args.command == "rollback":
        return rollback_snapshot(
            args.state_dir,
            args.snapshot_id,
            approved_by=args.approved_by,
            reason=args.reason,
            confirmed_human_approval=args.confirm_human_approval,
            dry_run=args.dry_run,
        )
    if args.command == "status":
        return store_status(args.state_dir)
    if args.command == "verify":
        return verify_store(args.state_dir)
    if args.command == "draft-observations":
        return draft_observations_from_ledger(args.ledger)
    if args.command == "template":
        return _template(args.kind)
    raise EvolutionError(f"未知命令：{args.command}。")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        result = _dispatch(args)
    except (EvolutionError, IntegrityError, OSError, KeyError, TypeError) as exc:
        print(
            json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
