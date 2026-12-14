import unittest
from io import BytesIO
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app.ingest import JOINED_TABLE_VALUE, file_chunks, knowledge_filename, normalize_collection_snapshot, pdf_cover_metadata, seed_rows, uploaded_csv_documents
from app.main import answer_implementation, has_valid_standard_citations
from app.search import implementation_standard, requires_standard_evidence


class KnowledgeBaseTests(unittest.TestCase):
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
        seed = Path(__file__).resolve().parents[1] / "data" / "processed" / "食品安全知识库_知识条目.csv"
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
