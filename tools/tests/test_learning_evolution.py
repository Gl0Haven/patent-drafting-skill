from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import learning_evolution  # noqa: E402


def _hash(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


class LearningEvolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "state"
        learning_evolution.initialize_store(self.state_dir, "unit-test-owner")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _observation(
        self,
        number: int,
        *,
        formula_sensitive: bool = False,
        legal_sensitive: bool = False,
        outcome: str = "PASS",
        domain_profile: dict[str, object] | None = None,
        category: str = "LOGIC",
        pattern_key: str = "logic.problem-means-effect",
    ) -> dict[str, object]:
        components = {
            "DESCRIPTION": _hash(f"description-{number}"),
            "DESCRIPTION_DRAWINGS": _hash(f"drawings-{number}"),
        }
        observation: dict[str, object] = {
            "schema_version": 1,
            "category": category,
            "pattern_key": pattern_key,
            "abstract_action": "按当前案件证据重建问题、必要手段与直接效果之间的因果链。",
            "applicability": "材料能够分别定位问题机制、必要技术手段及其直接技术效果时适用。",
            "limits": "不得迁移样本中的事实、数值、公式、法律结论或独特措辞。",
            "outcome": outcome,
            "risk": "HIGH" if formula_sensitive or legal_sensitive else "MEDIUM",
            "formula_sensitive": formula_sensitive,
            "legal_sensitive": legal_sensitive,
            "contains_raw_material": False,
            "source": {
                "case_id": f"case-{number}",
                "ledger_sha256": _hash(f"ledger-{number}"),
                "sample_id": f"S{number}",
                "family_id": f"family-{number}",
                "publication_number": f"CN10000000{number}A",
                "components_sha256": components,
                "document_sha256": learning_evolution._document_digest(components),
                "source_refs": [
                    {
                        "component": "DESCRIPTION",
                        "page": number,
                        "anchor": "发明内容中的因果链定位",
                    },
                    {
                        "component": "DESCRIPTION_DRAWINGS",
                        "page": 1,
                        "anchor": "图1中的处理关系",
                    },
                ],
            },
            "failure_attribution": {
                "layer": "LEARNING",
                "summary": "已由复核者完成证据回查和反事实检查。",
                "correctable": False,
            },
        }
        if domain_profile is not None:
            observation["domain_profile"] = domain_profile
        return observation

    def _single_domain_profile(
        self,
        domain_key: str,
        route_key: str,
        *,
        role: str = "PRIMARY",
    ) -> dict[str, object]:
        return {
            "domains": [
                {
                    "domain_key": domain_key,
                    "role": role,
                    "route_key": route_key,
                    "evidence_refs": [
                        {
                            "component": "DESCRIPTION",
                            "page": 1,
                            "anchor": "技术领域和具体实现路线的明确记载",
                        }
                    ],
                }
            ],
            "integration_links": [],
        }

    def _composite_domain_profile(self) -> dict[str, object]:
        return {
            "domains": [
                {
                    "domain_key": "communications.signal-processing",
                    "role": "PRIMARY",
                    "route_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        {
                            "component": "DESCRIPTION",
                            "page": 1,
                            "anchor": "通信信号处理对象及信道估计步骤",
                        }
                    ],
                },
                {
                    "domain_key": "artificial-intelligence.deep-learning",
                    "role": "ENABLING",
                    "route_key": "supervised-end-to-end",
                    "evidence_refs": [
                        {
                            "component": "DESCRIPTION",
                            "page": 2,
                            "anchor": "神经网络输入输出和训练方式",
                        }
                    ],
                },
            ],
            "integration_links": [
                {
                    "from_domain": "artificial-intelligence.deep-learning",
                    "to_domain": "communications.signal-processing",
                    "relation_key": "model-assisted-channel-estimation",
                    "evidence_refs": [
                        {
                            "component": "DESCRIPTION_DRAWINGS",
                            "page": 1,
                            "anchor": "图1中模型输出参与信道估计的连接关系",
                        }
                    ],
                }
            ],
        }

    def _record_support(
        self, *, formula_sensitive: bool = False, legal_sensitive: bool = False
    ) -> list[str]:
        ids: list[str] = []
        for number in (1, 2):
            result = learning_evolution.record_observation(
                self.state_dir,
                self._observation(
                    number,
                    formula_sensitive=formula_sensitive,
                    legal_sensitive=legal_sensitive,
                    domain_profile=self._composite_domain_profile(),
                ),
                reviewed_by="reviewer-a",
            )
            ids.append(result["observation_id"])
        return ids

    def _few_shot_abstraction(
        self, observation_ids: list[str]
    ) -> dict[str, object]:
        return copy.deepcopy(learning_evolution._few_shot_template(observation_ids))

    def _candidate(
        self,
        observation_ids: list[str],
        *,
        formula_sensitive: bool = False,
        legal_sensitive: bool = False,
        category: str = "LOGIC",
        pattern_key: str = "logic.problem-means-effect",
    ) -> dict[str, object]:
        return {
            "schema_version": 2,
            "pattern_key": pattern_key,
            "category": category,
            "abstract_rule": "仅用当前案件证据，把问题机制、必要技术手段和直接技术效果组成可逆检查的因果链。",
            "applicability": "至少两个独立专利族支持同一组织动作，且当前案件材料存在对应关系时适用。",
            "limits": "证据不足时退回案件级观察；不得迁移样本事实、参数、公式、法律结论或独特措辞。",
            "risk": "HIGH" if formula_sensitive or legal_sensitive else "MEDIUM",
            "formula_sensitive": formula_sensitive,
            "legal_sensitive": legal_sensitive,
            "supporting_observation_ids": observation_ids,
            "support_rationales": [
                {
                    "observation_id": observation_id,
                    "rationale": f"独立样本 {index} 支持相同组织动作且已完成证据复核。",
                }
                for index, observation_id in enumerate(observation_ids, start=1)
            ],
            "success_criteria": ["留出案件的逻辑链完整度提高且所有指标均不回退。"],
            "known_failure_modes": ["把示例中的技术事实或公式关系错误迁移到当前案件。"],
            "transfer_contract": {
                key: True for key in sorted(learning_evolution.TRANSFER_CONTRACT_KEYS)
            },
            "transfer_scope": "COMPOSITE_DOMAIN",
            "target_domain_keys": [
                "artificial-intelligence.deep-learning",
                "communications.signal-processing",
            ],
            "target_route_keys": [],
            "few_shot_abstraction": self._few_shot_abstraction(observation_ids),
        }

    def _propose(
        self, *, formula_sensitive: bool = False, legal_sensitive: bool = False
    ) -> tuple[str, str]:
        observations = self._record_support(
            formula_sensitive=formula_sensitive,
            legal_sensitive=legal_sensitive,
        )
        result = learning_evolution.propose_candidate(
            self.state_dir,
            self._candidate(
                observations,
                formula_sensitive=formula_sensitive,
                legal_sensitive=legal_sensitive,
            ),
            proposed_by="reviewer-b",
        )
        return result["candidate_id"], result["status"]

    def _evaluation(
        self,
        split: str,
        number: int,
        *,
        regress: bool = False,
        guardrail_failure: bool = False,
    ) -> dict[str, object]:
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
        candidate["logic_chain_completeness"] = 0.76
        if regress:
            candidate["unsupported_assertion_rate"] = 0.11
        guardrails = {key: True for key in sorted(learning_evolution.GUARDRAILS)}
        if guardrail_failure:
            guardrails["current_case_evidence_bound"] = False
        return {
            "schema_version": 1,
            "split": split,
            "case_id": f"evaluation-case-{number}",
            "family_id": f"evaluation-family-{number}",
            "publication_number": f"CN90000000{number}A",
            "document_sha256": _hash(f"evaluation-document-{number}"),
            "baseline_metrics": baseline,
            "candidate_metrics": candidate,
            "guardrails": guardrails,
            "notes": "基线与候选规则对同一份脱敏评估材料进行独立盲评。",
            "evidence_refs": [f"review/evaluation-{number}.json"],
        }

    def _validated_candidate(self) -> str:
        candidate_id, status = self._propose()
        self.assertEqual("CANDIDATE", status)
        first = learning_evolution.evaluate_candidate(
            self.state_dir,
            candidate_id,
            self._evaluation("HELD_OUT", 3),
            reviewed_by="reviewer-c",
        )
        self.assertEqual("EVALUATING", first["candidate_status"])
        second = learning_evolution.evaluate_candidate(
            self.state_dir,
            candidate_id,
            self._evaluation("ADVERSARIAL", 4),
            reviewed_by="reviewer-d",
        )
        self.assertEqual("VALIDATED", second["candidate_status"])
        return candidate_id

    def test_full_lifecycle_is_auditable_and_rollback_restores_rule(self) -> None:
        candidate_id = self._validated_candidate()
        with self.assertRaises(learning_evolution.EvolutionError):
            learning_evolution.promote_candidate(
                self.state_dir,
                candidate_id,
                approved_by="human-owner",
                reason="已完成独立评估并核对迁移边界。",
                confirmed_human_approval=False,
            )

        promoted = learning_evolution.promote_candidate(
            self.state_dir,
            candidate_id,
            approved_by="human-owner",
            reason="已完成独立评估并核对迁移边界。",
            confirmed_human_approval=True,
        )
        rule_id = promoted["rule_id"]
        state = json.loads(
            (self.state_dir / learning_evolution.STATE_FILENAME).read_text(
                encoding="utf-8"
            )
        )
        active_rule = state["active_rules"][rule_id]
        self.assertEqual(2, active_rule["candidate_schema_version"])
        self.assertEqual("FEW_SHOT", active_rule["sample_regime"])
        self.assertEqual(
            "FEW_SHOT_HYPOTHESIS",
            active_rule["few_shot_abstraction"]["epistemic_level"],
        )
        demoted = learning_evolution.demote_rule(
            self.state_dir,
            rule_id,
            actor="human-owner",
            reason="发现新的独立反例，先停用规则等待复核。",
            evidence_id="counterexample-001",
        )
        status = learning_evolution.store_status(self.state_dir)
        self.assertEqual(0, status["counts"]["active_rules"])
        self.assertEqual(1, status["counts"]["demoted_rules"])

        rolled_back = learning_evolution.rollback_snapshot(
            self.state_dir,
            demoted["snapshot_id"],
            approved_by="human-owner",
            reason="反例归因完成，确认恢复降级前的已验证注册表。",
            confirmed_human_approval=True,
        )
        self.assertEqual(demoted["snapshot_id"], rolled_back["restored_snapshot_id"])
        status = learning_evolution.store_status(self.state_dir)
        self.assertEqual([rule_id], status["active_rule_ids"])
        verification = learning_evolution.verify_store(self.state_dir)
        self.assertTrue(verification["ok"])
        self.assertEqual(8, verification["revision"])

    def test_candidate_v1_is_read_only_compatible_but_cannot_be_proposed(self) -> None:
        observation_ids = self._record_support()
        legacy = self._candidate(observation_ids)
        legacy["schema_version"] = 1
        for field in (
            "transfer_scope",
            "target_domain_keys",
            "target_route_keys",
            "few_shot_abstraction",
        ):
            legacy.pop(field)

        normalized = learning_evolution._normalize_candidate(legacy)
        self.assertEqual(1, normalized["schema_version"])
        self.assertNotIn("few_shot_abstraction", normalized)
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError, "仅用于读取历史状态"
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                legacy,
                proposed_by="reviewer-b",
            )

    def test_few_shot_abstraction_requires_every_leave_one_out_check(self) -> None:
        observation_ids = self._record_support()
        candidate = self._candidate(observation_ids)
        abstraction = candidate["few_shot_abstraction"]
        abstraction["derivation_checks"].pop()  # type: ignore[index,union-attr]
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError, "每个支持观察提供一次留一验证"
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_few_shot_invariant_must_be_supported_by_every_sample(self) -> None:
        observation_ids = self._record_support()
        candidate = self._candidate(observation_ids)
        abstraction = candidate["few_shot_abstraction"]
        abstraction["invariants"][0]["supporting_observation_ids"].pop()  # type: ignore[index,union-attr]
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError, "全部支持观察共同支持"
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_few_shot_structural_prototype_rejects_self_loop(self) -> None:
        observation_ids = self._record_support()
        candidate = self._candidate(observation_ids)
        abstraction = candidate["few_shot_abstraction"]
        first_edge = abstraction["structural_prototype"]["edges"][0]  # type: ignore[index,union-attr]
        first_edge["to_node"] = first_edge["from_node"]
        with self.assertRaisesRegex(learning_evolution.EvolutionError, "不得形成自环"):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_few_shot_falsification_decision_is_not_user_selectable(self) -> None:
        observation_ids = self._record_support()
        candidate = self._candidate(observation_ids)
        abstraction = candidate["few_shot_abstraction"]
        lexical_decoy = next(  # type: ignore[union-attr]
            item
            for item in abstraction["falsification_tests"]
            if item["test_type"] == "LEXICAL_DECOY"
        )
        lexical_decoy["expected_decision"] = "HOLD"
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "LEXICAL_DECOY 必须为 REJECT",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_candidate_rejects_non_independent_support(self) -> None:
        first = self._observation(1)
        second = self._observation(2)
        second["source"]["family_id"] = first["source"]["family_id"]  # type: ignore[index]
        second["source"]["publication_number"] = first["source"]["publication_number"]  # type: ignore[index]
        second["source"]["components_sha256"] = copy.deepcopy(  # type: ignore[index]
            first["source"]["components_sha256"]  # type: ignore[index]
        )
        second["source"]["document_sha256"] = first["source"]["document_sha256"]  # type: ignore[index]
        observations = [
            learning_evolution.record_observation(
                self.state_dir, value, reviewed_by="reviewer-a"
            )["observation_id"]
            for value in (first, second)
        ]
        with self.assertRaisesRegex(learning_evolution.EvolutionError, "至少需要两个独立"):
            learning_evolution.propose_candidate(
                self.state_dir,
                self._candidate(observations),
                proposed_by="reviewer-b",
            )

    def test_formula_sensitive_candidate_is_audit_only_and_cannot_promote(self) -> None:
        candidate_id, status = self._propose(formula_sensitive=True)
        self.assertEqual("AUDIT_ONLY", status)
        learning_evolution.evaluate_candidate(
            self.state_dir,
            candidate_id,
            self._evaluation("HELD_OUT", 3),
            reviewed_by="reviewer-c",
        )
        learning_evolution.evaluate_candidate(
            self.state_dir,
            candidate_id,
            self._evaluation("ADVERSARIAL", 4),
            reviewed_by="reviewer-d",
        )
        with self.assertRaisesRegex(learning_evolution.EvolutionError, "VALIDATED"):
            learning_evolution.promote_candidate(
                self.state_dir,
                candidate_id,
                approved_by="human-owner",
                reason="尝试晋级公式敏感规则以验证安全门禁。",
                confirmed_human_approval=True,
            )

    def test_metric_regression_or_guardrail_failure_rejects_candidate(self) -> None:
        candidate_id, _ = self._propose()
        result = learning_evolution.evaluate_candidate(
            self.state_dir,
            candidate_id,
            self._evaluation("HELD_OUT", 3, regress=True, guardrail_failure=True),
            reviewed_by="reviewer-c",
        )
        self.assertFalse(result["passed"])
        self.assertEqual("REJECTED", result["candidate_status"])
        self.assertTrue(any("指标回退" in reason for reason in result["failure_reasons"]))
        self.assertTrue(any("安全护栏失败" in reason for reason in result["failure_reasons"]))

    def test_dry_run_does_not_change_state_bytes(self) -> None:
        state_path = self.state_dir / learning_evolution.STATE_FILENAME
        before = state_path.read_bytes()
        result = learning_evolution.record_observation(
            self.state_dir,
            self._observation(1),
            reviewed_by="reviewer-a",
            dry_run=True,
        )
        self.assertTrue(result["dry_run"])
        self.assertEqual(before, state_path.read_bytes())

    def test_forbidden_raw_material_field_is_rejected(self) -> None:
        observation = self._observation(1)
        observation["source"]["raw_text"] = "不应写入进化状态的专利原文"  # type: ignore[index]
        with self.assertRaisesRegex(learning_evolution.EvolutionError, "禁止持久化"):
            learning_evolution.record_observation(
                self.state_dir,
                observation,
                reviewed_by="reviewer-a",
            )

    def test_absolute_url_and_traversal_evidence_refs_are_rejected(self) -> None:
        for reference in (
            r"C:\\Users\\DemoUser\\review.json",
            "/home/user/review.json",
            r"\\server\share\review.json",
            "https://example.invalid/review.json",
            "../review.json",
            "review/../../secret.json",
        ):
            with self.subTest(reference=reference):
                evaluation = self._evaluation("HELD_OUT", 3)
                evaluation["evidence_refs"] = [reference]
                with self.assertRaisesRegex(
                    learning_evolution.EvolutionError,
                    "相对定位符或不透明证据 ID",
                ):
                    learning_evolution._normalize_evaluation(evaluation)

    def test_actor_is_normalized_before_persistence(self) -> None:
        result = learning_evolution.record_observation(
            self.state_dir,
            self._observation(1),
            reviewed_by="  reviewer-a  ",
        )
        state = json.loads(
            (self.state_dir / learning_evolution.STATE_FILENAME).read_text(encoding="utf-8")
        )
        self.assertEqual(
            "reviewer-a", state["observations"][result["observation_id"]]["recorded_by"]
        )
        self.assertEqual("reviewer-a", state["audit"][-1]["actor"])

    def test_existing_lock_fails_closed_without_mutation(self) -> None:
        state_path = self.state_dir / learning_evolution.STATE_FILENAME
        before = state_path.read_bytes()
        lock_path = self.state_dir / learning_evolution.LOCK_FILENAME
        lock_path.write_text('{"pid":999999,"created_at":"test"}', encoding="utf-8")
        with self.assertRaisesRegex(learning_evolution.EvolutionError, "并发或残留锁"):
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(1),
                reviewed_by="reviewer-a",
            )
        self.assertEqual(before, state_path.read_bytes())

    def test_tampered_state_fails_integrity_verification(self) -> None:
        learning_evolution.record_observation(
            self.state_dir,
            self._observation(1),
            reviewed_by="reviewer-a",
        )
        state_path = self.state_dir / learning_evolution.STATE_FILENAME
        state = json.loads(state_path.read_text(encoding="utf-8"))
        observation_id = next(iter(state["observations"]))
        state["observations"][observation_id]["abstract_action"] = "被篡改的规则内容"
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaises(learning_evolution.IntegrityError):
            learning_evolution.verify_store(self.state_dir)

    def test_composite_domain_transfer_accepts_connected_hybrid_samples(self) -> None:
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(number, domain_profile=self._composite_domain_profile()),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number in (1, 2)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "COMPOSITE_DOMAIN",
                "target_domain_keys": [
                    "artificial-intelligence.deep-learning",
                    "communications.signal-processing",
                ],
                "target_route_keys": [],
            }
        )
        result = learning_evolution.propose_candidate(
            self.state_dir,
            candidate,
            proposed_by="reviewer-b",
        )
        self.assertEqual("CANDIDATE", result["status"])

    def test_separate_single_domain_samples_do_not_prove_cross_domain_coupling(self) -> None:
        profiles = (
            self._single_domain_profile(
                "artificial-intelligence.deep-learning", "supervised-end-to-end"
            ),
            self._single_domain_profile(
                "communications.signal-processing", "pilot-channel-estimation"
            ),
        )
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(number, domain_profile=profile),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number, profile in enumerate(profiles, start=1)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "COMPOSITE_DOMAIN",
                "target_domain_keys": [
                    "artificial-intelligence.deep-learning",
                    "communications.signal-processing",
                ],
                "target_route_keys": [],
            }
        )
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "每个组合领域观察都必须同时包含全部目标领域",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_same_domain_transfer_requires_and_accepts_route_diversity(self) -> None:
        profiles = (
            self._single_domain_profile(
                "communications.signal-processing", "pilot-channel-estimation"
            ),
            self._single_domain_profile(
                "communications.signal-processing", "blind-channel-estimation"
            ),
        )
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(number, domain_profile=profile),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number, profile in enumerate(profiles, start=1)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "SAME_DOMAIN",
                "target_domain_keys": ["communications.signal-processing"],
                "target_route_keys": [],
            }
        )
        result = learning_evolution.propose_candidate(
            self.state_dir,
            candidate,
            proposed_by="reviewer-b",
        )
        self.assertEqual("CANDIDATE", result["status"])

    def test_case_only_observation_cannot_be_promoted_as_general_rule(self) -> None:
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(
                    number,
                    domain_profile=self._single_domain_profile(
                        "communications.signal-processing", "pilot-channel-estimation"
                    ),
                ),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number in (1, 2)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "CASE_ONLY",
                "target_domain_keys": [],
                "target_route_keys": [],
            }
        )
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "CASE_ONLY",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_same_route_requires_exact_route_support_from_every_observation(self) -> None:
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(
                    number,
                    domain_profile=self._single_domain_profile(
                        "communications.signal-processing", "pilot-channel-estimation"
                    ),
                ),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number in (1, 2)
        ]
        accepted = self._candidate(observation_ids)
        accepted.update(
            {
                "transfer_scope": "SAME_ROUTE",
                "target_domain_keys": ["communications.signal-processing"],
                "target_route_keys": [
                    "communications.signal-processing::pilot-channel-estimation"
                ],
            }
        )
        result = learning_evolution.propose_candidate(
            self.state_dir,
            accepted,
            proposed_by="reviewer-b",
        )
        self.assertEqual("CANDIDATE", result["status"])

        unsupported = self._candidate(observation_ids)
        unsupported.update(
            {
                "transfer_scope": "SAME_ROUTE",
                "target_domain_keys": ["communications.signal-processing"],
                "target_route_keys": [
                    "communications.signal-processing::blind-channel-estimation"
                ],
            }
        )
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "未被每个支持观察",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                unsupported,
                proposed_by="reviewer-b",
            )

    def test_cross_domain_general_accepts_only_diverse_generic_logic(self) -> None:
        profiles = (
            self._single_domain_profile(
                "communications.signal-processing", "pilot-channel-estimation"
            ),
            self._single_domain_profile(
                "artificial-intelligence.deep-learning", "supervised-end-to-end"
            ),
            self._single_domain_profile(
                "control.model-predictive", "receding-horizon-optimization"
            ),
        )
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(number, domain_profile=profile),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number, profile in enumerate(profiles, start=1)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "CROSS_DOMAIN_GENERAL",
                "target_domain_keys": [],
                "target_route_keys": [],
            }
        )
        result = learning_evolution.propose_candidate(
            self.state_dir,
            candidate,
            proposed_by="reviewer-b",
        )
        self.assertEqual("CANDIDATE", result["status"])

    def test_cross_domain_general_rejects_technical_content(self) -> None:
        profiles = (
            self._single_domain_profile(
                "communications.signal-processing", "pilot-channel-estimation"
            ),
            self._single_domain_profile(
                "artificial-intelligence.deep-learning", "supervised-end-to-end"
            ),
            self._single_domain_profile(
                "control.model-predictive", "receding-horizon-optimization"
            ),
        )
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(
                    number,
                    domain_profile=profile,
                    category="CONTENT",
                    pattern_key="content.technical-selection",
                ),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number, profile in enumerate(profiles, start=1)
        ]
        candidate = self._candidate(
            observation_ids,
            category="CONTENT",
            pattern_key="content.technical-selection",
        )
        candidate.update(
            {
                "transfer_scope": "CROSS_DOMAIN_GENERAL",
                "target_domain_keys": [],
                "target_route_keys": [],
            }
        )
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "CONTENT 不得跨领域泛化",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )

    def test_cross_domain_general_requires_three_distinct_domains(self) -> None:
        profiles = (
            self._single_domain_profile(
                "communications.signal-processing", "pilot-channel-estimation"
            ),
            self._single_domain_profile(
                "artificial-intelligence.deep-learning", "supervised-end-to-end"
            ),
        )
        observation_ids = [
            learning_evolution.record_observation(
                self.state_dir,
                self._observation(number, domain_profile=profile),
                reviewed_by="reviewer-a",
            )["observation_id"]
            for number, profile in enumerate(profiles, start=1)
        ]
        candidate = self._candidate(observation_ids)
        candidate.update(
            {
                "transfer_scope": "CROSS_DOMAIN_GENERAL",
                "target_domain_keys": [],
                "target_route_keys": [],
            }
        )
        with self.assertRaisesRegex(
            learning_evolution.EvolutionError,
            "至少需要覆盖三个领域",
        ):
            learning_evolution.propose_candidate(
                self.state_dir,
                candidate,
                proposed_by="reviewer-b",
            )


if __name__ == "__main__":
    unittest.main()
