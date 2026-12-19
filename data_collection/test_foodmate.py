import unittest

from bs4 import BeautifulSoup

from foodmate import AMENDMENT, monitored_links


class FoodmateCoverageTests(unittest.TestCase):
    def test_standard_watch_selects_new_version_and_dates_each_amendment(self):
        page = BeautifulSoup(
            '<a href="/standard/sort/3/1.html">GB 2762-2022</a>'
            '<a href="/standard/sort/3/2.html">GB 2762-2026 食品中污染物限量</a>',
            "html.parser",
        )
        self.assertEqual(monitored_links(page, {"2762"}), {
            "GB 2762-2026": "https://down.foodmate.net/standard/sort/3/2.html",
        })
        self.assertEqual(
            AMENDMENT.findall("2026-12-01，根据2026年第8号公告，第1号修改单发布，自2027-12-01日起实施。"),
            [("2026-12-01", "第1号修改单", "2027-12-01")],
        )


if __name__ == "__main__":
    unittest.main()
