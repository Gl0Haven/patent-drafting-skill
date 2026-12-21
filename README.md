# patent-drafting

面向中国发明专利的端到端起草技能。它可以从论文、代码、技术交底书、**仿真/实验报告**、测试记录、图片、表格、Word/PPT/PDF 或混合材料中理解方案，先查新和审查材料，再与用户完成两次对齐，最后起草并审计申请文件。

## 输入建议

**推荐优先提供 PDF。** PDF 最能固定公式、图片、表格、分页和版式，是本技能进行逐页视觉审阅的基准格式。

- `.pdf`：抽取文本用于导航，并把每一页渲染为图片逐页审阅；
- `.doc/.docx/.docm/.rtf`：先用 Microsoft Word 或 LibreOffice 导出 PDF，再按 PDF 流程审阅；
- `.ppt/.pptx`：先导出 PDF，再检查每张幻灯片；
- 图片：将原图或多帧图像逐项规范化为 PNG，写入审阅索引，再查看标注、图例、坐标轴、单位和可辨性；
- 代码、日志、表格：使用对应工具检查实际数据流、配置、公式、隐藏内容和结果口径。

Word 转换失败时，技能会要求用户另存为 PDF，不会用纯文本解析替代完整审阅。原始材料不会被修改。

## 核心流程

1. 最小预检：只获取材料路径和目标交付物；
2. 材料接入：Office→PDF、PDF 全页/图片逐项渲染、视觉审阅、证据索引；
3. 初步技术图谱：问题—手段—效果、输入—处理—输出、事实/推断/未知；
4. 提问前查新与说明书学习：技能按 3—8 个可解释方向检索中文 CN 专利，每个方向最终推荐至少 5 件经同族去重且具有实质相关性的候选，并给出相关性说明、来源链接和建议下载项；用户从合法可访问的页面逐篇下载并汇总提供。默认只学习**说明书正文和说明书附图**，先重建章节功能和五层技术公开主链，再把单篇观察、同路线规律、同领域多路线规律、真实组合领域规律和跨领域通用写作逻辑分开；
5. 可选受控进化：把通过门禁的跨案经验表示为关系原型、样本映射、不变量和本案可变槽位，经留一推导、反例证伪、独立留出、对抗测试和人工批准后才启用；支持降级和回滚，不自动改写技能；
6. 独立材料审查 agent：检查完整性、合理性、可复现性、充分公开和专利支撑；
7. 发明人访谈：按风险每轮提出 1—3 个检索知情问题；支持用户不了解源材料的代写场景；
8. 创新性对齐：确认拟保护主题、区别特征、技术效果和创造性逻辑；
9. 起草对齐：确认权利要求类型、实施例、附图、脱敏范围和交付格式；
10. 起草与审计：权利要求、说明书、摘要、附图及视觉/一致性/支持性检查。

在两次对齐完成前，技能不会直接生成完整说明书。未知事实保留在“待发明人确认清单”，不会被自动补造。

当前默认**不自动从 CNIPA 下载专利全文**。技能先给出逐篇候选交接单（公开号、题名、官方/可核对来源、与本案的相关点、建议学习的章节和需下载的文件）。每个检索方向的最终推荐不得少于 5 件中文 CN 公开专利；同族重复、非 CN 文献和低相关文献不计数，原始命中、筛选后文献与最终推荐分别统计。这个数量只是候选交接的最低门槛，不能证明检索已经饱和，也不能替代停止条件或全文深读。用户自行遵守网站条款、登录要求和访问限制下载，再把文件汇总提供给技能。用户提供的样本可用于说明书写法学习，但默认不因此成为现有技术或法律证据；若案件结论需要依赖该专利，仍须另走原始公布文本身份与全文证据核验。

说明书学习不是摘几句模板。每个样本都要逐页重建章节功能、内容公开层次、技术问题—技术手段—技术效果、输入—处理—输出、实施例承接以及正文—附图对应，并从最终输出逆向检查必要输入、步骤、条件和未闭合项。每条学习结论必须回指页码、段落/公式附近文字或图号；只能迁移写作动作，不能复制他案事实、参数、术语或有辨识度的句子。

技能内置的[中国发明专利说明书抽象架构](references/specification-architecture.md)把范例中的共性压缩为可审计骨架：章节按“标题与技术领域—背景技术—发明内容—附图说明—具体实施方式—替代方案与保护范围”承担不同功能；方案按“技术问题模型—无公式或低符号总述—步骤机制—形式化细节—实施例实例化”逐层公开；全文同时闭合问题—手段—效果、输入—处理—输出、权利要求—说明书支持、正文—附图四条链。它是内容槽位和关系约束，不是可直接照抄的固定措辞。

多领域案件采用“可组合而不锁死”的学习方式。例如深度学习与通信结合时，候选池同时覆盖：真正公开二者耦合接口、数据流和协同作用的组合领域专利；深度学习及其不同实现路线的单领域专利；通信及其不同实现路线的单领域专利；以及用于验证通用说明书组织逻辑的相邻领域样本。各层可以交叉提供写作启发，但证明责任不同：分开的单领域样本不能拼成一个未经公开的跨域耦合关系，通用写作规律也不能补造本案技术内容。

所谓“可进化”不是训练神经网络，也不是让模型根据一次成功就永久自改。它把经验放在案件外部的脱敏状态中：2—5 个支持样本只能形成 `FEW_SHOT_HYPOTHESIS`，候选必须给出关系图、逐样本节点/边映射、全样本不变量、本案可变槽位、竞争假设、逐样本留一推导和三类证伪测试；再经历跨案独立性、无数据泄漏的留出/对抗评估、逐项无回退和人工批准。公式、法律或高风险经验只能作为审计提醒。完整机制见 [learning-evolution.md](references/learning-evolution.md)。

## 快速开始

### 1. 初始化环境

```powershell
pwsh -NoProfile -File .\tools\setup_env.ps1
```

脚本创建或修复 `patent-drafting` conda 环境，并安装材料处理、CNIPA 检索、公式/流程图和 DOCX 生成依赖。Linux/macOS 或已有 Bash 环境可改用 `bash tools/setup_env.sh`。

### 2. 初始化统一案件状态

每个案件先建立唯一的 `case_state.json`。它把材料、逐页审阅、公式链、查新、说明书学习、法律基线、模板、两次对齐、草稿和最终审计组织为依赖图：

```powershell
python tools/patent_case.py init `
  --case-dir "D:\case" --case-id "case-001" --mode full --owner "review-team"
python tools/patent_case.py status --case-dir "D:\case"
python tools/patent_case.py next --case-dir "D:\case"
```

只做说明书样本学习时，把 `--mode full` 改为 `--mode learning-only`。外部文件必须通过 `attach` 导入，随后用对应语义校验器 `verify`；文件出现只会进入 `PRESENT_UNVERIFIED`，不会自动视为通过：

```powershell
python tools/patent_case.py attach `
  --case-dir "D:\case" --artifact source_materials --source "D:\inputs"
python tools/patent_case.py verify `
  --case-dir "D:\case" --artifact source_materials --verifier "reviewer-id"
```

状态同时绑定文件哈希、语义校验结果、法律快照有效期和已解析模板指纹。上游材料、规则或模板变化后，所有依赖它的下游产物会沿依赖图变为 `STALE`；结构化硬门禁不能靠手工批准绕过。`next` 给出最早可继续动作，只有完整依赖图通过时 `package` 才允许生成交付包。

### 3. 建立材料清单并渲染全部 PDF 页面

```powershell
conda run --no-capture-output -n patent-drafting python tools/material_intake.py `
  "D:\path\to\report.docx" "D:\path\to\figures.pdf" `
  --output-dir "D:\path\to\patent_intake"
```

输出包括：

- `material_manifest.json`：来源/转换件 SHA-256、转换与渲染参数、页数和错误；
- `materials/<source_id>/converted.pdf`：Office 转换件；
- `materials/<source_id>/pages/page-*.png` 或 `image-*.png`：PDF 页或独立图片/帧的规范化渲染图；
- `materials/<source_id>/page_index.json`：逐项待审阅索引；
- `materials/<source_id>/extracted_text.md`：仅用于导航的文本。

工具会把每个视觉项标记为 `PENDING`。渲染成功不等于已经视觉审阅；同批任一来源接入失败时，整批门禁仍不通过。

### 4. 写入并校验逐项审阅账本

实际逐项查看 PNG 后，建立 `page_review.json`；每项写具体笔记，再执行：

```powershell
conda run --no-capture-output -n patent-drafting python tools/material_review.py apply `
  --manifest "D:\path\to\patent_intake\material_manifest.json" `
  --review-file "D:\path\to\page_review.json" `
  --reviewer "agent-or-human-id"

conda run --no-capture-output -n patent-drafting python tools/material_review.py check `
  --manifest "D:\path\to\patent_intake\material_manifest.json"
```

`check` 同时核验所有来源成功状态，源文件/PDF、页面索引和渲染项哈希，以及审阅笔记、计数和完成标记。任何证据文件变化后，旧审阅不会被当作有效结论。

### 5. 校验候选清单并提供说明书学习材料

技能先建立 `work/prior_art_candidates.json`。每个已声明检索方向至少保留 5 件方向内专利族去重的 `HIGH/MEDIUM` 中文 CN 候选，并分别记录原始命中数、完成筛选数和最终推荐数：

```powershell
python tools/prior_art_candidate_check.py --print-template
python tools/prior_art_candidate_check.py "D:\case\work\prior_art_candidates.json"
```

未输出 `PASS` 时，候选清单不能标为交接完成。某方向不足 5 件时，应真实扩展同义词/上位概念、IPC/CPC、引证/申请人/相邻技术路线并记录；仍不足则保留 `INSUFFICIENT_CANDIDATES` 和失败状态，不能拿同族、非 CN 或低相关文献补位。跨方向复用必须分别说明相关理由，全局统计仍去重。达到 5 件不等于可以停止检索；停止仍取决于新增查询、分类号和引证是否继续改变最近现有技术或区别特征判断。

候选门禁通过后，技能返回中文 CN 专利候选交接单。用户从中逐篇下载并提供对应文件；默认学习包必须同时包含：

- `DESCRIPTION`：说明书正文；
- `DESCRIPTION_DRAWINGS`：说明书附图，不以摘要附图代替。

对这些文件重复执行上面的材料接入和逐页审阅流程，然后建立 `specification_learning_ledger.json`：

```powershell
python tools/specification_learning_check.py --print-template
python tools/specification_learning_check.py "D:\path\to\specification_learning_ledger.json"
```

学习账本必须覆盖四类可核查结果：

- **写作风格**：章节如何承接、概括层和展开层如何配合，而不是统计连接词或模仿句皮；
- **写作内容**：技术对象、必要手段、关系、参数/边界、实施例和效果证据分别公开到什么粒度；
- **写作需求**：清楚完整、问题—方案—效果、章节功能、图文一致和用语清晰是否满足；样本缺陷也要记录，不能照抄；
- **写作逻辑**：同时重建问题—手段—效果、输入—处理—输出，并从输出逆推前置状态、操作和条件。

校验器还会检查材料清单哈希、全部学习页的视觉审阅状态、页级引用、正文—附图映射和迁移边界；多篇样本必须逐篇完成全部章节、内容、逻辑、逆向重建、图文、要求和反事实分析，不能跨样本凑数。单篇样本只能产生 `SINGLE_EXEMPLAR_OBSERVATION`；至少两个独立专利族、两个不同公开（公告）号和两个不同样本文档指纹共同支持时才可标为 `FIELD_PATTERN`。进入长期候选时还必须把抽象关系逐篇映射回样本，完成留一推导并用词汇诱饵、关系调换和必要槽位缺失三类反例证伪。`PASS` 只证明学习过程可审计，不自动证明技术解释或法律判断正确。

#### 5.1 组合领域、同领域多路线与交叉迁移

账本可为每个样本登记 `domain_profile`：`domains` 描述领域键、在方案中的角色和具体实现路线，`integration_links` 描述由该样本原页证据支撑的跨域耦合。领域名不是隔离墙，而是迁移时的适用性坐标；候选规则须显式选择：

- `CASE_ONLY`：仅保留本样本观察，不晋级；
- `SAME_ROUTE`：只适用于相同领域和相同实现路线；
- `SAME_DOMAIN`：提炼领域级规律，支持样本必须来自同一领域且至少覆盖两种实现路线；
- `COMPOSITE_DOMAIN`：提炼组合领域规律，每个支持样本必须同时包含全部目标领域，并由样本内证据形成连通的耦合图；
- `CROSS_DOMAIN_GENERAL`：从至少三个不同领域提炼通用风格、公开要求或写作逻辑，不允许迁移 `CONTENT` 类技术内容。

因此，单领域样本可以帮助理解各自模块如何公开、参数如何分层、实施例如何展开；只有真实组合样本才能证明领域之间如何连接。同一领域也不能视为一种固定实现：端到端学习、分阶段学习、监督、无监督或不同信号处理链应分别登记路线，在足够路线覆盖后才能声称是领域通用写法。

#### 5.2 起草前的本案材料证据门禁

从大量专利中总结出的通用逻辑只决定“如何组织和检查”，不决定“本案有什么”。在任何技术事实、参数、公式关系、结构关系、图文关系或技术效果写入草稿前，建立并校验 `drafting_evidence_ledger.json`：

```powershell
python tools/drafting_evidence_check.py --print-template
python tools/drafting_evidence_check.py "D:\path\to\drafting_evidence_ledger.json"
```

只有当前案件材料明确记载且逐项定位，或用户通过可追溯记录明确确认的技术单元，才可标为 `ADOPT`。材料缺失或冲突时必须客观写入 `gap_note`，并保持 `HOLD`、`OMIT` 或 `ASK_USER`；参考专利、领域常识、单篇观察和 `ACTIVE` 规则均不能替代本案证据。`WRITING_MOVE` 可以引用学习规则，但不得伪装成技术事实。

如果还要学习权利要求书、摘要、摘要附图或著录项目，用户必须**另行明确提出并提供对应文件**；技能会把额外范围记录在 `scope_authorization` 中。没有明确授权时，这些部分即使混在下载包里也不纳入学习。

仓库保留 CNIPA 单篇监督式接收工具供特殊场景选用，但它不是默认路径，也不承诺可以越过登录、安全防护或站点限制。任何登录、验证码和下载点击均由用户本人完成；工具不得批量、规避限制或反复触发风控。完整边界见 [cnipa-compliant-acquisition.md](references/cnipa-compliant-acquisition.md)。

### 6. 可选：建立受控进化状态

先确认学习账本为 `PASS`，再生成观察草案。草案不是可直接登记的结论，必须由审阅者回到原页完成语义归因、风险分类与脱敏：

```powershell
python tools/learning_evolution.py init `
  --state-dir "D:\private-case\learning-state" --owner "review-team"

python tools/learning_evolution.py draft-observations `
  --ledger "D:\path\to\specification_learning_ledger.json"

python tools/learning_evolution.py verify `
  --state-dir "D:\private-case\learning-state"
```

只有至少两个独立案件、专利族、公开（公告）号和文档指纹支持的候选，才可进入评估；候选还必须满足所选迁移范围的领域、路线或组合耦合门槛。候选 schema 2 必须完整记录 `epistemic_level`、`structural_prototype`、`sample_mappings`、`invariants`、`variable_slots`、`rival_hypotheses`、`derivation_checks` 和 `falsification_tests`；2—5 个支持样本只允许 `FEW_SHOT_HYPOTHESIS`，更多样本才可进入多样本级别。随后分别通过未参与支持集的 `HELD_OUT` 与 `ADVERSARIAL` 评估，并由人工显式批准后才能成为 `ACTIVE`。schema 1 旧候选可只读验证和回滚，但不能新建。状态只保存抽象规则、哈希和相对证据引用，不保存原文、凭据、URL 或绝对路径。发现回归立即降级；并发/残留锁必须在确认无写入进程后人工处理。完整命令、指标与回滚边界见 [learning-evolution.md](references/learning-evolution.md)。

### 7. 纵向验证“是否真的变好”

候选规则的单次留出测试只决定它能否晋级；长期成效还要在多个时间批次、领域和修订轮次上做脱敏成对盲评：

```powershell
python tools/evolution_effectiveness.py template --output effectiveness_input.json
python tools/evolution_effectiveness.py validate-input --input effectiveness_input.json
python tools/evolution_effectiveness.py evaluate `
  --input effectiveness_input.json --output evolution_effectiveness_report.json `
  --min-pairs 5 --min-cohort 2 --alpha 0.05
python tools/evolution_effectiveness.py verify-report `
  --input evolution_effectiveness_report.json
```

报告同时比较来源绑定、风格/内容/公开要求/逻辑、图文一致、无依据断言、公式关系误判、特色短语重合和用户纠正率，并用精确成对符号检验判断 `IMPROVING`、`INCONCLUSIVE`、`REGRESSION` 或 `INSUFFICIENT`。只有 `IMPROVING` 可作为最终案件门禁的通过证据，而且仍须人工决定是否晋级；工具不会自行改写技能。

### 8. 法律快照与呈现模板

法律基线先验证内置清单，再逐个访问 CNIPA 官方来源生成带有效期的最小快照。快照只记录 URL、访问时间、状态和摘要哈希，不保存响应正文；最终法律确认必须由有资格的人员显式完成：

```powershell
python tools/legal_baseline.py validate `
  --manifest legal\cn-invention-legal-baseline.json
python tools/legal_baseline.py snapshot `
  --manifest legal\cn-invention-legal-baseline.json `
  --output "D:\case\evidence\legal_snapshot.json"
python tools/legal_baseline.py verify-snapshot `
  --manifest legal\cn-invention-legal-baseline.json `
  --snapshot "D:\case\evidence\legal_snapshot.json"
python tools/legal_baseline.py confirm `
  --manifest legal\cn-invention-legal-baseline.json `
  --snapshot "D:\case\evidence\legal_snapshot.json" `
  --output "D:\case\evidence\legal_baseline_report.json" `
  --confirmed-by "patent-professional-id" --confirm-current-law
```

律所或团队的版式差异使用受限配置表达，不复制一份分叉脚本：

```powershell
python tools/template_profile.py resolve `
  --profile-id law-firm-example --profiles-dir profiles `
  --output "D:\case\evidence\template_profile_resolved.json"
python tools/template_profile.py verify-resolved `
  --profile "D:\case\evidence\template_profile_resolved.json"
python tools/md_to_docx.py -i draft.md -o draft.docx `
  --render-profile "D:\case\evidence\template_profile_resolved.json"
```

配置只能改变受允许的标题、字体、页边距和交付命名；被锁定的法律/实质约束不能覆盖。模板或其继承链变化会使既有 DOCX、视觉审阅和最终审计失效。

### 9. 调用技能

示例：

```text
请使用 $patent-drafting，从这些仿真报告和代码中挖掘并起草一件中国发明专利。请先完成材料逐页审阅，识别组合领域、各领域实现路线和材料中真实存在的耦合关系，再按组合领域、单领域多路线和跨领域通用逻辑检索中文 CN 专利并给我逐篇下载清单；我提供说明书正文和说明书附图后，你再完成可追溯的写法学习、本案证据门禁并向我确认关键问题。
```

## 输出物

按任务裁剪，完整案件通常包含：

- 材料清单、逐页审阅记录和技术图谱；
- 查新矩阵、`work/prior_art_candidates.json`、每方向至少 5 件的候选门禁输出、中文 CN 专利候选交接单，以及用户提供文件的来源/范围记录；案件需要时另附原始公布文本与现有技术证据账本；
- `specification_learning_ledger.json`、说明书学习报告、组合领域/实现路线画像、页级依据、单篇观察/跨族规律分类及本案迁移动作；
- `drafting_evidence_ledger.json`、已采用技术单元的本案来源/确认记录及未补造的客观缺口清单；
- 启用受控进化时：私有 `evolution_state.json`、校验摘要、实际采用的规则 ID/版本及本案适用性记录；
- `case_state.json`、各产物哈希/验证记录、上游变更造成的失效传播记录；
- `legal_snapshot.json`、人工确认的 `legal_baseline_report.json` 和已解析的 `template_profile_resolved.json`；
- 有足够跨案数据时的 `evolution_effectiveness_report.json`；数据不足时明确保留 `INSUFFICIENT`，不伪造改善结论；
- 独立材料完整性/合理性审查报告；
- 创新性对齐卡、起草对齐卡及确认记录；
- 权利要求书、说明书、摘要、说明书附图草稿，以及从说明书附图中指定的摘要附图；
- 待发明人确认清单与最终审计报告。

## 目录结构

```text
patent-drafting/
├── SKILL.md
├── README.md
├── agents/
│   ├── material-reviewer.md
│   └── openai.yaml
├── references/
│   ├── material-intake-and-review.md
│   ├── prior-art-and-eligibility.md
│   ├── cnipa-compliant-acquisition.md
│   ├── fulltext-and-writing-learning.md
│   ├── specification-architecture.md
│   ├── learning-evolution.md
│   ├── workflow-quality-gates.md
│   ├── application-package-and-format.md
│   ├── spec-writing.md
│   ├── figure-drafting.md
│   └── disclosure-writing.md
├── legal/
│   └── cn-invention-legal-baseline.json
├── profiles/
│   ├── cnipa-default.json
│   └── law-firm-example.json
├── evals/
│   ├── golden_cases.json
│   └── golden_reviews/
├── templates/
│   └── specification_architecture.json
└── tools/
    ├── patent_case.py
    ├── legal_baseline.py
    ├── template_profile.py
    ├── evolution_effectiveness.py
    ├── golden_case_runner.py
    ├── material_intake.py
    ├── material_review.py
    ├── cnipa_epub_*.py
    ├── cnipa_publication_download.py / cnipa_access_policy.py
    ├── patent_fulltext_fetch.py / prior_art_evidence_check.py
    ├── specification_learning_check.py
    ├── specification_architecture_check.py
    ├── drafting_evidence_check.py
    ├── learning_evolution.py
    ├── tests/test_patent_case.py
    ├── tests/test_legal_baseline.py
    ├── tests/test_template_profile.py
    ├── tests/test_evolution_effectiveness.py
    ├── tests/test_golden_case_runner.py
    ├── tests/test_specification_architecture_check.py
    ├── tests/test_learning_evolution.py
    ├── case_matcher.py
    ├── patent_figures*.py
    ├── md_to_docx.py / docx_to_md.py / pptx_to_md.py
    ├── math_render.py / mermaid_render.py
    └── setup_env.ps1 / setup_env.sh / requirements*.txt
```

## 官方基线

本技能的当前规则基线包括：

- [《中华人民共和国专利法》第二十六条等](https://www.cnipa.gov.cn/art/2020/11/23/art_524_171347.html)；
- [《中华人民共和国专利法实施细则》](https://www.cnipa.gov.cn/art/2023/12/21/art_98_189197.html)；
- [《专利审查指南》（2023）](https://www.cnipa.gov.cn/art/2023/12/21/art_526_189193.html)；
- [CNIPA《专利审查指南》修改解读（2025，2026-01-01 起施行）](https://www.cnipa.gov.cn/art/2025/12/4/art_66_202935.html)；
- [CNIPA《专利审查指南》修改决定（局令第84号）](https://www.cnipa.gov.cn/art/2025/11/13/art_526_202559.html)；
- [CNIPA 专利公布公告系统用户手册](https://ggfw.cnipa.gov.cn/PatentCMS_Center/uploads/1/doc/public/202301/20230109154433_rqsyxuk93c.pdf)；
- [CNIPA 电子申请文件 XML 格式实施清单](https://www.cnipa.gov.cn/art/2025/11/12/art_75_202551.html)。

`legal/cn-invention-legal-baseline.json` 是可机读的来源清单，不是永久正确的法律结论。提交前仍应生成新快照、由人员确认 CNIPA 当日规则、客户端和官方表格要求，并保留确认者与时间。本项目不是法律意见，关键案件建议由中国专利代理师复核。

## 安装

把整个目录复制到所用工具的技能目录：

| 工具 | 技能目录 |
|---|---|
| Claude Code | `~/.claude/skills/patent-drafting` |
| Codex | `~/.agents/skills/patent-drafting`（已装在 `~/.codex/skills/` 的可以不动） |
| Antigravity | `~/.gemini/config/skills/patent-drafting` |
| 只给单个项目用（Codex、Antigravity） | `<项目根>/.agents/skills/patent-drafting` |

不要把 `tools/puppeteer-config.json` 跨机器复制；它包含机器本地浏览器路径，应由 `tools/setup_env.ps1`（或 `setup_env.sh`）重建。

## License

本项目原创部分采用 [MITNC-1.0](LICENSE)（MIT + NO CLAUDE）。第三方材料保留各自的许可与署名。 详见 [NOTICE](NOTICE)。
