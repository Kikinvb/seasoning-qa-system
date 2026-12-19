import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import requests
from bs4 import BeautifulSoup

from collector import Collector
from foodmate_standards import (
    PUBLICATION_PAGES, collect_product_original, export_verified_pdfs, fetch_standard_pdf, original_follow_up,
    publication_pdf, read_catalog, read_graded_table, save_evidence, verify_pdf_cover,
)


class CatalogNumberTests(unittest.TestCase):
    def test_reads_full_catalog_numbers_with_uncommon_formats(self):
        for number, title in (
            ("T/NMSP .MZB04.04-2024", "草原盐湖食用盐"),
            ("T/NMSP .MZB01.42-2024", "开鲁红辣椒酱"),
            ("T/511500YBFIA 04-2023", "调味汁"),
            ("Q/Q/KH 0004 S-2021", "半固态调味料"),
            ("KJ 201801", "辣椒制品中苏丹红I的快速检测"),
            ("GB/T 15691-2026", "香辛料调味品通用技术条件"),
        ):
            with self.subTest(number=number):
                html = f'<div class="pos"><a>{number} {title}</a></div>'
                record = read_catalog(BeautifulSoup(html, "html.parser"), number)
                self.assertEqual(record["doc_number"], number)
                self.assertEqual(record["doc_title"], title)


class GradedTableTests(unittest.TestCase):
    def test_keeps_product_and_grade_separate_from_merged_requirement(self):
        headers = [
            ["项目", "指标", None, None, None, None, None, None, None],
            [None, "高盐稀态发酵酱油", None, None, None, "低盐固态发酵酱油", None, None, None],
            [None, "特级", "一级", "二级", "三级", "特级", "一级", "二级", "三级"],
        ]
        rows = [
            *headers,
            ["氨基酸态氮/（g/100 mL） ≥", "0.80", "0.70", "0.55", "0.40", "0.80", "0.70", "0.60", "0.40"],
            ["铵盐/（g/100 mL）", "不应超过氨基酸态氮含量的28%", None, None, None, None, None, None, None],
        ]
        records = list(read_graded_table(rows, {"position": "第 5.3 条 / 表2 / PDF 第 6 页"}))
        self.assertEqual(len(records), 9)
        self.assertEqual(
            [(row["product_type"], row["limit_value"]) for row in records if row.get("grade") == "二级"],
            [("高盐稀态发酵酱油", "0.55"), ("低盐固态发酵酱油", "0.60")],
        )
        self.assertEqual(records[-1]["limit_text"], "不应超过氨基酸态氮含量的28%")
        self.assertIsNone(records[-1].get("limit_value"))


class OriginalFollowUpTests(unittest.TestCase):
    def test_replacement_only_retires_old_edition_after_taking_effect(self):
        editions = {
            "GB/T 15691-2008": ("2009-09-01", "", ""),
            "GB/T 15691-2026": ("2026-10-01", "", "GB/T 15691-2008"),
            "GB/T 20903-2007": ("2007-09-01", "2027-09-01", ""),
            "GB/T 20903-2026": ("2027-09-01", "", "GB/T 20903-2007"),
        }
        records = [
            {"coverage": "目录信息", "doc_number": number, "effective_at": effective,
             "withdrawn_at": withdrawn, "replaces": old}
            for number, (effective, withdrawn, old) in editions.items()
        ]
        evidence = {number: {"pdf_status": "metadata_only"} for number in editions}
        evidence["GB/T 15691-2026"]["pdf_status"] = "verified_cover"
        result = original_follow_up(records, evidence, "2026-12-15")
        self.assertEqual(result["historical"], ["GB/T 15691-2008"])
        self.assertEqual(result["upcoming"], {"GB/T 20903-2026": "2027-09-01"})
        self.assertIn("GB/T 20903-2007", result["priority_missing"])
        self.assertNotIn("GB/T 15691-2026", result["priority_missing"])


class PdfDeliveryTests(unittest.TestCase):
    def test_exports_checked_pdf_without_renaming_or_rewriting_original(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            pdf = b"%PDF-example"
            raw_file = save_evidence(output, "gb-t-15691-2026", pdf, ".pdf")
            verified = {
                "doc_title": "香辛料/调味品通用技术条件",
                "pdf_file": raw_file, "pdf_status": "verified_cover",
                "pdf_url": "https://file4.foodmate.net/standard.pdf",
            }
            unverified = {**verified, "pdf_status": "needs_review"}
            standards = {"GB/T 15691-2026": verified, "GB/T 45352-2025": unverified}
            export_verified_pdfs(output, standards)
            name = "documents/GB-T 15691-2026_香辛料-调味品通用技术条件_食品伙伴网.pdf"
            self.assertEqual(verified["delivery_file"], name)
            self.assertEqual((output / name).read_bytes(), pdf)
            self.assertEqual((output / raw_file).read_bytes(), pdf)
            self.assertNotIn("delivery_file", unverified)
            modified = (output / name).stat().st_mtime_ns
            export_verified_pdfs(output, standards)
            self.assertEqual((output / name).stat().st_mtime_ns, modified)

    def test_rejects_raw_pdf_whose_content_differs_from_its_hash(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            raw_file = save_evidence(output, "gb-t-24399-2009", b"%PDF-example", ".pdf")
            (output / raw_file).write_bytes(b"%PDF-modified")
            evidence = {
                "doc_title": "黄豆酱", "pdf_file": raw_file, "pdf_status": "verified_cover",
                "pdf_url": "https://i7.antpedia.com/standard.pdf",
            }
            export_verified_pdfs(output, {"GB/T 24399-2009": evidence})
            self.assertIn("哈希不符", evidence["delivery_error"])
            self.assertNotIn("delivery_file", evidence)


class CoverVerificationTests(unittest.TestCase):
    def test_uses_visual_text_order_and_checks_split_cover_dates(self):
        page = MagicMock()
        page.get_text.side_effect = [
            "2763—2026\nGB\n2026)))02)))12 发布\n－\n－\n2026)))03)))01 实施",
            "GB 2763—2026\n食品中农药最大残留限量\n2026)))02)))12－ － 发布   2026)))03)))01－ － 实施",
        ]
        dates = {"doc_number": "GB 2763-2026", "published_at": "2026-02-12", "effective_at": "2026-03-01"}
        document = MagicMock(is_pdf=True, needs_pass=False)
        document.__len__.return_value = 1
        document.__getitem__.return_value = page
        verify_pdf_cover(document, dates, {})


class PdfFetchTests(unittest.TestCase):
    def test_reuses_verified_file_when_source_returns_not_modified(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            collector = Collector(output)
            url = "https://example.org/original.pdf"
            pdf = b"%PDF-verified"
            raw_path = save_evidence(output, "gb-2760-2024", pdf, ".pdf")
            previous = {"pdf_url": url, "pdf_file": raw_path, "pdf_status": "verified_cover",
                        "pdf_validators": {"ETag": '"known"'}}
            unchanged = requests.Response()
            unchanged.status_code = 304
            evidence = {"pdf_url": url}
            with patch.object(collector, "fetch", return_value=(unchanged, b"")) as fetch:
                self.assertEqual(fetch_standard_pdf(collector, evidence, previous), pdf)
                fetch.assert_called_once_with(url, {"If-None-Match": '"known"'})
            self.assertEqual(evidence["pdf_fetch"], "reused")
            self.assertEqual(evidence["pdf_validators"], previous["pdf_validators"])

    def test_downloads_again_when_a_not_modified_response_has_no_valid_local_copy(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            collector = Collector(output)
            pdf = b"%PDF-verified"
            raw_path = save_evidence(output, "gb-2760-2024", pdf, ".pdf")
            (output / raw_path).write_bytes(b"%PDF-damaged")
            url = "https://example.org/original.pdf"
            previous = {"pdf_url": url, "pdf_file": raw_path, "pdf_status": "verified_cover",
                        "pdf_validators": {"ETag": '"known"'}}
            unchanged = requests.Response()
            unchanged.status_code = 304
            downloaded = requests.Response()
            downloaded.status_code = 200
            downloaded.headers["ETag"] = '"new"'
            evidence = {"pdf_url": url}
            with patch.object(collector, "fetch", side_effect=[(unchanged, b""), (downloaded, pdf)]) as fetch:
                content = fetch_standard_pdf(collector, evidence, previous)
                fetch.assert_called_with(url)
            self.assertEqual(content, pdf)
            self.assertEqual(evidence["pdf_fetch"], "downloaded")
            self.assertEqual(evidence["pdf_validators"], {"ETag": '"new"'})
            self.assertEqual(save_evidence(output, "gb-2760-2024", content, ".pdf"), raw_path)
            self.assertEqual((output / raw_path).read_bytes(), pdf)


class PublicationFallbackTests(unittest.TestCase):
    def test_matches_exact_version_and_same_site_attachment(self):
        page = "https://example.gov.cn/standards/detail.htm"
        html = b"""
            <title>GB 2717-2018 standard</title>
            <a href="old.pdf">GB 2717-2003.pdf</a>
            <a href="https://other.example/file.pdf">GB 2717-2018.pdf</a>
            <a href="./current.pdf#page=1">GB2717-2018.pdf</a>
        """
        self.assertEqual(publication_pdf(page, html, "GB 2717-2018"),
                         "https://example.gov.cn/standards/current.pdf")
        with self.assertRaisesRegex(ValueError, "未确认标准编号"):
            publication_pdf(page, html, "GB 2717-2003")

    def test_failed_primary_then_verified_publication_keeps_one_original(self):
        with TemporaryDirectory() as directory:
            collector = Collector(directory)
            source = {"pdf_url": "https://example.org/primary.pdf"}
            number = "GB 2717-2018"
            metadata = {"doc_number": number, "doc_id": "gb-2717-2018"}
            evidence = {"pdf_status": "metadata_only"}
            html = b'<title>GB 2717-2018</title><a href="./file.pdf">GB2717-2018.pdf</a>'
            pdf = b"%PDF-government"
            clause = {"coverage": "原文条款", "content": "正文"}
            with patch.object(collector, "fetch", return_value=(None, html)) as get_page, patch(
                "foodmate_standards.fetch_standard_pdf",
                side_effect=[requests.ConnectionError("timeout"), pdf],
            ), patch("foodmate_standards.read_pdf_rows", return_value=[clause]):
                rows = collect_product_original(collector, metadata, source, evidence, None)

            get_page.assert_called_once_with(PUBLICATION_PAGES[number])
            self.assertEqual(rows, [clause])
            self.assertEqual(evidence["pdf_status"], "verified_cover")
            self.assertEqual([item["status"] for item in evidence["pdf_attempts"]], ["failed", "verified_cover"])
            self.assertEqual(metadata["source_url"], evidence["pdf_url"])
            self.assertEqual((collector.output / evidence["pdf_file"]).read_bytes(), pdf)
            self.assertEqual(len(list((collector.output / "raw").rglob("*.pdf"))), 1)


if __name__ == "__main__":
    unittest.main()
