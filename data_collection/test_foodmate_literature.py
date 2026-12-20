import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

from collector import LITERATURE_REVIEW_NOTE
from foodmate_literature import (
    collect_from_html_dir,
    is_seasoning_literature,
    listing,
    next_page,
    package_literature_documents,
    read_literature,
)


class FoodmateLiteratureTests(unittest.TestCase):
    def test_listing_and_pagination_extract_article_links_and_dates(self):
        html = """
        <ul class="catlist">
          <li class="catlist_li">
            <a href="/tech/jiagong/jiagong12/196203.html">小龙虾、回锅肉等5种风味复合调味料的研制工艺和配方</a>
            <span class="f_r">2026-10-10</span>
          </li>
          <li class="catlist_li">
            <a href="https://news.foodmate.net/2026/10/755823.html">内蒙古检出不合格小米醋及调味料</a>
            <span>2026年10月28日</span>
          </li>
          <li class="catlist_li">
            <a href="https://other.example.org/tech/jiagong/123.html">外部无关链接不应混入</a>
          </li>
        </ul>
        <div class="pages">
          <a href="/tech/jiagong/jiagong12/list_2.html">下一页</a>
        </div>
        """
        soup = BeautifulSoup(html, "html.parser")
        base_url = "https://www.foodmate.net/tech/jiagong/jiagong12/"
        records = listing(soup, "调味品技术文章", base_url)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["source_url"], "https://www.foodmate.net/tech/jiagong/jiagong12/196203.html")
        self.assertEqual(records[0]["published_at"], "2026-10-10")
        self.assertEqual(records[1]["published_at"], "2026-10-28")
        self.assertEqual(next_page(soup, base_url), "https://www.foodmate.net/tech/jiagong/jiagong12/list_2.html")

        last_page = BeautifulSoup(
            '<div class="pages"><a href="/tech/jiagong/jiagong12/list_1.html">下一页</a></div>',
            "html.parser",
        )
        self.assertEqual(next_page(last_page, "https://www.foodmate.net/tech/jiagong/jiagong12/list_3.html"), "")

    def test_seasoning_relevance_filter(self):
        self.assertTrue(is_seasoning_literature("高盐稀态酿造酱油风味物质形成机理研究"))
        self.assertTrue(is_seasoning_literature("香辛料超临界萃取在火锅底料中的应用"))
        self.assertFalse(is_seasoning_literature("婴幼儿配方乳粉喷雾干燥塔清洗规程"))

    def test_read_literature_parses_metadata_sections_and_packages_manifest(self):
        detail_html = """
        <html>
          <head><link rel="canonical" href="https://www.foodmate.net/tech/jiagong/jiagong12/196203.html"/></head>
          <body>
            <h1 id="title">高盐稀态酱油发酵与减盐增鲜工艺研究</h1>
            <div class="info">2026-10-12 09:30 来源：中国调味品科技 浏览次数：128</div>
            <div class="introduce">核心提示：探讨高盐稀态发酵酱油在减盐条件下的氨基酸态氮保持与风味调控工艺。</div>
            <div id="article">
              <script>console.log("noise")</script>
              <p>一、原料配比与制曲工艺</p>
              <p>选用脱脂大豆与焙炒小麦按比例混合，控制曲室温度与湿度以提高蛋白酶活力。</p>
              <p>二、发酵周期与理化控制</p>
              <p>通过多菌种协同发酵，可在降低食盐浓度的同时维持氨基酸态氮与呈味有机酸平衡。</p>
              <table class="spec" style="width:100%"><tr><td>阶段</td><td>温度</td></tr><tr><td>前酵</td><td>30℃</td></tr></table>
            </div>
          </body>
        </html>
        """
        soup = BeautifulSoup(detail_html, "html.parser")
        record = {
            "source_url": "https://www.foodmate.net/tech/jiagong/jiagong12/196203.html",
            "subcategory": "调味品技术文章",
        }
        doc, chunks = read_literature(soup, record)
        self.assertEqual(doc["doc_id"], "fm-tech-196203")
        self.assertEqual(doc["doc_type"], "文献资料")
        self.assertEqual(doc["status"], "参考信息（非规范文件）")
        self.assertEqual(doc["published_at"], "2026-10-12")
        self.assertEqual(doc["issuer"], "中国调味品科技")
        self.assertIn("酱油", doc["matched_products"])
        self.assertEqual(doc["review_note"], LITERATURE_REVIEW_NOTE)
        self.assertEqual([section for section, _, _ in chunks], ["一、原料配比与制曲工艺", "二、发酵周期与理化控制"])
        self.assertIn("<table>", chunks[1][2])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html_dir = root / "html"
            html_dir.mkdir()
            (html_dir / "196203.html").write_text(detail_html, encoding="utf-8")

            docs = collect_from_html_dir(html_dir)
            self.assertEqual(len(docs), 1)
            rel_manifest = package_literature_documents(root, docs)
            self.assertIsNotNone(rel_manifest)

            out_dir = root / "foodmate-literature"
            manifest_path = out_dir / rel_manifest
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["collection_key"], "foodmate-literature")
            self.assertEqual(manifest["mode"], "full")
            self.assertEqual(manifest["documents"], 1)
            self.assertEqual(manifest["rows"], 2)

            part_info = manifest["files"][0]
            part_bytes = (manifest_path.parent / part_info["name"]).read_bytes()
            self.assertEqual(len(part_bytes), part_info["bytes"])
            self.assertEqual(hashlib.sha256(part_bytes).hexdigest(), part_info["sha256"])

            with (out_dir / "records.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["doc_type"], "文献资料")
            self.assertEqual(rows[0]["review_reason"], "")


if __name__ == "__main__":
    unittest.main()
