from __future__ import annotations

import copy
import unittest
from datetime import datetime, timedelta, timezone

from tools.legal_baseline import (
    LegalBaselineError,
    SafeRedirectHandler,
    build_confirmation,
    sha256_json,
    validate_manifest,
    verify_confirmation,
    verify_snapshot,
)


def manifest() -> dict:
    return {
        "schema_version": 1,
        "baseline_id": "cn-test-2026",
        "jurisdiction": "CN",
        "document_type": "invention_patent_application",
        "as_of": "2026-07-23",
        "status": "MACHINE_CURATED_REQUIRES_CASE_CONFIRMATION",
        "scope_note": "测试基线，不是法律意见，具体案件仍须人工核验。",
        "sources": [
            {
                "source_id": "effective_source",
                "title": "有效规范",
                "authority": "国家知识产权局",
                "source_status": "EFFECTIVE",
                "effective_from": "2026-01-01",
                "url": "https://www.cnipa.gov.cn/effective",
                "required_for_currentness": True,
            },
            {
                "source_id": "guidance_source",
                "title": "解释材料",
                "authority": "国家知识产权局",
                "source_status": "NON_BINDING_GUIDANCE",
                "effective_from": "2026-01-01",
                "url": "https://www.cnipa.gov.cn/guidance",
                "required_for_currentness": False,
            },
            {
                "source_id": "historical_source",
                "title": "历史征求意见稿",
                "authority": "国家知识产权局",
                "source_status": "HISTORICAL_NOT_EFFECTIVE",
                "effective_from": None,
                "url": "https://www.cnipa.gov.cn/history",
                "required_for_currentness": False,
            },
        ],
        "rules": [
            {
                "rule_id": "clear_and_complete",
                "principle": "说明书应当清楚完整，并由具体案件材料提供支持。",
                "legal_weight": "STATUTE",
                "source_ids": ["effective_source", "guidance_source"],
            }
        ],
        "confirmation_policy": {
            "required": True,
            "maximum_snapshot_age_days": 30,
            "allowed_hosts": ["www.cnipa.gov.cn"],
            "human_identity_required": True,
            "automatic_legal_conclusion_forbidden": True,
            "historical_sources_cannot_support_current_rules": True,
        },
    }


def snapshot(payload: dict, *, fetched_at: datetime | None = None) -> dict:
    validation = validate_manifest(payload)
    value = {
        "schema_version": 1,
        "baseline_id": payload["baseline_id"],
        "manifest_sha256": validation["manifest_sha256"],
        "fetched_at": (fetched_at or datetime.now(timezone.utc))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "request_policy": {
            "sequential": True,
            "authenticated": False,
            "retry_count": 0,
            "protection_bypass": False,
            "delay_seconds": 0.8,
            "maximum_response_bytes": 4 * 1024 * 1024,
        },
        "sources": [
            {
                "source_id": source["source_id"],
                "status": "PASS",
                "http_status": 200,
                "final_url": source["url"],
                "content_type": "text/html",
                "bytes": 1000,
                "sha256": f"{index + 1:064x}",
            }
            for index, source in enumerate(payload["sources"])
        ],
        "status": "PASS",
    }
    value["snapshot_sha256"] = sha256_json(value)
    return value


class LegalBaselineTests(unittest.TestCase):
    def test_manifest_passes(self) -> None:
        self.assertEqual(validate_manifest(manifest())["status"], "PASS")

    def test_historical_source_cannot_support_current_rule(self) -> None:
        payload = manifest()
        payload["rules"][0]["source_ids"].append("historical_source")
        with self.assertRaises(LegalBaselineError):
            validate_manifest(payload)

    def test_redirect_off_allowlist_is_rejected(self) -> None:
        handler = SafeRedirectHandler({"www.cnipa.gov.cn"})
        with self.assertRaises(LegalBaselineError):
            handler.redirect_request(
                None,
                None,
                302,
                "Moved",
                {},
                "https://example.com/redirect",
            )

    def test_stale_snapshot_is_rejected(self) -> None:
        payload = manifest()
        old = datetime.now(timezone.utc) - timedelta(days=31)
        with self.assertRaises(LegalBaselineError):
            verify_snapshot(payload, snapshot(payload, fetched_at=old))

    def test_confirmation_requires_explicit_flag(self) -> None:
        payload = manifest()
        with self.assertRaises(LegalBaselineError):
            build_confirmation(
                payload,
                snapshot(payload),
                confirmed_by="reviewer-001",
                explicit_confirmation=False,
            )

    def test_confirmation_is_bound_and_tamper_evident(self) -> None:
        payload = manifest()
        snap = snapshot(payload)
        report = build_confirmation(
            payload,
            snap,
            confirmed_by="reviewer-001",
            explicit_confirmation=True,
        )
        self.assertEqual(
            verify_confirmation(payload, snap, report)["status"],
            "PASS",
        )
        changed = copy.deepcopy(report)
        changed["legal_opinion"] = True
        with self.assertRaises(LegalBaselineError):
            verify_confirmation(payload, snap, changed)


if __name__ == "__main__":
    unittest.main()
