# 食品伙伴网调味品资料采集

## 当前进展

- 专项限量已采集 **5,572 行**，覆盖添加剂、真菌毒素、污染物和农药残留。兽药残留库按动物种类组织，未找到调味品分类。
- 首批产品标准已采集 **33 个版本**，覆盖酱油、食醋、酿造酱、调味料酒、香辛料、调味料、食盐、味精及通用分类。已核对并保存 **7 份公开 PDF**，其余 26 个版本有目录信息。CSV 共 37 行，含 33 行版本信息、3 条适用范围和 1 条表格指标。

## 如何运行

启动 Docker Desktop，在仓库根目录按需执行。

```powershell
# 采集专项限量
docker compose -f data_collection/compose.yaml run --rm --build foodmate

# 采集产品标准
docker compose -f data_collection/compose.yaml run --rm --build --entrypoint python foodmate foodmate_standards.py
```

| 输出目录 | 内容 |
| --- | --- |
| `data_collection/output/foodmate/` | 专项限量 |
| `data_collection/output/foodmate-product-standards/` | 正式产品标准 |

每个目录的 `records.csv` 是采集结果，`raw/` 保存原始网页及已取得的 PDF，`run_summary.json` 记录采集数量和失败原因。查看报告中的 `snapshot_updated` 可确认本轮是否更新了 CSV。

## 对接问答知识库

采集结果是本地待审核资料。管理员对照原文核实后，可通过 `PUT /api/sources/collections/{collection_key}` 提交 CSV 草稿。专项限量使用 `foodmate-seasoning`，产品标准使用 `foodmate-product-standards`。导入解析完成后，「文件列表」可下载资料包，「标准目录」可按标准编号查找文档。
