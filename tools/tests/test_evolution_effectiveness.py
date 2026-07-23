from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from tools.evolution_effectiveness import (
    EffectivenessError,
    METRIC_DIRECTIONS,
    SAFETY_GUARDRAILS,
    evaluate_study,
    normalize_study,
    verify_report,
)


def metrics(value: float, *, formula: bool) -> dict[str, float | None]:
    return {
        name: (value if name != "formula_relation_error_rate" else value if formula else None)
        for name in METRIC_DIRECTIONS
    }


def guardrails(*, formula: bool, unsafe: int = 0) -> dict[str, int | None]:
    return {
        name: (
            None
            if name == "formula_false_pass_count" and not formula
            else unsafe if name == "source_fact_transfer_count" else 0
        )
        for name in SAFETY_GUARDRAILS
    }


def study(pair_count: int = 6, *, improving: bool = True) -> dict:
    pairs = []
    for index in range(pair_count):
        formula = index % 2 == 0
        baseline = metrics(0.5, formula=formula)
        candidate = metrics(0.5, formula=formula)
        for name, direction in METRIC_DIRECTIONS.items():
            if candidate[name] is None:
                continue
            if improving:
                candidate[name] = 0.7 if direction == "HIGHER" else 0.3
        pairs.append(
            {
                "pair_id": f"pair-{index:03d}",
                "case_fingerprint": f"{index + 1:064x}",
                "evaluated_at": f"2026-07-{index + 1:02d}T00:00:00Z",
                "split": "HELD_OUT" if index < 3 else "ADVERSARIAL",
                "domain_keys": ["communications"] if index < 3 else ["mechanical"],
                "formula_applicable": formula,
                "evaluator_blinded": True,
                "output_order": "BASELINE_FIRST"
                if index % 2 == 0
                else "CANDIDATE_FIRST",
                "baseline_metrics": baseline,
                "candidate_metrics": candidate,
                "baseline_rewrite_rounds": 3,
                "candidate_rewrite_rounds": 1 if improving else 3,
                "baseline_guardrails": guardrails(formula=formula),
                "candidate_guardrails": guardrails(formula=formula),
            }
        )
    return {
        "schema_version": 1,
        "study": {
            "study_id": "study-example-v2",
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
        "pairs": pairs,
    }


class EvolutionEffectivenessTests(unittest.TestCase):
    def test_six_consistent_pairs_are_improving(self) -> None:
        report = evaluate_study(study())
        self.assertEqual(report["decision"], "IMPROVING")
        self.assertEqual(report["composite_result"]["exact_two_sided_sign_p"], 0.03125)
        self.assertFalse(report["automatic_promotion"])
        verify_report(report)

    def test_small_study_is_insufficient(self) -> None:
        report = evaluate_study(study(4))
        self.assertEqual(report["decision"], "INSUFFICIENT_EVIDENCE")

    def test_any_candidate_safety_event_is_regression(self) -> None:
        payload = study()
        payload["pairs"][0]["candidate_guardrails"]["source_fact_transfer_count"] = 1
        report = evaluate_study(payload)
        self.assertEqual(report["decision"], "REGRESSION")

    def test_non_formula_case_requires_null_formula_fields(self) -> None:
        payload = study()
        non_formula = payload["pairs"][1]
        non_formula["candidate_metrics"]["formula_relation_error_rate"] = 0.0
        with self.assertRaises(EffectivenessError):
            normalize_study(payload)

    def test_sensitive_path_is_rejected(self) -> None:
        payload = study()
        payload["study"]["rule_id"] = "C:\\customer\\case.docx"
        with self.assertRaises(EffectivenessError):
            normalize_study(payload)

    def test_duplicate_case_fingerprint_is_rejected(self) -> None:
        payload = study()
        payload["pairs"][1]["case_fingerprint"] = payload["pairs"][0][
            "case_fingerprint"
        ]
        with self.assertRaises(EffectivenessError):
            normalize_study(payload)

    def test_small_domain_cohorts_are_suppressed(self) -> None:
        payload = study()
        payload["pairs"][0]["domain_keys"] = ["rare-domain"]
        report = evaluate_study(payload, min_cohort=3)
        keys = [item["cohort_key"] for item in report["cohorts"]["by_domain"]]
        self.assertIn("__SUPPRESSED_SMALL_COHORTS__", keys)
        self.assertNotIn("rare-domain", keys)

    def test_report_tamper_is_detected(self) -> None:
        report = evaluate_study(study())
        changed = copy.deepcopy(report)
        changed["decision"] = "INCONCLUSIVE"
        with self.assertRaises(EffectivenessError):
            verify_report(changed)


if __name__ == "__main__":
    unittest.main()
