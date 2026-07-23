# 国知局公开文本逐篇合规获取规范（可选流程）

> 本流程不是当前默认入口。默认由 Agent 检索并给出中国专利候选清单、选择理由和需要下载的组成部分，用户从合法来源逐篇下载后汇总提供；随后默认只学习说明书正文和说明书附图。只有用户明确要求尝试监督式获取时，才调用本文件。
>
> 调用方：`SKILL.md` 阶段 3 的可选获取分支。目标是在不规避登录、验证码、访问控制或频率限制的前提下，逐篇取得中国专利公开文本，并把“文件下载成功”“说明书写法学习通过”和“法律全文证据通过”严格分开。

## 1. 本流程的硬边界

1. **一篇一篇处理**：每次运行只接收一个规范化中国公开号，例如 `CN122197993A`；拒绝列表、通配符和批量任务。
2. **说明书和说明书附图是说明书学习硬门槛**：二者均须取得并定位，任一缺失即不能进入默认写法学习。它们即使齐全也不能自动升级为 `FULLTEXT_VERIFIED` 或最终现有技术证据；用户提供的材料只有在逐页审阅和 `specification_learning_check.py` 通过后，才可作为 `USER_SUPPLIED_LEARNING_ONLY` 样本。
3. **其他组成部分尽力获取**：权利要求书、摘要、摘要附图、著录项目/扉页和更正文件均应尝试取得；确实未取得时必须逐项记录原因，不能静默省略。
4. 这里的“说明书附图必需”是为了满足本技能的图文联合学习要求，**不是对所有中国发明专利申请法定文件构成作普遍断言**。若目标文献依法或事实上没有附图，本流程不把它纳入当前默认学习样本，也不把它用作最终全文证据；可保留为受限候选并另选有完整图文的样本。
5. 只允许使用 CNIPA 公开网页中用户可见、可操作的下载入口。用户本人处理登录、验证码和网站条款；工具不得读取、填写、识别或绕过凭据与验证码，不导出 Cookie，不调用逆向发现的隐藏接口，不轮换代理/IP，不并发，不自动重试。
6. 遇到 `401`、`403`、`412`、`429`、`503`、验证码/登录提示、访问过于频繁、“业务访问触发安全防护规则，请刷新页面后访问业务”或网站明确禁止自动化时立即停止。PSS `/retrieveList` 在 `document.readyState=complete` 后标题和正文持续空白至少 5 秒，也按成功不可确认终止；空白页本身不能证明原因是 WAF。两种情形都不刷新、不重新查询、不自动重试，不轮换出口，生成 `MANUAL_DOWNLOAD_REQUIRED` 单篇交接单，由用户稍后从官方页面手工继续。

## 2. 官方路径和用途边界

- **专利公布公告系统**：优先用于查看并下载单篇公布/授权公告文件。CNIPA 用户手册显示，下载设置可包含摘要信息、全文文本和全文图像，下载前可能需要用户输入验证码，结果保存为压缩包。
- **专利检索及分析系统（PSS）**：可用于检索和单篇查看/下载，但相关功能可能要求注册登录。其批量下载能力不是本流程的默认路径；本技能不自动执行批量下载。
- **知识产权数据资源公共服务系统（IPDPS）**：CNIPA 对 API/批量数据需求的官方答复指向该系统；它涉及注册、协议、目录和授权条件。未取得明确授权及接口文档前，不把它当作匿名单篇下载 API，也不猜测接口。
- WIPO、Espacenet、Google Patents 等可用于交叉定位或回退，但若要声明“CNIPA 官方全文已核验”，最终证据必须回到 CNIPA 原始公布文件；做不到时如实标注来源和限制。

## 3. 安装与逐篇执行

先安装专用依赖和 Chromium：

```powershell
python -m pip install -r tools/requirements-cnipa.txt
python -m playwright install chromium
```

先查看不会联网的计划：

```powershell
python tools/cnipa_publication_download.py --dry-run CN122197993A
```

随后打开可见浏览器，每次只处理一篇：

```powershell
python tools/cnipa_publication_download.py `
  --portal publication `
  --accept-cnipa-site-terms `
  CN122197993A
```

若公布公告入口当日不可用，可显式改用 PSS：

```powershell
python tools/cnipa_publication_download.py `
  --portal pss `
  --accept-cnipa-site-terms `
  CN122197993A
```

若官方交互流程终止，先生成可审计的单篇人工交接单；用户从官方页面下载 PDF/ZIP 后再完全离线导入：

```powershell
python tools/cnipa_publication_download.py `
  --portal pss `
  --output-dir fulltext `
  --manual-handoff-reason "PSS 结果页持续空白；未刷新或重试" `
  CN122197993A

python tools/cnipa_publication_download.py `
  --local-artifact "C:\Downloads\CN122197993A.pdf" `
  --output-dir fulltext `
  CN122197993A
```

人工交接与本地导入均不联网；本地源文件只复制不移动，并校验副本字节数与 SHA-256。由于工具不能证明用户文件的取得路径，来源固定标为 `USER_SUPPLIED_UNVERIFIED_ORIGIN`，且不保存原文件绝对路径。结构审计通过不能升级为官方来源已核验或 `FULLTEXT_VERIFIED`；但用户明确将其作为学习材料提供、说明书正文与附图完成逐页审阅且 `specification_learning_check.py` 通过后，可另记为 `USER_SUPPLIED_LEARNING_ONLY`。该状态只允许研究说明书写法，不能承担现有技术、法律状态或官方来源证明。

浏览器打开后，由用户在官方页面完成检索、文献选择、登录/验证码和点击下载。一次运行只接受与目标公开号相符、来自允许的 CNIPA 域名的一个 PDF 或 ZIP。不要同时下载第二篇；下一篇应重新运行命令并建立独立目录和审计记录。

## 4. 组成部分判定

| 组成部分 | 门槛 | 可接受证据 |
|---|---|---|
| 说明书 | 硬必需 | 原始 PDF 中可定位的“说明书”正文，或官方包内相应 XML/PDF/图像文件 |
| 说明书附图 | 硬必需 | 原始 PDF 中可定位的附图页，或官方包内明确属于说明书附图的文件；摘要附图不能替代 |
| 权利要求书 | 尽力获取 | 原始页或官方包内相应文件；未取得须记录原因 |
| 摘要、摘要附图 | 尽力获取 | 原始页或官方包内相应文件；未取得须记录原因 |
| 著录项目/扉页、更正文件 | 尽力获取 | 官方页面或下载包中的对应记录；未取得须记录原因 |

脚本对 PDF 逐页解析并对 ZIP 做路径穿越、符号链接、加密、成员数和解压体积限制检查。结构检测只用于初筛：扫描文本、图像页、旧版排版或特殊 XML 可能无法自动确认，必须人工查看原始页面。

## 5. 状态与后续门禁

- `CNIPA_PACKAGE_STRUCTURALLY_COMPLETE_PENDING_VISUAL_REVIEW`：自动检查发现说明书和说明书附图，且从工件正文命中目标公开号，但仍未完成逐页视觉核验。外层文件名或 ZIP 内路径命中只能作为候选线索，不能确认身份。
- `CNIPA_PACKAGE_ACQUIRED_PENDING_MANUAL_STRUCTURE_REVIEW`：文件已取得，但自动检查不能可靠判断结构；需人工分项确认。
- `CNIPA_PACKAGE_INCOMPLETE_MISSING_REQUIRED_COMPONENTS`：说明书或说明书附图缺失；不得作为最终全文证据。
- `ACCESS_BLOCKED`：登录、验证码、限流、权限或网络阻断；保留失败记录，不推断正文。
- `MANUAL_DOWNLOAD_REQUIRED`：自动流程已无重试停止并生成单篇交接单；尚未取得文件，`retrieval_success`、`fulltext_verified` 和 `eligible_for_writing_exemplar` 均为 `false`。

无论下载脚本返回哪一种成功获取状态，`eligible_for_writing_exemplar` 都保持 `false`，因为下载脚本本身不做语义学习审查。后续分两条互不替代的路径：

- **说明书写法学习**：用户确认提供用途，说明书正文与附图完成逐页视觉审阅，页码/段落/图号引用可回到原件，并由 `specification_learning_check.py` 输出 `PASS` 后，可标为 `USER_SUPPLIED_LEARNING_ONLY` 或相应官方来源的学习样本。单篇只能形成 `SINGLE_EXEMPLAR_OBSERVATION`；两个独立专利族共同支持且边界一致时，才可形成 `FIELD_PATTERN`。
- **法律全文证据**：原始页面、组成部分、文献身份、SHA-256/字节/页数和引用全部核验，并由 `prior_art_evidence_check.py` 输出 `PASS` 后，才可升级为 `FULLTEXT_VERIFIED`。只有这条路径可承担最终现有技术或官方全文证据；学习门禁通过不能替代它。

## 6. 官方依据与动态复核

- [CNIPA：专利公布公告系统使用说明](https://www.cnipa.gov.cn/attach/0/bd3cf6e2338e4f838fcf86a69e68fc32.pdf)
- [CNIPA：专利公布公告系统使用问题答复（2025-03-07）](https://www.cnipa.gov.cn/jact/front/mailpubdetail.do?sysid=12&transactId=488081)
- [CNIPA：专利全文数据及 API 获取问题答复（2025-06-27）](https://www.cnipa.gov.cn/jact/front/mailpubdetail.do?sysid=12&transactId=496965)
- [CNIPA：专利公布公告系统用户手册](https://ggfw.cnipa.gov.cn/PatentCMS_Center/uploads/1/doc/public/202301/20230109154433_rqsyxuk93c.pdf)
- [CNIPA：专利电子申请文件 XML 格式实施清单（2025）](https://www.cnipa.gov.cn/art/2025/5/26/art_75_199841.html)
- [CNIPA：网站声明](https://www.cnipa.gov.cn/col/col209/index.html)

网站入口、验证码策略、使用条款和数据服务规则会变化。每次实际执行前查看当日页面提示；正式项目报告记录检索/下载日期、入口、用户操作边界、失败状态和替代来源。
