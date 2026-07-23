# tools / 工作流脚本

`patent_case.py` 是案件级统一编排入口；其他脚本是它调用或登记的确定性门禁与转换工具。技能规则仍以 `SKILL.md`、`agents/` 与 `references/` 为准。任何脚本输出都不能替代逐页视觉审阅、领域专家的公式判断、人员法律确认或最终 PDF 复核。

当前默认的同领域说明书学习流程不调用自动下载：Agent 先划分 3—8 个可解释检索方向，每个方向至少给出 5 个方向内同族去重、相关性为 `HIGH/MEDIUM` 的中文 CN 专利候选，并附选择理由、检索来源和建议下载项；用户从合法来源逐篇下载并汇总提供；Agent 仅对用户提供的说明书正文与说明书附图逐页学习，并用 `specification_learning_check.py` 验证是否真正提炼出写作风格、写作内容、公开要求和写作逻辑。权利要求书、摘要等其他组成部分只有在用户明确要求学习且实际提供后才纳入。下述 CNIPA 浏览器工具只是用户明确要求时的可选辅助能力。

## patent_case.py — 统一案件状态、依赖门禁与失效传播

```powershell
python tools/patent_case.py init `
  --case-dir "D:\case" --case-id "case-001" --mode full --owner "review-team"
python tools/patent_case.py status --case-dir "D:\case"
python tools/patent_case.py next --case-dir "D:\case"
```

- `full` 管理从源材料到最终交付的完整依赖图；`learning-only` 只管理样本接入、逐页审阅、说明书学习和黄金回归；
- `attach` 把单个文件或目录复制进预设案件位置并记录 SHA-256；路径穿越、符号链接和未声明产物会被拒绝；
- `verify` 运行产物自己的语义校验器。仅有文件时状态为 `PRESENT_UNVERIFIED`，不能手工伪装为 `PASS`；
- 上游哈希变化、语义复验失败、法律快照过期或模板指纹变化，会把所有依赖产物递归标为 `STALE`；
- `approve` 只适用于明确规定为人工审阅的产物，不能绕过结构化硬门禁；
- `package` 仅在全部适用产物通过且无过期/失效项时生成交付包。

常用命令：

```powershell
python tools/patent_case.py attach `
  --case-dir "D:\case" --artifact source_materials --source "D:\inputs"
python tools/patent_case.py verify `
  --case-dir "D:\case" --artifact source_materials --verifier "reviewer-id"
python tools/patent_case.py invalidate `
  --case-dir "D:\case" --artifact source_materials --reason "source corrected"
python tools/patent_case.py package `
  --case-dir "D:\case" --output "D:\case-delivery.zip"
```

## legal_baseline.py — CNIPA 法律基线快照与人工确认

```powershell
python tools/legal_baseline.py validate `
  --manifest legal\cn-invention-legal-baseline.json
python tools/legal_baseline.py snapshot `
  --manifest legal\cn-invention-legal-baseline.json `
  --output "D:\case\evidence\legal_snapshot.json"
python tools/legal_baseline.py verify-snapshot `
  --manifest legal\cn-invention-legal-baseline.json `
  --snapshot "D:\case\evidence\legal_snapshot.json"
```

工具按清单顺序访问白名单中的 CNIPA HTTPS 页面；不携带登录信息、不并发、不重试、不绕过验证，也不保存响应正文。默认快照有效期为 30 天。`HTTP 200` 只证明抓取时该来源可访问，不能证明某项法律解释正确。正式使用前由人员阅读当前来源并显式确认：

```powershell
python tools/legal_baseline.py confirm `
  --manifest legal\cn-invention-legal-baseline.json `
  --snapshot "D:\case\evidence\legal_snapshot.json" `
  --output "D:\case\evidence\legal_baseline_report.json" `
  --confirmed-by "patent-professional-id" --confirm-current-law
```

## template_profile.py — 受限律所/团队版式配置

```powershell
python tools/template_profile.py resolve `
  --profile-id law-firm-example --profiles-dir profiles `
  --output "D:\case\evidence\template_profile_resolved.json"
python tools/template_profile.py verify-resolved `
  --profile "D:\case\evidence\template_profile_resolved.json"
```

配置支持单继承并生成完整解析结果和指纹；循环继承、目录逃逸、未知字段、锁定约束覆盖或解析结果篡改会失败关闭。配置只控制允许的呈现项，不改变实质披露、法律边界、权利要求支持、公式链和未知事实处理。

## golden_case_runner.py — 两类真实样例回归

```powershell
python tools/golden_case_runner.py validate
python tools/golden_case_runner.py run `
  --sample-dir "C:\path\to\patent_sample" `
  --output "D:\case\evidence\golden_regression_report.json"
```

内置目录只保存样例身份、预期能力和脱敏审阅结论，不保存原始专利全文或绝对路径。当前两个黄金样例分别覆盖机械结构/动作链，以及公式密集的 AI＋通信数据链。运行器校验 PDF 身份、页数、说明书/附图覆盖和审阅结论完整性；它不能代替当前案件的逐页阅读，也不能把两个样例的具体事实迁入草稿。

## material_intake.py — 任意材料清单、Office→PDF、PDF 全页/图片逐项渲染

```powershell
conda run --no-capture-output -n patent-drafting python tools/material_intake.py `
  "D:\path\to\report.docx" "D:\path\to\figures.pdf" `
  --output-dir "D:\path\to\patent_intake"
```

- PDF：每页输出 PNG、文本导航和 `page_index.json`；
- Word/PowerPoint：Windows 优先用 Office COM 导出 PDF，失败后尝试 LibreOffice；宏文件仅在能确认 Office 强制禁用宏时打开，不安全回退；
- 图片：原图或多帧图像逐帧规范化为 PNG，写入与 PDF 相同结构的待审阅索引；代码/日志建立文本索引，电子表格与不支持格式会显式提示专用审阅；
- 原文件不修改；已有同一来源输出默认拒绝覆盖，确认重建时使用 `--overwrite`；
- 视觉项状态初始为 `PENDING`，渲染成功不等于视觉审阅完成。
- 清单保存源文件/PDF、页面索引和每个渲染项的 SHA-256，以及转换器、转换时间、渲染器和 DPI；自动转换不执行宏，也不把无法证明的外部链接状态写成已确认事实。

依赖：`pip install -r tools/requirements.txt`。Word/PPT 转换还需要本机 Microsoft Office 或 LibreOffice。

## material_review.py — 应用并核验逐项视觉审阅账本

逐项实际查看 PDF 页或独立图片/帧后，建立单独的审阅 JSON；不得直接手改 `page_index.json` 把视觉项批量标为已审阅。每项必须有具体 `notes`。

```powershell
conda run --no-capture-output -n patent-drafting python tools/material_review.py apply `
  --manifest "D:\path\to\patent_intake\material_manifest.json" `
  --review-file "D:\path\to\patent_intake\visual_review.json" `
  --reviewer "reviewer-id"

conda run --no-capture-output -n patent-drafting python tools/material_review.py check `
  --manifest "D:\path\to\patent_intake\material_manifest.json"
```

`check` 会拒绝任何失败来源，并复核源文件/PDF、页面索引和每个渲染项的哈希，以及文件存在性、连续编号、审阅状态、具体笔记和覆盖率。默认拒绝覆盖已有审阅记录；确需更正时显式使用 `--replace-reviewed`，历史仍保留在 manifest 的审阅账本中。

## formula_chain_check.py — 公式关系证据账本门禁

材料含相互关联公式、分段/迭代/优化关系、矩阵或张量规则、隐含前提时，先按 `references/formula-chain-review.md` 建立账本，再运行：

```powershell
python tools/formula_chain_check.py formula_chain_ledger.json `
  --manifest "D:\path\to\patent_intake\material_manifest.json"
python tools/formula_chain_check.py --print-template
```

正式校验必须传入 `--manifest`。当前模板为 `schema_version: 2`。校验器会先确认清单已完整审阅、公式存在性分拣无 `UNCERTAIN`、账本记录的清单 SHA-256 与当前文件一致，并要求账本的公式来源位置与清单逐式枚举结果完全相同且不被多个节点重复占用；符号、公式来源性质、语义剖面、依赖边、终端输出和 issue 的证据既要绑定当前材料来源，也要与所属公式或边的端点局部相连。随后拒绝审阅者假设冒充事实、派生式无推导验证、代码反推式无代码追踪、八类语义剖面缺失或存在 `UNKNOWN/CONFLICT`、语义仅由不相容测试虚假覆盖、目标/更新/归一化/经验关系缺少专门语义检查、未登记符号、缺失或重复的生产者—消费者边、未继承的上游假设/输出条件、伪造反馈边、反馈环初始化/固定量/更新量/顺序/终止信息不全、无去向输出、无证据的笼统 `PASS`、独立逆向重建不完整和未关闭的关键问题。除材料确实没有实现可对照时 `source_code_alignment` 可为 `NA` 外，其余逐式核验不得以 `NA` 跳过。每个公式节点必须分别通过边界、量纲/形状，以及数值抽查/推导/反事实至少一种对抗检查；任何当前 `FAIL` 都阻断门禁。`--allow-unbound` 仅供模板/中间结构诊断。校验器只证明审阅记录形成了可追责、可证伪的结构闭环，不自动证明公式数学上正确，也不替代逐式来源核验或领域专家确认。

## 国知局公布公告检索（epub.cnipa.gov.cn，阶段 3 查新入口）

检索结果先写入 `work/prior_art_candidates.json`，再运行候选硬门禁：

```powershell
python tools/prior_art_candidate_check.py --print-template
python tools/prior_art_candidate_check.py `
  "D:\case\work\prior_art_candidates.json"
```

`prior_art_candidate_check.py` 强制每个方向至少有 5 个方向内同族去重的中文 CN `HIGH/MEDIUM` 候选，并分开记录原始命中数、筛选后数量和最终推荐数；非 CN、`LOW`、缺少可追溯来源或同族重复均不能计数。跨方向复用只有在确实同时相关且逐方向写明理由时才允许，最终汇总仍按专利族去重。某方向不足 5 件时须继续扩展同义词/上位概念、IPC/CPC、引证/申请人和相邻技术路线；仍不足则标记 `INSUFFICIENT_CANDIDATES` 并保持失败，不能用低相关文献凑数。每方向 5 件只是候选交接下限，不是检索饱和、现有技术覆盖充分或全文已经核验的证明；后续用于写作学习的全文应从最近似专利族中另行筛选，并由用户合法下载。

| 脚本 | 作用 |
|------|------|
| **`cnipa_epub_search.py`** | 阶段 3 的 CNIPA 辅助入口：拉取 + 解析，**不写结果页 HTML 落盘**；Agent 按 `references/prior-art-and-eligibility.md` 迭代检索、保留检索日志并自行合并 JSON；脚本在单次命令多词时也会进程内循环检索并合并；stdout 仅一行 `EPUB_HITS_JSON:`，stderr 的 `EPUB_*` 为 ASCII。 |
| **`cnipa_epub_crawler.py`** | 仅 Playwright 拉取并**默认保存**结果页 HTML；stdout 亦含 **`EPUB_HITS_JSON:`**。 |
| **`cnipa_epub_parse.py`** | 仅解析已保存的 HTML：`python tools/cnipa_epub_parse.py path/to/_last_result_xxx.html`；字段含标题、公开号、链接、**`abstract`**（若有）。 |

依赖：`pip install -r tools/requirements-cnipa.txt` 与 `python -m playwright install chromium`。环境变量见各脚本文件头。默认结果 HTML 落在 **`tools/_last_result_*.html`**（已 `.gitignore`）。

抓取失败或解析无命中时，Agent 按 **`references/prior-art-and-eligibility.md`** 降级网页检索并记录来源和失败证据。以上三个脚本只定位候选及摘要，**不下载、拼接或核验专利全文**。

## cnipa_publication_download.py — 国知局单篇监督式获取（可选、非默认）

本工具控制可见浏览器，**一次运行只接受一个 CN 公开号**。用户在国知局官方页面自行完成检索、选择文献、登录或验证码；工具不读取或填写凭据/验证码，不复用 Cookie，不探测隐藏接口，不并发、不批量，也不在 401/403/412/429/503、验证码、频率/安全防护提示后自动重试。正式运行前必须显式确认已阅读并接受当次站点条款：

```powershell
python tools/cnipa_publication_download.py --dry-run CN123456789A
python tools/cnipa_publication_download.py `
  --accept-cnipa-site-terms `
  --output-dir fulltext `
  CN123456789A
```

若出现“业务访问触发安全防护规则，请刷新页面后访问业务”，立即停止且不按页面提示自动刷新。若 PSS `/retrieveList` 已加载完成但标题和正文持续空白至少 5 秒，也停止本轮：该现象可能来自前端、网络、服务或访问控制，不能断言就是 WAF，更不能断言检索成功。工具会自动生成 `MANUAL_DOWNLOAD_REQUIRED` 交接单；也可离线复现交接并在用户手工下载后导入：

```powershell
python tools/cnipa_publication_download.py `
  --portal pss `
  --output-dir fulltext `
  --manual-handoff-reason "PSS 结果页持续空白；未刷新或重试" `
  CN123456789A

python tools/cnipa_publication_download.py `
  --local-artifact "C:\Downloads\CN123456789A.pdf" `
  --output-dir fulltext `
  CN123456789A
```

人工下载应优先取得完整 PDF/ZIP，默认学习硬要求为说明书正文和说明书附图；其余组成部分尽力取得。离线导入只复制文件并校验副本的大小与 SHA-256，来源标记为 `USER_SUPPLIED_UNVERIFIED_ORIGIN`，不保存原文件绝对路径，也不把结构完整误报为官方来源或法律证据已核验。外层文件名和 ZIP 内路径中的公开号只记为候选线索；文件可被任意重命名，只有工件正文命中公开号才可通过机器身份门禁，而且仍须逐页视觉确认。用户提供的材料在说明书学习门禁通过后可以标为 `USER_SUPPLIED_LEARNING_ONLY`，但仍不能承担现有技术、法律状态或官方来源证明。

优先在国知局公布公告系统中勾选“摘要信息、全文文本、全文图像”等可用下载项；若使用专利检索及分析系统，可加 `--portal pss`。下载包必须逐篇、逐文件进入结构审计。**说明书正文与说明书附图是本技能的硬门槛**；权利要求书、摘要、摘要附图、著录页和更正文按“尽量获取”记录。这里的附图专指说明书附图；该硬门槛是用户指定的工作流质量标准，不表示法律上每件发明公布都必须具有附图。

脚本只能给出 `CNIPA_PACKAGE_STRUCTURALLY_COMPLETE_PENDING_VISUAL_REVIEW`、`CNIPA_PACKAGE_ACQUIRED_PENDING_MANUAL_STRUCTURE_REVIEW` 或 `CNIPA_PACKAGE_INCOMPLETE_MISSING_REQUIRED_COMPONENTS`，并始终把 `eligible_for_writing_exemplar` 置为 `false`。脚本之后必须另走门禁：说明书写法学习用 `specification_learning_check.py`，法律全文证据用 `prior_art_evidence_check.py`；前者通过不能升级为 `FULLTEXT_VERIFIED`。完整规则见 `references/cnipa-compliant-acquisition.md`。

## patent_fulltext_fetch.py — 已知官方直链的安全获取

本工具只接收已经人工确认合法、无需登录/验证码/付费绕过的单个直接 PDF URL：

```powershell
python tools/patent_fulltext_fetch.py `
  "https://data.epo.org/.../document.pdf" "fulltext\EPxxxx.pdf"
```

默认仅允许 HTTPS、公网地址和同主机重定向，并检查下载大小、PDF 文件头和每页可解析性；拒绝 HTML 登录页/验证码页、伪 PDF、私网目标、跨主机重定向和默认覆盖。成功输出固定状态 `ARTIFACT_ACQUIRED_NOT_FULLTEXT_VERIFIED`：它只证明本次拿到了可解析 PDF，不证明文献身份、章节齐全或逐页读完。站点需要交互时回到官方网页手工下载或请用户提供文件，不得用参数规避访问控制。

若企业或沙箱 DNS 把公开域名映射到 RFC 2544 的 `198.18.0.0/15`，可在确认
URL 主机确为官方来源后显式加 `--allow-benchmark-proxy`。该选项仍拒绝回环、
RFC1918 和链路本地地址；不要用更宽的 `--allow-private-host` 处理公开网络下载。

## prior_art_evidence_check.py — 法律全文证据门禁

先生成结构模板，再填入真实文件与逐页审阅证据：

```powershell
python tools/prior_art_evidence_check.py --print-template
python tools/prior_art_evidence_check.py prior_art_evidence_ledger.json
```

校验器会重新计算 PDF 的 SHA-256、字节和页数，检查文献身份、逐页视觉覆盖、原始页精确引用及摘录可定位性。每篇文献的著录信息、摘要、权利要求书、说明书正文和说明书附图都必须逐项登记；其中说明书正文与说明书附图必须为 `PRESENT`，其余项目若确实未取得或不适用，必须写明原因。只有输出 `PASS` 才可把文献记为 `FULLTEXT_VERIFIED`。校验通过证明法律证据链记录完整，不自动证明法律结论、OCR 文本法律权威性或技术判断正确，也不替代说明书写法学习门禁。

## specification_learning_check.py — 说明书真实学习门禁

默认只学习用户提供的说明书正文和说明书附图。先生成模板，再把每条分析绑定到当前材料清单中的来源、SHA-256、页码/段落或图号：

```powershell
python tools/specification_learning_check.py --print-template
python tools/specification_learning_check.py specification_learning_ledger.json
```

账本自身通过 `material_manifest.path` 和 `material_manifest.sha256` 绑定材料清单。校验器要求每个样本用自己的 `sample_id` 和来源定位，独立完成章节功能图、内容公开图、问题—手段—效果链、输入—处理—输出链、逆向重建、正文—附图对应、样本质量判断、要求检查和三类反事实检查；不得跨样本凑齐矩阵。学习结论必须覆盖 `STYLE`、`CONTENT`、`REQUIREMENT`、`LOGIC` 四类，并逐条说明原页依据、适用边界、可迁移写作动作和禁止复制的内容。单篇样本只能记为 `SINGLE_EXEMPLAR_OBSERVATION`，不能冒充领域规律；`FIELD_PATTERN` 至少需要两个独立专利族、两个不同公开（公告）号和两个不同样本文档指纹。用户未明确要求或未提供的权利要求书、摘要等组成部分会被拒绝进入学习范围。

组合发明可在每篇样本中增加 `domain_profile`，记录多个领域的角色、具体实现路线及有同篇证据的 `integration_links`。迁移计划可选择 `CASE_ONLY`、`SAME_ROUTE`、`SAME_DOMAIN`、`COMPOSITE_DOMAIN` 或 `CROSS_DOMAIN_GENERAL`：同领域规律必须覆盖至少两条路线，组合领域规律必须由每篇真实组合样本的连通耦合关系支撑，分开的单领域样本不能冒充组合证据；跨领域通用规则只能是 `STYLE`、`REQUIREMENT` 或 `LOGIC`。没有这些新字段的旧账本继续兼容，但不会获得新范围门禁的证明力。

`PASS` 证明学习记录具有可追溯、可反驳的结构，能区分“学到的写法”“样本本身的缺陷”和“仍待确认的技术问题”；它不证明样本内容正确，也不替代公式链审阅、现有技术核验、法律判断或本案事实证据。完整规则见 `references/fulltext-and-writing-learning.md`。

## drafting_evidence_check.py — 本案技术内容证据门禁

把参考专利中学到的撰写方法与当前案件可写入的技术事实彻底分开：

```powershell
python tools/drafting_evidence_check.py --print-template
python tools/drafting_evidence_check.py drafting_evidence_ledger.json
```

账本绑定当前案件的 `material_manifest`，并把拟写单元分类为 `TECHNICAL_FACT`、`PARAMETER`、`FORMULA_RELATION`、`STRUCTURE_RELATION`、`FIGURE_RELATION`、`TECHNICAL_EFFECT` 或 `WRITING_MOVE`。前六类只有在 `MATERIAL_EXPLICIT` 且定位到本案材料，或 `USER_CONFIRMED` 且带可追溯确认记录时才能 `ADOPT`。`MISSING` 或 `CONFLICTING` 必须客观记录缺口并 `HOLD`、`OMIT` 或 `ASK_USER`；学习样本和活动规则不能作为本案技术证据。只有纯写作动作使用 `NOT_APPLICABLE_WRITING_MOVE`。

## specification_architecture_check.py — 抽象说明书架构门禁

校验 `templates/specification_architecture.json` 是否仍保持领域无关：章节顺序与职责、五层公开、步骤的输入—操作—输出—下游关系、四条全文追踪链、领域适配器、少样本关系学习和个案泄漏防线必须齐全；公式编号可以按需使用，但不能把全局禁止编号或只用编号代替语义写进模板。

```powershell
python tools/specification_architecture_check.py
python tools/specification_architecture_check.py --json
python tools/specification_architecture_check.py "D:\path\to\specification_architecture.json"
```

该门禁只证明抽象模板结构完整，不证明某个具体案件已经充分公开。案件技术内容仍须通过 `drafting_evidence_check.py`，含公式材料仍须通过公式链审阅。

## learning_evolution.py — 说明书写作受控进化

把通过学习门禁的跨案经验保存为脱敏、可审计、可降级和可回滚的外部规则。它不会训练模型、自动改写 `SKILL.md` 或把单篇专利直接变成长期规则。schema 2 把少量样本学习限制为关系假设：2—5 个支持样本为 `FEW_SHOT_HYPOTHESIS`，更多样本才可为 `MULTI_SAMPLE_HYPOTHESIS`。观察可携带组合领域画像；候选必须按同路线、同领域多路线、组合领域或跨领域通用范围通过相应门槛，才能进入后续盲测与对抗测试。

```powershell
python tools/learning_evolution.py init --state-dir learning-state --owner "review-team"
python tools/learning_evolution.py draft-observations --ledger specification_learning_ledger.json
python tools/learning_evolution.py template --kind observation
python tools/learning_evolution.py record --state-dir learning-state --input observation.json --reviewed-by "reviewer-id"
python tools/learning_evolution.py template --kind candidate
python tools/learning_evolution.py propose --state-dir learning-state --input candidate.json --proposed-by "reviewer-id"
python tools/learning_evolution.py template --kind evaluation
python tools/learning_evolution.py evaluate --state-dir learning-state --candidate-id cand-... --input heldout.json --reviewed-by "reviewer-b"
python tools/learning_evolution.py evaluate --state-dir learning-state --candidate-id cand-... --input adversarial.json --reviewed-by "reviewer-c"
python tools/learning_evolution.py promote --state-dir learning-state --candidate-id cand-... --approved-by "human-approver" --reason "independent gates passed" --confirm-human-approval
python tools/learning_evolution.py status --state-dir learning-state
python tools/learning_evolution.py verify --state-dir learning-state
```

`draft-observations` 只输出 `record_ready: false` 的草案；审阅者必须回到原页完成语义归因和风险分类。新候选必须使用 schema 2，并填写 `epistemic_level`、`structural_prototype`、`sample_mappings`、`invariants`、`variable_slots`、`rival_hypotheses`、`derivation_checks` 和 `falsification_tests`。支持样本的每个节点和关系都必须完成映射；不变量必须由全部样本支持；每个样本都要做一次留一推导；词汇诱饵和关系调换必须拒绝，必要槽位缺失必须保持待定。候选随后还要分别通过互不泄漏的 `HELD_OUT` 和 `ADVERSARIAL` 评估。schema 1 旧候选仅支持只读验证和回滚，不能新建。公式敏感、法律敏感、`HIGH`/`PROHIBITED` 候选只能 `AUDIT_ONLY`。状态拒绝原文、凭据、URL、绝对/UNC 路径和路径穿越引用；检测到写入锁时失败关闭。完整状态机、指标、降级/回滚命令与安全边界见 `references/learning-evolution.md`。

## evolution_effectiveness.py — 纵向成对盲评

候选晋级只证明一次留出/对抗评估没有已知回退；是否在真实修订中持续改善，要用跨时间批次、领域和修订轮次的脱敏成对盲评另行验证：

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

每对样本必须是同一任务、同一材料边界和同一评分量规下的基线版与规则版，并记录领域队列、修订轮次、盲化顺序、独立评审者及十项指标：七项候选门禁指标，加上 `rewrite_rounds`、`critical_issue_count` 和 `review_minutes`。脚本逐项执行精确双侧符号检验，并把结论限制为 `IMPROVING`、`INCONCLUSIVE`、`REGRESSION` 或 `INSUFFICIENT`；护栏失败、关键指标反向或安全回归不得被平均改善抵销。报告哈希与输入绑定，可复验但不能代替人工盲评，也不能证明模型已被训练或必然继续变好。

---

## Office 文档（Word / PPT）转成辅助文本

`docx_to_md.py`、`pptx_to_md.py` 可用于全文检索，但不保留完整视觉信息。专利材料理解必须优先用 `material_intake.py` 转 PDF 并逐页审阅。

## mermaid_render.py — mermaid：图示 → PNG + 定稿 Markdown + **默认生成 Word**

将 fenced **mermaid**（`` ```mermaid`` ``）逐块交给 **`mmdc`** 渲染为 PNG；输出 `.md` 中**保留** mermaid 围栏源码，并追加 ``<!-- ![图示 n](mermaid_figures/…) -->`` 供 **`md_to_docx.py`** 嵌入 Word（Word **仅**嵌 PNG，不写 mermaid 代码块）。**3.2 系统框图**与 **3.4 流程图**均用 mermaid（`flowchart` / `subgraph` 等），交底书正文**不再**要求单独的文字框图或 PlantUML。

**生图失败降级**：某一围栏 `mmdc` 失败时**不中断**——该处**保留**原 `` ```mermaid`` … `` ``` `` 源码；其余块照常出图。仍写出定稿 `.md`，并**照常尝试**生成 Word（未出图块在 Word 中为 **Consolas 代码块**，与 `md_to_docx` 行为一致）。

### 依赖：mermaid（须 Node.js + `mmdc`）

| 方式 | 安装 | 说明 |
|------|------|------|
| **本地 npm（推荐）** | **Node.js** + 本目录 `npm install`（见 `package.json`） | 优先使用 `tools/node_modules/.bin/mmdc`，避免每次 npx 拉包 |
| **npx（显式授权后）** | 追加 `--allow-npx-download` 后，脚本才可调用 `npx -y @mermaid-js/mermaid-cli mmdc` | 会联网下载并执行包；默认禁用 |
| **全局 npm** | `npm install -g @mermaid-js/mermaid-cli` | 提供 **PATH** 上的 `mmdc` |

mermaid 脚本默认按顺序查找：`tools/node_modules/.bin/mmdc` → **PATH** 上的 `mmdc`。只有显式传入 `--allow-npx-download` 时才追加 `npx` 回退，避免一次普通渲染在未告知用户时下载并执行外部包。

生成 Word 仍需：`pip install -r tools/requirements.txt`（与上表无关）。

**npm 推荐（本地 CLI）**：

```powershell
cd tools
npm install
```

`package.json` 已包含 **`puppeteer`**（`@mermaid-js/mermaid-cli` 的 peer）。**Puppeteer 23+** 可能不会在 `npm install` 时自动下载浏览器；若自检或 `mmdc` 报错 **Could not find Chrome**，在 **`tools/`** 再执行：

```powershell
npx puppeteer browsers install chrome-headless-shell
```

（或按报错提示选用 `chrome` 等；详见 [Puppeteer 文档](https://pptr.dev/)。）

### mermaid CLI 与手动试转

**`mermaid_render.py` 与 11.x 一致**：在 **`mmdc -i <.mmd> -o <.png> -b white`** 基础上默认追加 **`-s 2 -w 1400 -H 1050`**（更高像素密度与视口，系统框图在 Word 中更清晰）。需要再锐化可 **`--mmdc-scale 3`**（PNG 更大）；恢复接近旧版可 **`--mmdc-scale 1 --mmdc-width 800 --mmdc-height 600`**。  
若某处写的是 `npx -y @mermaid-js/mermaid-cli -i …`，**少了子命令 `mmdc`**，参数会错位；正确示例：

```powershell
npx -y @mermaid-js/mermaid-cli mmdc -i sample.mmd -o sample.png -b white
```

可自建极简 `sample.mmd`（如一行 `flowchart LR; A-->B`）试转；能出 PNG 则说明 **mmdc + Chrome** 正常，否则按上文安装 **`puppeteer` 浏览器**。

### 用法

```powershell
# 写出定稿 .md，并在同目录生成同名 .docx（默认）；-o 须为「案件名_YYYYMMDDHHmmss.md」（见 references/disclosure-prompts/disclosure_builder.md §7.3 第 5 点）
python tools/mermaid_render.py -i draft.md -o "一种XXX方法及系统_20260408143025.md"

# 指定 .docx 路径（.md 主名仍须含时间戳）
python tools/mermaid_render.py -i draft.md -o out/一种XXX方法及系统_20260408143025.md --docx out/一种XXX方法及系统_20260408143025.docx

# 仅 Markdown，不要 Word
python tools/mermaid_render.py -i draft.md -o "一种XXX方法及系统_20260408143025.md" --no-docx

# 更高清晰度（可选）
python tools/mermaid_render.py -i draft.md -o "…定稿.md" --mmdc-scale 3 --mmdc-width 1600 --mmdc-height 1200

# 指定 mermaid 图片子目录（相对输出 .md）
python tools/mermaid_render.py -i draft.md -o out/一种XXX方法及系统_20260408143025.md --assets-dir figures/mermaid

# 本机没有 mmdc，且用户明确同意联网下载并执行 Mermaid CLI 时
python tools/mermaid_render.py -i draft.md -o "一种XXX方法及系统_20260408143025.md" --allow-npx-download
```

**Word 生成失败**（缺依赖、版式报错等）时：Markdown 仍会保留，但只要本次请求了 Word，脚本就以退出码 **4** 结束；stderr 会打印 **`md_to_docx.py` 的手动命令**。这样上层流程不会把不完整交付误判为成功。

Windows 上若仅装 Node 未执行 `npm install`，脚本不会自动下载包；应先安装本地依赖，或在得到用户明确同意后使用 `--allow-npx-download`。

### 与交底书约定

- 技能要求定稿**同时**交付 **Markdown + Word**，且 **`-o` 主文件名须含 `_{YYYYMMDDHHmmss}`**（`references/disclosure-prompts/disclosure_builder.md` §7.3 第 5 点，含首次定稿）；**3.2 系统框图**与 **3.4 流程图**均用 fenced mermaid，**不要** ASCII 文字流程图或框图。
- 交付代理人前：运行 `mermaid_render.py` 一步即可（默认再调 `md_to_docx.py`）；若 Word 失败，按 stderr 提示手动执行 `md_to_docx.py`。

---

## math_render.py — LaTeX 公式 → PNG

将 Markdown 中的 **LaTeX 公式**（``$...$`` / ``\\(...\\)`` 行内；``$$...$$`` / ``\\[...\\]`` 块级）用 **matplotlib mathtext** 渲染为 PNG；**保留 LaTeX 原文**，图片引用写入 HTML 注释 ``<!-- ![...](math_figures/...) -->``（Markdown 预览不显示图），供 **`md_to_docx.py`** 嵌入 Word。

**Mermaid 框图**：``mermaid_render.py`` **保留** `` ```mermaid`` 源码，并追加 ``<!-- ![图示 n](mermaid_figures/...) -->``（预览隐藏图引用，Word 仍大图嵌入）。

**mathtext 兼容**：渲染前自动将常见 LaTeX 简写映射为 mathtext 符号（如 ``\ge``→``\geq``、``\le``→``\leq``、``\land``→``\wedge``）；块级式内**换行压成一行**、``\tag{1}`` 转为式末 ``(1)``；仍无法解析的公式保留原文。

**失败降级**：某一公式渲染失败时**不中断**——该处**保留原文**（``$...$`` 或 ``$$...$$``）；``md_to_docx`` 对未转换的 ``$$`` 块以 **Consolas 代码块**写入 Word。

**Word 版式**：**全部公式图**（行内与块级式 (1) 等）在 Word 中统一按约 **0.17 英寸**高度嵌入；**mermaid 框图/流程图**仍按 **5.5×8.2 英寸**上限等比嵌入。块级 PNG 默认与行内同字号（10.5pt）渲染，避免块级式显得过粗过大。

### 依赖

```powershell
pip install -r tools/requirements.txt   # 含 matplotlib
```

### 用法

```powershell
python tools/math_render.py -i draft.md -o draft_with_math.md
python tools/math_render.py -i draft.md -o out.md --assets-dir math_figures
```

定稿流水线：**``mermaid_render.py`` 默认先跑公式再跑 mermaid**（可用 ``--no-math`` 跳过）。单独转 Word 时 **`md_to_docx.py` 也会自动尝试公式渲染**（``--no-math-render`` 可关闭）。

---

## md_to_docx.py — Markdown → Word

将交底书 Markdown 转为 `.docx`，**`#`–`######` 映射为 Word 内置「标题 1」–「标题 9」**，正文为宋体 10.5pt，代码块为 Consolas，便于交给代理人或所内用 Word 修订。

**图示**：定稿应用 **`mermaid_render.py`** 将 mermaid 转为 PNG；若个别块生图失败被降级保留围栏，本脚本会将**仍存在的** `` ```mermaid`` 块按**代码块**写入 Word。本脚本不调用 `mmdc`。

### 依赖

```powershell
pip install -r tools/requirements.txt
```

依赖为 `python-docx`（见 `tools/requirements.txt`）。

### 用法

```powershell
python tools/md_to_docx.py --input path/to/交底书.md --output path/to/交底书.docx

# 使用已经解析并校验过的所内呈现配置
python tools/md_to_docx.py -i draft.md -o draft.docx `
  --render-profile evidence/template_profile_resolved.json
```

`--render-profile` 只接受 `template_profile.py resolve` 生成且完整性哈希匹配的解析配置。被锁定的 A4、黑白可辨、图号/术语一致和不改变技术实质等约束不能由子配置覆盖；配置只控制允许的字体、字号、页边距和图片上限等呈现项。生成 DOCX 后仍须转 PDF 逐页检查，不能把“配置已加载”当作版式已经正确。

图片 `![](相对路径.png)`：默认相对 **Markdown 文件所在目录**；也可指定根目录：

```powershell
python tools/md_to_docx.py -i ./outputs/case/disclosure.md -o ./outputs/case/disclosure.docx --base-dir ./outputs/case
```

**插图**：对 PNG/GIF/JPEG 会读取像素尺寸，在默认 **最大宽 5.5" × 最大高 8.2"** 内**等比缩放**并同时指定 `width`/`height`，避免竖长流程图仅按宽度放大后**高度超出版心**、打印或阅读时像被裁切。可按纸张边距调整，例如：

```powershell
python tools/md_to_docx.py -i a.md -o a.docx --image-max-width-inches 6 --image-max-height-inches 9
```

若不在技能根目录运行，请把 `tools/...` 替换为本机技能根目录下的绝对路径。

### 支持的 Markdown 子集

| 元素 | 行为 |
|------|------|
| `#`–`######` | Word 标题 1–9 |
| 段落 | 宋体正文，支持 `**粗体**`、`` `行内代码` ``；**相邻非空行（中间无空行）各自成段**，「（1）…（2）…」会分行显示 |
| `-` / `*` 列表 | 项目符号列表 |
| `1.` 列表 | 编号列表 |
| ` ``` ` 围栏 | 等宽代码块 |
| `\| 表格 \|` | 简单表格（Table Grid）；单元格内 ``\\(...\\)``、``$...$``、``<!-- -->`` 及 ``\\|`` 中的 ``|`` **不会**被当作列分隔符 |
| `> ` | 左缩进引用 |
| `---` 等 | 浅色分隔线 |
| `![](path)` | 嵌入图片（路径需存在；默认宽/高上限内等比缩放；公式图与正文混排） |
| `$` / `\\(...\\)` / `$$` / `\\[...\\]` LaTeX | 默认先 **`math_render`** 转 PNG（注释隐藏引用）；失败则 **原文**写入 Word |

**未完整支持**：复杂嵌套列表、HTML 块、**未预渲染的** mermaid 围栏（仍为代码块）、脚注、任务列表等。定稿前请运行 **`mermaid_render.py`**；若仅用外部工具导出 PNG，可直接写 `![](...)`。

### 版式说明（md_to_docx）

- 不同语言 Word 中「标题 1」显示名可能为「Heading 1」或「标题 1」，样式仍为大纲级别标题，可用导航窗格与目录域。
- 若需所内固定模版（页眉、首页不同），可在本脚本生成后套用单位 `.dotx`，或后续扩展 `python-docx` 打开模版再写入。

---

## iteration_dialog_log.py — 修订对话记录（迭代用）

每轮 **`merger.md` / `correction_handler.md`** 交付后，在**案件目录**追加一条 **`交底书修订对话记录.md`**：含**本地时间与 UTC**、用户说明摘要、本轮交付文件名、合并/纠正摘要摘录。规则见 **`references/disclosure-prompts/iteration_context.md`**。

**依赖**：仅标准库。

```powershell
python tools/iteration_dialog_log.py --case-dir outputs/某案件 --kind merge `
  --user "补充了调度装置资料，合并进第三章" `
  --summary "已扩写 3.4，并更新实施例；未改保护点表述。" `
  --artifacts "一种XXX方法及系统_20260408143025.md,一种XXX方法及系统_20260408143025.docx"
```

- `--kind`：`merge` 或 `correct`。  
- `--log-name`：可选，默认 `交底书修订对话记录.md`；英文环境可改用 `disclosure_revision_log.md`。  
- 无法执行脚本时，由 Agent 按同结构手工追加。

---

## docx_to_md.py — Word → Markdown + 抽取图片

将 **.docx** 的文本与内嵌图片抽取为 Markdown 辅助索引。专利起草的权威材料审阅入口仍是 `material_intake.py`：先转 PDF、逐页渲染并完成视觉复核；本工具不能替代页面级审阅。项目扫描细则见 `references/disclosure-prompts/project_scan.md`。

### 依赖

与 `md_to_docx` 共用 `tools/requirements.txt`（`python-docx` + **`mammoth`**）。

```powershell
pip install -r tools/requirements.txt
```

### 用法

```powershell
python tools/docx_to_md.py --input path/to/设计说明.docx --output outputs/case/design.md
```

- 默认图片目录：`outputs/case/design_media/`，Markdown 内为相对路径 `![](design_media/img_0001.png)`。
- 自定义图片目录：

```powershell
python tools/docx_to_md.py -i ./raw/spec.docx -o ./knowledge/spec.md --media-dir ./knowledge/spec_assets
```

转换警告（如部分样式、WMF 图）会输出到 **stderr**，仍可能生成可用 `.md`。

### 局限（mammoth）

- 仅 **`.docx`**（OOXML）；老版 **`.doc`** 不支持。
- **Markdown 输出在 mammoth 侧标记为 deprecated**，复杂排版可能弱于「先导出 HTML 再转 MD」；专利扫描一般足够。若版式崩坏，建议所内 **另存为 PDF 或纯文本** 再扫。
- **WMF/EMF** 等 Windows 图元可能需单独处理（见 [mammoth WMF 配方](https://github.com/mwilliamson/python-mammoth)）。

若不在技能根目录运行，请把 `tools/...` 替换为本机技能根目录下的绝对路径。

---

## pptx_to_md.py — PowerPoint → Markdown + 抽取图片

将 **.pptx** / **.ppsx** 按幻灯片页抽取为 Markdown，并导出内嵌位图作为辅助索引。专利起草的权威材料审阅入口仍是 `material_intake.py`：先转 PDF、逐页渲染并完成视觉复核；本工具不能替代页面级审阅。项目扫描细则见 `references/disclosure-prompts/project_scan.md`。

### 依赖

`tools/requirements.txt` 中的 **`python-pptx`**。

```bash
pip install -r tools/requirements.txt
```

### 用法

```powershell
python tools/pptx_to_md.py --input path/to/评审材料.pptx --output outputs/case/review.md
```

- 默认图片目录：`outputs/case/review_media/`，文件名形如 `slide03_img0001.png`。
- 自定义图片目录：

```powershell
python tools/pptx_to_md.py -i ./raw/deck.pptx -o ./knowledge/deck.md --media-dir ./knowledge/deck_media
```

每页输出二级标题 `## 第 N 页`，其后为该页形状中的**文本与表格**（简化为管道表）及图片引用；若存在**演讲者备注**，以「**备注**」小节附于该页末尾。

### 局限（python-pptx）

- 仅 **`.pptx` / `.ppsx`**（OOXML）；**`.ppt`** 不支持，请先另存。
- **图表、SmartArt、嵌入 OLE** 等若未以普通图片形状存在，**不会**自动栅格化为 PNG；可先在 PowerPoint 中另存为图片或导出 PDF 作补充材料。
- 文本按形状遍历顺序输出，与视觉阅读顺序可能略有差异。

若不在技能根目录运行，请把 `tools/...` 替换为本机技能根目录下的绝对路径。

---

## 扩展其它脚本时

- Word / PPT 转换依赖写在 `tools/requirements.txt`。
- 在 `SKILL.md`「工具与数据来源」表中增加一行调用说明。
- 勿将密钥写入仓库；配置使用环境变量或用户主目录。
