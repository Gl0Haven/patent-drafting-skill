import copy
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from tools.prior_art_candidate_check import (
    CandidateSearchError,
    main,
    validate_candidate_ledger,
    verify_candidate_ledger,
)


def candidate(direction: int, rank: int) -> dict:
    publication_number = f"CN{direction}{rank:08d}A"
    return {
        "rank": rank,
        "publication_number": publication_number,
        "family_id": f"FAMILY-D{direction}-{rank}",
        "family_basis": "DATABASE_FAMILY",
        "language": "zh-CN",
        "title": f"用于候选校验的中文专利方法{direction}-{rank}",
        "source_database": "CNIPA 专利检索及分析系统",
        "source_url": f"https://example.cn/patent/{publication_number}",
        "evidence_level": "METADATA_ONLY",
        "relevance": "HIGH" if rank <= 2 else "MEDIUM",
        "matched_features": [f"方向{direction}的匹配技术特征{rank}"],
        "recommendation_reason": (
            f"该公开文本的结构与数据流对应方向{direction}的第{rank}项待核特征。"
        ),
        "download_priority": "P1" if rank <= 2 else "P2",
    }


def valid_ledger() -> dict:
    directions = []
    for direction in range(1, 4):
        directions.append(
            {
                "direction_id": f"D{direction}",
                "name": f"第{direction}个独立检索方向",
                "layer": "COMPOSITE_DOMAIN" if direction == 1 else "SINGLE_DOMAIN",
                "status": "HANDOFF_READY",
                "rationale": (
                    f"本方向核验材料中的第{direction}组结构、处理关系和输出效果。"
                ),
                "queries": [
                    {
                        "database": "CNIPA",
                        "query": f"方向{direction} 核心结构 数据流",
                        "raw_hit_count": 30,
                        "screened_count": 8,
                    }
                ],
                "candidates": [candidate(direction, rank) for rank in range(1, 6)],
                "shortage_evidence": None,
            }
        )
    return {
        "schema_version": 1,
        "case_id": "candidate-golden",
        "scope": "CN_PATENT_CANDIDATES",
        "search_date": "2026-07-23",
        "directions": directions,
        "declarations": {
            "minimum_five_per_direction": True,
            "cn_only_counted": True,
            "family_deduplicated_within_direction": True,
            "no_relevance_padding": True,
            "raw_hits_distinguished_from_recommendations": True,
            "five_is_not_saturation_proof": True,
        },
    }


class PriorArtCandidateCheckTests(unittest.TestCase):
    def test_valid_three_direction_ledger_passes(self):
        errors, warnings, summary = validate_candidate_ledger(valid_ledger())
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(summary["direction_count"], 3)
        self.assertEqual(summary["recommended_candidate_count"], 15)
        self.assertEqual(summary["global_unique_family_count"], 15)

    def test_four_candidates_fails_hard_gate_and_requires_shortage_record(self):
        ledger = valid_ledger()
        ledger["directions"][0]["candidates"].pop()
        errors, _, _ = validate_candidate_ledger(ledger)
        joined = "\n".join(errors)
        self.assertIn("at least 5 are required", joined)
        self.assertIn("INSUFFICIENT_CANDIDATES", joined)
        self.assertIn("shortage_evidence is required", joined)

    def test_same_family_cannot_pad_direction(self):
        ledger = valid_ledger()
        first = ledger["directions"][0]["candidates"][0]
        second = ledger["directions"][0]["candidates"][1]
        second["family_id"] = first["family_id"]
        with self.assertRaises(CandidateSearchError) as context:
            verify_candidate_ledger(ledger)
        self.assertIn("repeats patent family", str(context.exception))

    def test_non_cn_or_low_relevance_candidate_does_not_count(self):
        ledger = valid_ledger()
        item = ledger["directions"][0]["candidates"][0]
        item["publication_number"] = "US12345678A1"
        item["relevance"] = "LOW"
        errors, _, summary = validate_candidate_ledger(ledger)
        joined = "\n".join(errors)
        self.assertIn("canonical Chinese CN publication number", joined)
        self.assertIn("LOW candidates cannot pad", joined)
        self.assertEqual(summary["recommended_candidate_count"], 14)

    def test_cross_direction_reuse_requires_reason_and_warns(self):
        ledger = valid_ledger()
        reused = copy.deepcopy(ledger["directions"][0]["candidates"][0])
        reused["rank"] = 1
        ledger["directions"][1]["candidates"][0] = reused
        errors, warnings, summary = validate_candidate_ledger(ledger)
        self.assertTrue(any("reused across directions" in item for item in warnings))
        self.assertTrue(
            any("cross_direction_reuse_reason is required" in item for item in errors)
        )
        self.assertEqual(summary["global_unique_family_count"], 14)

        for direction in ledger["directions"][:2]:
            direction["candidates"][0]["cross_direction_reuse_reason"] = (
                "该文献分别对应两个方向的不同技术关系，故在两张方向清单中交叉列示。"
            )
        errors, warnings, _ = validate_candidate_ledger(ledger)
        self.assertEqual(errors, [])
        self.assertTrue(warnings)

    def test_shortage_records_three_expansion_routes_but_still_fails(self):
        ledger = valid_ledger()
        direction = ledger["directions"][0]
        direction["candidates"] = direction["candidates"][:3]
        direction["status"] = "INSUFFICIENT_CANDIDATES"
        direction["shortage_evidence"] = {
            "reason": "已扩展三类检索路线，仍只有三件中高相关且非同族中国文献。",
            "expansion_attempts": [
                {
                    "type": "SYNONYM_OR_BROADER_TERM",
                    "query": "上位概念 同义词",
                    "result": "新增结果均为低相关文献",
                },
                {
                    "type": "CLASSIFICATION",
                    "query": "G06F 分类检索",
                    "result": "同族结果已合并排除",
                },
                {
                    "type": "CITATION_APPLICANT_OR_ADJACENT_ROUTE",
                    "query": "引证链 相邻路线",
                    "result": "未发现新的中高相关中国公开",
                },
            ],
        }
        errors, _, _ = validate_candidate_ledger(ledger)
        joined = "\n".join(errors)
        self.assertIn("at least 5 are required", joined)
        self.assertNotIn("must cover all three expansion routes", joined)

    def test_cli_pass_and_template_is_not_valid_evidence(self):
        with tempfile.TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "candidates.json"
            path.write_text(
                json.dumps(valid_ledger(), ensure_ascii=False),
                encoding="utf-8",
            )
            stdout = StringIO()
            stderr = StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = main([str(path)])
            self.assertEqual(result, 0)
            self.assertIn("PRIOR_ART_CANDIDATE_CHECK: PASS", stdout.getvalue())
            self.assertEqual(stderr.getvalue(), "")

        stdout = StringIO()
        with redirect_stdout(stdout):
            result = main(["--print-template"])
        self.assertEqual(result, 0)
        template = json.loads(stdout.getvalue())
        errors, _, _ = validate_candidate_ledger(template)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
