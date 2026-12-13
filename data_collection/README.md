# 独立资料采集工具

从公开网站下载公告和附件，整理成便于查阅的文件。采集命令默认只写入 data_collection。采集结果可通过下文的批量接口导入问答知识库。

## 对接问答知识库

把完整的 `output/records.csv` 通过 `PUT /api/sources/collections/{collection_key}` 以 multipart 的 `file` 字段提交。使用已有管理员登录会话。首次提交时用 `collection_name` 登记中文资料名，可加 `category` 字段，默认为「业务资料」。`collection_key` 使用稳定的内部标识，如 `cq-inspections`。

- CSV 使用 UTF-8。必填列为 `doc_id`（采集工具现有的 `record_id` 也可）、`doc_title`、`content`、`source_url`。同一个 `doc_id` 可有多个条款或段落。
- 可选列为 `doc_number`、`doc_type`、`subcategory`、`section`、`position`、`scope`、`published_at`、`effective_at`、`version`、`status`、`review_reason`。日期用 `YYYY-MM-DD`。没有规范文件类型和时效依据的记录按参考信息处理。填写了 `review_reason` 的片段不参与问答检索。
- 接口按内容去重，采集时间变化不会产生新批次。新内容更新该资料集的待审核草稿；已有发布版继续用于问答，直到管理员在知识库维护发布替代版。草稿正在解析时返回 HTTP 409，等待后可重试。
- 知识库统一将快照保存为 `中文资料名_YYYYMMDD_第NN版.csv`。日期使用保存时的北京时间，版号随同一资料集的内容更新递增。相同内容的重复提交保留现有版号。采集工具仍可提交 `records.csv`，由服务生成名称。
- 用 `GET /api/sources/collections/{collection_key}` 查看解析和发布状态。若本轮采集只产出了部分数据，先保留当前完整快照；审核时按整批核对，发布后新快照会接替旧版。

知识库中的资料包也以 UTF-8 CSV 下载。每行保留文档标识、条款、原文位置和来源链接。

以下例子使用通过项目登录接口获得的管理员会话 Cookie 文件：

```powershell
curl.exe --fail --cookie session.cookies.txt --request PUT --form "file=@output/records.csv" --form "collection_name=重庆食品抽检公告" http://127.0.0.1:8000/api/sources/collections/cq-inspections
curl.exe --fail --cookie session.cookies.txt http://127.0.0.1:8000/api/sources/collections/cq-inspections
```

## 当前工作结论

**重庆单来源的基本流程已跑通：采集 → 附件更新检查 → Excel 整理 → 结果报告 → 人工核对。** 使用一条采集命令即可，无需再手动执行表格提取。

| 最近一次完整验证 | 结果 |
|---|---|
| 公开列表 | 2 页、16 篇公告，全部处理，未触及数量上限 |
| 附件 | 49 个均返回“未修改”，无需重复下载正文 |
| Excel | 33 个文件成功整理，无未识别表头或未拆分文本 |
| 整理结果 | 64,217 条产品记录、288 条检测明细 |
| 待人工核对 | 7 条多样本检测记录，已列入 review_required.csv |
| 验证 | 19 项离线测试通过；一键流程已实际运行成功 |

这些是当前样本数量，不代表每次运行都相同，也不代表全部属于调味品。当前公开列表最早为 2026 年 1 月，**尚未补齐五年历史**。
## 1. 目前能做什么

| 功能 | 当前情况 |
|---|---|
| 来源 | 仅接入重庆市市场监督管理局“检查结果及后处置”栏目 |
| 采集数量 | 默认最多查看 3 页列表、采集 100 篇公告及附件；实际数量以网站公开列表为准 |
| 时间范围 | 每次按北京时间当天倒退五年；闰日取有效日期 |
| 文件整理 | 保存公告标题、日期、正文、网址；附件按公告分文件夹 |
| 表格提取 | 读取 XLSX，整理产品和部分检测项目，保留原表位置 |
| 更新检查 | 询问服务器附件是否变化，未变化时不重复下载文件正文 |
| 失败处理 | 临时网络错误有限重试；支持恢复未完成的详情任务 |

**还没完成五年全量采集，也没有覆盖最初讨论的全部网站。** 当前产品清单包含其他食品和保健食品，尚未筛选为纯调味品数据。法规、标准、处罚及文献来源留待后续扩展；现行适用的早期法规标准不统一受五年限制。

## 2. 怎么运行

先启动 Docker Desktop，再在 PowerShell 进入本目录：

```powershell
cd D:\lizhao\lab_proj\seasoning-qa-system\data_collection
```

### 第一步：准备环境

```powershell
docker compose build
```

只构建运行环境，**不会采集**。首次使用、代码或依赖变化后执行；仅修改采集配置不用重新构建。

### 第二步：一键采集和整理

```powershell
docker compose run --rm collector
```

自动完成公告采集、附件下载或更新检查、Excel 整理，最后生成 output/REPORT.md 和 review_required.csv。先看报告，再按待核对清单回原表检查。--rm 只清除临时容器，不删除结果；不会自动定时运行，不需要启动问答系统。

### 可选：只整理已下载的文件

```powershell
docker compose run --rm collector --local-only
```

只读取本地 XLSX，不访问网站。重新生成明细和工作人员报告，不重新采集。若只需要原始提取功能，仍可用 --entrypoint python 执行 extract_excel.py。

### 中断后接着跑

```powershell
docker compose run --rm collector --config config/sources.json --output output --resume
```

按 tasks.json 重试未完成或失败的详情任务，跳过已完成任务。不查找新公告。需要恢复时先用这条命令；普通采集会重建任务清单。列表查找阶段中断，仍需普通采集重跑。

### 强制重新下载附件

```powershell
docker compose run --rm collector --config config/sources.json --output output --force-attachments
```

不用服务器的“未修改”判断，直接下载，用于核查网站更新。文件内容不同会另存，旧原件不覆盖。--resume 仍跳过已完成任务，即使同时使用强制选项。

## 3. 结果在哪里

工作人员优先看下面这些文件：

| output 下的路径 | 用来做什么 |
|---|---|
| REPORT.md | 优先看这里：本轮结果、采集范围、接下来要检查什么 |
| review_required.csv | 产品明细中需要核对的记录，附原文和位置 |
| run_summary.txt | 看最近一轮采集是否成功 |
| run_summary.json | 看失败原因、采集数量和任务进度 |
| records.csv | 看公告清单、正文和原始网址 |
| attachments.csv | 找附件、下载状态、本地路径和原始网址 |
| attachments/ | 打开原始附件，文件名可读 |
| extracted/inspection_rows.csv | 产品清单，一行对应原表的一条产品记录 |
| extracted/inspection_items.csv | 检测项目明细，一个产品可对应多个项目 |
| extracted/extraction_summary.json | 看 Excel 整理是否有遗漏或待核对内容 |
| extracted/sheet_coverage.csv | 看每张表输出、跳过了多少行 |
| extracted/skipped_rows.csv | 看哪些行未输出、原因及原文 |

下面这些主要供程序和排错使用，不必逐个打开：

| 路径 | 用途 |
|---|---|
| records/ | 每篇公告的 JSON 档案，用来更新及重新生成清单 |
| raw/ | 原始网页，哈希文件名用于核对；不放旧版附件 |
| quarantine/ | 日期或正文异常的公告档案，需核查，不进入公告 CSV |
| excluded/ | 超出日期范围的公告档案，不进入公告 CSV |
| tasks.json | 本轮选中的详情任务及完成进度 |
| runs.jsonl | 累计执行日志，排查具体请求 |
| pagination_check/ | 曾用于分页测试的临时副本；正式采集不依赖它 |

同一公告只保留一个当前 JSON 状态，原件仍保留。网络失败时可能保留旧档案，不能把它误认为本轮更新成功。附件清单包含各类档案中的附件，用 record_state 区分。

采集汇总每轮覆盖，日志持续追加。CSV 和表格整理结果会重新生成。不要同时启动多个程序写同一个 output。CSV 含网页原文，勿执行原文带入的表格公式。

## 4. 怎么判断运行是否正常

### 采集结果

打开 run_summary.json：

| 字段或状态 | 含义 |
|---|---|
| success | 本轮没有记录到失败或隔离，仍需业务审核 |
| needs_review | 有日期或正文异常的公告 |
| partial_failure | 页面或附件有失败，查看 errors |
| attachment_saved | 本轮完整下载并保存的附件数量 |
| attachment_not_modified | 服务器返回 304：附件未变，保留本地文件 |
| detail_limit_reached: true | 找到的公告多于下载上限，还没全部采集 |
| task_counts | 任务完成、失败及待执行数量 |

例如 attachment_not_modified 为 16，表示 16 个附件不需要重复下载正文。已经在重庆本批附件上实际验证成功；其他网站或未来响应可能不同。

ETag 和 Last-Modified 是服务器提供的文件版本标记，保存在附件清单。无标记、文件丢失或本地校验失败时，会完整下载。基础校验能拦截空文件、错误网页及部分类型不符文件，但不能保证文档内容正确。

网络超时和部分临时错误最多尝试 3 次。403、404 不反复重试；服务器要求等待超过 60 秒时停止，稍后再运行。详细日志查看：

```powershell
Get-Content .\output\runs.jsonl -Tail 20
```

### Excel 整理结果

**“无异常”不等于“所有数据都正确、完整”。** 网站改变表头、合并单元格或排版，都可能让原规则失效。

| 检查项 | 去哪里看 |
|---|---|
| 文件打不开、表头认不出 | extraction_summary.json 的 issues |
| 有多少复杂检测文本未拆开 | unparsed_result_rows |
| 有多少多样本检测记录要人工核对 | sampling_plan_rows；明细的 parse_status |
| 哪些行被跳过 | skipped_rows.csv |
| 输出行数是否能对上原表 | sheet_coverage.csv |
| 某条结果来自哪里 | 明细中的附件网址、sheet、row、result_cell |

行数分为：空行、表头、表头前内容、产品输出、表头后跳过行；五类合计等于文件实际存储的行数。标题说明属于表头前内容，不一定是错误。

status 为 needs_review 时需排查；completed_pending_review 表示通过现有检查，仍待人工审核。文件异常和表头后跳过行会使命令返回 1；仅有复杂检测文本未拆分时不一定返回 1，因此也要看状态和数量。

每次抽查几条原表和结果，尤其检查新格式、检测值、单位、标准值及来源位置。当前仅识别部分表头；数值和日期保留底层原值，未套用 Excel 显示格式，公式只读缓存并标记。

## 5. 检测明细有什么用

原表可能把多个结果放在同一格：

> 铅║0.2mg/kg║≤0.1mg/kg；菌落总数║100CFU/g║不得检出

程序将能明确识别的内容整理为：

| 检测项目 | 检测结果 | 原表中的标准值 |
|---|---|---|
| 铅 | 0.2mg/kg | ≤0.1mg/kg |
| 菌落总数 | 100CFU/g | 不得检出 |

上例仅演示格式，不是实际产品判断。拆不清的保留原文，在产品清单中标记“待核对”。不凭空补充合格表里没有的检测结果，不换算单位，不判断超标或处罚。

每条明细保留“原始网址 → 附件 → 工作表 → 行号/单元格”，为以后展示回答依据做准备；当前没有导入问答系统。

### 新增业务列怎么读

| 列名 | 含义 |
|---|---|
| manufacturer、manufacturer_address | 原表标称的生产企业及地址 |
| sampled_unit、sampled_address | 被抽样单位及地址 |
| sampled_province、sampled_district | 原表中的省份、区县 |
| specification、brand | 规格、商标 |
| production_date、batch_no | 原表单独列出的生产日期、批号 |
| production_date_or_batch | 原表合写的“生产日期/批号”，不强行拆开 |
| test_agency、tested_items_raw | 检验机构、原表检验项目 |
| food_category、remarks | 食品类别、备注；没有就留空 |
| field_cells | 各字段在原表中的单元格位置 |

旧 batch 列为兼容保留，可能是日期或混合文本，不能直接当成批号。本批原表没有食品类别列，food_category 留空。

“一个项目测多个样本”不等于“多个检测项目”。遇到含 n、c、m、M 的多样本方案，完整保留结果并提示人工核对，不自动判定合格。Excel 上标等显示样式尚未保留，例如“×105”需回原表确认，不能直接拿来计算。
## 6. 常用配置

修改 config/sources.json：

| 配置 | 含义 |
|---|---|
| enabled | 是否采集该来源 |
| url、id | 来源入口及标识 |
| max_details | 最多采几篇公告，当前 100 |
| max_list_pages | 最多查几页列表，当前 3 |
| lookback_years | 设为 5 表示滚动五年；省略则不限制历史年份 |
| download_attachments | 是否下载附件 |
| pagination | 重庆用 wcm，读取网页提供的页码参数 |
| resource_type、region、publisher | 资料类型、地域及发布单位 |

维护人员才需调整：page_type（入口是列表还是详情）、list_link_selector（详情链接位置）、next_page_selector（普通下一页链接位置）、body_selector（正文位置）、date_selector（日期位置）、detail_urls（补充详情网址）、min_content_chars（正文最少字符数，默认 150）。重庆页面的标题和日期优先取官方元数据。

详情和附件仅访问同域；单份下载上限 25 MB，Office 解压总量上限 150 MB。请求至少间隔两秒，遵循 robots.txt。访问受限或重定向时需核实来源，不绕过限制。

## 7. 验证命令

在本目录运行全部离线测试，不访问网站、不覆盖已有结果：

```powershell
docker compose run --rm -v "${PWD}:/checks:ro" --entrypoint python collector -m unittest discover -s /checks -p "test_*.py"
```

当前 19 项测试通过。真实附件变更后的更新分支主要由离线测试覆盖；重庆 304 返回已实际验证。

## 8. 尚未完成

优先顺序：先稳定当前来源的数据质量，再补齐历史范围，最后扩展来源。

- 五年完整历史来源覆盖，以及其他网站接入。
- 调味品分类筛选、更多表头和复杂检测文本识别。
- PDF、Word、旧 XLS 内容解析，以及法规条款定位。
- 列表阶段的恢复、单篇处理中断时的更细进度保存。
- Excel 日期和上标等显示格式的保留。

### 日常运行需注意

- 正常采集会重建任务清单；有中断任务时，先用 --resume。
- 恢复模式也会自动整理并生成报告，但不查找新增公告。
- --local-only 只整理本地文件，不更新采集汇总，不能据此判断网站采集成功。
- 采集失败时，历史档案仍可能进入整理结果；看 REPORT.md 时要区分“本次采集”与“全部已保存资料”。
- review_required.csv 只列产品记录的待核对项；文件打不开、未知表头和跳过行还要看提取汇总及 skipped_rows.csv。
- 命令正常退出不等于业务审核通过；7 条多样本记录仍需人工确认。

## 9. 分阶段改进记录

以下数字为历史阶段；当前行为以上方操作说明为准。

| 阶段 | 改了什么 | 有什么用 / 验证结果 |
|---|---|---|
| 1 | 试采数据库导航首页 | 发现只是目录，不能当正式资料 |
| 2 | 接入重庆抽检公告及附件 | 成功下载 5 篇公告、16 个附件 |
| 3 | 滚动五年、异常隔离、运行汇总 | 明确日期范围，失败不再被当作成功 |
| 4 | 附件可读命名，生成附件清单 | 工作人员能按公告和文件名查找 |
| 5 | 清理旧版哈希附件 | 迁移 3 个历史引用，核对副本后删除 16 个旧文件 |
| 6 | 读取 Excel，保存原表位置 | 初步提取 27,779 条产品记录 |
| 7 | 兼容“标称产品名称”表头 | 补回 226 条，总计 28,005 条；增加普通分页 |
| 8 | 适配重庆网页分页 | 实测 2 页发现 16 个链接，仍只选前 5 篇 |
| 9 | 统计输出与跳过行 | 样本 28,044 行 = 26 行说明 + 13 行表头 + 28,005 行产品 |
| 10 | 网络错误有限重试 | 临时故障可自动再试，最多 3 次 |
| 11 | 下载文件类型校验 | 拦截错误网页；本地 19 个附件通过检查 |
| 12 | 校验本地附件后复用 | 减少重复保存；后被第 14 阶段更新检查完善 |
| 13 | 保存任务，支持 --resume | 中断后继续未完成的详情，跳过已完成项 |
| 14 | 询问服务器附件是否变化 | 未变则复用，有变则下载；增加强制下载选项 |
| 15 | 实际验证服务器“未修改”响应 | 16 个附件返回 304，本地 19 个附件路径和哈希正常 |
| 16 | 把一格中的多项检测结果拆开 | 初次输出 112 条项目明细，2 行复杂文本待核对 |
| 17 | 正确保留一个项目下的多个样本结果 | 明细增至 114 条；其中 2 条标记多样本方案，需人工核对 |
| 18 | 验证当前栏目全部公开公告 | 16 篇公告、49 个附件全部成功；33 个 Excel 输出 64,217 条产品和 288 条检测明细 |
| 19 | 将企业、规格等信息单独列出 | 方便筛选和核对；每个字段记录原单元格，不猜测缺失信息 |
| 20 | 一条命令串起采集、整理和报告 | 自动生成 REPORT.md 和待核对清单，减少手工操作 |

以上数量是当时样本结果，不代表以后每次运行的数量，也不代表全部属于调味品。
