import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from app import main, web_fallback as web
from app.core_standards import lookup_limits
from app.qa_scope import chat_title, public_answer


class Retest(unittest.IsolatedAsyncioTestCase):
    def test_alert_scope(self):
        for food, factor in [("香辣海带丝", "山梨酸及其钾盐超标"), ("肥牛卷", "兽药残留")]:
            question = (f"- 涉事食品：{food}\n- 涉及地区：聊城高唐县\n- 风险因素：{factor}\n"
                        "- 事件摘要：农药残留、黄曲霉毒素、脱氢乙酸、过期 GB 9999\n- 原文证据摘录：保质期")
            self.assertEqual(chat_title(question), f"【预警】聊城高唐县·{food}")
            with patch.object(web, "_search_foodmate", return_value=([], [])) as search, \
                 patch.object(web, "_search_openstd_samr", return_value=([], [])):
                result = web.run_web_fallback(question, context_state={"food": ["酱油"]})
            query = result["sanitized_query"]
            self.assertEqual(search.call_args.args[1], [query])
            self.assertIn(food, query)
            self.assertIn(factor.removesuffix("超标"), query)
            self.assertNotRegex(query, "农药|黄曲|脱氢|过期|9999|保质期|酱油|聊城")

    def test_case_scope(self):
        rows = [dict(title=t, url=f"https://news.foodmate.net/{i}") for i, t in enumerate([
            "韩国召回酱油虾酱", "韩国酱油抽检不合格", "全国酱油抽检全部合格", "山东省市场监管局通报酱油抽检不合格"])]
        with patch.object(web, "_search_foodmate_cases", return_value=(rows, [])), \
             patch.object(web, "_search_cfsn_cases", return_value=([], [])), \
             patch.object(web, "_search_foodmate_choujian", return_value=([], [])):
            result = web.run_web_fallback("国内酱油抽检不合格", allowed_domains=["news.foodmate.net"])
        self.assertEqual([r["title"] for r in result["sources"]], [rows[-1]["title"]])
        for word in ("国内", "酱油", "抽检", "不合格"):
            self.assertIn(word, result["sanitized_query"])

    def test_no_dangling_references(self):
        self.assertEqual(public_answer("本轮 evidence 为空" + "[1]" * 6, 0), "本地知识库暂未匹配到相关标准原文")
        self.assertEqual(public_answer("依据[1, 3]和[2]【4】", 2), "依据[1]和[2]")

    async def test_core_questions_without_model(self):
        state = {}
        for question, expected in [
                ("酿造酱油中氨基酸态氮和苯甲酸钠的现行国标限量是多少？", ["0.4 g/100 mL", "1.0 g/kg", "以苯甲酸计"]),
                ("那脱氢乙酸呢？", ["不得在酱油中直接添加"]),
                ("食醋总酸现行标准要求", ["3.5 g/100 mL", "2.5 g/100 mL"])]:
            with patch.object(main, "search", return_value=([], [], state, {}, None)), \
                 patch.object(main, "model_config", return_value=("", "", "")), \
                 patch.object(main, "save_turn", return_value={}) as save:
                response = await main.ask(uuid4(), main.Question(question=question), SimpleNamespace(state=None))
                events = [json.loads(line) async for line in response.body_iterator]
            self.assertEqual([e["type"] for e in events], ["citations", "text", "meta", "done"])
            refs, answer = [e["value"] for e in events[:2]]
            self.assertTrue(main.has_valid_standard_citations(answer, len(refs)))
            self.assertEqual(save.call_args.args[2:4], (answer, refs))
            for value in expected:
                self.assertIn(value, answer)
            if "食醋" in question:
                self.assertNotIn("酱油", answer)
            state = {"food": ["酱油"]}

    def test_scope_guards(self):
        for q in ("酱油总酸", "食醋苯甲酸钠", "特级酱油氨基酸态氮", "酱油氨基酸态氮和全氮"):
            self.assertIsNone(lookup_limits(q, date(2026, 12, 30), {}))
        self.assertIsNone(lookup_limits("酱油苯甲酸钠限量", date(2024, 1, 1), {}))
