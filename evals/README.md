# 知识库问答评测

评测直接使用已经运行的知识库和已发布资料。运行前启动项目的应用与数据库，在仓库根目录使用 Python 3.10 或以上版本。宿主机无需额外安装 Python 包，索引检查借用应用容器里的环境。

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `foodmate_pdf_eval.py` | 评测入口。检查目标原文是否已入库、是否进入本次检索、答案和引用是否符合预期。 |
| `foodmate_pdf_cases.json` | 默认的 5 道对照题，覆盖武威熏醋条款、食用盐指标和实施日期，以及证据不足时的回答。 |
| `foodmate_scenario_cases.json` | 7 道实际场景题，覆盖日常问法、信息不足时追问、福建标签通知和香辛料质检的多轮追问。也定义了全套评测用的两道补充对照题。 |
| `foodmate_extended_cases.json` | 2 道独立补充题，分别检查香辛料标准的适用范围和福建通知的标签审核要求。 |

## 怎么运行

```powershell
# 默认运行 5 道对照题
python evals/foodmate_pdf_eval.py

# 全套 14 题，对比指定标准和自然问法
python evals/foodmate_pdf_eval.py --suite all

# 全套仅测入库和检索
python evals/foodmate_pdf_eval.py --suite all --retrieval-only

# 单独运行 2 道补充题
python evals/foodmate_pdf_eval.py --cases evals/foodmate_extended_cases.json
```

- **完整问答**需要输入现有知识库账号和密码。脚本通过真实接口新建评测对话，通常调用应用已配置的 DeepSeek。实施日期题也可能直接使用结构化元数据。评测对话会保留在账号历史中，资料的发布状态保持原样。
- **仅测检索**无需登录，也无需调用问答模型。可加到任一用例集，答案阶段显示「未验证」。
- 只跑 7 道自然问法可用 `--suite scenarios`。`--cases` 直接指定用例文件，优先于 `--suite`。
- 默认连接 `http://127.0.0.1:8000`，读取 `seasoning-qa-system-app-1` 容器。部署地址或容器名不同时，用 `--base-url` 和 `--app-container` 指定。

## 怎么看结果

终端每题依次显示 **入库、检索证据、答案忠实度**。第三项综合检查答案或必要追问是否符合预期，以及引用是否支持结论。

报告默认保存在 `data_collection/output/kb-eval/<运行时间>/`，也可用 `--output` 指定目录。`result.md` 是摘要，`result.json` 记录实际答案、证据片段、引用顺序、页码、文件 ID 和对话 ID。退出码 `0` 表示所测项通过，`1` 表示有失败，`2` 表示存在未验证的所测项。仅测检索时，答案阶段不计入退出码。

知识库新增资料后，复跑证据不足题前先核对预期，因为新资料可能已经包含直接依据。
