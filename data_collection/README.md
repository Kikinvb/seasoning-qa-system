# 食品伙伴网调味品资料采集与入库

## 采集范围

| 脚本 | 内容 | 默认输出目录（相对于 `data_collection/output/`） |
| --- | --- | --- |
| `foodmate.py` | 调味品相关的添加剂、真菌毒素、污染物、农药和兽药残留等专项限量，并检查标准新版和修改单 | `foodmate/` |
| `foodmate_standards.py` | 「调味品」总列表和各子栏目的标准，保留不同年份的版本。取得 PDF 后核验封面并提取正文和表格 | `foodmate-product-standards/` |
| `foodmate_laws.py` | 国家、地方、其他、国外法规的正文和附件链接。加 `--seasoning` 后只导出调味品相关法规与适用的通用要求 | `foodmate-laws-seasoning/`（调味品）或 `foodmate-laws/`（全栏目） |

## 首轮导入知识库

### 1. 准备三份完整快照

已有 `records.csv` 可以直接打包，无需重新采集。首次导入建议使用 **完整快照**。当前三批的检查结果如下，数量按 `doc_id` 和 CSV 数据行统计。

| 页面中选哪个资料集 | 原始 CSV 所在目录（相对于 `output/`） | 文档数 | 数据行 | 分卷数 |
| --- | --- | ---: | ---: | ---: |
| 调味品产品标准 | `foodmate-product-standards/` | 5,288 | 8,777 | 1 |
| 调味品专项限量 | `foodmate/` | 4 | 5,572 | 1 |
| 调味品法规 | `foodmate-laws-seasoning/` | 2,034 | 81,755 | 7 |

已打包时，在各输出目录查看 `import/latest.txt`，它指向最近生成的 `manifest.json`。确认清单里的 `mode` 为 `full`。重新打包可在仓库根目录执行下列命令。编辑过用于入库的工作副本时，也用同一方式为副本重新生成清单。

```powershell
docker compose -f data_collection/compose.yaml build foodmate
docker compose -f data_collection/compose.yaml run --rm --entrypoint python foodmate collector.py --package output/foodmate-product-standards/records.csv
docker compose -f data_collection/compose.yaml run --rm --entrypoint python foodmate collector.py --package output/foodmate/records.csv
docker compose -f data_collection/compose.yaml run --rm --entrypoint python foodmate collector.py --package output/foodmate-laws-seasoning/records.csv
```

打包会在 `import/<批次>/` 内生成清单和 CSV 分卷。同一 `doc_id` 始终在同一卷，自动切分目标为每卷最多 24 MiB。上传接口限制每卷 25 MiB、每批 256 MiB。

### 2. 在页面提交草稿

1. 本地应用若尚未运行这版代码，在仓库根目录执行 `docker compose up -d --build app`，然后用管理员账号登录应用。
2. 进入 **开发者工作台 → 知识库维护 → 导入采集快照**。每次选一个资料集，从同一批次目录同时选择 `manifest.json` 和它列出的全部 `records-*.csv`，再点 **提交草稿**。
3. 在 **导入任务** 中等解析成功，再到文件列表或标准目录查看文档数、切片数和待核对原因。页面报告缺卷或校验失败时，按对应清单重新选取文件。三个资料集分别提交一次。

### 3. 复核后发布

**解析成功只表示资料已入库。** 发布后问答仍会跳过带 `review_reason` 的切片。采集来源和一般核对说明放在 `review_note`，OCR 条款、未识别的法规状态、列表与详情状态冲突等具体问题才留在 `review_reason`。实际核验结果以审核记录为准。

先对照原文抽查常用产品的条款、单位、适用范围和时效。对带异常标记的内容，只在入库工作副本中清除已经核实的问题，再重新打包更新同一草稿。审核后在文件列表设为 **已发布**，用代表性问题核对引用的版本和条款。已有采集结果使用各目录 `import/latest.txt` 指向的新版分卷和清单，原始 CSV 已备份在该目录的 `import/backups/` 下。

### 可选的单文件 API

如需通过命令上传一份不超过 25 MiB 的 CSV，可在仓库根目录用 PowerShell 7 执行。多卷批次使用上面的页面入口。

```powershell
$baseUrl = 'http://127.0.0.1:8000'
$credential = Get-Credential -UserName 'admin' -Message '请输入知识库管理员密码'
$login = @{ username = $credential.UserName; password = $credential.GetNetworkCredential().Password } | ConvertTo-Json -Compress

Invoke-RestMethod "$baseUrl/api/auth/login" -Method Post -ContentType 'application/json; charset=utf-8' -Body $login -SessionVariable kbSession -ErrorAction Stop | Out-Null

Invoke-RestMethod "$baseUrl/api/sources/collections/foodmate-product-standards" -Method Put -WebSession $kbSession -Form @{
    file = Get-Item 'data_collection/output/foodmate-product-standards/records.csv' -ErrorAction Stop
    collection_name = '调味品产品标准'
    category = '产品标准'
} -ErrorAction Stop
```

已有资料集可省略 `collection_name`，系统会沿用登记名称。专项限量和法规的资料集标识分别为 `foodmate-seasoning` 和 `foodmate-regulations`。

## 日常采集与更新

在仓库根目录执行相应命令。已有完整采集基线时，默认检查增量。完成首轮发布后，可在同一个页面提交脚本生成的增量清单和分卷，审核通过后发布。服务器会保留已有文档，只有新增或检索文本变化的片段需要生成新向量。

```powershell
docker compose -f data_collection/compose.yaml run --rm --build foodmate
docker compose -f data_collection/compose.yaml run --rm --build --entrypoint python foodmate foodmate_standards.py
docker compose -f data_collection/compose.yaml run --rm --build --entrypoint python foodmate foodmate_laws.py --seasoning
```

- **增量扫描**从栏目前面开始，遇到连续两页的链接都见过时停止，每个栏目默认最多检查 20 页。网站如果把补录条目插到后面，本轮可能漏掉。报告中的「未发现更新」只覆盖本轮检查范围。需要扩大窗口可用 `--update-page-limit`。
- **全量核对**时，产品标准或专项限量加 `--rebuild`。法规用 `--seasoning --output output/foodmate-laws-seasoning-rebuild` 在新目录遍历，便于和现有基线核对。专项限量默认先查版本与修改单，检测到变化时再读取相关限量表。
- **试跑或续采**时，产品标准可用 `--catalog-preview`，法规可用 `--first-page`。法规从头采集或续采时，也可用 `--pages-per-run 50` 分批。中断后保留原输出目录和 `crawl_state.sqlite3`，用原命令续跑，同一目录一次只运行一个采集进程。
- **增量按顺序提交**。报告没有新导入清单时，无需再次上传。已产生多批增量时按先后顺序提交；若缺了中间批次，可从当前 `records.csv` 重新打包完整快照，审核后接续。

## 输出文件

| 文件或目录 | 用途 |
| --- | --- |
| `records.csv` | 当前累计采集快照，保留 `doc_id`、`doc_title`、`content`、`source_url` 等入库字段 |
| `import/` | 完整快照或增量的导入清单和分卷 |
| `raw/`、`documents/` | 原始网页、已有 PDF，以及核验后生成的可读文件名副本 |
| `run_summary.md`、`run_summary.json`、`reports/` | 最近一轮简报、运行明细及历史归档。用 `snapshot_updated` 确认是否写入了新 CSV |

产品标准「已采详情」表示保存了详情信息。PDF 状态 `verified_cover` 表示已保存并通过封面核验，`needs_review` 表示获取、核验或正文提取有问题，`metadata_only` 表示仅有详情信息。试跑、旧的全栏目法规、归档和问答评测目录不属于上述三批首轮快照。

## 采集脚本测试

- `test_collector.py` 检查请求重试、`304 Not Modified`、分卷和增量扫描边界。
- `test_foodmate.py` 检查专项标准的新版识别及修改单日期提取。
- `test_foodmate_standards.py` 检查产品标准编号、PDF 核验与复用、备用来源、表格提取和版本替代判断。

安装 `data_collection/requirements.txt` 中的依赖后，在仓库根目录运行 `python -m unittest discover -s data_collection`。
