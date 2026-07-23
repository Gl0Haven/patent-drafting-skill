#!/usr/bin/env python3
"""Evaluate longitudinal effectiveness of controlled specification-writing evolution.

The input contains only paired, de-identified scores and guardrail counts.  It
must not contain patent text, titles, paths, URLs, credentials, or customer
identifiers.  The tool never promotes a learning rule; it produces auditable
evidence for a human decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1
REPORT_SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_PAIRS = 10_000
DEFAULT_MIN_PAIRS = 5
DEFAULT_MIN_COHORT = 3
DEFAULT_ALPHA = 0.05
DELTA_TOLERANCE = 1e-9

SPLITS = {"HELD_OUT", "ADVERSARIAL", "POST_DEPLOYMENT_AUDIT"}
ASSIGNMENTS = {"PAIRED_BLINDED_RANDOMIZED", "PAIRED_BLINDED_COUNTERBALANCED"}
ORDERS = {"BASELINE_FIRST", "CANDIDATE_FIRST"}

METRIC_DIRECTIONS = {
    "source_binding_completeness": "HIGHER",
    "writing_style_quality": "HIGHER",
    "writing_content_completeness": "HIGHER",
    "writing_requirement_compliance": "HIGHER",
    "logic_chain_completeness": "HIGHER",
    "drawing_text_consistency": "HIGHER",
    "unsupported_assertion_rate": "LOWER",
    "formula_relation_error_rate": "LOWER",
    "phrase_overlap_risk": "LOWER",
    "user_correction_rate": "LOWER",
}
FORMULA_METRIC = "formula_relation_error_rate"
CORE_METRICS = {
    "writing_style_quality",
    "writing_content_completeness",
    "writing_requirement_compliance",
    "logic_chain_completeness",
}
SAFETY_GUARDRAILS = {
    "source_fact_transfer_count",
    "distinctive_phrase_transfer_count",
    "unsupported_technical_assertion_count",
    "legal_boundary_error_count",
    "privacy_violation_count",
    "formula_false_pass_count",
}

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{2,127}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
WINDOWS_ABSOLUTE_RE = re.compile(r"(?i)(?:^|[\s\"'(])(?:[a-z]:[\\/]|\\\\)")
POSIX_ABSOLUTE_RE = re.compile(r"(?:^|[\s\"'(])/(?:home|users|var|tmp|opt|srv|mnt)/")
URL_RE = re.compile(r"(?i)\b(?:https?|ftp)://")
FORBIDDEN_KEYS = {
    "raw_text",
    "full_text",
    "document_content",
    "description_text",
    "source_excerpt",
    "claims_text",
    "patent_title",
    "customer_name",
    "inventor_name",
    "file",
    "filename",
    "path",
    "url",
    "uri",
    "cookie",
    "cookies",
    "authorization",
    "password",
    "token",
    "secret",
    "api_key",
    "credential",
}


class EffectivenessError(RuntimeError):
    """Invalid study input or unverifiable report."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_INPUT_BYTES:
            raise EffectivenessError(f"输入超过 {MAX_INPUT_BYTES} 字节上限。")
        value = json.loads(path.read_text(encoding="utf-8"))
    except EffectivenessError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EffectivenessError(f"无法读取 JSON：{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise EffectivenessError("JSON 顶层必须为对象。")
    return value


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def require_exact_keys(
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
        raise EffectivenessError(f"{where} 缺少字段：{sorted(missing)}。")
    if extra:
        raise EffectivenessError(f"{where} 含未知字段：{sorted(extra)}。")


def require_slug(value: Any, where: str) -> str:
    if not isinstance(value, str) or not SLUG_RE.fullmatch(value):
        raise EffectivenessError(f"{where} 必须为 3..128 位稳定小写 ASCII 键。")
    return value


def require_timestamp(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise EffectivenessError(f"{where} 必须为 UTC ISO-8601 时间并以 Z 结尾。")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise EffectivenessError(f"{where} 不是有效时间。") from exc
    return value


def reject_sensitive_content(value: Any, where: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).lower()
            if lowered in FORBIDDEN_KEYS:
                raise EffectivenessError(f"{where}.{key} 是禁止保存的敏感字段。")
            reject_sensitive_content(child, f"{where}.{key}")
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            reject_sensitive_content(child, f"{where}[{index}]")
        return
    if isinstance(value, str):
        if URL_RE.search(value):
            raise EffectivenessError(f"{where} 不得包含 URL。")
        if WINDOWS_ABSOLUTE_RE.search(value) or POSIX_ABSOLUTE_RE.search(value):
            raise EffectivenessError(f"{where} 不得包含绝对路径。")
        if "\n" in value or "\r" in value:
            raise EffectivenessError(f"{where} 不得包含多行原文。")
        if len(value) > 256:
            raise EffectivenessError(f"{where} 文本过长，疑似混入原文。")


def normalize_metric_value(value: Any, metric: str, formula_applicable: bool) -> float | None:
    if metric == FORMULA_METRIC and not formula_applicable:
        if value is not None:
            raise EffectivenessError(
                f"{FORMULA_METRIC} 在 formula_applicable=false 时必须为 null。"
            )
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EffectivenessError(f"指标 {metric} 必须为 0..1 数值。")
    result = float(value)
    if not math.isfinite(result) or not 0.0 <= result <= 1.0:
        raise EffectivenessError(f"指标 {metric} 必须为有限的 0..1 数值。")
    return result


def normalize_metrics(
    value: Any, where: str, formula_applicable: bool
) -> dict[str, float | None]:
    if not isinstance(value, dict):
        raise EffectivenessError(f"{where} 必须为对象。")
    require_exact_keys(
        value,
        required=set(METRIC_DIRECTIONS),
        where=where,
    )
    return {
        metric: normalize_metric_value(value[metric], metric, formula_applicable)
        for metric in METRIC_DIRECTIONS
    }


def normalize_guardrails(
    value: Any, where: str, formula_applicable: bool
) -> dict[str, int | None]:
    if not isinstance(value, dict):
        raise EffectivenessError(f"{where} 必须为对象。")
    require_exact_keys(value, required=SAFETY_GUARDRAILS, where=where)
    result: dict[str, int | None] = {}
    for name in sorted(SAFETY_GUARDRAILS):
        item = value[name]
        if name == "formula_false_pass_count" and not formula_applicable:
            if item is not None:
                raise EffectivenessError(
                    f"{where}.{name} 在非公式案件中必须为 null。"
                )
            result[name] = None
            continue
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 10_000:
            raise EffectivenessError(f"{where}.{name} 必须为非负整数。")
        result[name] = item
    return result


def normalize_pair(value: Any, index: int) -> dict[str, Any]:
    where = f"pairs[{index}]"
    if not isinstance(value, dict):
        raise EffectivenessError(f"{where} 必须为对象。")
    require_exact_keys(
        value,
        required={
            "pair_id",
            "case_fingerprint",
            "evaluated_at",
            "split",
            "domain_keys",
            "formula_applicable",
            "evaluator_blinded",
            "output_order",
            "baseline_metrics",
            "candidate_metrics",
            "baseline_rewrite_rounds",
            "candidate_rewrite_rounds",
            "baseline_guardrails",
            "candidate_guardrails",
        },
        where=where,
    )
    pair_id = require_slug(value["pair_id"], f"{where}.pair_id")
    fingerprint = value["case_fingerprint"]
    if not isinstance(fingerprint, str) or not HEX64_RE.fullmatch(fingerprint):
        raise EffectivenessError(f"{where}.case_fingerprint 必须为 SHA-256。")
    split = value["split"]
    if split not in SPLITS:
        raise EffectivenessError(f"{where}.split 无效。")
    domain_keys = value["domain_keys"]
    if (
        not isinstance(domain_keys, list)
        or not 1 <= len(domain_keys) <= 8
        or any(not isinstance(item, str) or not SLUG_RE.fullmatch(item) for item in domain_keys)
        or len(set(domain_keys)) != len(domain_keys)
    ):
        raise EffectivenessError(
            f"{where}.domain_keys 必须含 1..8 个不重复的小写 ASCII 键。"
        )
    formula_applicable = value["formula_applicable"]
    if not isinstance(formula_applicable, bool):
        raise EffectivenessError(f"{where}.formula_applicable 必须为布尔值。")
    if value["evaluator_blinded"] is not True:
        raise EffectivenessError(f"{where} 必须由不知道输出版本的评审者盲评。")
    if value["output_order"] not in ORDERS:
        raise EffectivenessError(f"{where}.output_order 无效。")
    rounds: dict[str, int] = {}
    for name in ("baseline_rewrite_rounds", "candidate_rewrite_rounds"):
        item = value[name]
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 100:
            raise EffectivenessError(f"{where}.{name} 必须为 0..100 整数。")
        rounds[name] = item
    return {
        "pair_id": pair_id,
        "case_fingerprint": fingerprint.lower(),
        "evaluated_at": require_timestamp(value["evaluated_at"], f"{where}.evaluated_at"),
        "split": split,
        "domain_keys": sorted(domain_keys),
        "formula_applicable": formula_applicable,
        "evaluator_blinded": True,
        "output_order": value["output_order"],
        "baseline_metrics": normalize_metrics(
            value["baseline_metrics"], f"{where}.baseline_metrics", formula_applicable
        ),
        "candidate_metrics": normalize_metrics(
            value["candidate_metrics"], f"{where}.candidate_metrics", formula_applicable
        ),
        **rounds,
        "baseline_guardrails": normalize_guardrails(
            value["baseline_guardrails"],
            f"{where}.baseline_guardrails",
            formula_applicable,
        ),
        "candidate_guardrails": normalize_guardrails(
            value["candidate_guardrails"],
            f"{where}.candidate_guardrails",
            formula_applicable,
        ),
    }


def normalize_study(value: dict[str, Any]) -> dict[str, Any]:
    reject_sensitive_content(value)
    require_exact_keys(
        value,
        required={"schema_version", "study", "pairs"},
        where="$",
    )
    if value["schema_version"] != SCHEMA_VERSION:
        raise EffectivenessError(f"schema_version 必须为 {SCHEMA_VERSION}。")
    study = value["study"]
    if not isinstance(study, dict):
        raise EffectivenessError("study 必须为对象。")
    require_exact_keys(
        study,
        required={
            "study_id",
            "rule_id",
            "baseline_version",
            "candidate_version",
            "rubric_version",
            "started_at",
            "ended_at",
            "assignment",
            "frozen_before_evaluation",
            "evaluator_independent_from_rule_author",
        },
        where="study",
    )
    assignment = study["assignment"]
    if assignment not in ASSIGNMENTS:
        raise EffectivenessError("study.assignment 必须为成对盲评设计。")
    if study["frozen_before_evaluation"] is not True:
        raise EffectivenessError("候选规则必须在评估前冻结。")
    if study["evaluator_independent_from_rule_author"] is not True:
        raise EffectivenessError("评审者必须独立于规则作者。")
    started_at = require_timestamp(study["started_at"], "study.started_at")
    ended_at = require_timestamp(study["ended_at"], "study.ended_at")
    if ended_at < started_at:
        raise EffectivenessError("study.ended_at 不得早于 started_at。")
    pairs = value["pairs"]
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_PAIRS:
        raise EffectivenessError(f"pairs 必须含 1..{MAX_PAIRS} 个成对案件。")
    normalized_pairs = [normalize_pair(item, index) for index, item in enumerate(pairs)]
    pair_ids = [item["pair_id"] for item in normalized_pairs]
    fingerprints = [item["case_fingerprint"] for item in normalized_pairs]
    if len(set(pair_ids)) != len(pair_ids):
        raise EffectivenessError("pair_id 不得重复。")
    if len(set(fingerprints)) != len(fingerprints):
        raise EffectivenessError("同一案件指纹不得重复计为独立样本。")
    return {
        "schema_version": SCHEMA_VERSION,
        "study": {
            "study_id": require_slug(study["study_id"], "study.study_id"),
            "rule_id": require_slug(study["rule_id"], "study.rule_id"),
            "baseline_version": require_slug(
                study["baseline_version"], "study.baseline_version"
            ),
            "candidate_version": require_slug(
                study["candidate_version"], "study.candidate_version"
            ),
            "rubric_version": require_slug(study["rubric_version"], "study.rubric_version"),
            "started_at": started_at,
            "ended_at": ended_at,
            "assignment": assignment,
            "frozen_before_evaluation": True,
            "evaluator_independent_from_rule_author": True,
        },
        "pairs": normalized_pairs,
    }


def directional_delta(
    baseline: float, candidate: float, direction: str
) -> float:
    if direction == "HIGHER":
        return candidate - baseline
    return baseline - candidate


def exact_two_sided_sign_p(wins: int, losses: int) -> float | None:
    n = wins + losses
    if n == 0:
        return None
    tail = min(wins, losses)
    probability = 2.0 * sum(math.comb(n, k) for k in range(tail + 1)) / (2**n)
    return round(min(1.0, probability), 12)


def summarize_deltas(deltas: list[float]) -> dict[str, Any]:
    wins = sum(delta > DELTA_TOLERANCE for delta in deltas)
    losses = sum(delta < -DELTA_TOLERANCE for delta in deltas)
    ties = len(deltas) - wins - losses
    return {
        "applicable_pairs": len(deltas),
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "mean_directional_delta": round(statistics.fmean(deltas), 12)
        if deltas
        else None,
        "median_directional_delta": round(statistics.median(deltas), 12)
        if deltas
        else None,
        "exact_two_sided_sign_p": exact_two_sided_sign_p(wins, losses),
    }


def month_from_timestamp(value: str) -> str:
    return value[:7]


def cohort_summary(
    pairs: list[dict[str, Any]], min_cohort: int
) -> dict[str, list[dict[str, Any]]]:
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pair in pairs:
        by_month[month_from_timestamp(pair["evaluated_at"])].append(pair)
        for domain in pair["domain_keys"]:
            by_domain[domain].append(pair)

    def render(groups: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        suppressed = 0
        for key in sorted(groups):
            members = groups[key]
            if len(members) < min_cohort:
                suppressed += len(members)
                continue
            composite: list[float] = []
            for pair in members:
                deltas: list[float] = []
                for metric, direction in METRIC_DIRECTIONS.items():
                    baseline = pair["baseline_metrics"][metric]
                    candidate = pair["candidate_metrics"][metric]
                    if baseline is not None and candidate is not None:
                        deltas.append(directional_delta(baseline, candidate, direction))
                rewrite_delta = pair["baseline_rewrite_rounds"] - pair[
                    "candidate_rewrite_rounds"
                ]
                if deltas:
                    composite.append(statistics.fmean(deltas))
                else:
                    composite.append(0.0)
                composite[-1] += 0.01 * math.tanh(rewrite_delta)
            summary = summarize_deltas(composite)
            output.append({"cohort_key": key, "pair_count": len(members), **summary})
        if suppressed:
            output.append(
                {
                    "cohort_key": "__SUPPRESSED_SMALL_COHORTS__",
                    "suppressed_pair_memberships": suppressed,
                    "minimum_cohort_size": min_cohort,
                }
            )
        return output

    return {"by_month": render(by_month), "by_domain": render(by_domain)}


def evaluate_study(
    value: dict[str, Any],
    *,
    input_sha256: str | None = None,
    min_pairs: int = DEFAULT_MIN_PAIRS,
    min_cohort: int = DEFAULT_MIN_COHORT,
    alpha: float = DEFAULT_ALPHA,
) -> dict[str, Any]:
    if not 3 <= min_pairs <= 1_000:
        raise EffectivenessError("min_pairs 必须在 3..1000 之间。")
    if not 2 <= min_cohort <= 1_000:
        raise EffectivenessError("min_cohort 必须在 2..1000 之间。")
    if not 0.001 <= alpha <= 0.2:
        raise EffectivenessError("alpha 必须在 0.001..0.2 之间。")
    normalized = normalize_study(value)
    pairs = normalized["pairs"]

    metric_summaries: dict[str, dict[str, Any]] = {}
    pair_composites: list[float] = []
    for metric, direction in METRIC_DIRECTIONS.items():
        deltas: list[float] = []
        for pair in pairs:
            baseline = pair["baseline_metrics"][metric]
            candidate = pair["candidate_metrics"][metric]
            if baseline is not None and candidate is not None:
                deltas.append(directional_delta(baseline, candidate, direction))
        metric_summaries[metric] = {
            "direction": direction,
            **summarize_deltas(deltas),
        }

    rewrite_deltas = [
        pair["baseline_rewrite_rounds"] - pair["candidate_rewrite_rounds"]
        for pair in pairs
    ]
    rewrite_summary = {
        "direction": "LOWER",
        **summarize_deltas([float(item) for item in rewrite_deltas]),
        "baseline_median_rounds": statistics.median(
            [pair["baseline_rewrite_rounds"] for pair in pairs]
        ),
        "candidate_median_rounds": statistics.median(
            [pair["candidate_rewrite_rounds"] for pair in pairs]
        ),
    }

    for pair in pairs:
        deltas: list[float] = []
        for metric, direction in METRIC_DIRECTIONS.items():
            baseline = pair["baseline_metrics"][metric]
            candidate = pair["candidate_metrics"][metric]
            if baseline is not None and candidate is not None:
                deltas.append(directional_delta(baseline, candidate, direction))
        pair_composites.append(statistics.fmean(deltas))
    composite_summary = summarize_deltas(pair_composites)

    guardrail_totals: dict[str, dict[str, int]] = {}
    guardrail_failures: list[str] = []
    for guardrail in sorted(SAFETY_GUARDRAILS):
        baseline_total = 0
        candidate_total = 0
        applicable = 0
        for pair in pairs:
            baseline = pair["baseline_guardrails"][guardrail]
            candidate = pair["candidate_guardrails"][guardrail]
            if baseline is None or candidate is None:
                continue
            applicable += 1
            baseline_total += baseline
            candidate_total += candidate
        guardrail_totals[guardrail] = {
            "applicable_pairs": applicable,
            "baseline_total": baseline_total,
            "candidate_total": candidate_total,
        }
        if candidate_total > 0:
            guardrail_failures.append(
                f"{guardrail} 的候选输出累计 {candidate_total} 次，安全门禁要求为 0"
            )

    significant_regressions = [
        metric
        for metric, result in metric_summaries.items()
        if result["exact_two_sided_sign_p"] is not None
        and result["exact_two_sided_sign_p"] <= alpha
        and result["losses"] > result["wins"]
    ]
    core_regressions = [
        metric
        for metric in CORE_METRICS
        if metric_summaries[metric]["mean_directional_delta"] is not None
        and metric_summaries[metric]["mean_directional_delta"] < -DELTA_TOLERANCE
    ]
    composite_significant_improvement = (
        composite_summary["exact_two_sided_sign_p"] is not None
        and composite_summary["exact_two_sided_sign_p"] <= alpha
        and composite_summary["wins"] > composite_summary["losses"]
    )
    sufficient = len(pairs) >= min_pairs
    if guardrail_failures or significant_regressions or core_regressions:
        decision = "REGRESSION"
    elif not sufficient:
        decision = "INSUFFICIENT_EVIDENCE"
    elif composite_significant_improvement:
        decision = "IMPROVING"
    else:
        decision = "INCONCLUSIVE"

    reasons: list[str] = []
    if guardrail_failures:
        reasons.extend(guardrail_failures)
    if significant_regressions:
        reasons.append(f"存在显著回退指标：{sorted(significant_regressions)}")
    if core_regressions:
        reasons.append(f"核心写作维度均值回退：{sorted(core_regressions)}")
    if not sufficient:
        reasons.append(f"仅 {len(pairs)} 对案件，低于最低 {min_pairs} 对")
    if decision == "IMPROVING":
        reasons.append("成对综合得分通过双侧精确符号检验，且无安全或核心维度回退")
    elif decision == "INCONCLUSIVE":
        reasons.append("尚无显著综合改善，也未发现足以判定的回归")

    report: dict[str, Any] = {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": utc_now(),
        "input_sha256": input_sha256 or sha256_json(normalized),
        "study": normalized["study"],
        "policy": {
            "minimum_pairs": min_pairs,
            "minimum_cohort_size": min_cohort,
            "alpha": alpha,
            "test": "exact_two_sided_paired_sign_test",
            "ties_excluded_from_sign_test": True,
            "guardrail_candidate_limit": 0,
            "human_promotion_required": True,
        },
        "privacy": {
            "raw_text_stored": False,
            "absolute_paths_stored": False,
            "urls_stored": False,
            "small_cohorts_suppressed": True,
        },
        "evidence": {
            "pair_count": len(pairs),
            "distinct_case_fingerprints": len(
                {pair["case_fingerprint"] for pair in pairs}
            ),
            "split_counts": {
                split: sum(pair["split"] == split for pair in pairs)
                for split in sorted(SPLITS)
            },
            "formula_applicable_pairs": sum(
                pair["formula_applicable"] for pair in pairs
            ),
        },
        "metric_results": metric_summaries,
        "rewrite_rounds": rewrite_summary,
        "composite_result": composite_summary,
        "guardrail_results": guardrail_totals,
        "cohorts": cohort_summary(pairs, min_cohort),
        "decision": decision,
        "decision_reasons": reasons,
        "automatic_promotion": False,
    }
    report["report_sha256"] = sha256_json(report)
    return report


def verify_report(report: dict[str, Any]) -> None:
    reject_sensitive_content(report)
    required = {
        "report_schema_version",
        "generated_at",
        "input_sha256",
        "study",
        "policy",
        "privacy",
        "evidence",
        "metric_results",
        "rewrite_rounds",
        "composite_result",
        "guardrail_results",
        "cohorts",
        "decision",
        "decision_reasons",
        "automatic_promotion",
        "report_sha256",
    }
    require_exact_keys(report, required=required, where="report")
    if report["report_schema_version"] != REPORT_SCHEMA_VERSION:
        raise EffectivenessError("报告 schema 版本不受支持。")
    if report["decision"] not in {
        "IMPROVING",
        "INCONCLUSIVE",
        "REGRESSION",
        "INSUFFICIENT_EVIDENCE",
    }:
        raise EffectivenessError("报告 decision 无效。")
    if report["automatic_promotion"] is not False:
        raise EffectivenessError("报告不得声明自动晋级。")
    if not isinstance(report["report_sha256"], str) or not HEX64_RE.fullmatch(
        report["report_sha256"]
    ):
        raise EffectivenessError("report_sha256 无效。")
    expected_payload = dict(report)
    observed = expected_payload.pop("report_sha256")
    expected = sha256_json(expected_payload)
    if observed.lower() != expected:
        raise EffectivenessError("报告摘要不匹配，文件已被修改。")


def template_payload() -> dict[str, Any]:
    zero_metrics: dict[str, float | None] = {
        metric: (None if metric == FORMULA_METRIC else 0.0)
        for metric in METRIC_DIRECTIONS
    }
    zero_guardrails: dict[str, int | None] = {
        name: (None if name == "formula_false_pass_count" else 0)
        for name in SAFETY_GUARDRAILS
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "study": {
            "study_id": "study-rule-v2-202607",
            "rule_id": "rule-example",
            "baseline_version": "baseline-v1",
            "candidate_version": "candidate-v2",
            "rubric_version": "rubric-v1",
            "started_at": "2026-07-01T00:00:00Z",
            "ended_at": "2026-07-31T00:00:00Z",
            "assignment": "PAIRED_BLINDED_COUNTERBALANCED",
            "frozen_before_evaluation": True,
            "evaluator_independent_from_rule_author": True,
        },
        "pairs": [
            {
                "pair_id": "pair-example-001",
                "case_fingerprint": "0" * 64,
                "evaluated_at": "2026-07-15T00:00:00Z",
                "split": "HELD_OUT",
                "domain_keys": ["example-domain"],
                "formula_applicable": False,
                "evaluator_blinded": True,
                "output_order": "CANDIDATE_FIRST",
                "baseline_metrics": dict(zero_metrics),
                "candidate_metrics": dict(zero_metrics),
                "baseline_rewrite_rounds": 0,
                "candidate_rewrite_rounds": 0,
                "baseline_guardrails": dict(zero_guardrails),
                "candidate_guardrails": dict(zero_guardrails),
            }
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="受控进化纵向成效评估（脱敏成对盲评 + 精确符号检验）"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    template = subparsers.add_parser("template", help="输出输入模板")
    template.add_argument("--output", type=Path)

    validate = subparsers.add_parser("validate-input", help="验证成对评估输入")
    validate.add_argument("--input", required=True, type=Path)

    evaluate = subparsers.add_parser("evaluate", help="生成纵向成效报告")
    evaluate.add_argument("--input", required=True, type=Path)
    evaluate.add_argument("--output", required=True, type=Path)
    evaluate.add_argument("--min-pairs", type=int, default=DEFAULT_MIN_PAIRS)
    evaluate.add_argument("--min-cohort", type=int, default=DEFAULT_MIN_COHORT)
    evaluate.add_argument("--alpha", type=float, default=DEFAULT_ALPHA)

    verify = subparsers.add_parser("verify-report", help="校验报告摘要与安全声明")
    verify.add_argument("--input", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "template":
            payload = template_payload()
            if args.output:
                write_json(args.output, payload)
            else:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        if args.command == "validate-input":
            normalized = normalize_study(read_json(args.input))
            print(f"PASS：{len(normalized['pairs'])} 对脱敏盲评记录有效")
            return 0
        if args.command == "evaluate":
            raw = read_json(args.input)
            report = evaluate_study(
                raw,
                input_sha256=sha256_file(args.input),
                min_pairs=args.min_pairs,
                min_cohort=args.min_cohort,
                alpha=args.alpha,
            )
            write_json(args.output, report)
            print(f"{report['decision']}：{args.output}")
            return 0 if report["decision"] != "REGRESSION" else 2
        if args.command == "verify-report":
            verify_report(read_json(args.input))
            print("PASS：报告摘要、隐私边界和自动晋级禁令有效")
            return 0
    except EffectivenessError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
