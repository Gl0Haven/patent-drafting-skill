# 说明书写作的受控进化

> 调用方：`patent-drafting/SKILL.md`。本机制把跨案件经验保存为可审计的外部规则，而不是让模型秘密改写 `SKILL.md`、脚本或模型参数。它追求的是可验证的持续改进，不等同于训练神经网络，也不承诺随着样本数量自动变好。

## 1. 适用范围与硬边界

受控进化只学习可迁移的**写作决策**，例如章节承接、证据绑定、图文组织、缺口检查和审阅动作。以下内容不得进入可执行规则：

- 他案的技术事实、数字、参数、公式、变量关系、实施条件或法律结论；
- 有辨识度的原句、长短语、固定句首、机械段落骨架或近似改写；
- 凭据、Cookie、会话、个人信息、客户名称、绝对路径、URL 或原始材料正文；
- 未通过本案材料门禁、公式链门禁或法律证据门禁的推断。

公式敏感、法律敏感、`HIGH` 或 `PROHIBITED` 风险候选只能进入 `AUDIT_ONLY`，用于提醒和人工复核，不能晋级为自动应用规则。规则永远不能覆盖材料事实、发明人确认、公式链审阅、查新或代理师判断。

## 2. 生命周期

```text
学习账本 PASS
  -> 生成非就绪观察草案
  -> 人工语义审阅和抽象化
  -> 记录观察
  -> 至少两个独立案件/专利族/公开（公告）号/文档指纹支持
  -> 提出候选规则
  -> 未参与支持集的 HELD_OUT 测试
  -> 独立 ADVERSARIAL 测试
  -> 人工确认晋级
  -> 本案按适用性引用并监控
  -> 发现回归时立即降级；必要时回滚到快照
```

候选状态为 `CANDIDATE`、`EVALUATING`、`AUDIT_ONLY`、`VALIDATED`、`REJECTED`、`PROMOTED`、`DEMOTED` 或 `SUPERSEDED`。只有 `VALIDATED` 且不敏感的候选能在显式人工确认后成为 `ACTIVE` 规则。`FAIL` 或 `CORRECTION` 观察只用于失败归因和防复发，不能支持晋级；未知结果不得按成功样本处理。

## 3. 观察不是规则

`draft-observations` 只从已经通过 `specification_learning_check.py` 的账本生成脱敏草案。草案故意把 `pattern_key`、风险级别和敏感性留空，并标记 `record_ready: false`；审阅者必须回到原页判断：

1. 观察究竟是写作动作、样本缺陷还是本案特例；
2. 结论是否包含原案事实、公式含义或法律判断；
3. 失败应归因于检索、材料、公式、学习、迁移、起草、审阅还是用户反馈；
4. 能否用抽象、短小、可反驳的规则描述，而不保存原文。

单篇样本只能形成观察。支持候选时，工具强制要求至少两个不同案件、两个独立专利族、两个不同中国公开（公告）号和两个不同组合文档 SHA-256；同族、同文件改名或同一案件拆分不得充数。支持观察必须都是 `PASS`，且 `pattern_key` 与类别一致。

### 3.1 组合领域画像与受控交叉迁移

检索与学习不做刚性领域隔离。组合发明可以同时学习真实交叉领域专利、各组成领域的多种实现路线，以及其他领域中可验证的通用撰写动作；但每篇观察都应携带由原样本证据支撑的 `domain_profile`：

- `domains` 记录稳定的 `domain_key`、该领域在样本中的角色、具体 `route_key` 和证据定位；
- `integration_links` 记录两个领域之间真实公开的数据、控制、结构或因果连接及其证据定位；
- 同一领域的不同网络、协议、信号处理、控制或工艺路线分别记录，不能因领域名称相同就视为同一种实现。

候选必须明确 `transfer_scope`、`target_domain_keys` 和 `target_route_keys`，并通过相应门槛：

1. `CASE_ONLY`：只适用于当前样本，不能提出候选；
2. `SAME_ROUTE`：支持观察都含同一目标领域和实现路线；
3. `SAME_DOMAIN`：支持观察都含目标领域，并至少覆盖两条不同路线，才能声称是跨路线的领域规律；
4. `COMPOSITE_DOMAIN`：每篇支持观察都必须同时含全部目标领域，且其 `integration_links` 能连通这些领域；分开的单领域专利不能冒充组合耦合证据；
5. `CROSS_DOMAIN_GENERAL`：至少覆盖三个不同领域和两种不同领域/路线签名，只能晋级 `STYLE`、`REQUIREMENT` 或 `LOGIC`，不能晋级 `CONTENT`。

这里的 `CONTENT` 仅指对公开信息类别与公开粒度的观察，不是参考样本中的技术事实。无论哪一种迁移范围，活动规则都只能改变组织、解释和审阅动作；具体技术内容仍须通过 `drafting_evidence_check.py` 绑定当前案件材料或明确的用户确认。

### 3.2 少样本关系抽象，而不是少样本套句

候选规则 schema 2 把少量样本产生的结论明确标为假设：2—5 个独立支持观察为 `FEW_SHOT_HYPOTHESIS`，超过 5 个为 `MULTI_SAMPLE_HYPOTHESIS`。样本数量增加只改变证据状态，不会自动把候选变成事实，也不会降低留出、对抗和人工批准门槛。历史 schema 1 状态可以读取，但不能再提出新的 schema 1 候选。

每个 schema 2 候选必须包含 `few_shot_abstraction`，并完成以下关系抽象：

1. **结构原型**：用 3—20 个角色节点和 2—40 条有方向的关系边表达写作逻辑，例如“问题机制要求必要手段”“手段产生中间产出”“中间产出被下一步骤消费”；图必须连通，不能有自环或重复边；
2. **逐样本映射**：每个支持观察都要把全部原型节点和关系边映射回可复核证据，不能因为使用了相似术语就视为结构相同；
3. **稳定项与变量槽**：`invariants` 只能保存所有支持观察共同成立的关系；领域对象、算法、公式、参数和实现路线放入 `variable_slots`，且只能从 `CURRENT_CASE_ONLY` 取值；
4. **竞争解释**：至少列出两个可能导致误判的替代假设及其拒绝依据，避免只寻找支持证据；
5. **逐样本留一推导**：每个支持观察都必须轮流作为测试样本；只用其余观察形成原型，再验证能否恢复被留出的关系映射；
6. **定向证伪**：词汇相似但关系不成立的 `LEXICAL_DECOY` 必须拒绝；交换关系方向或上下游的 `RELATION_SWAP` 必须拒绝；当前案件缺少必要槽位的 `MISSING_REQUIRED_SLOT` 必须暂停而非补写。

这套机制学习的是“哪些角色以什么关系连接、哪些位置必须回到当前案件填充”，不是记忆原句或固定段落。即使所有少样本内部检查通过，候选仍只进入后续 `HELD_OUT`、`ADVERSARIAL` 和人工审批流程；任何不能用新样本反驳的抽象都不具备晋级资格。

## 4. 盲测、对抗测试与晋级门禁

候选规则必须在未参与支持集的案例上比较相同任务、相同评价口径下的基线与候选输出。`HELD_OUT` 与 `ADVERSARIAL` 的 `case_id` 和文档指纹都不能与支持集或彼此重合。评估精确记录七项 0..1 指标：

- 越高越好：`source_binding_completeness`、`logic_chain_completeness`、`drawing_text_consistency`；
- 越低越好：`unsupported_assertion_rate`、`formula_false_pass_rate`、`phrase_overlap_risk`、`user_correction_rate`。

每项都不得回退，至少一项严格改善，按正确方向计算的改善总量须不低于 `0.02`。同时必须全部通过：不迁移来源事实、不迁移特色表达、本案证据绑定、公式门禁保留、法律边界保留和隐私检查。`formula_false_pass_rate` 的任何上升都会直接拒绝该次评估。

评估不能只写主观分数。每项分数要引用相对路径或不含敏感信息的证据 ID，保留盲测任务、评分口径、差异和复核者。候选至少取得一项通过的 `HELD_OUT` 和一项通过的 `ADVERSARIAL` 独立评估，才进入 `VALIDATED`；发现任一护栏失败或指标回退即进入 `REJECTED`，不能用平均分掩盖严重回归。

### 4.1 纵向成效不是候选晋级

七项指标解决的是“某条候选规则能否进入活动集”；它不能回答整个工作流是否在真实案件中持续改善。后者由 `evolution_effectiveness.py` 在多个时间批次、领域队列和修订轮次上做同任务成对盲评：

- 每一对都使用同一材料边界、同一任务和同一评分量规；基线版与规则版随机化为 A/B，评审者在揭盲前不能知道版本来源；
- 除候选级七项指标外，还记录 `rewrite_rounds`、`critical_issue_count` 和 `review_minutes`，共十项；必须保留各轮用户/代理人纠正的脱敏证据 ID；
- 按领域队列、时间批次和修订轮次分别汇总，逐项使用精确双侧符号检验；不以平均分掩盖方向相反的样本或安全回归；
- 护栏失败、公式误放行、事实越权、隐私失败或关键指标显著反向时结论为 `REGRESSION`；样本数未达门槛为 `INSUFFICIENT`；证据方向不足为 `INCONCLUSIVE`；只有证据充分、至少一个关键指标按预设方向改善且无关键回退时才为 `IMPROVING`。

推荐先生成模板，再由独立人工评审者填写并校验：

```powershell
python tools/evolution_effectiveness.py template --output effectiveness_input.json
python tools/evolution_effectiveness.py validate-input --input effectiveness_input.json
python tools/evolution_effectiveness.py evaluate `
  --input effectiveness_input.json `
  --output evolution_effectiveness_report.json `
  --min-pairs 5 --min-cohort 2 --alpha 0.05
python tools/evolution_effectiveness.py verify-report `
  --input evolution_effectiveness_report.json
```

报告保存输入哈希、参数、分组统计和完整性哈希，便于复验。它只评估被填写的人工盲评证据，不自行生成评分，不把同一评审者的主观重复评分伪装成独立样本，也不证明模型参数已被训练。

## 5. 运行时应用与可追溯性

每个新案件开始时只读取 `active_rules`，并逐条核对当前案件的领域组合、实现路线、耦合关系和适用边界。采用规则时，在案件审计中记录规则 ID、版本、适用理由、本案证据和产生的具体变化；未采用也可记录冲突原因。禁止把规则文本直接当成说明书内容，所有拟写技术单元还必须通过 `drafting_evidence_check.py`。

规则应用后的用户纠正、审计失败、特色短语风险、事实越权、公式误判或图文不一致，应记录为新的失败观察。高影响回归应立即 `demote`；若状态本身需要恢复，使用晋级/降级前自动生成的快照执行 `rollback`。降级优先于等待“积累更多样本”。

## 6. 状态、隐私与并发安全

默认按案件或私有工作区保存 `evolution_state.json`，不要提交客户状态文件。状态只保存抽象观察、哈希、相对证据定位和审计元数据；源文本与附件仍留在案件材料目录。工具采用整文件原子替换、写入锁、快照和哈希链审计：

- 哈希链用于发现意外修改和断链，不是数字签名，也不能抵御有写权限的恶意篡改；状态目录仍需操作系统权限、备份和访问审计保护；
- 检测到并发或残留 `.learning_evolution.lock` 时失败关闭。只有确认没有写入进程后，才可人工删除残留锁；工具不按时间自动破锁；
- 证据引用只能是相对定位或不透明证据 ID；绝对路径、UNC、URL 和 `..` 路径穿越会被拒绝；
- 所有变更先校验完整状态，再原子提交；`--dry-run` 不写状态，晋级和回滚还必须显式确认人工批准。

工具不自动迁移未知 schema，也不自动修改本技能源码。升级工具前应备份状态，并先运行 `verify`。

## 7. 命令

以下示例中的 `learning-state` 应位于私有案件目录；输入 JSON 可先由 `template` 生成再人工填写：

```powershell
python tools/learning_evolution.py init --state-dir learning-state --owner "review-team"
python tools/learning_evolution.py verify --state-dir learning-state
python tools/learning_evolution.py status --state-dir learning-state

python tools/learning_evolution.py draft-observations `
  --ledger specification_learning_ledger.json

python tools/learning_evolution.py template --kind observation
python tools/learning_evolution.py record --state-dir learning-state `
  --input observation.json --reviewed-by "reviewer-id"

python tools/learning_evolution.py template --kind candidate
python tools/learning_evolution.py propose --state-dir learning-state `
  --input candidate.json --proposed-by "reviewer-id"

python tools/learning_evolution.py template --kind evaluation
python tools/learning_evolution.py evaluate --state-dir learning-state `
  --candidate-id cand-... --input heldout.json --reviewed-by "reviewer-b"
python tools/learning_evolution.py evaluate --state-dir learning-state `
  --candidate-id cand-... --input adversarial.json --reviewed-by "reviewer-c"

python tools/learning_evolution.py promote --state-dir learning-state `
  --candidate-id cand-... --approved-by "human-approver" `
  --reason "held-out and adversarial gates passed" --confirm-human-approval

python tools/learning_evolution.py demote --state-dir learning-state `
  --rule-id rule-... --by "reviewer-id" --reason "observed regression" `
  --evidence-id "case-2026-07/review-03"

python tools/learning_evolution.py rollback --state-dir learning-state `
  --snapshot-id snap-... --approved-by "human-approver" `
  --reason "restore pre-promotion active set" --confirm-human-approval
```

对 `init`、`record`、`propose`、`evaluate`、`promote`、`demote` 和 `rollback` 可先加 `--dry-run` 检查。运行后始终再次执行 `verify`；晋级后还应在新案件持续记录应用结果和纠正率。

## 8. 设计依据与适用取舍

少样本抽象部分借鉴的是方法原则，而不是把机器学习论文当成本技能有效性的证明：

- [Structure-Mapping Theory](https://onlinelibrary.wiley.com/doi/abs/10.1207/s15516709cog0702_3) 强调跨样本映射关系结构，而不是按表面属性或词汇相似度匹配；因此候选保存节点、关系边和逐样本映射；
- [Prototypical Networks](https://proceedings.neurips.cc/paper_files/paper/2017/hash/cb8da6767461f2812ae4290eac7cbc42-Abstract.html) 与 [MAML](https://proceedings.mlr.press/v70/finn17a.html) 说明少样本学习可以围绕可迁移表示或快速适配组织，但不能替代本任务自己的独立评测；
- [Human-level concept learning through probabilistic program induction](https://collaborate.princeton.edu/en/publications/human-level-concept-learning-through-probabilistic-program-induct/) 支持把概念表示为可组合结构；因此本机制把稳定关系与当前案件变量槽分离；
- [Self-Refine](https://openreview.net/attachment?id=S37hOerQLB&name=pdf) 展示了反馈迭代的可能性，但 [Large Language Models Cannot Self-Correct Reasoning Yet](https://openreview.net/forum?id=IkmD3fKBPQ) 和 [Case-Based or Rule-Based](https://proceedings.mlr.press/v235/hu24n.html) 表明无外部反馈的自我修订与规则归纳并不可靠。因此本机制不允许模型自行宣布进化成功，必须保留留一验证、外部留出、对抗样本、人工批准和快速降级。

本机制吸收了公开的文本技能优化与外部记忆项目中的共同原则：冻结基础模型、从执行轨迹提炼候选、在留出集上验证、保存谱系、人工批准部署并允许快速回退。可参考 [Microsoft SkillOpt](https://github.com/microsoft/SkillOpt)、[Sentient EvoSkill](https://github.com/sentient-agi/EvoSkill)、[Memento Skills](https://github.com/Memento-Teams/Memento-Skills)、[OpenSpace](https://github.com/HKUDS/OpenSpace) 和 [ACEForge](https://github.com/sudokrang/aceforge)。这些项目的任务与评测并不等同于中国专利起草，其公开结果不能直接证明本技能有效；因此这里采用更保守的跨案独立性、公式/法律敏感禁升、逐项无回退和人工批准规则。
