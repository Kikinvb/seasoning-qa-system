# 调味品安全风险监测预警及问答系统

系统提供调味品标准问答、食品安全风险预警和管理员工作台。标准问答从已发布的知识库检索依据，并在回答中提供引用。风险预警采集公开信息，由模型分析风险。管理员通过工作台维护资料、采集任务和模型配置。

[访问已部署系统](https://47.111.231.12/food/) · [Ubuntu 原生部署与维护](deploy/native/README.md)

## 更新记录

| 更新时间（北京时间） | 提交人 | 提交内容 |
| --- | --- | --- |
| 2026-12-14 00:50 | 廖晨宇 | 新增员工自助注册与一次性恢复码找回密码，分开管理员重置密码和角色调整入口，修复多份 CSV 并存时测试误选文件的问题。 |

## 注册与密码找回

首次使用时请先创建管理员。系统初始化后，**任何能访问登录页的人都可以注册员工账号，无需管理员审核**。自助注册只授予员工权限。团队内部使用时，请在对外部署前确认访问范围。

| 操作 | 入口与步骤 |
| --- | --- |
| 注册员工账号 | 在登录页选择「创建员工账号」，填写账号并两次输入至少 10 个字符的密码。注册后复制或下载恢复码，妥善保管。 |
| 已有账号生成恢复码 | 登录后打开右上角账号菜单，选择「账号恢复码」，验证当前密码后生成。管理员也可使用此入口。 |
| 忘记密码 | 在登录页选择「忘记密码」，输入账号、含短横线的恢复码和新密码。重置后保存新恢复码。整个过程无需邮箱或短信。 |
| 员工遗失密码和恢复码 | 管理员核实身份后，进入「开发者工作台 → 系统管理 → 用户管理」，点击对应账号旁的「重置密码」，两次输入新密码并确认。员工重新登录后请修改密码并生成新恢复码。 |
| 修改本人密码 | 在右上角账号菜单选择「修改密码」。管理员不能在用户管理列表中重置自己的密码。 |

恢复码只显示一次，数据库仅保存摘要。使用恢复码或生成新码后，旧码立即失效。管理员重置密码、调整角色或启停账号时，原恢复码和已有登录会话也会失效。建议管理员首次登录后就保存恢复码。

**升级提示**　请同时更新前后端并重启问答服务。启动时系统会给 `app_user` 表增加可空的 `recovery_digest` 字段，已有账号仍可使用原密码。无需重新导入知识库，也无需配置发件邮箱。

## 当前知识库

当前整理完成的知识库共有 **238 份文档**，按用途归入 **4 个 UTF-8 CSV 资料包**。下面是本地项目在 2026-12-13 核对的资料状态。

| 资料包 | 内容 | 文档数 | 发布状态 |
| --- | --- | ---: | --- |
| `核心调味品标准_20261213_第01版.csv` | 已对照标准原文核验的酱油、食醋标准 | 3 | 已发布，参与问答 |
| `标准储备_20261213_第01版.csv` | 其他国家标准、地方标准和行业标准 | 19 | 草稿，待审核 |
| `法规与规章_20261213_第01版.csv` | 法律、行政法规和部门规章 | 90 | 草稿，待审核 |
| `行业文献与资讯_20261213_第01版.csv` | 行业文献和资讯，供背景查阅 | 126 | 草稿，待审核 |

核心标准包收录 **GB 2717-2018《食品安全国家标准 酱油》**、**GB 2719-2018《食品安全国家标准 食醋》**和 **GB/T 18186-2025《酱油质量通则》**。表格条款保留指标、限值、单位以及原文位置和来源。按产品类型和等级分列的限值分别保存，检验方法保留完整编号。

管理员在「知识库维护」按资料包管理和下载，在「标准目录」可按编号、名称或分类查找 **22 份标准**。原混合包和此前逐份导入的文件已归档。四个资料包及其发布状态保存在现有部署的数据库中。仓库的 `data/processed/` 只提供新部署可选的种子文件，新建数据库后需自行导入资料、核对版本并发布。

## 仓库结构

| 路径 | 用途 |
| --- | --- |
| `app/` | FastAPI 后端，负责账号与会话、资料导入、标准检索、问答和预警转发。数据库结构在 `app/schema.sql`。 |
| `frontend/` | React 和 Vite 主界面，包含标准问答和开发者工作台。 |
| `warning-integration/` | 将上游预警服务接入主系统的身份认证、界面和附件处理。 |
| `data/processed/` | 新部署可选的种子 CSV。当前四个分类资料包由部署数据库管理。 |
| `data_collection/` | 独立的公开资料采集工具，保存公告和附件、整理 Excel，并可将完整 CSV 快照送入知识库审核。 |
| `deploy/native/` | Ubuntu 部署所需的 systemd、Nginx 和环境配置模板。 |
| `tests/` | 问答后端、知识库导入和部署配置的自动化测试。 |

`compose.yaml` 启动问答服务和 PostgreSQL，`compose.warning.yaml` 加入风险预警服务。完整部署需要另行获取固定版本的上游预警源码，放在仓库根目录的 `warning-system/`。

## 本地启动

以下步骤适用于 Windows PowerShell 和运行 Linux 容器的 Docker Desktop。已经装好 Windows 原生运行包的环境，可以使用随运行包提供的「启动助手」和「停止助手」。

首次部署先克隆仓库。已有仓库直接进入项目根目录。

```powershell
git clone https://github.com/Kikinvb/seasoning-qa-system.git
cd seasoning-qa-system
```

首次获取预警源码时切到下方固定提交。已有预警目录时先核对 `git -C warning-system rev-parse HEAD`。

```powershell
if (-not (Test-Path warning-system)) {
  git clone https://github.com/xiaotianxucode/food-safety-warning-system.git warning-system
  git -C warning-system checkout --detach 8fd7242599c870d1fea0c19baa334549e7e2f49a
}
```

准备本地环境文件和两服务共用的签名密钥。预警首次启动时关闭自动采集，便于先做人工试采。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path .model.env)) { Copy-Item .model.env.example .model.env }

if (-not (Test-Path warning-system/.env)) {
  (Get-Content warning-system/.env.example) -replace '^SCHEDULER_ENABLED=.*$', 'SCHEDULER_ENABLED=false' |
    Set-Content -LiteralPath warning-system/.env -Encoding ascii
}

if (-not (Test-Path .warning-secret)) {
  $warningSecretBytes = New-Object byte[] 32
  $warningSecretGenerator = [Security.Cryptography.RandomNumberGenerator]::Create()
  try {
    $warningSecretGenerator.GetBytes($warningSecretBytes)
    ([BitConverter]::ToString($warningSecretBytes) -replace '-') |
      Set-Content -LiteralPath .warning-secret -Encoding ascii -NoNewline
  } finally {
    $warningSecretGenerator.Dispose()
  }
}
```

编辑 `.model.env`，填写所用模型服务的 `MODEL_BASE_URL`、`MODEL_NAME` 和 `MODEL_API_KEY`。问答和预警共用这份配置，各自的提示词在工作台维护。

```powershell
docker compose -f compose.yaml -f compose.warning.yaml up -d --build --wait
docker compose -f compose.yaml -f compose.warning.yaml ps
```

打开 [本地系统](http://127.0.0.1:8000/)。新数据库按页面提示创建管理员，密码至少 10 位。已有部署继续使用原问答账号。管理员可在「开发者工作台 → 系统管理 → 模型管理」分别测试问答和预警的模型连接。

## 知识库与标准问答

1. 管理员在「知识库维护」上传 PDF、DOCX、XLSX 或 UTF-8 CSV，单文件上限 25 MB。首次索引需要下载中文嵌入模型。
2. 在「导入任务」查看文件处理结果。已就绪表示解析和索引完成，**审核发布后才参与问答**。上传请求失败可按请求编号定位，解析失败会显示原因。
3. 在「标准目录」按标准编号、名称或分类查找包内文档。可识别的 PDF 和 DOCX 表格会保留行列关系，数值连写等待核对片段会排除出检索。已上传的 PDF 和 DOCX 可在导入任务中重新解析。
4. 问答可指定查询日期，例如「截至 2026-11-30，GB/T 18186-2025 是否已实施？」。核对回答时打开引用，确认版本、条款、数值、单位和适用范围。跨类别比较时，逐项查看每个类别是否都有对应引用。

资料包和采集快照采用 `中文资料名_YYYYMMDD_第NN版.csv`。每行保留文档标识、内容、位置和来源。历史版本和待确认的条款应先核对时效和适用范围，再决定是否发布。

## 两种采集流程

- **风险预警**在系统内运行。管理员在「预警管理 → 采集配置」启用所需来源，再到「任务中心」手动试采。试采确认后，可在 `warning-system/.env` 设置 `SCHEDULER_ENABLED=true`，重建或重启预警服务。普通用户从主界面查看已发布预警。
- **独立资料采集**在 `data_collection/` 中运行，产出公告、附件、整理结果和待核对清单。后续可将完整 UTF-8 CSV 通过管理员接口 `PUT /api/sources/collections/{collection_key}` 提交为草稿。同一批次内容去重，内容更新会刷新草稿。审核发布后才替换原发布版。 [采集操作与接入格式](data_collection/README.md#对接问答知识库)

## 开发、更新与排查

本地开发使用 Python 3.12。安装根目录 `requirements.txt` 后运行后端测试。完整预警集成使用 Node.js 24。

```text
python -m unittest discover -s tests -v
npm ci --prefix frontend
npm run build --prefix frontend
```

升级前备份 PostgreSQL、预警 SQLite 和部署配置。更新源码后使用原启动命令重建，应用启动时会更新数据库结构。

```powershell
docker compose -f compose.yaml -f compose.warning.yaml logs --tail 100 app warning
docker compose -f compose.yaml -f compose.warning.yaml stop
```

`stop` 会保留数据卷。`down -v` 会删除数据卷。实际环境文件、签名密钥和数据库由部署者保管。配置外部模型后，问答会发送问题和命中的资料片段，预警分析会发送待分析内容。

共享服务器使用子路径时，请统一配置后端、前端构建和 Nginx 路径。 [部署模板与验证步骤](deploy/native/README.md)
