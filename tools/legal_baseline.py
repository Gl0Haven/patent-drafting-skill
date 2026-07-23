#!/usr/bin/env python3
"""Validate and refresh the Chinese invention-patent legal baseline.

The tool only reads public CNIPA pages, one URL at a time, without login,
cookies, CAPTCHA handling, retries, or protection bypass.  It records hashes
and response metadata, never page contents.  A human current-law confirmation
is still required before a case can pass its legal-baseline gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1
SNAPSHOT_SCHEMA_VERSION = 1
REPORT_SCHEMA_VERSION = 1
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_DELAY_SECONDS = 0.8
SOURCE_STATUSES = {
    "EFFECTIVE",
    "NON_BINDING_GUIDANCE",
    "HISTORICAL_NOT_EFFECTIVE",
}
BLOCK_MARKERS = (
    "业务访问触发安全防护规则",
    "安全防护",
    "访问过于频繁",
    "captcha",
)
IDENTITY_RE = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._:@-]{2,127}$")


class LegalBaselineError(RuntimeError):
    """Legal baseline input is invalid or cannot be verified."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _without_hash(payload: dict[str, Any], field: str) -> dict[str, Any]:
    copy = dict(payload)
    copy.pop(field, None)
    return copy


def read_json(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            raise LegalBaselineError(f"JSON 超过 {MAX_JSON_BYTES} 字节上限：{path}")
        value = json.loads(path.read_text(encoding="utf-8"))
    except LegalBaselineError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LegalBaselineError(f"无法读取 JSON：{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise LegalBaselineError("JSON 顶层必须为对象。")
    return value


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _parse_date(value: Any, field: str, *, allow_null: bool = False) -> date | None:
    if value is None and allow_null:
        return None
    if not isinstance(value, str):
        raise LegalBaselineError(f"{field} 必须为 YYYY-MM-DD。")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise LegalBaselineError(f"{field} 不是有效日期：{value}") from exc


def _parse_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise LegalBaselineError(f"{field} 必须为 ISO 8601 时间。")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LegalBaselineError(f"{field} 不是有效时间：{value}") from exc
    if parsed.tzinfo is None:
        raise LegalBaselineError(f"{field} 必须包含时区。")
    return parsed.astimezone(timezone.utc)


def _validate_https_url(url: Any, allowed_hosts: set[str]) -> str:
    if not isinstance(url, str):
        raise LegalBaselineError("来源 URL 必须为字符串。")
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise LegalBaselineError(f"来源必须是允许列表内的无凭据 HTTPS URL：{url}")
    return url


def validate_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    required_top = {
        "schema_version",
        "baseline_id",
        "jurisdiction",
        "document_type",
        "as_of",
        "status",
        "scope_note",
        "sources",
        "rules",
        "confirmation_policy",
    }
    unknown = set(payload) - required_top
    missing = required_top - set(payload)
    if unknown or missing:
        raise LegalBaselineError(
            f"基线顶层字段不匹配；缺少={sorted(missing)}，未知={sorted(unknown)}"
        )
    if payload["schema_version"] != SCHEMA_VERSION:
        raise LegalBaselineError("不支持的基线 schema_version。")
    if payload["jurisdiction"] != "CN":
        raise LegalBaselineError("本工具只接受 CN 法域基线。")
    as_of = _parse_date(payload["as_of"], "as_of")
    policy = payload["confirmation_policy"]
    if not isinstance(policy, dict):
        raise LegalBaselineError("confirmation_policy 必须为对象。")
    required_policy = {
        "required",
        "maximum_snapshot_age_days",
        "allowed_hosts",
        "human_identity_required",
        "automatic_legal_conclusion_forbidden",
        "historical_sources_cannot_support_current_rules",
    }
    if set(policy) != required_policy:
        raise LegalBaselineError("confirmation_policy 字段不完整或含未知字段。")
    if (
        policy["required"] is not True
        or policy["human_identity_required"] is not True
        or policy["automatic_legal_conclusion_forbidden"] is not True
        or policy["historical_sources_cannot_support_current_rules"] is not True
    ):
        raise LegalBaselineError("法律确认与非自动结论保护项不得关闭。")
    maximum_age = policy["maximum_snapshot_age_days"]
    if not isinstance(maximum_age, int) or not 1 <= maximum_age <= 90:
        raise LegalBaselineError("maximum_snapshot_age_days 必须在 1–90 之间。")
    hosts = policy["allowed_hosts"]
    if (
        not isinstance(hosts, list)
        or not hosts
        or any(not isinstance(item, str) or not item for item in hosts)
    ):
        raise LegalBaselineError("allowed_hosts 必须为非空字符串列表。")
    allowed_hosts = set(hosts)

    sources = payload["sources"]
    if not isinstance(sources, list) or not sources:
        raise LegalBaselineError("sources 必须为非空列表。")
    source_by_id: dict[str, dict[str, Any]] = {}
    required_source_fields = {
        "source_id",
        "title",
        "authority",
        "source_status",
        "effective_from",
        "url",
        "required_for_currentness",
    }
    for index, source in enumerate(sources):
        if not isinstance(source, dict) or set(source) != required_source_fields:
            raise LegalBaselineError(f"sources[{index}] 字段不匹配。")
        source_id = source["source_id"]
        if not isinstance(source_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9_]{2,95}", source_id
        ):
            raise LegalBaselineError(f"非法 source_id：{source_id!r}")
        if source_id in source_by_id:
            raise LegalBaselineError(f"重复 source_id：{source_id}")
        if source["source_status"] not in SOURCE_STATUSES:
            raise LegalBaselineError(f"未知 source_status：{source['source_status']}")
        effective = _parse_date(
            source["effective_from"],
            f"{source_id}.effective_from",
            allow_null=True,
        )
        if source["source_status"] == "HISTORICAL_NOT_EFFECTIVE":
            if effective is not None or source["required_for_currentness"] is not False:
                raise LegalBaselineError("历史未生效来源不得声明生效日期或当前性必需。")
        elif effective is None or effective > as_of:
            raise LegalBaselineError(f"{source_id} 的生效日期缺失或晚于 as_of。")
        if not isinstance(source["required_for_currentness"], bool):
            raise LegalBaselineError("required_for_currentness 必须为布尔值。")
        _validate_https_url(source["url"], allowed_hosts)
        source_by_id[source_id] = source

    statuses = {item["source_status"] for item in sources}
    if "EFFECTIVE" not in statuses or "NON_BINDING_GUIDANCE" not in statuses:
        raise LegalBaselineError("基线至少需要有效规范来源和非约束性指导来源。")

    rules = payload["rules"]
    if not isinstance(rules, list) or not rules:
        raise LegalBaselineError("rules 必须为非空列表。")
    rule_ids: set[str] = set()
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict) or set(rule) != {
            "rule_id",
            "principle",
            "legal_weight",
            "source_ids",
        }:
            raise LegalBaselineError(f"rules[{index}] 字段不匹配。")
        rule_id = rule["rule_id"]
        if not isinstance(rule_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9_]{2,95}", rule_id
        ):
            raise LegalBaselineError(f"非法 rule_id：{rule_id!r}")
        if rule_id in rule_ids:
            raise LegalBaselineError(f"重复 rule_id：{rule_id}")
        rule_ids.add(rule_id)
        if not isinstance(rule["principle"], str) or len(rule["principle"].strip()) < 10:
            raise LegalBaselineError(f"{rule_id} 的 principle 过短。")
        ids = rule["source_ids"]
        if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
            raise LegalBaselineError(f"{rule_id} 的 source_ids 必须为非空去重列表。")
        for source_id in ids:
            if source_id not in source_by_id:
                raise LegalBaselineError(f"{rule_id} 引用了未知来源 {source_id}。")
            if source_by_id[source_id]["source_status"] == "HISTORICAL_NOT_EFFECTIVE":
                raise LegalBaselineError(f"{rule_id} 不得引用历史未生效来源。")

    return {
        "status": "PASS",
        "baseline_id": payload["baseline_id"],
        "as_of": payload["as_of"],
        "source_count": len(sources),
        "rule_count": len(rules),
        "manifest_sha256": sha256_json(payload),
        "warnings": [
            "该结果只证明结构与来源状态声明通过校验，不替代案件级现行法律确认。"
        ],
    }


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that leave the exact HTTPS host allowlist."""

    def __init__(self, allowed_hosts: set[str]):
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        _validate_https_url(newurl, self.allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_source(
    source: dict[str, Any],
    *,
    allowed_hosts: set[str],
    timeout_seconds: float,
) -> dict[str, Any]:
    url = _validate_https_url(source["url"], allowed_hosts)
    opener = urllib.request.build_opener(SafeRedirectHandler(allowed_hosts))
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "patent-drafting-skill/1.0 legal-baseline-check "
                "(public-page metadata; no-auth; single-request)"
            ),
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.8,*/*;q=0.2",
        },
        method="GET",
    )
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            final_url = response.geturl()
            _validate_https_url(final_url, allowed_hosts)
            status_code = int(getattr(response, "status", 200))
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip()
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        return {
            "source_id": source["source_id"],
            "status": "FAIL",
            "error_type": type(exc).__name__,
            "error": str(exc)[:240],
        }
    if len(data) > MAX_RESPONSE_BYTES:
        return {
            "source_id": source["source_id"],
            "status": "FAIL",
            "error_type": "ResponseTooLarge",
            "error": f"响应超过 {MAX_RESPONSE_BYTES} 字节上限。",
        }
    preview = data[:200_000].decode("utf-8", errors="ignore").lower()
    marker = next((item for item in BLOCK_MARKERS if item.lower() in preview), None)
    if marker:
        return {
            "source_id": source["source_id"],
            "status": "FAIL",
            "error_type": "SafetyProtectionPage",
            "error": f"官方站点返回安全防护页面标记：{marker}",
        }
    if status_code != 200 or len(data) < 200:
        return {
            "source_id": source["source_id"],
            "status": "FAIL",
            "error_type": "UnexpectedResponse",
            "error": f"HTTP={status_code}, bytes={len(data)}",
        }
    return {
        "source_id": source["source_id"],
        "status": "PASS",
        "http_status": status_code,
        "final_url": final_url,
        "content_type": content_type,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def build_snapshot(
    manifest: dict[str, Any],
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
) -> dict[str, Any]:
    validation = validate_manifest(manifest)
    allowed_hosts = set(manifest["confirmation_policy"]["allowed_hosts"])
    results: list[dict[str, Any]] = []
    for index, source in enumerate(manifest["sources"]):
        if index and delay_seconds:
            time.sleep(delay_seconds)
        results.append(
            fetch_source(
                source,
                allowed_hosts=allowed_hosts,
                timeout_seconds=timeout_seconds,
            )
        )
    snapshot: dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "baseline_id": manifest["baseline_id"],
        "manifest_sha256": validation["manifest_sha256"],
        "fetched_at": utc_now(),
        "request_policy": {
            "sequential": True,
            "authenticated": False,
            "retry_count": 0,
            "protection_bypass": False,
            "delay_seconds": delay_seconds,
            "maximum_response_bytes": MAX_RESPONSE_BYTES,
        },
        "sources": results,
        "status": "PASS"
        if all(item["status"] == "PASS" for item in results)
        else "FAIL",
    }
    snapshot["snapshot_sha256"] = sha256_json(
        _without_hash(snapshot, "snapshot_sha256")
    )
    return snapshot


def verify_snapshot(
    manifest: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    max_age_days: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    validation = validate_manifest(manifest)
    if snapshot.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise LegalBaselineError("不支持的快照 schema_version。")
    expected_hash = sha256_json(_without_hash(snapshot, "snapshot_sha256"))
    if snapshot.get("snapshot_sha256") != expected_hash:
        raise LegalBaselineError("快照哈希不匹配，文件可能已被修改。")
    if snapshot.get("manifest_sha256") != validation["manifest_sha256"]:
        raise LegalBaselineError("快照绑定的基线清单已变化，必须重新刷新。")
    if snapshot.get("baseline_id") != manifest["baseline_id"]:
        raise LegalBaselineError("快照 baseline_id 不匹配。")
    if snapshot.get("status") != "PASS":
        raise LegalBaselineError("快照含失败来源，不能用于案件确认。")
    results = snapshot.get("sources")
    if not isinstance(results, list):
        raise LegalBaselineError("快照 sources 必须为列表。")
    expected_ids = [item["source_id"] for item in manifest["sources"]]
    actual_ids = [item.get("source_id") for item in results if isinstance(item, dict)]
    if actual_ids != expected_ids or any(item.get("status") != "PASS" for item in results):
        raise LegalBaselineError("快照来源顺序、集合或状态不匹配。")
    fetched_at = _parse_datetime(snapshot.get("fetched_at"), "fetched_at")
    current = now or datetime.now(timezone.utc)
    age_seconds = (current - fetched_at).total_seconds()
    if age_seconds < -300:
        raise LegalBaselineError("快照时间晚于当前时间。")
    allowed_age = (
        max_age_days
        if max_age_days is not None
        else manifest["confirmation_policy"]["maximum_snapshot_age_days"]
    )
    if not isinstance(allowed_age, int) or allowed_age < 1:
        raise LegalBaselineError("max_age_days 必须为正整数。")
    if age_seconds > allowed_age * 86400:
        raise LegalBaselineError(f"快照已超过 {allowed_age} 天，必须重新刷新。")
    return {
        "status": "PASS",
        "baseline_id": manifest["baseline_id"],
        "snapshot_sha256": expected_hash,
        "age_days": round(max(age_seconds, 0) / 86400, 3),
    }


def build_confirmation(
    manifest: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    confirmed_by: str,
    explicit_confirmation: bool,
) -> dict[str, Any]:
    if explicit_confirmation is not True:
        raise LegalBaselineError("必须显式传入 --confirm-current-law。")
    if not IDENTITY_RE.fullmatch(confirmed_by):
        raise LegalBaselineError(
            "confirmed_by 必须是 3–128 位可审计人员标识，不能留空或写自然语言。"
        )
    verified = verify_snapshot(manifest, snapshot)
    report: dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "status": "PASS",
        "baseline_id": manifest["baseline_id"],
        "baseline_as_of": manifest["as_of"],
        "manifest_sha256": sha256_json(manifest),
        "snapshot_sha256": verified["snapshot_sha256"],
        "confirmed_at": utc_now(),
        "confirmed_by": confirmed_by,
        "confirmation": "CURRENT_OFFICIAL_SOURCES_REVIEWED_FOR_CASE",
        "automatic_legal_conclusion": False,
        "legal_opinion": False,
        "warnings": [
            "该报告是案件流程门禁证据，不构成法律意见。",
            "提交前仍须由具备权限的专利代理师或申请人进行最终法律与格式复核。"
        ],
    }
    report["report_sha256"] = sha256_json(_without_hash(report, "report_sha256"))
    return report


def verify_confirmation(
    manifest: dict[str, Any],
    snapshot: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    verify_snapshot(manifest, snapshot)
    if report.get("schema_version") != REPORT_SCHEMA_VERSION:
        raise LegalBaselineError("不支持的确认报告 schema_version。")
    expected = sha256_json(_without_hash(report, "report_sha256"))
    if report.get("report_sha256") != expected:
        raise LegalBaselineError("确认报告哈希不匹配。")
    if (
        report.get("status") != "PASS"
        or report.get("manifest_sha256") != sha256_json(manifest)
        or report.get("snapshot_sha256") != snapshot["snapshot_sha256"]
        or report.get("automatic_legal_conclusion") is not False
        or report.get("legal_opinion") is not False
    ):
        raise LegalBaselineError("确认报告绑定关系或保护字段无效。")
    if not IDENTITY_RE.fullmatch(str(report.get("confirmed_by", ""))):
        raise LegalBaselineError("确认报告缺少有效 confirmed_by。")
    return {
        "status": "PASS",
        "baseline_id": manifest["baseline_id"],
        "report_sha256": expected,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="中国发明专利法律基线：结构校验、合规刷新与人工确认"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="校验静态法律基线清单")
    validate.add_argument("--manifest", required=True)

    snapshot = sub.add_parser(
        "snapshot", help="逐一读取 CNIPA 公开页面并只保存哈希与响应元数据"
    )
    snapshot.add_argument("--manifest", required=True)
    snapshot.add_argument("--output", required=True)
    snapshot.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    snapshot.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS)

    verify = sub.add_parser("verify-snapshot", help="校验快照绑定、完整性和时效")
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--snapshot", required=True)
    verify.add_argument("--max-age-days", type=int, default=None)

    confirm = sub.add_parser("confirm", help="由人员明确确认现行来源后生成案件门禁报告")
    confirm.add_argument("--manifest", required=True)
    confirm.add_argument("--snapshot", required=True)
    confirm.add_argument("--output", required=True)
    confirm.add_argument("--confirmed-by", required=True)
    confirm.add_argument("--confirm-current-law", action="store_true")

    verify_report = sub.add_parser("verify-report", help="复核案件确认报告未被篡改")
    verify_report.add_argument("--manifest", required=True)
    verify_report.add_argument("--snapshot", required=True)
    verify_report.add_argument("--report", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        manifest = read_json(Path(args.manifest))
        if args.command == "validate":
            result = validate_manifest(manifest)
        elif args.command == "snapshot":
            if args.timeout <= 0 or not 0 <= args.delay <= 30:
                raise LegalBaselineError("timeout 必须为正数，delay 必须在 0–30 秒。")
            result = build_snapshot(
                manifest,
                timeout_seconds=args.timeout,
                delay_seconds=args.delay,
            )
            write_json(Path(args.output), result)
        elif args.command == "verify-snapshot":
            result = verify_snapshot(
                manifest,
                read_json(Path(args.snapshot)),
                max_age_days=args.max_age_days,
            )
        elif args.command == "confirm":
            result = build_confirmation(
                manifest,
                read_json(Path(args.snapshot)),
                confirmed_by=args.confirmed_by,
                explicit_confirmation=args.confirm_current_law,
            )
            write_json(Path(args.output), result)
        else:
            result = verify_confirmation(
                manifest,
                read_json(Path(args.snapshot)),
                read_json(Path(args.report)),
            )
    except LegalBaselineError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
