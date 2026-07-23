#!/usr/bin/env python3
"""Validate the per-direction Chinese patent candidate handoff ledger.

This gate checks the breadth and auditability of the candidate handoff.  It is
deliberately separate from full-text/legal-evidence validation: five candidates
per direction are a delivery floor, not proof that the search is saturated.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import re
import sys
from typing import Any
from urllib.parse import urlparse


MIN_DIRECTIONS = 3
MAX_DIRECTIONS = 8
MIN_CANDIDATES_PER_DIRECTION = 5
CN_PUBLICATION_RE = re.compile(r"^CN\d{7,12}[A-Z]\d?$")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
ALLOWED_LAYERS = {
    "COMPOSITE_DOMAIN",
    "SINGLE_DOMAIN",
    "ADJACENT_DOMAIN",
    "OTHER",
}
ALLOWED_STATUSES = {"HANDOFF_READY", "INSUFFICIENT_CANDIDATES"}
ALLOWED_EVIDENCE_LEVELS = {
    "METADATA_ONLY",
    "PARTIAL_TEXT",
    "FULLTEXT_VERIFIED",
}
ALLOWED_RELEVANCE = {"HIGH", "MEDIUM"}
ALLOWED_FAMILY_BASIS = {"DATABASE_FAMILY", "PRIORITY_CHAIN"}
ALLOWED_EXPANSION_TYPES = {
    "SYNONYM_OR_BROADER_TERM",
    "CLASSIFICATION",
    "CITATION_APPLICANT_OR_ADJACENT_ROUTE",
}
REQUIRED_DECLARATIONS = {
    "minimum_five_per_direction": True,
    "cn_only_counted": True,
    "family_deduplicated_within_direction": True,
    "no_relevance_padding": True,
    "raw_hits_distinguished_from_recommendations": True,
    "five_is_not_saturation_proof": True,
}
PLACEHOLDER_MARKERS = {
    "",
    "待填写",
    "待核实",
    "未知",
    "unknown",
    "todo",
    "tbd",
    "replace",
    "placeholder",
}


class CandidateSearchError(ValueError):
    """Raised when the candidate ledger does not satisfy the hard gate."""


TEMPLATE: dict[str, Any] = {
    "schema_version": 1,
    "case_id": "replace-with-case-id",
    "scope": "CN_PATENT_CANDIDATES",
    "search_date": "2026-07-23",
    "template_notice": (
        "Schema scaffold only. Remove template_notice and replace every example "
        "value with checked search evidence. Add 3-8 directions and at least five "
        "unique Chinese CN patent families to every direction."
    ),
    "directions": [
        {
            "direction_id": "D1",
            "name": "替换为可审计的检索方向",
            "layer": "COMPOSITE_DOMAIN",
            "status": "INSUFFICIENT_CANDIDATES",
            "rationale": "说明该方向对应本案哪组结构、功能、数据流或跨域耦合关系。",
            "queries": [
                {
                    "database": "CNIPA",
                    "query": "替换为真实查询式",
                    "raw_hit_count": 0,
                    "screened_count": 0,
                }
            ],
            "candidates": [],
            "shortage_evidence": {
                "reason": "模板尚未检索，不能通过门禁。",
                "expansion_attempts": [
                    {
                        "type": "SYNONYM_OR_BROADER_TERM",
                        "query": "替换为同义词或上位概念查询",
                        "result": "替换为真实结果",
                    },
                    {
                        "type": "CLASSIFICATION",
                        "query": "替换为 IPC/CPC 查询",
                        "result": "替换为真实结果",
                    },
                    {
                        "type": "CITATION_APPLICANT_OR_ADJACENT_ROUTE",
                        "query": "替换为引证链、申请人或相邻路线查询",
                        "result": "替换为真实结果",
                    },
                ],
            },
        }
    ],
    "declarations": dict(REQUIRED_DECLARATIONS),
}


def _is_meaningful(value: Any, *, minimum: int = 2) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if len(text) < minimum:
        return False
    lowered = text.casefold()
    return not any(marker and marker in lowered for marker in PLACEHOLDER_MARKERS)


def _valid_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.netloc)
        and parsed.username is None
        and parsed.password is None
    )


def _validate_search_date(value: Any, errors: list[str]) -> None:
    if not isinstance(value, str):
        errors.append("search_date must be YYYY-MM-DD")
        return
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append("search_date must be a valid YYYY-MM-DD date")


def _validate_queries(
    direction_label: str,
    queries: Any,
    errors: list[str],
) -> None:
    if not isinstance(queries, list) or not queries:
        errors.append(f"{direction_label}.queries must contain at least one query")
        return
    for query_index, query in enumerate(queries, start=1):
        label = f"{direction_label}.queries[{query_index}]"
        if not isinstance(query, dict):
            errors.append(f"{label} must be an object")
            continue
        if not _is_meaningful(query.get("database")):
            errors.append(f"{label}.database must identify the searched database")
        if not _is_meaningful(query.get("query"), minimum=4):
            errors.append(f"{label}.query must record the actual query")
        raw = query.get("raw_hit_count")
        screened = query.get("screened_count")
        if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
            errors.append(f"{label}.raw_hit_count must be a non-negative integer")
        if not isinstance(screened, int) or isinstance(screened, bool) or screened < 0:
            errors.append(f"{label}.screened_count must be a non-negative integer")
        if (
            isinstance(raw, int)
            and not isinstance(raw, bool)
            and isinstance(screened, int)
            and not isinstance(screened, bool)
            and screened > raw
        ):
            errors.append(
                f"{label}.screened_count cannot exceed raw_hit_count"
            )


def _validate_shortage(
    direction_label: str,
    shortage: Any,
    errors: list[str],
) -> None:
    if not isinstance(shortage, dict):
        errors.append(
            f"{direction_label}.shortage_evidence is required when fewer than "
            f"{MIN_CANDIDATES_PER_DIRECTION} candidates remain"
        )
        return
    if not _is_meaningful(shortage.get("reason"), minimum=10):
        errors.append(f"{direction_label}.shortage_evidence.reason is too vague")
    attempts = shortage.get("expansion_attempts")
    if not isinstance(attempts, list):
        errors.append(
            f"{direction_label}.shortage_evidence.expansion_attempts must be a list"
        )
        return
    found_types: set[str] = set()
    for attempt_index, attempt in enumerate(attempts, start=1):
        label = (
            f"{direction_label}.shortage_evidence."
            f"expansion_attempts[{attempt_index}]"
        )
        if not isinstance(attempt, dict):
            errors.append(f"{label} must be an object")
            continue
        attempt_type = attempt.get("type")
        if attempt_type not in ALLOWED_EXPANSION_TYPES:
            errors.append(
                f"{label}.type must be one of "
                f"{sorted(ALLOWED_EXPANSION_TYPES)}"
            )
        else:
            found_types.add(attempt_type)
        if not _is_meaningful(attempt.get("query"), minimum=4):
            errors.append(f"{label}.query must record the expansion query")
        if not _is_meaningful(attempt.get("result"), minimum=4):
            errors.append(f"{label}.result must record what the expansion found")
    missing = ALLOWED_EXPANSION_TYPES - found_types
    if missing:
        errors.append(
            f"{direction_label}.shortage_evidence must cover all three expansion "
            f"routes; missing {sorted(missing)}"
        )


def _validate_candidate(
    direction_label: str,
    candidate_index: int,
    candidate: Any,
    errors: list[str],
) -> tuple[str | None, str | None, bool]:
    label = f"{direction_label}.candidates[{candidate_index}]"
    if not isinstance(candidate, dict):
        errors.append(f"{label} must be an object")
        return None, None, False

    eligible = True
    publication = candidate.get("publication_number")
    if not isinstance(publication, str) or not CN_PUBLICATION_RE.fullmatch(
        publication
    ):
        errors.append(
            f"{label}.publication_number must be a canonical Chinese CN "
            "publication number"
        )
        publication_key = None
        eligible = False
    else:
        publication_key = publication

    family_id = candidate.get("family_id")
    if not _is_meaningful(family_id, minimum=4):
        errors.append(f"{label}.family_id must be a checked non-placeholder family key")
        family_key = None
        eligible = False
    else:
        family_key = str(family_id).strip().casefold()
    if candidate.get("family_basis") not in ALLOWED_FAMILY_BASIS:
        errors.append(
            f"{label}.family_basis must be DATABASE_FAMILY or PRIORITY_CHAIN"
        )
        eligible = False

    if candidate.get("language") != "zh-CN":
        errors.append(f"{label}.language must be zh-CN")
        eligible = False
    title = candidate.get("title")
    if not _is_meaningful(title, minimum=4) or not CJK_RE.search(str(title)):
        errors.append(f"{label}.title must be a checked Chinese patent title")
        eligible = False
    if not _is_meaningful(candidate.get("source_database")):
        errors.append(f"{label}.source_database is required")
        eligible = False
    if not _valid_url(candidate.get("source_url")):
        errors.append(f"{label}.source_url must be an http(s) record URL")
        eligible = False
    if candidate.get("evidence_level") not in ALLOWED_EVIDENCE_LEVELS:
        errors.append(
            f"{label}.evidence_level must be one of "
            f"{sorted(ALLOWED_EVIDENCE_LEVELS)}"
        )
        eligible = False
    if candidate.get("relevance") not in ALLOWED_RELEVANCE:
        errors.append(
            f"{label}.relevance must be HIGH or MEDIUM; LOW candidates cannot pad "
            "the five-item minimum"
        )
        eligible = False

    features = candidate.get("matched_features")
    if not isinstance(features, list) or not features:
        errors.append(f"{label}.matched_features must contain checked matching features")
        eligible = False
    elif any(not _is_meaningful(item, minimum=4) for item in features):
        errors.append(f"{label}.matched_features contains a vague or placeholder item")
        eligible = False
    if not _is_meaningful(candidate.get("recommendation_reason"), minimum=12):
        errors.append(f"{label}.recommendation_reason must explain the technical match")
        eligible = False
    if candidate.get("download_priority") not in {"P1", "P2", "P3"}:
        errors.append(f"{label}.download_priority must be P1, P2, or P3")
        eligible = False

    rank = candidate.get("rank")
    if not isinstance(rank, int) or isinstance(rank, bool) or rank < 1:
        errors.append(f"{label}.rank must be a positive integer")
        eligible = False
    return publication_key, family_key, eligible


def validate_candidate_ledger(
    data: Any,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """Return validation errors, warnings, and derived counts."""

    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {
        "direction_count": 0,
        "recommended_candidate_count": 0,
        "global_unique_publication_count": 0,
        "global_unique_family_count": 0,
    }
    if not isinstance(data, dict):
        return ["ledger root must be an object"], warnings, summary
    if data.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if not _is_meaningful(data.get("case_id"), minimum=3):
        errors.append("case_id must be a non-placeholder identifier")
    if data.get("scope") != "CN_PATENT_CANDIDATES":
        errors.append("scope must be CN_PATENT_CANDIDATES")
    _validate_search_date(data.get("search_date"), errors)
    if "template_notice" in data:
        errors.append("template_notice must be removed after replacing scaffold values")

    declarations = data.get("declarations")
    if not isinstance(declarations, dict):
        errors.append("declarations is required")
    else:
        for key, expected in REQUIRED_DECLARATIONS.items():
            if declarations.get(key) is not expected:
                errors.append(f"declarations.{key} must be true")

    directions = data.get("directions")
    if not isinstance(directions, list):
        errors.append("directions must be a list")
        return errors, warnings, summary
    summary["direction_count"] = len(directions)
    if not MIN_DIRECTIONS <= len(directions) <= MAX_DIRECTIONS:
        errors.append(
            f"directions must contain {MIN_DIRECTIONS}-{MAX_DIRECTIONS} declared "
            "search directions"
        )

    direction_ids: set[str] = set()
    global_publications: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    global_families: dict[str, list[tuple[str, dict[str, Any]]]] = {}

    for direction_index, direction in enumerate(directions, start=1):
        label = f"directions[{direction_index}]"
        if not isinstance(direction, dict):
            errors.append(f"{label} must be an object")
            continue
        direction_id = direction.get("direction_id")
        if not _is_meaningful(direction_id):
            errors.append(f"{label}.direction_id is required")
            direction_name = label
        else:
            direction_name = str(direction_id).strip()
            if direction_name in direction_ids:
                errors.append(f"duplicate direction_id: {direction_name}")
            direction_ids.add(direction_name)
        direction_label = f"{label}({direction_name})"
        if not _is_meaningful(direction.get("name"), minimum=4):
            errors.append(f"{direction_label}.name is too vague")
        if direction.get("layer") not in ALLOWED_LAYERS:
            errors.append(
                f"{direction_label}.layer must be one of {sorted(ALLOWED_LAYERS)}"
            )
        status = direction.get("status")
        if status not in ALLOWED_STATUSES:
            errors.append(
                f"{direction_label}.status must be one of {sorted(ALLOWED_STATUSES)}"
            )
        if not _is_meaningful(direction.get("rationale"), minimum=12):
            errors.append(
                f"{direction_label}.rationale must bind the direction to case features"
            )
        _validate_queries(direction_label, direction.get("queries"), errors)

        candidates = direction.get("candidates")
        if not isinstance(candidates, list):
            errors.append(f"{direction_label}.candidates must be a list")
            candidates = []
        seen_publications: set[str] = set()
        seen_families: set[str] = set()
        ranks: list[int] = []
        eligible_count = 0
        for candidate_index, candidate in enumerate(candidates, start=1):
            publication, family, eligible = _validate_candidate(
                direction_label,
                candidate_index,
                candidate,
                errors,
            )
            if isinstance(candidate, dict):
                rank = candidate.get("rank")
                if isinstance(rank, int) and not isinstance(rank, bool):
                    ranks.append(rank)
            if publication is not None:
                if publication in seen_publications:
                    errors.append(
                        f"{direction_label} repeats publication {publication}; "
                        "duplicates cannot count toward five"
                    )
                    eligible = False
                seen_publications.add(publication)
                if isinstance(candidate, dict):
                    global_publications.setdefault(publication, []).append(
                        (direction_name, candidate)
                    )
            if family is not None:
                if family in seen_families:
                    errors.append(
                        f"{direction_label} repeats patent family {candidate.get('family_id')}; "
                        "same-family records cannot count toward five"
                    )
                    eligible = False
                seen_families.add(family)
                if isinstance(candidate, dict):
                    global_families.setdefault(family, []).append(
                        (direction_name, candidate)
                    )
            if eligible:
                eligible_count += 1

        if ranks and sorted(ranks) != list(range(1, len(candidates) + 1)):
            errors.append(
                f"{direction_label}.candidates ranks must be unique and consecutive "
                "from 1"
            )
        summary["recommended_candidate_count"] += eligible_count
        if eligible_count < MIN_CANDIDATES_PER_DIRECTION:
            errors.append(
                f"{direction_label} has only {eligible_count} eligible unique CN "
                f"patent families; at least {MIN_CANDIDATES_PER_DIRECTION} are required"
            )
            if status != "INSUFFICIENT_CANDIDATES":
                errors.append(
                    f"{direction_label}.status must be INSUFFICIENT_CANDIDATES "
                    "while the minimum is unmet"
                )
            _validate_shortage(
                direction_label,
                direction.get("shortage_evidence"),
                errors,
            )
        else:
            if status != "HANDOFF_READY":
                errors.append(
                    f"{direction_label}.status must be HANDOFF_READY after the "
                    "minimum is met"
                )
            shortage_evidence = direction.get("shortage_evidence")
            if shortage_evidence is not None and shortage_evidence != "":
                errors.append(
                    f"{direction_label}.shortage_evidence must be null when the "
                    "handoff minimum is met"
                )

    def _check_cross_direction_reuse(
        occurrences: dict[str, list[tuple[str, dict[str, Any]]]],
        kind: str,
    ) -> None:
        for key, records in occurrences.items():
            direction_names = {direction_name for direction_name, _ in records}
            if len(direction_names) <= 1:
                continue
            warnings.append(
                f"{kind} {key} is reused across directions "
                f"{sorted(direction_names)}; count it once in global-unique reporting"
            )
            for direction_name, candidate in records:
                if not _is_meaningful(
                    candidate.get("cross_direction_reuse_reason"),
                    minimum=12,
                ):
                    errors.append(
                        f"{direction_name} reuses {kind} {key} across directions; "
                        "cross_direction_reuse_reason is required for each occurrence"
                    )

    _check_cross_direction_reuse(global_publications, "publication")
    _check_cross_direction_reuse(global_families, "family")
    summary["global_unique_publication_count"] = len(global_publications)
    summary["global_unique_family_count"] = len(global_families)
    return errors, warnings, summary


def verify_candidate_ledger(data: Any) -> dict[str, Any]:
    """Raise CandidateSearchError on failure; return derived counts on success."""

    errors, warnings, summary = validate_candidate_ledger(data)
    if errors:
        preview = "; ".join(errors[:8])
        if len(errors) > 8:
            preview += f"; ... and {len(errors) - 8} more error(s)"
        raise CandidateSearchError(preview)
    return {**summary, "warnings": warnings}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate that every declared search direction recommends at least "
            "five unique, relevant Chinese CN patent families."
        )
    )
    parser.add_argument("ledger", nargs="?")
    parser.add_argument("--print-template", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.print_template:
        print(json.dumps(TEMPLATE, ensure_ascii=False, indent=2))
        return 0
    if args.ledger is None:
        print(
            "PRIOR_ART_CANDIDATE_CHECK: FAIL: ledger path is required",
            file=sys.stderr,
        )
        return 2
    try:
        with open(args.ledger, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(
            f"PRIOR_ART_CANDIDATE_CHECK: FAIL: cannot read ledger: {exc}",
            file=sys.stderr,
        )
        return 2

    errors, warnings, summary = validate_candidate_ledger(data)
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    if errors:
        print(
            f"PRIOR_ART_CANDIDATE_CHECK: FAIL ({len(errors)} error(s))",
            file=sys.stderr,
        )
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(
        "PRIOR_ART_CANDIDATE_CHECK: PASS "
        f"(directions={summary['direction_count']}, "
        f"recommended={summary['recommended_candidate_count']}, "
        f"global_unique_families={summary['global_unique_family_count']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
