import unittest
import hashlib
from io import BytesIO
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app.ingest import (JOINED_TABLE_VALUE, classify_category_group, combine_collection_parts, file_chunks,
                        knowledge_filename, merge_collection_upload, normalize_collection_snapshot, pdf_cover_metadata,
                        seed_rows, uploaded_csv_documents)
from app.kb_audit import classify_document_health, render_health_markdown, summarize_documents_health
from app.main import (ChunkUpdate, DocumentMetadataUpdate, answer_implementation, apply_chunk_update,
                      apply_document_metadata_update, has_grounded_measurements, has_valid_standard_citations,
                      resolve_query_date, validate_document_metadata)
from app.search import focus_terms, implementation_standard, operational_context, requires_standard_evidence, retrieve


class KnowledgeBaseTests(unittest.TestCase):
    def test_collection_bundle_rejects_missing_and_split_documents(self):
        header = b"doc_id,doc_title,content,source_url\n"
        parts = [("1.csv", header + b"a,First,one,https://example.org/a\n"),
                 ("2.csv", header + b"b,Second,two,https://example.org/b\n")]
        def manifest_for(files):
            entries = [{"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in files]
            batch = hashlib.sha256(("full" + "".join(entry["sha256"] for entry in entries)).encode()).hexdigest()
            return {"version": 1, "mode": "full", "files": entries, "documents": 2, "rows": 2, "batch_id": batch}

        self.assertEqual(len(combine_collection_parts(parts, manifest_for(parts))[1]), 2)
        with self.assertRaisesRegex(ValueError, "缺少分卷"):
            combine_collection_parts(parts[:1], manifest_for(parts))
        with self.assertRaisesRegex(ValueError, "多个分卷"):
            split = [parts[0], ("2.csv", parts[0][1])]
            combine_collection_parts(split, manifest_for(split))

    def test_collection_delta_upserts_withdrawal_date_without_removing_other_documents(self):
        header = "doc_id,doc_title,content,source_url,doc_type,effective_at,withdrawn_at,status\n"
        old = "a,First,one,https://example.org/a,标准,2024-01-01,,现行有效\n"
        same = "b,Second,two,https://example.org/b,标准,2024-01-01,,现行有效\n"
        change = "a,First,one,https://example.org/a,标准,2024-01-01,2026-12-19,已废止/失效\n"
        fields, rows, _ = combine_collection_parts([("delta.csv", (header + change).encode())])
        merged, overview = merge_collection_upload(fields, rows, (header + old + same).encode(), "delta")
        self.assertEqual(overview, {"added": 0, "changed": 1, "removed": 0, "documents": 2, "rows": 2})
        (first, _), (second, _) = uploaded_csv_documents(merged, collection=True)
        self.assertEqual(first["withdrawn_date"], date(2026, 12, 19))
        self.assertEqual(second["title"], "Second")

    def test_query_date_preserves_its_origin(self):
        today = date(2026, 12, 18)
        self.assertEqual(resolve_query_date("什么时候实施？", None, today), (today, "default"))
        self.assertEqual(resolve_query_date("截至12月20日是否实施？", None, today), (date(2026, 12, 20), "question"))
        self.assertEqual(resolve_query_date("截至12月20日是否实施？", today, today), (today, "request"))
        with self.assertRaises(ValueError):
            resolve_query_date("截至2月30日是否实施？", None, today)

    def test_collection_origin_and_review_notes_are_not_chunk_warnings(self):
        raw = ("doc_id,doc_title,content,source_url,issuer,attribute,review_note,pdf_error\n"
               "a,通知,正文,https://example.org/a,发布单位,监管工作通知,候选说明,附件缺失\n").encode()
        (document, chunks), = uploaded_csv_documents(normalize_collection_snapshot(raw), collection=True)
        self.assertEqual(document["extra"].obj, {"issuer": "发布单位", "document_kind": "监管工作通知",
                                                  "review_note": "候选说明", "data_issue": "附件缺失",
                                                  "collection_document_id": "a"})
        self.assertIsNone(chunks[0]["review_reason"])

    def test_operational_context_extracts_subject_and_requested_process(self):
        self.assertEqual(operational_context("福建食品厂想按当地监管要求完善标签标识和审核机制"),
                         (["福建"], ["标签标识", "审核机制"]))
        self.assertEqual(operational_context("复合香辛料调味粉的出厂检验有哪些必检项目？"),
                         (["香辛料", "调味粉"], ["出厂检验", "必检"]))

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_context_match_can_recall_an_eligible_clause_below_semantic_threshold(self, _vectors):
        from unittest.mock import MagicMock

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        row = {"id": "foreword", "similarity": 0.2, "keyword_match": False,
               "scope_hit": False, "term_hit": False, "clause_hit": False, "context_hits": 0}
        conn.execute.return_value.fetchall.return_value = [row, {**row, "id": "body", "context_hits": 2}]
        result = retrieve(conn, "香辛料调味粉出厂检验有哪些必检项目？", [], date(2026, 12, 18), False)
        self.assertEqual(result, [{"id": "body"}])

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_sampling_follow_up_uses_previous_product_and_current_process(self, _vectors):
        from unittest.mock import MagicMock

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        conn.execute.return_value.fetchall.return_value = []
        previous = "复合香辛料调味粉的出厂检验有哪些必检项目？"
        retrieve(conn, "那另外两项要隔多久抽一次？", [previous], date(2026, 12, 18), True)
        self.assertEqual(conn.execute.call_args.args[1][5:7], (["香辛料", "调味粉"], ["抽检"]))
        self.assertEqual(operational_context("那食用盐要隔多久抽一次？", previous), (["食用盐"], ["抽检"]))
        self.assertEqual(operational_context("另外两项要隔多久抽一次？"), ([], ["抽检"]))

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_multi_standard_retrieval_preserves_scope_and_focused_evidence(self, _vectors):
        from unittest.mock import MagicMock

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        unrelated = {"id": "other", "similarity": 0.9, "keyword_match": True, "term_hit": False, "scope_hit": False}
        term = {**unrelated, "id": "term", "similarity": 0.1, "term_hit": True}
        scope = {**unrelated, "id": "scope", "similarity": 0.1, "scope_hit": True}
        conn.execute.return_value.fetchall.side_effect = [[term, unrelated], [scope]]
        question = "仅依据 DBS 62/021-2026 和 GB 2721-2026，能否确认成品中苯并[a]芘的限量？"
        self.assertEqual(focus_terms(question), ["苯并[a]芘"])
        rows = retrieve(conn, question, [], date(2027, 12, 1), False)
        self.assertEqual([(row["id"], row["evidence_role"]) for row in rows],
                         [("term", "术语命中"), ("scope", "标准范围")])
        params = [call.args[1] for call in conn.execute.call_args_list[1:]]
        self.assertEqual([item[-5] for item in params], [["DBS62/021-2026"], ["GB2721-2026"]])

    @patch("app.search.reranker_config", return_value={"enabled": False})
    @patch("app.search.vectors", return_value=[[0.0]])
    def test_vinegar_metric_question_recovers_table_from_label_hit(self, _vectors, _reranker):
        from unittest.mock import MagicMock

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        label = {"id": "label", "standard_no": "GB 2719-2018", "title": "食品安全国家标准 食醋",
                 "content": "预包装食醋的标签应标示总酸含量", "authority_level": "标准",
                 "similarity": 0.9, "keyword_match": True, "term_hit": False, "scope_hit": False}
        table = {**label, "id": "table", "content": "总酸（以乙酸计）：食醋 ≥ 3.5 g/100 mL，甜醋 ≥ 2.5 g/100 mL"}
        for initial in ([label], [label, table]):
            conn.execute.return_value.fetchall.side_effect = [initial, [table]]
            result = retrieve(conn, "食醋总酸现行标准要求？", [], date(2026, 12, 29), False)
            self.assertEqual([item["id"] for item in result], ["table", "label"])

    def test_focused_measurement_requires_the_term_and_value_in_the_cited_clause(self):
        evidence = [
            {"evidence_role": "术语命中", "content": "苯并[a]芘等应符合食品安全限值。另一指标为2 mg/kg。"},
            {"evidence_role": "标准范围", "content": "食用盐中其他指标2 mg/kg。"},
        ]
        terms = ["苯并[a]芘"]
        self.assertFalse(has_grounded_measurements("最高限量为2 mg/kg。[1]", evidence, terms))
        self.assertFalse(has_grounded_measurements("最高限量为2 mg/kg。[2]", evidence, terms))
        self.assertTrue(has_grounded_measurements("仅凭目前证据无法确认。[1]", evidence, terms))
        evidence[0]["content"] = "苯并[a]芘的限量为2 mg/kg。"
        self.assertTrue(has_grounded_measurements("限量为2 mg/kg。[1]", evidence, terms))

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_numbered_clause_uses_exact_evidence_when_available(self, _vectors):
        from unittest.mock import MagicMock

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        row = {"id": "neighbor", "similarity": 0.9, "keyword_match": True,
               "scope_hit": False, "term_hit": False, "clause_hit": False}
        conn.execute.return_value.fetchall.return_value = [row, {**row, "id": "exact", "clause_hit": True}]
        found = retrieve(conn, "DBS 62/021-2026 第4.1.6条有哪些要求？", [], date(2027, 7, 1), False)
        self.assertEqual(found, [{"id": "exact"}])

    def test_implementation_question_keeps_exact_standard_version(self):
        self.assertEqual(
            implementation_standard("截至2026年11月30日，GB/T 18186—2025 是否已经实施？"),
            "GB/T18186-2025",
        )
        self.assertEqual(
            implementation_standard("截至 2026 年 11 月 30 日，GB/T 18186-2025 是否已实施？"),
            "GB/T18186-2025",
        )
        self.assertIsNone(implementation_standard("GB/T 18186-2025 实施后，二级酱油的指标是什么？"))

    @patch("app.main.implementation_evidence")
    @patch("app.main.db")
    def test_implementation_date_boundary(self, _db, evidence):
        evidence.return_value = {
            "standard_no": "GB/T 18186-2025", "effective_date": date(2026, 12, 1), "status": "即将实施",
        }
        before, before_citations = answer_implementation("GB/T18186-2025", date(2026, 11, 30))
        on_date, on_date_citations = answer_implementation("GB/T18186-2025", date(2026, 12, 1))
        self.assertIn("尚未实施", before)
        self.assertIn("已实施", on_date)
        self.assertTrue(before_citations)
        self.assertTrue(on_date_citations)

    def test_seed_keeps_limits_and_methods_with_their_applicable_rows(self):
        from app.ingest import SEED_FILE

        seed = Path(__file__).resolve().parents[1] / "data" / "processed" / "食品安全知识库_知识条目.csv"
        if not seed.is_file():
            seed = SEED_FILE
        rows = seed_rows(seed.read_bytes())
        safety = next(row["content"] for row in rows["FM-STD-53161"] if row["entry_id"] == "KB04244-T2")
        self.assertIn("≥ 0.4 g/100 mL", safety)
        self.assertIn("GB 5009.235", safety)
        grades = [row["content"] for row in rows["FM-STD-164514"] if "· 二级" in row["section"]]
        self.assertEqual(len(grades), 2)
        self.assertTrue(any("高盐稀态" in row and "≥ 0.55 g/100 mL" in row for row in grades))
        self.assertTrue(any("低盐固态" in row and "≥ 0.60 g/100 mL" in row for row in grades))

    def test_invalid_csv_encoding_has_actionable_import_error(self):
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            list(file_chunks(b"invalid\xff", ".csv"))

    @patch("pymupdf.open")
    def test_cover_metadata_recognizes_dbs_and_normalizes_pdf_date_dashes(self, open_pdf):
        pdf = open_pdf.return_value.__enter__.return_value
        pdf.__len__.return_value = 1
        cover = pdf.__getitem__.return_value
        cover.get_text.return_value = "DBS 62/021—2026\n2026-12-03 发布\n2027-06-02 实施"
        self.assertEqual(pdf_cover_metadata(b"", "DBS62- 021-2026_武威熏醋.pdf"), {
            "standard_no": "DBS 62/021-2026", "category": "地方标准",
            "publish_date": date(2026, 12, 3), "effective_date": date(2027, 6, 2),
        })
        self.assertEqual(pdf_cover_metadata(b"", "DBS62- 022-2026_不匹配.pdf"), {})
        self.assertEqual(implementation_standard("DBS 62/021—2026 何时实施？"), "DBS62/021-2026")

        cover.get_text.return_value = "GB 2721—2026\n2026⁃12⁃01 发布\n2027⁃12⁃01 实施"
        self.assertEqual(pdf_cover_metadata(b"", "GB 2721-2026_食用盐.pdf"), {
            "standard_no": "GB 2721-2026", "category": "国家标准",
            "publish_date": date(2026, 12, 1), "effective_date": date(2027, 12, 1),
        })
        cover.get_text.return_value += "\n2028-01-01 实施"
        self.assertNotIn("effective_date", pdf_cover_metadata(b"", "GB 2721-2026_食用盐.pdf"))

    def test_pdf_preserves_table_rows_and_glyph_order(self):
        import pymupdf

        with pymupdf.open() as pdf:
            cover = pdf.new_page()
            cover.insert_text((55, 55), "GB 99999-2026")
            cover.insert_text((55, 80), "2026-06-01 发布 2027-01-01 实施", fontname="china-s")
            page = pdf.new_page()
            page.insert_text((60, 64), "表2 理化指标", fontname="china-s")
            for y in (85, 115, 175):
                page.draw_line((60, y), (405, y))
            for x in (60, 175, 290, 405):
                page.draw_line((x, 85), (x, 175))
            for x, label in ((65, "项目"), (180, "指标"), (295, "检验方法")):
                page.insert_text((x, 105), label, fontname="china-s")
            page.insert_text((65, 135), "品种甲≥", fontname="china-s")
            page.insert_text((65, 155), "品种乙≥", fontname="china-s")
            page.insert_text((65, 123), "指标单位", fontname="china-s", fontsize=6)
            page.insert_text((180, 135), "3")
            page.insert_text((190, 135), "5")
            page.insert_text((187, 135), ".")
            page.insert_text((180, 155), "2.5")
            page.insert_text((295, 135), "GB/T 5009")
            page.insert_text((353, 135), "41")
            page.insert_text((350, 135), ".")
            data = pdf.tobytes()
        metadata = pdf_cover_metadata(data, "原文.pdf")
        self.assertEqual(metadata["standard_no"], "GB 99999-2026")
        self.assertEqual(metadata["effective_date"], date(2027, 1, 1))
        rows = [row["content"] for row in file_chunks(data, ".pdf") if row.get("heading_path")]
        self.assertEqual(len(rows), 2)
        self.assertIn("品种甲", rows[0])
        self.assertIn("指标：3.5", rows[0])
        self.assertIn("5009.41", rows[0])
        self.assertIn("品种乙", rows[1])
        self.assertIn("指标：2.5", rows[1])

    def test_docx_keeps_merged_parent_and_child_headers(self):
        from docx import Document

        document = Document()
        table = document.add_table(rows=3, cols=5)
        table.cell(0, 0).merge(table.cell(1, 0)).text = "指标"
        table.cell(0, 1).merge(table.cell(0, 2)).text = "类别甲"
        table.cell(0, 3).merge(table.cell(0, 4)).text = "类别乙"
        for column, label in enumerate(("一级", "二级", "一级", "二级"), 1):
            table.cell(1, column).text = label
        for column, text in enumerate(("指标 A", "0.80", "0.70", "0.90", "0.60")):
            table.cell(2, column).text = text
        stream = BytesIO()
        document.save(stream)
        rows = list(file_chunks(stream.getvalue(), ".docx"))
        self.assertEqual(len(rows), 4)
        self.assertTrue(any("类别甲 / 二级：0.70" in row["content"] for row in rows))
        self.assertTrue(any("类别乙 / 二级：0.60" in row["content"] for row in rows))

    def test_legacy_run_on_table_values_and_regulatory_question(self):
        self.assertTrue(JOINED_TABLE_VALUE.search("≥0.800.700.550"))
        self.assertTrue(JOINED_TABLE_VALUE.search("≥0.4GB5009.3."))
        self.assertFalse(JOINED_TABLE_VALUE.search("≥ 0.4 g/100 mL | 检验方法：GB 5009.235"))
        self.assertTrue(requires_standard_evidence("食醋的国家标准规定最低总酸是多少？"))
        self.assertTrue(requires_standard_evidence("甜醋总酸最低多少？"))
        self.assertFalse(requires_standard_evidence("为什么醋尝起来是酸的？"))
        self.assertFalse(has_valid_standard_citations("最低要求是 3.5。", 2))
        self.assertFalse(has_valid_standard_citations("最低要求是 3.5。[3]", 2))
        self.assertTrue(has_valid_standard_citations("最低要求是 3.5。[1]", 2))

    def test_uploaded_csv_catalogues_each_standard(self):
        csv = ("doc_id,doc_title,doc_number,content,section\n"
               "a,糖标准,GB 10000-2026,表格甲,表1\n"
               "b,盐标准,GB 20000-2026,表格乙,表2\n"
               "a,糖标准,GB 10000-2026,表格丙,表3\n").encode()
        documents = list(uploaded_csv_documents(csv))
        self.assertEqual([doc["title"] for doc, _ in documents], ["糖标准", "盐标准"])
        self.assertEqual([len(chunks) for _, chunks in documents], [2, 1])
        self.assertIsNone(uploaded_csv_documents("项目,数值\n含量,5\n".encode()))

    def test_collection_accepts_existing_collector_csv_without_clock_churn(self):
        header = "record_id,doc_title,content,source_url,published_at,collected_at\n"
        row = "notice-id,抽检通告,公告正文,https://example.org/notice,2026-10-01,"
        first = normalize_collection_snapshot((header + row + "2026-10-02\n").encode())
        second = normalize_collection_snapshot((header + row + "2026-10-03\n").encode())
        self.assertEqual(first, second)
        (document, chunks), = uploaded_csv_documents(first, collection=True)
        self.assertEqual(document["file_uri"], "https://example.org/notice")
        self.assertEqual(document["publish_date"], date(2026, 10, 1))
        self.assertEqual(document["status"], "参考信息（非规范文件）")
        self.assertEqual(chunks[0]["content"], "公告正文")

    def test_knowledge_filename_uses_chinese_name_date_and_revision(self):
        self.assertEqual(
            knowledge_filename("重庆食品抽检公告", date(2026, 12, 13), 2),
            "重庆食品抽检公告_20261213_第02版.csv",
        )

    def test_reimported_bundle_keeps_source_position_and_review_mark(self):
        csv = ("doc_id,doc_title,content,source_url,position,review_reason\n"
               "a,测试文件,原文条款,https://example.org/notice,第 4 页,表格待核对\n").encode()
        (_, chunks), = uploaded_csv_documents(normalize_collection_snapshot(csv), collection=True)
        self.assertEqual(chunks[0]["position"], "第 4 页")
        self.assertEqual(chunks[0]["review_reason"], "表格待核对")

    def test_catalog_category_groups_cover_all_regulations_standards_and_literature(self):
        self.assertEqual(classify_category_group("法律", "通用基础"), "法律法规")
        self.assertEqual(classify_category_group("行政法规", "通用基础"), "法律法规")
        self.assertEqual(classify_category_group("规章", "食品安全相关"), "部门规章")
        self.assertEqual(classify_category_group("标准", "国家标准/酱油", standard_no="GB 2717-2018"), "国家标准")
        self.assertEqual(classify_category_group("标准", "轻工行业标准/盐及代盐制品", standard_no="QB/T 4972-2016"), "行业标准")
        self.assertEqual(classify_category_group("标准", "食品安全地方标准/食醋", standard_no="DBS14/ 008-2024"), "地方标准")
        self.assertEqual(classify_category_group("用户上传", "", "企业标准", "Q/QH 0001S-2026"), "企业标准")
        self.assertEqual(classify_category_group("文献资料", "调味品技术文章"), "文献资料")
        self.assertEqual(classify_category_group("用户上传", "内部培训材料", "业务资料"), "其他业务资料")

    def test_literature_collection_snapshot_preserves_literature_authority_level(self):
        csv_bytes = (
            "doc_id,doc_title,content,source_url,doc_type,subcategory,published_at,status,issuer\n"
            "fm-tech-196203,高盐稀态酱油风味工艺研究,工艺正文段落,https://www.foodmate.net/tech/jiagong/jiagong12/196203.html,"
            "文献资料,调味品技术文章,2026-10-10,参考信息（非规范文件）,食品伙伴网\n"
        ).encode("utf-8")
        (doc, chunks), = uploaded_csv_documents(normalize_collection_snapshot(csv_bytes), collection=True)
        self.assertEqual(doc["authority_level"], "文献资料")
        self.assertEqual(doc["status"], "参考信息（非规范文件）")
        self.assertEqual(doc["category"], "调味品技术文章")
        self.assertEqual(doc["publish_date"], date(2026, 10, 10))
        self.assertEqual(chunks[0]["content"], "工艺正文段落")

    def test_document_metadata_validation_and_keyword_refresh(self):
        from fastapi import HTTPException
        from unittest.mock import MagicMock
        from uuid import uuid4

        valid = validate_document_metadata(DocumentMetadataUpdate(
            title="  GB/T 18186-2025 酱油质量通则  ",
            standard_no=" GB/T 18186-2025 ",
            authority_level="标准",
            category="国家标准/酱油",
            status="现行有效",
            publish_date=date(2025, 5, 30),
            effective_date=date(2026, 12, 1),
            scope_text=" 适用于酿造酱油 ",
        ))
        self.assertEqual(valid["title"], "GB/T 18186-2025 酱油质量通则")
        self.assertEqual(valid["scope_text"], "适用于酿造酱油")

        with self.assertRaises(HTTPException) as ctx:
            validate_document_metadata(DocumentMetadataUpdate(
                title="错误日期顺序",
                status="现行有效",
                publish_date=date(2026, 12, 2),
                effective_date=date(2026, 12, 1),
            ))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("发布日期不能晚于实施日期", ctx.exception.detail)

        with self.assertRaises(HTTPException) as ctx2:
            validate_document_metadata(DocumentMetadataUpdate(
                title="错误废止日期",
                status="已废止/失效",
                effective_date=date(2025, 5, 1),
                withdrawn_date=date(2025, 2, 8),
            ))
        self.assertEqual(ctx2.exception.status_code, 400)
        self.assertIn("废止日期不能早于实施日期", ctx2.exception.detail)

        doc_id = uuid4()
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.side_effect = [
            {"id": doc_id, "title": "旧标题", "standard_no": "Q/OLD 01-2025", "archived_at": None},
            {"id": doc_id, "title": "新标题", "standard_no": "Q/NEW 02-2026", "status": "现行有效"},
        ]
        cursor.execute.return_value.fetchall.return_value = [
            {"id": "c1", "heading_path": "3 技术要求", "content": "氨基酸态氮 ≥ 0.80 g/100mL"},
        ]
        updated = apply_document_metadata_update(conn, doc_id, DocumentMetadataUpdate(
            title="新标题",
            standard_no="Q/NEW 02-2026",
            authority_level="标准",
            category="企业标准",
            status="现行有效",
        ))
        self.assertEqual(updated["title"], "新标题")
        cursor.executemany.assert_called_once()
        kw_arg, chunk_arg = cursor.executemany.call_args.args[1][0]
        self.assertEqual(chunk_arg, "c1")
        self.assertIn("new", kw_arg)

    @patch("app.main.vectors", return_value=[[0.25, -0.5]])
    def test_chunk_review_approval_clears_review_reason_and_recomputes_vectors(self, mocked_vectors):
        from unittest.mock import MagicMock
        from uuid import uuid4

        chunk_id = uuid4()
        doc_id = uuid4()
        source_id = uuid4()
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.side_effect = [
            {
                "id": chunk_id, "document_id": doc_id, "source_id": source_id,
                "heading_path": "3 技术要求", "clause_no": None, "position": "条目 KB04247",
                "review_reason": "表格单元格无法可靠分离，需对照原表核对。",
                "document_title": "GB 2719-2018 食品安全国家标准 食醋",
                "standard_no": "GB 2719-2018", "archived_at": None,
            },
            {
                "id": chunk_id, "document_id": doc_id, "source_id": source_id,
                "document_title": "GB 2719-2018 食品安全国家标准 食醋",
                "standard_no": "GB 2719-2018", "position": "条目 KB04247",
                "heading_path": "3.3 理化指标", "clause_no": None,
                "content": "食醋：总酸（以乙酸计）≥ 3.5 g/100mL | 甜醋：总酸（以乙酸计）≥ 2.5 g/100mL | 检验方法：GB/T 5009.41",
                "review_reason": None, "reviewed_by": "auto_qa_admin",
            },
            {"count": 0},
            {"count": 0},
        ]

        result = apply_chunk_update(
            conn,
            chunk_id,
            ChunkUpdate(
                content="食醋：总酸（以乙酸计）≥ 3.5 g/100mL | 甜醋：总酸（以乙酸计）≥ 2.5 g/100mL | 检验方法：GB/T 5009.41",
                heading_path="3.3 理化指标",
                approve=True,
            ),
            "auto_qa_admin",
        )
        mocked_vectors.assert_called_once()
        self.assertIsNone(result["chunk"]["review_reason"])
        self.assertEqual(result["document_review_chunks"], 0)
        self.assertEqual(result["source_review_chunks"], 0)
        update_sql, update_params = cursor.execute.call_args_list[1].args
        self.assertIn("review_reason=NULL", update_sql)
        self.assertIn("reviewed_at=now()", update_sql)
        self.assertEqual(update_params[4], "[0.25,-0.5]")

    def test_kb_health_audit_grades_a_b_and_c_tiers_accurately(self):
        as_of = date(2026, 12, 20)
        clean_std = {
            "id": "1", "title": "GB 2717-2018 酱油", "standard_no": "GB 2717-2018",
            "authority_level": "标准", "category_group": "国家标准", "status": "现行有效",
            "publish_date": date(2018, 6, 21), "effective_date": date(2019, 12, 21),
            "withdrawn_date": None, "publication": "published", "review_chunks": 0,
        }
        clean_lit = {
            "id": "2", "title": "复合调味料工艺研究", "standard_no": None,
            "authority_level": "文献资料", "category_group": "文献资料", "status": "参考信息（非规范文件）",
            "publish_date": date(2026, 10, 10), "effective_date": None,
            "withdrawn_date": None, "publication": "published", "review_chunks": 0,
        }
        stale_upcoming = {
            "id": "3", "title": "GB/T 18186-2025 酱油质量通则", "standard_no": "GB/T 18186-2025",
            "authority_level": "标准", "category_group": "国家标准", "status": "即将实施",
            "publish_date": date(2025, 5, 30), "effective_date": date(2026, 12, 1),
            "withdrawn_date": None, "publication": "published", "review_chunks": 0,
        }
        bad_table = {
            "id": "4", "title": "GB 2719-2018 食醋", "standard_no": "GB 2719-2018",
            "authority_level": "标准", "category_group": "国家标准", "status": "现行有效",
            "publish_date": date(2018, 6, 21), "effective_date": date(2019, 12, 21),
            "withdrawn_date": None, "publication": "published", "review_chunks": 1,
            "review_reasons": ["表格单元格无法可靠分离，需对照原表核对。"],
        }
        self.assertEqual(classify_document_health(clean_std, as_of)["grade"], "A")
        self.assertEqual(classify_document_health(clean_lit, as_of)["grade"], "A")
        self.assertEqual(classify_document_health(stale_upcoming, as_of)["grade"], "B")
        self.assertEqual(classify_document_health(bad_table, as_of)["grade"], "C")

        summary = summarize_documents_health([clean_std, clean_lit, stale_upcoming, bad_table], as_of)
        self.assertEqual(summary["by_grade"], {"A": 2, "B": 1, "C": 1})
        self.assertEqual([item["grade"] for item in summary["attention_items"]], ["C", "B"])
        md = render_health_markdown(summary)
        self.assertIn("A 级（干净可发布）", md)
        self.assertIn("GB/T 18186-2025", md)

    def test_multi_turn_session_context_inherits_seasoning_subject_metrics_and_noncompliance(self):
        from app.main import sanitize_history_for_prompt
        from app.search import extract_session_context, operational_subjects

        for item, expected in [
            ("蚝油和料酒标签需要注意什么？", ["蚝油", "料酒"]),
            ("豆瓣酱、辣椒酱、腐乳和鸡精的抽检要求", ["豆瓣酱", "辣椒酱", "腐乳", "鸡精"]),
            ("茶卡盐和复合调味料有什么标准？", ["茶卡盐", "复合调味料"]),
        ]:
            self.assertEqual(operational_subjects(item), expected)

        history = [
            {"role": "user", "content": "酱油主要涉及哪些理化和食品安全指标？相关国家标准是怎么规定的？"},
            {"role": "assistant", "content": "按 GB 2717-2018 规定，酱油氨基酸态氮 ≥ 0.4 g/100 mL [1]，并应符合微生物限量 [2]。"},
            {"role": "user", "content": "我们抽检了一批产品，实测氨基酸态氮只有 0.25，另外菌落总数也超过了食品安全国家标准限量，这批产品合格吗？"},
            {"role": "assistant", "content": "该批酱油菌落总数超标，不符合 GB 2717-2018，判定不合格 [1]。"},
        ]
        ctx = extract_session_context("那如果企业生产经营这批产品，货值金额 3 万元，依据法律规定应当如何处罚？", history)
        self.assertEqual(ctx["subjects"], ["酱油"])
        self.assertEqual(ctx["inherited_subjects"], ["酱油"])
        self.assertIn("氨基酸态氮", ctx["metrics"])
        self.assertIn("菌落总数", ctx["metrics"])
        self.assertIn("GB2717-2018", ctx["prior_standards"])
        self.assertTrue(ctx["noncompliance"])

        cleaned = sanitize_history_for_prompt(history)
        self.assertNotIn("[1]", cleaned[1]["content"])
        self.assertNotIn("[2]", cleaned[1]["content"])
        self.assertIn("0.4 g/100 mL", cleaned[1]["content"])

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_penalty_follow_up_expands_statutory_terms_and_merges_penalty_clauses(self, _vectors):
        from unittest.mock import MagicMock
        from app.search import is_penalty_question, penalty_expansion_terms

        q3 = "那如果企业生产经营这批产品，货值金额 3 万元，依据法律规定应当如何处罚？"
        self.assertTrue(is_penalty_question(q3))
        history = [
            {"role": "user", "content": "酱油主要涉及哪些理化和食品安全指标？"},
            {"role": "assistant", "content": "酱油执行 GB 2717-2018，氨基酸态氮 ≥ 0.4 g/100 mL。"},
            {"role": "user", "content": "我们抽检了一批产品，实测氨基酸态氮只有 0.25，菌落总数也超过了食品安全国家标准限量，合格吗？"},
        ]
        expanded = penalty_expansion_terms(q3, {"metrics": ["氨基酸态氮", "菌落总数"]})
        self.assertIn("第一百二十四条", expanded)
        self.assertIn("第六十七条", expanded)

        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        std_row = {
            "id": "chunk-gb2717", "title": "GB 2717-2018 食品安全国家标准 酱油", "standard_no": "GB 2717-2018",
            "authority_level": "标准", "document_kind": "国家标准", "status": "现行有效",
            "effective_date": date(2019, 12, 21), "withdrawn_date": None,
            "similarity": 0.65, "keyword_match": True, "scope_hit": False,
            "term_hit": False, "clause_hit": False, "context_hits": 1,
        }
        law_row = {
            "id": "chunk-law-124", "title": "中华人民共和国食品安全法", "standard_no": "主席令第二十一号",
            "clause_no": "第一百二十四条", "authority_level": "法律", "document_kind": "法律",
            "status": "现行有效", "effective_date": date(2015, 10, 1), "withdrawn_date": None,
        }
        conn.execute.return_value.fetchall.side_effect = [[std_row], [law_row]]
        results = retrieve(conn, q3, history, date(2026, 12, 20), False)
        self.assertEqual([item["id"] for item in results], ["chunk-law-124", "chunk-gb2717"])
        self.assertEqual(results[0]["hierarchy_tier"], "食品法律法规")
        self.assertEqual(results[1]["hierarchy_tier"], "国家标准")
        search_words = conn.execute.call_args_list[1].args[1][0]
        self.assertIn("酱油", search_words)
        self.assertIn("法律责任", search_words)
        self.assertIn("二十四条", search_words)
        self.assertIn("第六十七条", search_words)

    def test_four_tier_literature_gate_and_dynamic_status_normalization(self):
        from app.search import (exclude_non_normative_literature, hierarchy_tier_label,
                                is_hierarchical_overview_question, normalize_document_status)

        overview_q = "我国对酱油和食醋生产经营有哪些法律法规、规章、标准及相关技术要求？请按效力层级梳理依据。"
        self.assertTrue(is_hierarchical_overview_question(overview_q))
        self.assertFalse(exclude_non_normative_literature(overview_q))
        self.assertFalse(exclude_non_normative_literature("高盐稀态酱油发酵工艺有哪些关键步骤？"))
        self.assertTrue(exclude_non_normative_literature("仅依据 DBS 62/021-2026 和 GB 2721-2026，苯并[a]芘最高允许含量是多少？"))
        self.assertTrue(exclude_non_normative_literature("甜醋总酸最低限量是多少？"))

        self.assertEqual(hierarchy_tier_label("法律", "法律"), "食品法律法规")
        self.assertEqual(hierarchy_tier_label("规章", "规章"), "部门规章")
        self.assertEqual(hierarchy_tier_label("标准", "国家标准", "GB 2717-2018"), "国家标准")
        self.assertEqual(hierarchy_tier_label("标准", "地方标准", "DBS14/ 008-2024"), "地方标准")
        self.assertEqual(hierarchy_tier_label("文献资料", "文献资料"), "调味品相关文献资料（非规范性技术参考）")

        self.assertEqual(
            normalize_document_status("即将实施", date(2026, 12, 1), None, date(2026, 12, 20)),
            "现行有效",
        )
        self.assertEqual(
            normalize_document_status("已废止/失效", date(2015, 5, 24), date(2025, 2, 8), date(2020, 6, 1)),
            "现行有效",
        )
        self.assertEqual(
            normalize_document_status("已废止/失效", date(2015, 5, 24), date(2025, 2, 8), date(2025, 3, 1)),
            "已废止/失效",
        )

    @patch("app.main.implementation_evidence")
    @patch("app.main.db")
    def test_historical_validity_question_and_withdrawn_date_reporting(self, _db, mocked_evidence):
        self.assertEqual(
            implementation_standard("截至2020年6月1日，GB 2760-2014 是否有效？"),
            "GB2760-2014",
        )
        self.assertEqual(
            implementation_standard("GB 2760-2014 是否有效？"),
            "GB2760-2014",
        )
        self.assertEqual(
            implementation_standard("截至2025年3月1日，GB 2760-2014 是否已废止？"),
            "GB2760-2014",
        )
        mocked_evidence.return_value = {
            "standard_no": "GB 2760-2014",
            "effective_date": date(2015, 5, 24),
            "withdrawn_date": date(2025, 2, 8),
            "status": "现行有效",
        }
        ans_2020, _ = answer_implementation("GB2760-2014", date(2020, 6, 1))
        self.assertIn("有效", ans_2020)
        self.assertIn("2015-05-24", ans_2020)
        self.assertIn("2025-02-08", ans_2020)

        mocked_evidence.return_value = {
            "standard_no": "GB 2760-2014",
            "effective_date": date(2015, 5, 24),
            "withdrawn_date": date(2025, 2, 8),
            "status": "已废止/失效",
        }
        ans_2025, _ = answer_implementation("GB2760-2014", date(2025, 3, 1))
        self.assertIn("已废止", ans_2025)
        self.assertIn("2025-02-08", ans_2025)

    def test_openai_compatible_payload_omits_deepseek_thinking_on_local_5090_endpoints(self):
        import os
        from app.main import build_chat_payload

        msgs = [{"role": "user", "content": "你好"}]
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODEL_THINKING_DISABLED", None)
            deepseek_payload = build_chat_payload(
                "deepseek-chat", msgs, base_url="https://api.deepseek.com", max_tokens=128, stream=True
            )
            self.assertEqual(deepseek_payload.get("thinking"), {"type": "disabled"})
            self.assertTrue(deepseek_payload.get("stream"))

            vllm_payload = build_chat_payload(
                "qwen2.5-72b-instruct", msgs, base_url="http://vllm-5090:8000/v1", max_tokens=512, stream=False
            )
            self.assertNotIn("thinking", vllm_payload)
            self.assertNotIn("stream", vllm_payload)

            local_payload = build_chat_payload(
                "qwen2.5-72b-instruct", msgs, base_url="http://127.0.0.1:8001/v1", max_tokens=512, stream=True
            )
            self.assertNotIn("thinking", local_payload)
            self.assertTrue(local_payload.get("stream"))

        with patch.dict(os.environ, {"MODEL_THINKING_DISABLED": "true"}):
            forced = build_chat_payload(
                "custom-model", msgs, base_url="http://127.0.0.1:8001/v1", max_tokens=64
            )
            self.assertEqual(forced.get("thinking"), {"type": "disabled"})

    def test_self_register_switch_and_maintainer_permission_boundaries(self):
        import os
        from fastapi import HTTPException
        from app.main import (Credentials, VALID_ROLES, allow_self_register,
                              check_route_permission, register_employee)

        self.assertEqual(VALID_ROLES, {"user", "maintainer", "admin"})

        with patch.dict(os.environ, {"ALLOW_SELF_REGISTER": "false"}):
            self.assertFalse(allow_self_register())
            with self.assertRaises(HTTPException) as ctx:
                register_employee(Credentials(username="new_staff", password="Password12345!"))
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.detail, "系统已关闭公开注册，请联系管理员分配账号。")

        with patch.dict(os.environ, {"ALLOW_SELF_REGISTER": "true"}):
            self.assertTrue(allow_self_register())

        # System management routes: admin allowed, maintainer and user blocked
        for sys_path in ("/api/users", "/api/audit", "/api/admin/model", "/api/admin/model/test"):
            self.assertIsNone(check_route_permission(sys_path, "GET", {}, "admin"))
            self.assertEqual(check_route_permission(sys_path, "GET", {}, "maintainer"), (403, "需要管理员权限。"))
            self.assertEqual(check_route_permission(sys_path, "GET", {}, "user"), (403, "需要管理员权限。"))

        # Knowledge base maintenance routes: admin and maintainer allowed, user blocked
        for kb_path, method in (
            ("/api/sources", "GET"),
            ("/api/sources", "POST"),
            ("/api/sources/documents", "GET"),
            ("/api/sources/health", "GET"),
            ("/api/sources/upload-attempts", "GET"),
            ("/api/sources/1234/review-chunks", "GET"),
            ("/api/sources/collections/foodmate-literature", "PUT"),
            ("/api/documents/1234", "PATCH"),
            ("/api/chunks/1234", "PATCH"),
        ):
            self.assertIsNone(check_route_permission(kb_path, method, {}, "admin"))
            self.assertIsNone(check_route_permission(kb_path, method, {}, "maintainer"))
            self.assertEqual(check_route_permission(kb_path, method, {}, "user"), (403, "需要知识库维护权限。"))

        # Citation file download and chat routes: accessible to user, maintainer, and admin
        for open_path, method in (
            ("/api/sources/e01703a8/file", "GET"),
            ("/api/chats", "GET"),
            ("/api/chats/session-1/ask", "POST"),
        ):
            for role in ("user", "maintainer", "admin"):
                self.assertIsNone(check_route_permission(open_path, method, {}, role))

    def test_warning_internal_kb_signature_and_news_reference_filtering(self):
        import hashlib
        import hmac
        import os
        import time
        from fastapi import HTTPException
        from app.main import extract_kb_query_from_news, filter_news_kb_references
        from app.warning import ADMIN_API, verify_internal_warning_signature

        self.assertIsNotNone(ADMIN_API.fullmatch("admin/no-warnings"))
        self.assertIsNotNone(ADMIN_API.fullmatch("admin/news"))

        secret = "s" * 40
        raw_body = '{"title":"俄罗斯通报我国出口辣椒不合格","body":"检出微生物超标","limit":3}'.encode("utf-8")
        now_ts = str(int(time.time()))
        valid_sig = hmac.new(secret.encode(), f"{now_ts}.".encode() + raw_body, hashlib.sha256).hexdigest()

        with patch.dict(os.environ, {"WARNING_INTEGRATION_SECRET": secret}):
            verify_internal_warning_signature(now_ts, raw_body, valid_sig)
            with self.assertRaises(HTTPException) as bad_sig:
                verify_internal_warning_signature(now_ts, raw_body, "0" * 64)
            self.assertEqual(bad_sig.exception.status_code, 401)
            with self.assertRaises(HTTPException) as expired_sig:
                old_ts = str(int(time.time()) - 300)
                old_hmac = hmac.new(secret.encode(), f"{old_ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
                verify_internal_warning_signature(old_ts, raw_body, old_hmac)
            self.assertEqual(expired_sig.exception.status_code, 401)

        query, subjects = extract_kb_query_from_news(
            "某批次酿造酱油抽检氨基酸态氮与菌落总数不合格",
            "市场监管部门开展抽检，发现1批次酿造酱油菌落总数超标。",
        )
        self.assertIn("酱油", subjects)
        self.assertIn("氨基酸态氮", query)

        candidates = [
            {
                "title": "食品安全国家标准 酱油",
                "standard_no": "GB 2717-2018",
                "clause_no": "表2",
                "status": "现行有效",
                "authority_level": "标准",
                "content": "酿造酱油微生物限量应符合表2规定。",
            },
            {
                "title": "食品安全国家标准 食醋",
                "standard_no": "GB 2719-2018",
                "clause_no": "表1",
                "status": "现行有效",
                "authority_level": "标准",
                "content": "食醋总酸不低于3.5g/100mL。",
            },
            {
                "title": "高盐稀态酱油发酵风味研究",
                "standard_no": None,
                "clause_no": None,
                "status": "参考信息（非规范文件）",
                "authority_level": "文献资料",
                "content": "文献研究内容。",
            },
            {
                "title": "中华人民共和国食品安全法",
                "standard_no": "主席令第二十一号",
                "clause_no": "第三十四条",
                "status": "现行有效",
                "authority_level": "法律",
                "content": "禁止生产经营致病性微生物等超过食品安全标准限量的食品。",
            },
        ]
        # Soy sauce news keeps GB 2717-2018 and Food Safety Law, drops unrelated 食醋 GB 2719-2018 and non-normative literature
        soy_filtered = filter_news_kb_references(candidates, ["酱油"], "某批次酿造酱油抽检不合格", limit=3)
        self.assertEqual([r["title"] for r in soy_filtered], ["食品安全国家标准 酱油", "中华人民共和国食品安全法"])

        # Non-seasoning news (e.g.草莓) drops both 酱油 and 食醋 product standards and keeps general Food Safety Law
        berry_filtered = filter_news_kb_references(candidates, [], "日本草莓检出农药残留不合格退运", limit=3)
        self.assertEqual([r["title"] for r in berry_filtered], ["中华人民共和国食品安全法"])

    def test_lexical_query_tokens_filters_conversational_stopwords(self):
        from app.search import lexical_query_tokens

        tokens = lexical_query_tokens("星河牌特制五香调味粉的水分含量要求是多少？")
        for expected in ("星河", "特制", "五香", "调味粉", "水分", "含量"):
            self.assertIn(expected, tokens)
        for stopword in ("的", "是", "多少", "要求", "牌"):
            self.assertNotIn(stopword, tokens)

    def test_parts_narrow_chunking_with_overlap_and_termination_guarantees(self):
        import os
        from app.ingest import crawl_documents, parts

        short = "GB 2717-2018 酿造酱油氨基酸态氮不低于 0.4 g/100mL。"
        self.assertEqual([item["content"] for item in parts(short, "第 1 页")], [short])

        sentence = "酿造酱油生产过程应严格控制原料验收、制曲发酵、压榨过滤与灭菌灌装等关键环节，并按批检验氨基酸态氮与菌落总数。"
        long_text = "".join(f"第{i}段：{sentence}\n" for i in range(1, 20))
        with patch.dict(os.environ, {"CHUNK_MAX_CHARS": "420", "CHUNK_OVERLAP_CHARS": "50"}):
            chunks = list(parts(long_text, "第 2 页", heading_path="3 技术要求"))
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            self.assertLessEqual(len(chunk["content"]), 420)
            self.assertEqual(chunk["position"], "第 2 页")
            self.assertEqual(chunk["heading_path"], "3 技术要求")
        for prev_chunk, next_chunk in zip(chunks, chunks[1:]):
            # Tail of previous chunk overlaps with start of next chunk
            tail_window = prev_chunk["content"][-60:]
            self.assertTrue(
                any(next_chunk["content"].startswith(tail_window[idx:]) for idx in range(len(tail_window) - 10)),
                f"Expected overlap between {tail_window!r} and {next_chunk['content'][:60]!r}",
            )

        # Punctuation-free and whitespace-heavy inputs terminate cleanly without infinite loop
        solid = "甲" * 1050
        solid_chunks = list(parts(solid, "第 3 页", max_chars=420, overlap_chars=50))
        self.assertEqual(len(solid_chunks), 3)
        self.assertTrue(all(len(item["content"]) <= 420 for item in solid_chunks))
        self.assertEqual(solid_chunks[0]["content"][-50:], solid_chunks[1]["content"][:50])

        spaced = ("乙" * 350) + (" " * 120) + ("丙" * 200)
        spaced_chunks = list(parts(spaced, "第 4 页", max_chars=420, overlap_chars=50))
        self.assertEqual(len(spaced_chunks), 2)
        self.assertTrue(spaced_chunks[1]["content"].startswith("丙"))

        # Seed CSV import path also splits oversized legal clauses while keeping position & clause_no
        oversized_clause = "第一百二十四条 " + ("违法生产经营不符合食品安全标准的食品，没收违法所得并处罚款。" * 25)
        docs = list(crawl_documents({
            "FM-LAW-TEST": [{
                "doc_id": "FM-LAW-TEST", "doc_title": "测试食品安全法", "doc_type": "法律",
                "subcategory": "通用基础", "doc_number": "主席令测试号", "version": "",
                "scope": "", "status": "现行有效", "effective_at": "2015-10-01",
                "published_at": "2015-04-24", "source_url": "https://example.org/law",
                "scope_status": "ok", "entry_id": "KB99999", "section": "法律责任",
                "content": oversized_clause, "seq": "1",
            }]
        }))
        _, seed_chunks = docs[0]
        self.assertGreater(len(seed_chunks), 1)
        self.assertEqual(seed_chunks[0]["external_entry_id"], "KB99999")
        self.assertEqual(seed_chunks[1]["external_entry_id"], "KB99999#p2")
        self.assertEqual([c["seq"] for c in seed_chunks], list(range(1, len(seed_chunks) + 1)))
        self.assertTrue(all(c["position"] == "条目 KB99999" for c in seed_chunks))
        self.assertTrue(all(c["clause_no"] == "第一百二十四条" for c in seed_chunks))
        self.assertTrue(all(len(c["content"]) <= 420 for c in seed_chunks))

    def test_packed_table_record_preserves_short_rows_and_retains_headers_when_split(self):
        import os
        from app.ingest import packed_table_record

        with patch.dict(os.environ, {"CHUNK_MAX_CHARS": "420", "CHUNK_OVERLAP_CHARS": "50"}):
            short_rows = list(packed_table_record(
                ["项目：总酸（以乙酸计）", "食醋：≥ 3.5 g/100mL", "甜醋：≥ 2.5 g/100mL", "检验方法：GB/T 5009.41"],
                "第 2 页 · 表2 · 表格第 1 行",
                heading_path="表2 理化指标",
            ))
            self.assertEqual(len(short_rows), 1)
            self.assertIn("食醋：≥ 3.5", short_rows[0]["content"])
            self.assertIn("甜醋：≥ 2.5", short_rows[0]["content"])

            wide_rows = list(packed_table_record(
                [
                    "项目：苯甲酸及其钠盐",
                    "类别甲：" + ("适用于酿造酱油与配制酱油最大使用量 1.0 g/kg，按苯甲酸计。" * 6),
                    "类别乙：" + ("适用于食醋及复合调味料最大使用量 1.0 g/kg，需符合安全规范。" * 6),
                    "检验方法：GB 5009.28",
                ],
                "第 5 页 · 表A.1 · 表格第 3 行",
                heading_path="表A.1",
            ))
            self.assertGreater(len(wide_rows), 1)
            for row in wide_rows:
                self.assertLessEqual(len(row["content"]), 420)
                self.assertTrue(row["content"].startswith("项目：苯甲酸及其钠盐 | "))

            giant_cell_rows = list(packed_table_record(
                [
                    "项目：氨基酸态氮",
                    "备注说明：" + ("样品测定前需充分混匀并按法定前处理步骤稀释至规定体积，平行测定两次取算术平均值。" * 15),
                ],
                "第 6 页 · 表2 · 表格第 4 行",
                heading_path="表2",
            ))
            self.assertGreater(len(giant_cell_rows), 1)
            for row in giant_cell_rows:
                self.assertLessEqual(len(row["content"]), 420)
                self.assertTrue(row["content"].startswith("项目：氨基酸态氮 | 备注说明："))

    @patch("pymupdf.open")
    def test_extended_standard_regex_recognizes_industry_local_enterprise_and_avoids_false_positives(self, open_pdf):
        from app.ingest import STANDARD, standard_base_key, standard_category_from_no, standard_key
        from app.search import hierarchy_tier_label, standard_references

        positive_cases = [
            ("查询 SB/T 10336-2012 配制酱油要求", ["SB/T10336-2012"], "SB/T10336", "行业标准"),
            ("SB 10336-2012 强制性商务标准", ["SB10336-2012"], "SB10336", "行业标准"),
            ("QB/T 4972-2016 暂养型海水精指标", ["QB/T4972-2016"], "QB/T4972", "行业标准"),
            ("QB 1505-2007 轻工标准", ["QB1505-2007"], "QB1505", "行业标准"),
            ("NY/T 743-2020 农业行业标准", ["NY/T743-2020"], "NY/T743", "行业标准"),
            ("NY 5001-2001 无公害食品", ["NY5001-2001"], "NY5001", "行业标准"),
            ("SC/T 3011-2001 水产行业标准", ["SC/T3011-2001"], "SC/T3011", "行业标准"),
            ("GH/T 1071-2011 供销合作行业标准", ["GH/T1071-2011"], "GH/T1071", "行业标准"),
            ("LS/T 3212-2014 粮食行业标准", ["LS/T3212-2014"], "LS/T3212", "行业标准"),
            ("SN/T 0173-2018 进出口商品检验行业标准", ["SN/T0173-2018"], "SN/T0173", "行业标准"),
            ("DB11/T 1234-2024 北京市地方标准", ["DB11/T1234-2024"], "DB11/T1234", "地方标准"),
            ("DB 31/ 2001-2020 上海市地方标准", ["DB31/2001-2020"], "DB31/2001", "地方标准"),
            ("DBS 62/021—2026 武威熏醋", ["DBS62/021-2026"], "DBS62/021", "地方标准"),
            ("企业标准 Q/XH 0021S-2025 复合调味汁", ["Q/XH0021S-2025"], "Q/XH0021S", "企业标准"),
            ("企业标准 Q/QH0001S-2026 调味粉", ["Q/QH0001S-2026"], "Q/QH0001S", "企业标准"),
        ]
        for text, expected_refs, expected_base, expected_cat in positive_cases:
            refs = standard_references(text)
            self.assertEqual(refs, expected_refs, f"Failed refs for {text!r}")
            self.assertEqual(standard_base_key(refs[0]), expected_base)
            self.assertEqual(standard_category_from_no(refs[0]), expected_cat)
            self.assertEqual(classify_category_group("标准", "", "", refs[0]), expected_cat)
            self.assertEqual(hierarchy_tier_label("标准", None, refs[0]), expected_cat)

        false_positive_samples = [
            "USB 2.0 接口传输速率与 SONY 1000 传感器测试",
            "Do we have ANY 2025 updates or MANY 100 items in company 2026?",
            "实验室噪声应小于 60 dB，数据库版本为 DB2 或 MariaDB 10",
            "设备序列号 SN 12345，型号 SC 200，批次 LS 10，编号 GH 5",
            "净含量 SB 100mg、NY 50kg、QB 10ml、GB 500g",
            "请访问 https://example.org/q/abc 123 或查看 FAQ/AB 12 与 Q/A 1 说明",
            "清真证书和清真标签（修订）令 2017 (S 5/2017) 与条目标识 KB04247",
        ]
        for text in false_positive_samples:
            self.assertEqual(standard_references(text), [], f"Unexpected false positive in {text!r}: {STANDARD.findall(text)}")

        pdf = open_pdf.return_value.__enter__.return_value
        pdf.__len__.return_value = 1
        cover = pdf.__getitem__.return_value
        cover.get_text.return_value = "SB/T 10336—2012\n2012-08-01 发布\n2012-12-01 实施"
        self.assertEqual(
            pdf_cover_metadata(b"", "SB-T 10336-2012_配制酱油.pdf"),
            {
                "standard_no": "SB/T 10336-2012",
                "category": "行业标准",
                "publish_date": date(2012, 8, 1),
                "effective_date": date(2012, 12, 1),
            },
        )
        cover.get_text.return_value = "Q/XH 0021S-2025\n2025-03-01 发布\n2025-04-01 实施"
        self.assertEqual(
            pdf_cover_metadata(b"", "Q_XH 0021S-2025_调味汁.pdf"),
            {
                "standard_no": "Q/XH 0021S-2025",
                "category": "企业标准",
                "publish_date": date(2025, 3, 1),
                "effective_date": date(2025, 4, 1),
            },
        )
        self.assertEqual(standard_key("DB11／T 1234—2024"), "DB11/T1234-2024")

    def test_duplicate_upload_precheck_matches_exact_similar_and_standard_base(self):
        from app.main import check_route_permission, match_duplicate_candidates, normalize_upload_stem

        self.assertEqual(normalize_upload_stem("企业内控管理规范_20251201_v1.docx"), "企业内控管理规范")
        self.assertEqual(normalize_upload_stem("企业内控管理规范_v2.pdf"), "企业内控管理规范")

        existing_rows = [
            {
                "source_id": "src-upload-1", "document_id": "doc-1",
                "filename": "QB_T 9999-2025_调味品测试规范_v1.pdf",
                "title": "QB/T 9999-2025 调味品测试规范",
                "standard_no": "QB/T 9999-2025",
                "source_type": "upload", "publication": "published",
                "category": "行业标准", "has_newer_version": False, "created_at": "2026-12-01",
            },
            {
                "source_id": "src-upload-2", "document_id": "doc-2",
                "filename": "企业内控管理规范_20251201_v1.docx",
                "title": "企业内控管理规范_20251201_v1.docx",
                "standard_no": None,
                "source_type": "upload", "publication": "published",
                "category": "业务资料", "has_newer_version": False, "created_at": "2026-12-02",
            },
            {
                "source_id": "src-seed", "document_id": "doc-gb2717",
                "filename": "食品安全知识库_知识条目.csv",
                "title": "GB 2717-2018 食品安全国家标准 酱油",
                "standard_no": "GB 2717-2018",
                "source_type": "foodmate", "publication": "published",
                "category": "国家标准", "has_newer_version": False, "created_at": "2026-11-01",
            },
            {
                "source_id": "src-upload-q", "document_id": "doc-q",
                "filename": "Q_XH 0021S-2025_复合调味汁.pdf",
                "title": "Q/XH 0021S-2025 复合调味汁",
                "standard_no": "Q/XH 0021S-2025",
                "source_type": "upload", "publication": "published",
                "category": "企业标准", "has_newer_version": True, "created_at": "2026-11-15",
            },
        ]

        # Same standard base + similar stem on replaceable upload
        by_std = match_duplicate_candidates(existing_rows, "QB_T 9999-2026_调味品测试规范_v2.pdf")
        self.assertEqual(len(by_std), 1)
        self.assertEqual(by_std[0]["source_id"], "src-upload-1")
        self.assertTrue(by_std[0]["can_replace"])
        self.assertTrue(any("QB/T9999" in r for r in by_std[0]["match_reasons"]))

        # Similar filename ignoring extension / version / date suffix
        by_stem = match_duplicate_candidates(existing_rows, "企业内控管理规范_v2.pdf")
        self.assertEqual(len(by_stem), 1)
        self.assertEqual(by_stem[0]["source_id"], "src-upload-2")
        self.assertTrue(by_stem[0]["can_replace"])
        self.assertIn("近似文件名/标题", by_stem[0]["match_reasons"])

        # Seed bundle match warns user but marks can_replace=False
        by_seed = match_duplicate_candidates(existing_rows, "GB 2717-2026_酱油.pdf")
        self.assertEqual(len(by_seed), 1)
        self.assertEqual(by_seed[0]["source_id"], "src-seed")
        self.assertFalse(by_seed[0]["can_replace"])
        self.assertTrue(any("GB2717" in r for r in by_seed[0]["match_reasons"]))

        # Enterprise standard base match with already-replaced source -> can_replace=False
        by_q = match_duplicate_candidates(existing_rows, "Q_XH 0021S-2026_新版.pdf")
        self.assertEqual(len(by_q), 1)
        self.assertFalse(by_q[0]["can_replace"])

        # Full underscore/hyphen filenames (no spaces, common on Windows/Linux) still match base standard & stem
        by_underscore_std = match_duplicate_candidates(existing_rows, "QB_T_9999-2026_调味品测试规范_v2.pdf")
        self.assertEqual(len(by_underscore_std), 1)
        self.assertEqual(by_underscore_std[0]["source_id"], "src-upload-1")
        self.assertTrue(by_underscore_std[0]["can_replace"])
        self.assertTrue(any("QB/T9999" in r for r in by_underscore_std[0]["match_reasons"]))

        by_underscore_gb = match_duplicate_candidates(existing_rows, "GB_2717-2026_酱油.pdf")
        self.assertEqual(len(by_underscore_gb), 1)
        self.assertEqual(by_underscore_gb[0]["source_id"], "src-seed")

        by_underscore_q = match_duplicate_candidates(existing_rows, "Q_XH_0021S-2026_新版.pdf")
        self.assertEqual(len(by_underscore_q), 1)
        self.assertEqual(by_underscore_q[0]["source_id"], "src-upload-q")
        self.assertTrue(by_q[0]["has_newer_version"])

        # Completely unrelated file -> no duplicates
        self.assertEqual(match_duplicate_candidates(existing_rows, "全新未收录车间清洁SOP_2026.pdf"), [])

        # Permission check for check-duplicate
        self.assertIsNone(check_route_permission("/api/sources/check-duplicate", "POST", {}, "admin"))
        self.assertIsNone(check_route_permission("/api/sources/check-duplicate", "POST", {}, "maintainer"))
        self.assertEqual(check_route_permission("/api/sources/check-duplicate", "POST", {}, "user"), (403, "需要知识库维护权限。"))

    def test_kb_gap_log_helpers_and_permissions(self):
        from unittest.mock import MagicMock
        from app.kb_gaps import delete_kb_gap, list_kb_gaps, normalize_gap_key, record_kb_gap, update_kb_gap_status
        from app.main import check_route_permission

        self.assertEqual(normalize_gap_key("蚝油按 GB 2760-2024 苯甲酸限量是多少？"), "std:GB2760-2024")
        self.assertEqual(normalize_gap_key("请问 SB/T 10336-2012 怎么规定？"), "std:SB/T10336-2012")
        self.assertEqual(normalize_gap_key("蚝油的防腐剂限量是多少？"), "topic:蚝油:防腐剂")

        conn = MagicMock()
        self.assertIsNone(record_kb_gap(conn, "脱氢乙酸 保质期 过期"))
        conn.execute.assert_not_called()
        from app.main import build_gap_payload
        sample, _, topic = build_gap_payload(
            "- 涉事食品：酱油\n- 风险因素：山梨酸\n- 事件摘要：其他批次脱氢乙酸、超过保质期",
            {"food": ["食醋"]},
        )
        self.assertEqual((sample, topic), ("酱油 山梨酸", "酱油"))
        conn.execute.return_value.fetchone.return_value = {
            "id": 7, "normalized_key": "std:GB2760-2024",
            "sample_question": "蚝油 GB 2760-2024 苯甲酸限量是多少？",
            "standard_no": "GB 2760-2024", "product_topic": "蚝油",
            "hit_count": 2, "web_fallback_used": True, "status": "open",
        }
        recorded = record_kb_gap(conn, "蚝油 GB 2760-2024 苯甲酸限量是多少？", web_fallback_used=True)
        self.assertEqual(recorded["normalized_key"], "std:GB2760-2024")
        sql_arg, params_arg = conn.execute.call_args.args
        self.assertIn("ON CONFLICT (normalized_key) DO UPDATE", sql_arg)
        self.assertEqual(params_arg[0], "std:GB2760-2024")
        self.assertEqual(params_arg[2], "GB 2760-2024")
        self.assertEqual(params_arg[3], "蚝油")
        self.assertTrue(params_arg[4])

        conn.execute.return_value.fetchall.side_effect = [
            [{"status": "open", "cnt": 2}, {"status": "resolved", "cnt": 1}],
            [recorded],
        ]
        listed = list_kb_gaps(conn, status="open", q="GB 2760")
        self.assertEqual(listed["counts"], {"total": 3, "open": 2, "resolved": 1, "ignored": 0})
        self.assertEqual(len(listed["items"]), 1)

        with self.assertRaises(ValueError):
            list_kb_gaps(conn, status="invalid")
        with self.assertRaises(ValueError):
            update_kb_gap_status(conn, 7, "invalid")

        conn.execute.return_value.fetchone.return_value = {**recorded, "status": "resolved"}
        updated = update_kb_gap_status(conn, 7, "resolved")
        self.assertEqual(updated["status"], "resolved")

        conn.execute.return_value.fetchone.return_value = {"id": 7}
        self.assertEqual(delete_kb_gap(conn, 7)["id"], 7)

        # Route permissions: GET/PATCH allow admin+maintainer; DELETE admin only
        for role in ("admin", "maintainer"):
            self.assertIsNone(check_route_permission("/api/kb/gaps", "GET", {}, role))
            self.assertIsNone(check_route_permission("/api/kb/gaps/7", "PATCH", {}, role))
        self.assertEqual(check_route_permission("/api/kb/gaps", "GET", {}, "user"), (403, "需要知识库维护权限。"))
        self.assertEqual(check_route_permission("/api/kb/gaps/7", "PATCH", {}, "user"), (403, "需要知识库维护权限。"))
        self.assertIsNone(check_route_permission("/api/kb/gaps/7", "DELETE", {}, "admin"))
        self.assertEqual(check_route_permission("/api/kb/gaps/7", "DELETE", {}, "maintainer"), (403, "需要管理员权限。"))
        self.assertEqual(check_route_permission("/api/kb/gaps/7", "DELETE", {}, "user"), (403, "需要管理员权限。"))

    def test_reranker_hook_passthrough_when_disabled_and_reorders_or_falls_back_when_enabled(self):
        import os
        from unittest.mock import MagicMock
        from app.ingest import embedding_device, embedding_model_name
        from app.search import rerank_candidates, reranker_config

        items = [
            {"id": "c1", "title": "文档A", "content": "内容A"},
            {"id": "c2", "title": "文档B", "content": "内容B"},
            {"id": "c3", "title": "文档C", "content": "内容C"},
        ]

        with patch.dict(os.environ, {}, clear=False):
            for k in ("EMBEDDING_MODEL", "EMBEDDING_DEVICE", "RERANKER_ENABLED", "RERANKER_BASE_URL", "RERANKER_MODEL"):
                os.environ.pop(k, None)
            self.assertEqual(embedding_model_name(), "BAAI/bge-small-zh-v1.5")
            self.assertEqual(embedding_device(), "cpu")
            self.assertFalse(reranker_config()["enabled"])
            with patch("app.search.httpx.Client") as mocked_client:
                passed = rerank_candidates("酱油总酸", items, top_k=2)
                mocked_client.assert_not_called()
                self.assertEqual([x["id"] for x in passed], ["c1", "c2"])

        env_enabled = {
            "RERANKER_ENABLED": "true",
            "RERANKER_BASE_URL": "http://127.0.0.1:8002/v1",
            "RERANKER_MODEL": "BAAI/bge-reranker-v2-m3",
            "RERANKER_API_KEY": "test-key",
            "RERANKER_TIMEOUT": "3",
        }
        with patch.dict(os.environ, env_enabled, clear=False):
            mock_resp = MagicMock()
            mock_resp.json.return_value = {
                "results": [
                    {"index": 2, "relevance_score": 0.95},
                    {"index": 0, "relevance_score": 0.62},
                ]
            }
            with patch("app.search.httpx.Client") as mocked_client:
                mocked_client.return_value.__enter__.return_value.post.return_value = mock_resp
                reordered = rerank_candidates("酱油指标", items, top_k=2)
                self.assertEqual([x["id"] for x in reordered], ["c3", "c1"])

            # Network error gracefully falls back to original order
            with patch("app.search.httpx.Client") as mocked_client:
                mocked_client.return_value.__enter__.return_value.post.side_effect = RuntimeError("timeout")
                fallback = rerank_candidates("酱油指标", items, top_k=2)
                self.assertEqual([x["id"] for x in fallback], ["c1", "c2"])

    @patch("scripts.rebuild_chunks_v2.vectors", side_effect=lambda texts: [[0.1, 0.2] for _ in texts])
    def test_rebuild_chunks_v2_preserves_reviewed_chunks_and_splits_oversized_unreviewed(self, mocked_vectors):
        from unittest.mock import MagicMock
        from scripts.rebuild_chunks_v2 import rebuild_published_chunks

        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        before_stats = {
            "published_docs": 1, "total_chunks": 2, "reviewed_chunks": 1,
            "pending_review_chunks": 0, "gt_420": 1, "gt_450": 1, "gt_550": 1,
            "gt_1000": 0, "max_len": 700, "avg_len": 500.0, "p95_len": 680.0,
        }
        after_stats = {**before_stats, "total_chunks": 3, "gt_420": 0, "gt_450": 0, "gt_550": 0, "max_len": 410}
        conn.execute.return_value.fetchone.side_effect = [before_stats, after_stats]
        conn.execute.return_value.fetchall.side_effect = [
            [{"id": "doc-1", "title": "GB 2719-2018 食品安全国家标准 食醋", "standard_no": "GB 2719-2018"}],
            [{"external_entry_id": "KB04247"}, {"external_entry_id": "KB04248"}],
        ]
        cursor.execute.return_value.fetchall.return_value = [
            {
                "id": "chunk-reviewed", "document_id": "doc-1", "external_entry_id": "KB04247",
                "clause_no": None, "heading_path": "3.3 理化指标",
                "content": "人工核对放行表" * 70,  # Intentionally > 420 to prove reviewed_at protects it!
                "page_no": None, "anchor": None, "position": "条目 KB04247",
                "seq": 1, "review_reason": None, "reviewed_at": "2026-12-20T16:11:55Z", "reviewed_by": "auto_qa_admin",
            },
            {
                "id": "chunk-long", "document_id": "doc-1", "external_entry_id": "KB04248",
                "clause_no": None, "heading_path": "正文",
                "content": "第三条 " + ("食醋生产应当符合食品安全国家标准及相关规范要求。" * 35),
                "page_no": None, "anchor": None, "position": "条目 KB04248",
                "seq": 2, "review_reason": None, "reviewed_at": None, "reviewed_by": None,
            },
        ]

        result = rebuild_published_chunks(conn, max_chars=420, overlap_chars=50)
        self.assertEqual(result["reviewed_chunks_preserved"], 1)
        self.assertEqual(result["chunks_split"], 1)
        self.assertGreaterEqual(result["chunks_inserted"], 1)
        mocked_vectors.assert_called_once()
        # Ensure chunk-reviewed was never updated or touched
        updated_ids = [
            call.args[1][-1]
            for call in cursor.execute.call_args_list
            if isinstance(call.args[0], str) and call.args[0].strip().startswith("UPDATE kb_chunk")
        ]
        self.assertNotIn("chunk-reviewed", updated_ids)
        self.assertIn("chunk-long", updated_ids)
        cursor.executemany.assert_called_once()
        inserted_rows = cursor.executemany.call_args.args[1]
        self.assertEqual(inserted_rows[0][1], "KB04248#p2")
        self.assertEqual(inserted_rows[0][2], "第三条")
        self.assertEqual(inserted_rows[0][7], "条目 KB04248")

    def test_kb_reference_truncation_sentence_boundary_and_web_noise_cleaning(self):
        from app.main import (
            _clean_kb_reference_content,
            _truncate_kb_reference_content,
            filter_news_kb_references,
        )

        # 1) Normal length (<= 1100 chars, including 840 chars) preserved completely with web nav noise removed
        noisy_text = (
            "本标准经食品安全国家标准审评委员会第五次主任会议审查通过，于2011年4月20日公布，自2012年4月20日正式施行。"
            + ("四、标准修订完善的主要内容包括明确食品添加剂标示与致敏物质提示要求。" * 10)
            + "\n您当前的位置：首页 >> 动态字体大小："
        )
        cleaned = _clean_kb_reference_content(noisy_text)
        self.assertNotIn("您当前的位置", cleaned)
        self.assertNotIn("动态字体大小", cleaned)
        kept = _truncate_kb_reference_content(noisy_text, max_chars=1100)
        self.assertIn("自2012年4月20日正式施行。", kept)
        self.assertFalse(kept.endswith("……"))
        self.assertLessEqual(len(kept), 1100)

        # 2) Oversized text (> 1100 chars) truncates on sentence boundary with ellipsis, never mid-year/mid-number
        long_text = (
            "本标准经审评委员会通过，于2011年4月20日公布，自2012年4月20日正式施行。" * 35
        )
        self.assertGreater(len(long_text), 1100)
        truncated = _truncate_kb_reference_content(long_text, max_chars=1100)
        self.assertLessEqual(len(truncated), 1100)
        self.assertTrue(truncated.endswith("。……"), truncated[-20:])
        self.assertNotRegex(truncated, r"自20……$")

        # 3) filter_news_kb_references uses new 1100-char boundary instead of hard [:450]
        rows = [{
            "title": "GB 7718-2011 食品安全国家标准 预包装食品标签通则",
            "standard_no": "GB 7718-2011",
            "clause_no": "条目 KB04595",
            "status": "现行有效",
            "authority_level": "标准",
            "content": noisy_text,
        }]
        out = filter_news_kb_references(rows, [], "预包装食品标签抽检不合格", limit=3)
        self.assertEqual(len(out), 1)
        self.assertIn("自2012年4月20日正式施行。", out[0]["content"])
        self.assertNotIn("动态字体大小", out[0]["content"])

    def test_document_file_uri_validation_and_link_health_audit(self):
        from fastapi import HTTPException
        from app.kb_audit import check_document_links, render_health_markdown, summarize_documents_health
        from app.main import DocumentMetadataUpdate, attach_document_health, validate_document_metadata, validate_file_uri

        # file_uri validation accepts http/https, clears blank, rejects bad schemes & credentials
        self.assertEqual(
            validate_file_uri("https://down.foodmate.net/standard/sort/3/53161.html"),
            "https://down.foodmate.net/standard/sort/3/53161.html",
        )
        self.assertIsNone(validate_file_uri("   "))
        for bad_uri in (
            "javascript:alert(1)",
            "ftp://down.foodmate.net/53161.pdf",
            "https://user:secret@down.foodmate.net/53161.html",
            "not-a-url",
        ):
            with self.assertRaises(HTTPException) as ctx:
                validate_file_uri(bad_uri)
            self.assertEqual(ctx.exception.status_code, 400, bad_uri)

        # Omitting file_uri in DocumentMetadataUpdate keeps field absent from validated patch dict
        omitted = validate_document_metadata(DocumentMetadataUpdate(
            title="GB 2717-2018 食品安全国家标准 酱油",
            status="现行有效",
        ))
        self.assertNotIn("file_uri", omitted)
        provided = validate_document_metadata(DocumentMetadataUpdate(
            title="GB 2717-2018 食品安全国家标准 酱油",
            status="现行有效",
            file_uri="https://down.foodmate.net/standard/sort/3/53161.html",
        ))
        self.assertEqual(provided["file_uri"], "https://down.foodmate.net/standard/sort/3/53161.html")

        # Link audit probes unique URLs and classifies ok / broken (404/410) / error, and renders markdown
        sample_rows = [
            {
                "id": "d1", "standard_no": "GB 2717-2018", "title": "酱油", "category_group": "国家标准",
                "status": "现行有效", "authority_level": "标准", "publish_date": date(2018, 6, 21),
                "effective_date": date(2019, 12, 21), "withdrawn_date": None, "publication": "published",
                "file_uri": "https://down.foodmate.net/standard/sort/3/53161.html", "review_chunks": 0,
            },
            {
                "id": "d2", "standard_no": "GB 4789.2-2016", "title": "旧版微生物", "category_group": "国家标准",
                "status": "已废止/失效", "authority_level": "标准", "publish_date": date(2016, 12, 23),
                "effective_date": date(2017, 6, 23), "withdrawn_date": None, "publication": "published",
                "file_uri": "https://scjgj.sc.gov.cn/old-dead.pdf", "review_chunks": 0,
            },
        ]
        def fake_prober(url, timeout=6.0):
            if "dead" in url:
                return {"url": url, "state": "broken", "status_code": 404, "detail": "HTTP 404 死链"}
            return {"url": url, "state": "ok", "status_code": 200, "detail": "HTTP 200"}

        link_report = check_document_links(sample_rows, prober=fake_prober)
        self.assertEqual(link_report["checked_urls"], 2)
        self.assertEqual(link_report["ok_count"], 1)
        self.assertEqual(link_report["broken_count"], 1)
        self.assertEqual(link_report["broken_items"][0]["status_code"], 404)

        summary = summarize_documents_health(sample_rows, date(2026, 12, 21))
        summary["link_check"] = link_report
        md = render_health_markdown(summary)
        self.assertIn("外部来源链接巡检结果", md)
        self.assertIn("HTTP 404 死链", md)

        # attach_document_health populates health_grade and health_issues for catalog filtering (V2-ISSUE-08)
        doc_a = attach_document_health(sample_rows[0], date(2026, 12, 21))
        doc_b = attach_document_health(sample_rows[1], date(2026, 12, 21))
        self.assertEqual(doc_a["health_grade"], "A")
        self.assertEqual(doc_a["health_issues"], [])
        self.assertEqual(doc_b["health_grade"], "B")
        self.assertIn("缺少废止日期", doc_b["health_issues"][0])

    def test_collection_csv_template_passes_ingest_validation(self):
        from app.ingest import collection_rows, uploaded_csv_documents

        csv_template = "\r\n".join([
            "doc_id,doc_title,content,source_url,doc_number,doc_type,subcategory,section,published_at,effective_at,withdrawn_at,version,status,scope,issuer",
            '"DEMO-STD-001","GB 2717-2018 食品安全国家标准 酱油","本标准适用于酱油的生产、加工和检验。","https://down.foodmate.net/standard/sort/3/53161.html","GB 2717-2018","标准","国家标准","1 范围","2018-06-21","2019-12-21","","2018","现行有效","适用于酱油","国家卫生健康委员会、国家市场监督管理总局"',
            '"DEMO-STD-001","GB 2717-2018 食品安全国家标准 酱油","酿造酱油氨基酸态氮（以氮计）应 ≥ 0.4 g/100mL。","https://down.foodmate.net/standard/sort/3/53161.html","GB 2717-2018","标准","国家标准","3.3 理化指标","2018-06-21","2019-12-21","","2018","现行有效","适用于酱油","国家卫生健康委员会、国家市场监督管理总局"',
        ]).encode("utf-8-sig")
        fields, rows = collection_rows(csv_template)
        self.assertIn("doc_id", fields)
        self.assertEqual(len(rows), 2)
        docs = list(uploaded_csv_documents(csv_template, collection=True))
        self.assertEqual(len(docs), 1)
        meta, chunks = docs[0]
        self.assertEqual(meta["standard_no"], "GB 2717-2018")
        self.assertEqual(meta["status"], "现行有效")
        self.assertEqual(meta["file_uri"], "https://down.foodmate.net/standard/sort/3/53161.html")
        self.assertEqual(len(chunks), 2)

    def test_strip_trailing_orphan_headings_cleans_clauses_without_false_positives(self):
        from app.ingest import crawl_documents, strip_trailing_orphan_headings, uploaded_csv_documents
        from app.main import _clean_kb_reference_content, _truncate_kb_reference_content

        # 1) KB00128 / KB00132 exact cases (newline-delimited trailing chapter heading)
        kb128 = (
            "第三十条 鼓励网约配送员等加强社会监督，发现入网餐饮服务提供者存在食品安全违法行为的，"
            "及时向平台提供者反映，并向入网餐饮服务提供者所在地县级以上地方市场监督管理部门举报。\r\n"
            "第四章 监督管理"
        )
        kb132 = (
            "第三十四条 市场监督管理部门应当加强跨区域监管执法协作，对涉及多地的网络餐饮服务食品安全事件核查、"
            "案件调查等事项，依照有关规定做好线索通报、调查取证、问题处置等工作。\n"
            "第五章 法律责任"
        )
        self.assertTrue(strip_trailing_orphan_headings(kb128).endswith("市场监督管理部门举报。"))
        self.assertNotIn("第四章", strip_trailing_orphan_headings(kb128))
        self.assertTrue(strip_trailing_orphan_headings(kb132).endswith("问题处置等工作。"))
        self.assertNotIn("第五章", strip_trailing_orphan_headings(kb132))

        # 2) No-space variant (e.g. 国境卫生检疫法) & multi-line consecutive chapter + section headings
        nospace = "第十五条 国境口岸应当依照规定开展检疫查验工作。\n第二章检疫查验"
        self.assertEqual(strip_trailing_orphan_headings(nospace), "第十五条 国境口岸应当依照规定开展检疫查验工作。")

        multiline = (
            "第三十二条 食品生产经营企业应当建立健全食品安全管理制度。\r\n"
            "第四章 食品生产经营\r\n"
            "第一节 一般规定"
        )
        self.assertEqual(strip_trailing_orphan_headings(multiline), "第三十二条 食品生产经营企业应当建立健全食品安全管理制度。")

        # 3) Flattened inline orphan heading (as in existing warning snapshots) cleaned by _clean_kb_reference_content
        flattened = "第三十四条 ……做好线索通报、调查取证、问题处置等工作。 第五章 法律责任"
        self.assertEqual(_clean_kb_reference_content(flattened), "第三十四条 ……做好线索通报、调查取证、问题处置等工作。")
        self.assertEqual(_truncate_kb_reference_content(kb128), strip_trailing_orphan_headings(kb128))

        flattened_double = "第三十二条 食品生产经营企业应当建立健全食品安全管理制度。 第四章 食品生产经营 第一节 一般规定"
        self.assertEqual(_clean_kb_reference_content(flattened_double), "第三十二条 食品生产经营企业应当建立健全食品安全管理制度。")

        # 4) Strict anti-false-positive checks: normal sentences citing a chapter MUST remain intact
        preserve_cases = [
            "监督抽查的产品有严重质量问题的，依照本法第五章的有关规定处罚。",
            "第四十一条 平台提供者在其平台上开展网络食品销售自营业务的，应当按照本规定第三章的规定执行。",
            "有权处理的部门应当及时处理，不得推诿；属于食品安全事故的，依照本法第七章有关规定进行处置。",
            "生产场所卫生要求应符合GB14881—2013中第10章的相关规定。",
            "第四章 监督管理",  # standalone heading must not be wiped to empty
        ]
        for sample in preserve_cases:
            self.assertEqual(strip_trailing_orphan_headings(sample), sample, f"False positive on: {sample!r}")
            self.assertEqual(_clean_kb_reference_content(sample), sample, f"False positive in clean_kb_ref on: {sample!r}")

        # 5) Ingest pipelines (crawl_documents & collection CSV) automatically clean law/regulation rows
        rows_by_doc = {
            "LAW-123": [
                {
                    "doc_id": "LAW-123", "entry_id": "KB00128",
                    "doc_title": "网络餐饮服务经营者落实食品安全主体责任监督管理规定",
                    "doc_type": "规章", "subcategory": "食品安全", "doc_number": "国家市场监督管理总局令第123号",
                    "version": "2026", "scope": "网络餐饮", "status": "现行有效",
                    "effective_at": "2026-06-01", "published_at": "2026-02-26",
                    "source_url": "https://example.org/law123", "scope_status": "explicit",
                    "section": "第三章 入网餐饮服务提供者", "content": kb128,
                },
            ]
        }
        docs = list(crawl_documents(rows_by_doc))
        self.assertEqual(len(docs), 1)
        self.assertTrue(docs[0][1][0]["content"].endswith("市场监督管理部门举报。"))
        self.assertNotIn("第四章", docs[0][1][0]["content"])

        csv_law = "\r\n".join([
            "doc_id,doc_title,content,source_url,doc_number,doc_type,subcategory,section,published_at,effective_at,withdrawn_at,version,status,scope,issuer",
            '"LAW-DEMO-1","测试规章","第三十四条 依照有关规定做好问题处置等工作。\n第五章 法律责任","https://law.foodmate.net/show-1.html","","规章","食品安全","第四章 监督管理","2026-02-26","2026-06-01","","2026","现行有效","网络餐饮","市场监管总局"',
        ]).encode("utf-8-sig")
        col_docs = list(uploaded_csv_documents(csv_law, collection=True))
        self.assertEqual(col_docs[0][1][0]["content"], "第三十四条 依照有关规定做好问题处置等工作。")




