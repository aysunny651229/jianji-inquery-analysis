# 稳定输出与高效运行合同

本文件补充 V4-3 主规则。目标是让同一输入得到同一业务内容、重复运行不重复消耗外部步骤、异常恢复不覆盖已验证成品。主文件优先；跨任务邮件判重与完成状态继续以精简的 `output/okki-runs/v42_mail_index.sqlite3` 为权威索引，本地状态迁移、页面准备状态、标准目录初始化和窗口连续性统一由 `scripts/runtime_state.py` 执行，不得为单次运行另写状态逻辑。

## 0. 运行入口与恢复优先级

每个新窗口先调用 `scripts/runtime_state.py init-run`，再使用可见 Chrome。初始化必须一次性创建标准台账、状态、输出清单、GPT 私有目录、审计目录和回执文件。恢复顺序固定为：

1. 先执行 `PREVIOUS_RUN_COMPLETION_GATE`，从 SQLite 取得按 Start 最早的未完成任务；未达到 `RUN_COMPLETE` 时只恢复该任务，不建立新窗口；
2. `WRITE_UNKNOWN/DELETE_UNKNOWN`：只读核验当前状态，禁止先重复点击；
3. 最早未完成 `run_id` 中可自动恢复的邮件；
4. 已持久化的 `GENERATING/COPY_READY` GPT 作业；
5. 已下载或已完成部分阶段的附件处理作业；
6. 当前连续窗口的新邮件；
7. 已 `CUSTOMER_READY` 且绑定GPT已经 `CAPTURED` 的报告和已验证附件合并件。

每次发现稳定 `mail_id`，先通过 SQLite 五表元数据索引查询 `NEW/IN_PROGRESS/PROCESSED`；`mails` 以 `mail_id` 为唯一主键，`background_jobs` 以 `job_type` 同时记录GPT和附件处理状态，`reports` 和 `deliveries` 提供报告/附件合并件路径及企业微信推送状态。数据库不保存邮件正文、附件正文、GPT回复正文或PDF二进制内容。已为 `PROCESSED` 时不得重复执行外部动作；`IN_PROGRESS` 只恢复缺失环节。

## 1. 先裁剪无效下游任务

`SPAM_GATE` 必须先于四轴评分、GPT 和公开深度研究。`spam_gate=D` 的邮件立即裁剪全部下游任务，只保留稳定 ID、命中特征、反证检查、目标文件夹唯一的删除意图及最终文件夹核验；不得为其建立标签、未读、实体研究、GPT Part 3、PDF 或交付作业。未命中闸门的邮件才进入 V/C/M/R，避免用昂贵背调证明明显垃圾邮件。

在 `final_grade` 与产品族冻结后立即生成 `report_plan`：

- D/E/N：不进入 GPT 报告作业、PDF 或交付。
- 碳化、活化、再生、固废及相关外热窑 AA/A/B：生成两个受众的三段式报告，跳过完整九章研究；Part 2 使用轻量证据，Part 3 使用 GPT 原文。
- 碳化、活化、再生、固废及相关外热窑 C：生成两个受众的三段式报告，跳过完整九章研究；供应链技术版按 group_3 交付。
- 所有产品 C1：只生成供应链技术版三段式报告，跳过完整九章研究，并按 group_5 交付。
- 普通产品 C：生成两个受众的三段式报告，跳过完整九章研究；供应链技术版按产品 group 路由。
- 普通产品 AA/A/B：完整执行内部九章研究并生成两个受众的三段式报告。

不得先生成全部内容再删除不适用部分。

邮件闭环采用固定流水线：`冻结 ID → 正文与附件清单一次读取并缓存 → 全量分析 → 集中删除并核验 D/E/N → 下载有效询盘安全附件并启动附件处理 → 提前启动符合条件的 GPT 作业 → 批量写标签 → 批量恢复未读 → 按稳定 ID 逐封终检 → CUSTOMER_READY 客户报告与附件合并件 / X=Y 窗口汇总`。`D/E/N` 移动后只核验“已删除邮件”目标文件夹，不补任何标签、不操作或核验未读；单封失败只挂起该稳定 ID，其他独立邮件继续执行。GPT 可以按主文件的提前启动条件在 `X=Y` 前采集；附件下载完成后的本地处理可与主报告生成并行；客户级 PDF 与交付按 `CUSTOMER_READY` 闸门，两个窗口汇总仍以 `X=Y` 为闸门。

供应链主报告与附件合并件共用同一客户快照、稳定来源邮件集合和供应链目标群，但分别生成、校验、登记哈希和取得逐文件回执；外销员报告及外销员群均不包含附件合并件。

## 2. 页面范围与批量写回

- **`DEDICATED_TAB_ONLY`**：每个任务只保留一个 OKKI 专属标签和一个 GPT 专属标签；先按 URL、标题和业务身份复用唯一页面，缺少时各新建一个，多于一个时不得猜选。记录 `extensionInstanceId + tabId`、页面角色、来源（本任务创建/用户原有）和验证时间。GPT 只进入既有 `1111背调专用1111` 对话，不得新建对话。
- **`FOCUS_CHROME_TAB_GATE`**：`claimTab` 只取得自动化控制权，不等于前台切换。进入任一专属标签或从 OKKI/GPT 切换到另一角色时，必须调用 `focusChromeTab(extensionInstanceId + tabId)`；随后重新读取当前前台标签并核验 `extensionInstanceId`、`tabId`、URL 和标题。缺少能力记 `FOCUS_CAPABILITY_UNAVAILABLE`，身份不符记 `TAB_FOCUS_FAILED`，两者均停止浏览器业务动作；不得把后台 DOM 可读当成前台成功。
- **调用实现**：从本轮Chrome控制组件的 `scripts/browser-client.mjs` 导入 `focusChromeTab`，不安装第二个浏览器扩展。`extensionInstanceId` 取自本轮 `agent.browsers.list()` 中实际选中的 Chrome 实例元数据；目标 ID 只取聚焦前最新一次 `openTabs()` 返回的 `openTab.id`，执行 `tabId = Number(openTab.id)` 并以 `Number.isInteger(tabId)` 校验。`providerTabId` 是复合标识，不是 `focusChromeTab` 接受的整数，严禁传入。每次调用后重新调用 `openTabs()`，以目标 `id`、URL、标题和 `lastOpened` 共同确认；互切后目标标签的 `lastOpened` 必须晚于另一业务标签，才可记录 `foregroundConfirmed=true`。
- **切换能力验收序列**：首次部署、Chrome控制组件更新或连续出现 `TAB_FOCUS_FAILED` 时，只执行无业务写入的诊断：聚焦OKKI并确认后等待 5 秒，记录 `OKKI_FOCUSED`；聚焦GPT并确认，等待 2 秒后刷新，再等待 5 秒并记录 `GPT_FOCUSED`；最后再次聚焦OKKI、重新读取两个标签状态并记录 `RETURNED_TO_OKKI`。仅当OKKI URL为 `crm.xiaoman.cn`邮件业务页面、GPT标题为 `1111背调专用1111`（短标题可为`1111`）、最后一次OKKI `lastOpened` 更新且 `foregroundConfirmed=true` 时通过。诊断不得读取或写回邮件、不得向GPT提交内容；完成后关闭本任务创建的测试标签，用户原有标签只释放。
- **`DEDICATED_TAB_REFRESH_GATE`**：前台聚焦确认后刷新目标专属标签，等待 2 秒，然后只执行一次轻量检测；仅核验 URL、标题、1 至 2 个关键元素及目标控件可交互性。OKKI 必须为 `crm.xiaoman.cn` 邮件业务页面；GPT 必须对应 `1111背调专用1111`（短标题可为 `1111`）。通过后连续操作，不得逐动作重复刷新或轻量检测。切换离开后再次返回、导航、人工干预、控制失联、主动刷新或锚点异常会使闸门失效，下一段连续操作前重走“聚焦确认 → 刷新 → 等待 2 秒 → 轻量检测”。
- 页面轻量检测只有三态：`PAGE_READY` 可执行；`PAGE_UNRESPONSIVE` 表示 10 秒无返回且锚点不可读；`AUTH_BLOCKED` 表示登录、验证码、二次验证或安全拦截。GPT 正常生成状态不属于页面卡死，回答完成轮询与邮件写后核验也不属于重复页面轻检。
- 连续操作中页面 10 秒无响应时，先原子保存状态和当前步骤，再对同一专属标签重新聚焦、刷新、等待 2 秒并只检测一次；通过后只重试当前步骤。仍无响应时，本任务创建的标签可关闭并为同一角色最多重建一次；用户原有标签只释放控制权。重建仍失败则记录 `PENDING(reason=BROWSER_CHANNEL_UNAVAILABLE)` 并结束本次触发，不得循环刷新或无限新建。
- 删除、打标签、恢复未读、GPT 提交及其他可能已经生效的动作一旦失联，统一进入未知态并遵守“先核验结果，后决定是否重试”。OKKI 按稳定 `mail_id` 核验目标状态；GPT 按 `gpt_job_id + prompt_sha256` 查找既有请求。未完成唯一核验前禁止重复点击或重复提交。
- GPT 页面仍可读取“正在生成/停止回答”等状态时不是页面卡死，继续按轮询合同处理。刷新不得导致 GPT 重复提交；OKKI 可能已经发出的写动作必须进入未知态并在现有页面中按稳定 `mail_id` 只读核验后再决定是否续行。
- 最多同时保留 5 个由本技能打开的邮件详情页。正文与头字段落盘并计算哈希后释放该详情页，不得关闭用户原先打开的页面。
- 页面读取只限冻结窗口、当前邮件行、当前详情 iframe、当前工具栏和当前标签菜单；不得读取或遍历整个收件箱 DOM，不得为定位单封邮件反复抓取全页快照。优先使用高级搜索或稳定详情 URL。
- 标签写回前收起 OKKI AI、往来信件或其他遮挡标签菜单的侧栏，使用收件箱顶部固定的“标记为”入口。共同标签写入批次最多包含 5 个稳定 mail_id，且成员的目标文件夹与写回签名必须一致。
- 每个保留邮件批次只执行一次批量恢复未读；批量动作后最终仍按稳定 mail_id 逐封核验未读状态、收件箱位置、唯一评级及业务标签顺序。
- 单封失败不阻塞其他邮件；在批次末尾只重试一次，仍失败则持久化 `PENDING(reason)`。

## 3. `ENTITY_EVIDENCE_CACHE`

- 实体缓存键由规范化法定名称、去除 `www.` 的根域和国家计算，缓存文件名只使用不可逆 `entity-<hash>`，不含客户敏感信息。
- 同一 `run_id` 内，同一实体的官网、主体、项目、联系人事实只检索一次，多个邮件与两个受众共享同一证据包。
- 跨运行只允许复用 7 个自然日内、主体匹配置信度为高、且保留来源 URL、取得时间和内容 SHA-256 的官网自述及稳定企业事实。
- 制裁、司法、项目动态、域名状态和其他时效性风险每个新运行都重新核验，不得跨运行直接沿用“未发现”结论。
- 根域与 `www.` 重试结果在同一运行内缓存，禁止对同一 URL 反复失败重试。

## 4. `REPORT_SOURCE_SNAPSHOT`

每个客户在渲染前冻结一个统一内容快照，两个受众只能从该快照派生。快照至少记录：合同版本、`run_id`、按 `received_at` 后接 `mail_id` 排序的来源邮件及正文哈希、译文哈希、终评等级、成熟度、优先级、产品族、`report_plan`、研究包哈希、GPT 主原文哈希、两个受众的隐私清单哈希、附件清单哈希、逐附件原件/译文/脱敏/渲染哈希、附件排序和合并件指纹、模板哈希、字体包哈希、渲染器版本、水印基线，以及两个互不相同的受众级销售寄语 ID。快照必须先通过 `scripts/output_contract.py::validate_source_snapshot`，才能进入渲染。

- 同一快照只构建一次共同 Part 1/Part 2 语义模型，再派生外销员版和供应链技术版；禁止两版分别分析、分别评级或分别研究。
- 同一客户只提交一次 GPT Part 3，并按 `prompt_sha256 + conversation_title` 恢复或复用；两个受众共享同一个 GPT 主原文哈希。
- 快照冻结后，报告渲染阶段不得再访问 OKKI、GPT 或公开网页。任何输入变化都必须使旧快照失效并生成新指纹。
- 附件合并件指纹固定为 `SHA256(run_id + paired_report_id + ordered_attachment_job_ids + source/translation/redaction/render hashes + privacy_contract_version)`；同一指纹只构建一次，冲突时不覆盖。
- 客户、邮件、章节、证据和来源顺序均使用固定排序；不得依赖页面出现顺序、并发完成顺序或文件系统枚举顺序。

## 5. 单一模板与廉价前置校验

- 正式运行必须使用技能内登记的统一报告合同与可复用生成器；不得为每次运行临时编写专用报告生成器。
- 先做廉价校验，再执行 PDF 渲染：依次检查报告矩阵、必填字段、邮件/译文哈希、Part 顺序、隐私清单、文件名、模板/字体/水印哈希和销售寄语唯一性。任一失败直接 `PENDING`，不得消耗渲染和逐页图像检查。
- 水印文件和字体包在每个 `run_id` 开始时校验一次；成品仍须逐页校验水印资源指纹、位置、透明度和尺寸。
- 当天销售寄语登记只读取并加锁一次，按稳定报告顺序批量分配；同一 `report_fingerprint` 恢复时必须复用原寄语，不得重新随机。

### 外销员固定隐私算法

- 邮箱：识别标准邮箱、星号化邮箱、正文中的 `mailto:` 及独立出现的邮件域名，整项静默删除；不得保留账号、`@`、域名或“已隐藏”等替代文字。
- 网页地址：邮件正文、Part 2 和 Part 3 中的客户官网、第三方官网、背调引用及其他公开来源 URL 均整项静默删除；客户已知官网根域及其 `www.` 变体即使独立出现也须删除。不得保留协议、主机名、星号化域名或占位文字。
- 电话：仅保留明确的国际区号和末 2 位，其余统一为 `*** **`；例如 `+1 202-555-0199` 显示为 `+1 *** **99`。
- 地址：只保留已经独立确认的国家或一级地区，更详细部分显示为 `***`；无法可靠拆分时整项显示 `***`。
- 原始询盘 From 字段中的询盘来源页面网址不是背调网址，只按主文件规定在 Part 1 完整出现一次。每一处删除或替换均进入 `EXTERNAL_PRIVACY_MANIFEST`，最终另做完整邮箱、星号化邮箱、`mailto:`、`http://`、`https://`、客户官网根域、电话和详细地址泄漏扫描；唯一允许的网址须与原始 From 字段逐字一致。

## 6. 指纹、原子发布与幂等恢复

`report_fingerprint = SHA256(REPORT_SOURCE_SNAPSHOT + audience + report_contract_version)`。正式 PDF 先写入同目录临时文件，通过全部文本、隐私、页面和水印检查后，再以不覆盖方式原子发布。

- 最终路径不存在：`BUILD`。
- 最终路径存在，指纹、账本 PDF SHA-256 与实文件 SHA-256 全部一致：`REUSE`，不得重复渲染、上传或发送。
- 最终路径存在但任一指纹或哈希不同：`PENDING(reason=REPORT_OUTPUT_CONFLICT)`，不得覆盖、重命名旧成品或假定其可复用。
- 审计 JSON、快照和清单使用 UTF-8 原子写入；不得通过系统代码页写中文 JSON。
- 交付以 `delivery_id` 和 PDF SHA-256 去重。`SEND_SUCCEEDED` 不得再次发送；`UNKNOWN` 先查本地回执，不得自动重发。

## 7. 安全并发与效率指标

- OKKI 和 GPT 的浏览器写操作严格串行；禁止并发点击、并发提交 GPT 或共享旧 DOM。
- 单次触发持有 GPT 浏览器写锁并等待生成期间，只允许执行本地计算或公开只读研究，不得操作 OKKI。前15秒每3秒、15—60秒每5秒、此后每15秒检测；检测到最后回答生成标志消失且对应复制按钮可用时立即复制。生成期间每次状态变化和轮询后记录可恢复检查点，不因固定总时长释放页面或中断任务；仅在用户明确暂停、登录或验证码阻塞、页面有界恢复失败等真实阻塞条件出现时，才通过 `scripts/runtime_state.py` 持久化 `GENERATING` 并释放 GPT 页面和浏览器写锁。恢复时继续原 GPT 作业，不得重复提交。任何时刻都不得同时操作 GPT 与 OKKI。
- 独立实体的公开检索可以批量发起，但实体归属判断和证据落盘必须按稳定实体键完成。
- 快照冻结且销售寄语预分配后，本地 PDF 构建默认最多 2 个并发作业；其中附件 OCR、Office、DWG和PDF处理在16GB内存电脑上最多一个附件处理作业。每个作业使用独立临时目录，不得并发写同一台账、销售寄语登记或最终文件。
- 每次运行只记录非敏感效率指标：各阶段耗时、单封及批次重试次数、实体缓存命中数、公开检索次数、GPT 实际提交数、PDF `BUILD/REUSE/CONFLICT` 数、渲染耗时与交付去重数。

效率硬上限：同一运行同一实体完整公开研究最多一次；同一提示词 GPT 实际提交最多一次；同一报告指纹成功渲染最多一次；同一 `delivery_id` 成功交付最多一次。

## 8. 固定目录与输出数量对账

每个窗口只使用一个目录树：

- `output/okki-runs/v42_mail_index.sqlite3`：跨任务 `mail_id` 防重复索引、任务完成状态和连续窗口边界；
- `output/okki-runs/<run_id>/run_ledger.json`：邮件闭环唯一事实账本；
- `output/okki-runs/<run_id>/snapshots/`：以不可逆客户键命名的 `REPORT_SOURCE_SNAPSHOT`；
- `output/okki-runs/<run_id>/private/gpt-part3/`：GPT 提示词和主原文；
- `output/okki-runs/<run_id>/private/attachments/`：原附件、提取、翻译、脱敏和逐附件渲染产物；
- `output/okki-runs/<run_id>/audits/`：逐报告审计 JSON；
- `output/okki-runs/<run_id>/receipts/delivery_receipts.json`：交付回执；
- `output/okki-runs/<run_id>/run_manifest.json`：预期与实际成品清单及终检结果；
- `output/pdf/<run_id>/`：该窗口唯一正式 PDF 目录。

SQLite `runs` 中最近已提交任务的 End 是新窗口 Start 的唯一依据。发现 gap 或 overlap 时停止建窗，不得通过调整查询条件掩盖。`PARTIAL_CLOSED` 保留在原 `run_ledger.json` 和数据库任务状态中，不得授权创建后续新窗口。

`run_manifest.json` 按稳定客户顺序列出两个询盘汇总、每个符合 `report_plan` 的受众报告，以及每个存在已验证附件客户的一个供应链附件合并件。每个 `CUSTOMER_READY` 客户可独立进入构建与交付；同一客户全部来源邮件必须均已 `CLOSED`，且不得与 `HUMAN_REVIEW_QUEUE` 中稳定 ID 关联。两个窗口汇总始终保留为预期项，但只有 `X=Y` 才可构建和交付；`PARTIAL_CLOSED` 时保持 `PENDING(reason=WINDOW_NOT_FULLY_CLOSED)`，不得用部分数据冒充正式汇总。完全闭环且没有客户级报告的窗口仍生成两个零结果汇总并如实显示 `Y/X` 和各等级数量。

完全闭环窗口的完成不变量为：`S_expected = S_built = S_watermarked = S_validated = S_ready`。其中 `S_expected = 2 + expected_customer_report_count + attachment_bundle_customer_count`；`expected_customer_report_count` 按报告矩阵计算，`attachment_bundle_customer_count` 只统计至少一个安全附件已 `VALIDATED` 的客户，同一主体多封邮件只生成一个附件合并件。`PARTIAL_CLOSED` 窗口按单份报告记录局部不变量，只有 `CUSTOMER_READY` 客户的报告和附件合并件允许达到 `ready`，两个汇总保持 pending。任何重复 `report_id`、遗漏受众或附件包、跨客户映射、清单外 PDF 或哈希不一致均阻止受影响文件审批与交付，不得阻断其他独立且已验证的报告。

## 9. 定时触发与任务续跑合同

当前版本只使用 Codex 定时触发和本地运行锁，不引入额外常驻恢复组件、晨间汇总或自动拉起服务。规则写入技能不等于外部调度器已经部署。

- **`PREVIOUS_RUN_COMPLETION_GATE`**：任何新触发的第一步都先查询 SQLite 中按 Start 最早的未完成任务与最近已提交 End；若存在未完成任务，再检查其 `run_ledger.json`、`run_manifest.json`、终检审计、审批记录、`delivery_receipts.json` 与 `run_brief.json`。只有 `X=Y`、所有计划客户GPT均 `CAPTURED`、附件作业均进入可审计终态且安全应处理附件全部 `VALIDATED`、应生成询盘报告和附件合并件全部验证通过并 `DELIVERED`、逐文件回执均 `SEND_SUCCEEDED`、附件合并件与配对供应链报告同群、简报为 `BRIEF_COMPLETED` 且无 `UNKNOWN`，才由数据库原子记录 `RUN_COMPLETE` 并提交该任务 End。
- 前序任务不完整时不得创建或冻结新任务，也不得先扫描新窗口；必须优先恢复 SQLite 返回的最早未完成任务，复用原 `run_id`、窗口、稳定 ID、GPT作业、报告哈希及交付去重键，只补缺失步骤。无法安全续行时保存断点并结束本次触发，不能绕过前序任务。只有前序任务达到 `RUN_COMPLETE` 才允许创建新窗口。

- 定时触发使用 `schedule_interval_minutes`，默认 20 分钟；每次任务取得唯一租约锁，锁记录所有者、进程身份、创建时间和租约截止时间。确认原进程不存在且账本已落盘后才能接管过期锁。
- 每次触发先执行一次 `FAST_HEALTH_CHECK`，总预算 10 秒，只检查 Chrome 控制、`focusChromeTab` 能力、网络基础连通及本地目录；页面身份与锚点检查必须在第 2 节规定的“前台聚焦 → 聚焦确认 → 刷新 → 等待 2 秒 → 只检测一次”之后完成。连续操作中页面 10 秒无响应时，只允许按本节对该角色进行一次有界恢复；仍无响应则结束本次触发并保留可恢复状态。
- 连续 3 次或持续 30 分钟仍无法安全处理的稳定 ID 进入 `HUMAN_REVIEW_QUEUE`，原窗口为 `PARTIAL_CLOSED`。该状态不改变 Y/X、不伪造 `CLOSED`；按 `PREVIOUS_RUN_COMPLETION_GATE`，在该前序任务未获得人工闭环或可审计终态前不得建立新任务窗口，也不得重复扫描、覆盖或重新计入旧 Y。
- 不设置固定的浏览器总活动时长上限。运行锁防止并发，任务按邮件闭环、GPT采集、报告生成、交付和简报阶段持续运行直至 `RUN_COMPLETE`；每个阶段完成后立即原子落盘。只有用户明确暂停或出现登录失效、验证码、页面有界恢复失败、主体冲突、确证制裁命中、关键事实矛盾、写回未知、终检失败或交付未知等真实阻塞条件时，才释放控制权并保留可恢复断点。
- 登录失效、验证码、二次验证、授权拦截、确证制裁命中、主体冲突、关键事实矛盾或写回未知状态不得自动绕过。将对应稳定 ID 隔离、告警并等待人工处理；其他独立工作继续。
