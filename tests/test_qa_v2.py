import os
import unittest
from datetime import date
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx

from app.main import (
    NO_STANDARD_EVIDENCE,
    build_gap_payload,
    execute_chat_web_fallback,
    should_offer_web_fallback,
)
from app.search import (
    COLLOQUIAL_SYNONYMS,
    PLANNER_LLM_TIMEOUT_SECONDS,
    catalog_inventory_scope,
    expand_colloquial_terms,
    extract_session_context,
    format_catalog_inventory_answer,
    is_catalog_inventory_question,
    is_hierarchical_overview_question,
    plan_query,
    retrieve,
    retrieve_catalog_inventory,
    update_context_state,
)
from app.web_fallback import (
    WEB_FALLBACK_DISCLAIMER,
    is_allowed_web_domain,
    run_web_fallback,
    sanitize_web_query,
)


class QAV2Tests(unittest.TestCase):
    def test_sanitize_web_query_strips_company_brand_batch_spec_measurement_and_value(self):
        cases = [
            (
                "XX公司生产的蚝油（批号202601）苯甲酸限量按 GB 2760-2024 是多少？",
                ["XX公司", "XX", "202601", "批号"],
                ["GB 2760-2024", "蚝油", "苯甲酸"],
            ),
            (
                "标称广东味鲜食品有限公司生产的海天牌酱油（批次20260501，规格500mL/瓶），实测苯甲酸 1.2 g/kg，货值金额 2.5 万元，按 GB 2760-2024 是否超标？",
                ["广东味鲜", "有限公司", "海天牌", "20260501", "500mL", "1.2", "2.5"],
                ["GB 2760-2024", "酱油", "苯甲酸"],
            ),
            (
                "某某调味品厂（许可证号SC10344060800123）2026-04-12 抽检的蚝油实测山梨酸 0.85 g/kg，货值 18000 元，符合 GB 2760-2024 吗？",
                ["某某", "SC10344060800123", "2026-04-12", "0.85", "18000"],
                ["GB 2760-2024", "蚝油", "山梨酸"],
            ),
        ]
        for question, forbidden, expected in cases:
            res = sanitize_web_query(question)
            sq = res["sanitized_query"]
            for bad in forbidden:
                self.assertNotIn(bad, sq, f"Sensitive token {bad!r} leaked into {sq!r}")
            for good in expected:
                self.assertIn(good, sq, f"Expected generic token {good!r} missing from {sq!r}")
            self.assertTrue(res["stripped_categories"])

        # Follow-up question without food inherits safe food name from context_state only
        res_ctx = sanitize_web_query("XX公司这批产品（批号998877）防腐剂按 GB 2760-2024 限量多少？", {"food": ["蚝油"]})
        self.assertNotIn("XX", res_ctx["sanitized_query"])
        self.assertNotIn("998877", res_ctx["sanitized_query"])
        self.assertIn("蚝油", res_ctx["sanitized_query"])
        self.assertIn("GB 2760-2024", res_ctx["sanitized_query"])

    def test_is_allowed_web_domain_enforces_authoritative_whitelist(self):
        allowed = ["samr.gov.cn", "nhc.gov.cn", "sppt.cfsa.net.cn", "foodmate.net", "gb688.cn", "sac.gov.cn"]
        for good_url in (
            "https://www.samr.gov.cn/zw/zfxxgk/",
            "https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=123",
            "https://down.foodmate.net/standard/sort/3/151263.html",
            "https://sppt.cfsa.net.cn:8086/db",
            "http://www.nhc.gov.cn/sps/",
            "https://c.gb688.cn/bzgk/gb/",
            "https://std.sac.gov.cn/",
        ):
            self.assertTrue(is_allowed_web_domain(good_url, allowed), good_url)

        for bad_url in (
            "https://evilfoodmate.net/standard",
            "https://foodmate.net.evil.com/phish",
            "https://www.baidu.com/s?wd=gb2760",
            "http://127.0.0.1:8000/api/status",
            "http://47.111.231.12/food/",
            "http://localhost:8000/",
            "ftp://down.foodmate.net/file.pdf",
            "https://user:pass@samr.gov.cn/",
            "javascript:alert(1)",
            "",
        ):
            self.assertFalse(is_allowed_web_domain(bad_url, allowed), bad_url)

    def test_colloquial_synonyms_has_25_plus_entries_and_expands_preservatives(self):
        self.assertGreaterEqual(len(COLLOQUIAL_SYNONYMS), 25)
        exp, matches = expand_colloquial_terms("酱油里的防腐剂怎么规定？")
        self.assertIn("防腐剂", matches)
        self.assertIn("苯甲酸及其钠盐", exp)
        self.assertIn("山梨酸及其钾盐", exp)
        self.assertIn("脱氢乙酸", exp)

        exp2, _ = expand_colloquial_terms("鸡精里的提鲜剂和甜味剂有什么限量要求？")
        self.assertIn("谷氨酸钠", exp2)
        self.assertIn("三氯蔗糖", exp2)

        exp3, _ = expand_colloquial_terms("勾兑醋的重金属和霉菌毒素怎么查？")
        self.assertIn("冰乙酸", exp3)
        self.assertIn("铅", exp3)
        self.assertIn("黄曲霉毒素", exp3)

    def test_plan_query_five_intents_jump_completion_and_3s_timeout_fallback(self):
        # 1) standard_lookup
        p_std = plan_query("酱油主要涉及哪些理化和食品安全指标？相关国家标准是怎么规定的？")
        self.assertEqual(p_std["intent"], "standard_lookup")
        self.assertFalse(p_std["topic_switched"])

        # 2) hierarchical_overview (including natural colloquial phrasings)
        for q in (
            "酱油生产要遵守哪些规定？",
            "管食醋的要求有哪些？",
            "做酱油要满足哪些法规和标准？",
            "我国对酱油和食醋生产经营有哪些法律法规、规章、标准及相关技术要求？请按效力层级梳理依据。",
        ):
            p_hier = plan_query(q)
            self.assertEqual(p_hier["intent"], "hierarchical_overview", q)
            self.assertTrue(is_hierarchical_overview_question(q), q)

        # Ensure narrow single-metric or preservative questions do NOT falsely trigger hierarchical overview
        self.assertFalse(is_hierarchical_overview_question("酱油里的防腐剂怎么规定？"))
        self.assertFalse(is_hierarchical_overview_question("酱油主要涉及哪些理化和食品安全指标？相关国家标准是怎么规定的？"))

        # 3) catalog_inventory
        for q in (
            "我国的食品的标准有哪些？",
            "目前库里收录了哪些酱油标准？",
            "库里有哪些食醋标准？",
        ):
            p_cat = plan_query(q)
            self.assertEqual(p_cat["intent"], "catalog_inventory", q)
            self.assertTrue(is_catalog_inventory_question(q), q)
        self.assertFalse(is_catalog_inventory_question("酱油主要涉及哪些理化和食品安全指标？相关国家标准是怎么规定的？"))
        self.assertEqual(catalog_inventory_scope("我国的食品的标准有哪些？")["groups"], ["国家标准", "行业标准", "地方标准", "企业标准"])
        self.assertEqual(catalog_inventory_scope("目前库里收录了哪些酱油标准？")["subjects"], ["酱油"])

        # 4) follow_up with jump-topic subject completion
        soy_history = [
            {"role": "user", "content": "国内酱油要符合哪些食品安全国家标准？"},
            {"role": "assistant", "content": "国内酱油应符合 GB 2717-2018 等国家标准。"},
        ]
        p_jump = plan_query("那出口欧盟的呢？", soy_history, {"food": ["酱油"]})
        self.assertEqual(p_jump["intent"], "follow_up")
        self.assertFalse(p_jump["topic_switched"])
        self.assertEqual(p_jump["inherited_food"], ["酱油"])
        self.assertIn("酱油", p_jump["rewritten_query"])
        self.assertIn("欧盟", p_jump["rewritten_query"])

        # 5) topic_switch (vinegar noncompliance -> soy sauce or food labeling)
        vinegar_history = [
            {"role": "user", "content": "我们抽检了一批食醋，菌落总数超标不合格，怎么处理？"},
            {"role": "assistant", "content": "该批食醋菌落总数超标，不符合 GB 2719-2018，判定不合格。"},
        ]
        vinegar_state = {
            "food": ["食醋"],
            "measurements": ["菌落总数超标"],
            "verdict": "不合格（不符合食品安全国家标准）",
            "standards": ["GB 2719-2018"],
            "topic_domain": "食醋",
        }
        p_sw1 = plan_query("酱油氨基酸态氮国标是多少？", vinegar_history, vinegar_state)
        self.assertEqual(p_sw1["intent"], "topic_switch")
        self.assertTrue(p_sw1["topic_switched"])
        self.assertTrue(p_sw1["reset_context"])
        self.assertEqual(p_sw1["active_food"], ["酱油"])
        self.assertEqual(p_sw1["inherited_food"], [])

        p_sw2 = plan_query("预包装食品标签通则对配料表有什么强制要求？", vinegar_history, vinegar_state)
        self.assertEqual(p_sw2["intent"], "topic_switch")
        self.assertTrue(p_sw2["topic_switched"])
        self.assertTrue(p_sw2["reset_context"])

        # Same food family (食醋 -> 山西陈醋) must NOT be misclassified as topic_switch
        p_same = plan_query("那山西陈醋总酸要求呢？", vinegar_history, vinegar_state)
        self.assertNotEqual(p_same["intent"], "topic_switch")
        self.assertFalse(p_same["topic_switched"])

        # 6) Ambiguous short follow-up triggers lightweight LLM with <= 3.0s timeout and gracefully degrades on timeout
        with patch("app.search.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.post.side_effect = httpx.ReadTimeout("timed out")
            p_ambig = plan_query(
                "还有别的要注意吗？",
                soy_history,
                {"food": ["酱油"]},
                model_cfg=("dummy-key", "https://api.deepseek.com", "deepseek-flash"),
            )
            self.assertEqual(p_ambig["intent"], "follow_up")
            self.assertFalse(p_ambig["used_llm"])
            self.assertEqual(p_ambig["llm_fallback_reason"], "timeout")
            self.assertLessEqual(mocked_client.call_args.kwargs["timeout"], PLANNER_LLM_TIMEOUT_SECONDS)

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_context_state_persists_across_12_turns_and_topic_switch_prevents_bleed(self, mocked_vectors):
        state = {}
        # Turn 1: declare production date, craft, grade, food
        state = update_context_state(
            state,
            "我们有一批 2020-05-01 生产的高盐稀态二级酱油，想核查标准要求。",
            "高盐稀态二级酱油参考 GB 2717-2018 与质量通则 [1]。",
            [{"standard_no": "GB 2717-2018", "authority_level": "标准"}],
            topic_anchor_message_id=101,
        )
        # Turns 2..11: intermediate questions pushing Turn 1 out of LIMIT 10 window
        recent_history = []
        for turn in range(2, 12):
            q = f"第{turn}轮追问：出厂检验和标签标识有什么注意事项？"
            a = f"第{turn}轮答复：需注意出厂检验记录与标签规范。"
            state = update_context_state(state, q, a, [])
            recent_history.append({"role": "user", "content": q})
            recent_history.append({"role": "assistant", "content": a})

        # Keep only last 10 messages (Turn 1 is completely rolled out!)
        window_10 = recent_history[-10:]
        self.assertTrue(all("2020-05-01" not in m["content"] and "高盐稀态" not in m["content"] for m in window_10))

        # Turn 12: context_state still preserves Turn 1 food, date, craft, grade
        # And standard numbers mentioned in intermediate turns must NOT be parsed as measurements
        state = update_context_state(state, "菌落总数和大肠菌群在 GB 2717-2018 里怎么采样检验？", "按 GB 2717-2018 执行。", [])
        self.assertFalse(any("2717" in m for m in (state.get("measurements") or [])))
        self.assertEqual(state["food"], ["酱油"])
        self.assertEqual(state["product_date"], "2020-05-01")
        self.assertIn("高盐稀态", state["process_grade"])
        self.assertIn("二级", state["process_grade"])
        self.assertEqual(state["topic_anchor_message_id"], 101)
        self.assertEqual(state["turn_count"], 12)

        plan_12 = plan_query("那这批产品按质量通则氨基酸态氮最低要达到多少？", window_10, state)
        self.assertEqual(plan_12["intent"], "follow_up")
        self.assertEqual(plan_12["inherited_food"], ["酱油"])
        self.assertIn("高盐稀态", plan_12["rewritten_query"])
        ctx_12 = extract_session_context("那这批产品按质量通则氨基酸态氮最低要达到多少？", window_10, state, plan_12)
        self.assertEqual(ctx_12["subjects"], ["酱油"])
        self.assertEqual(ctx_12["context_card"]["product_date"], "2020-05-01")

        # Turn 13: switch topic from vinegar noncompliance to soy sauce; verify zero bleed into vectors or context
        vinegar_hist = [
            {"role": "user", "content": "我们抽检了一批食醋，菌落总数超标不合格。"},
            {"role": "assistant", "content": "该批食醋不符合 GB 2719-2018，判定不合格。"},
        ]
        vinegar_state = {
            "food": ["食醋"],
            "verdict": "不合格（不符合食品安全国家标准）",
            "standards": ["GB 2719-2018"],
            "topic_anchor_message_id": 201,
        }
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        conn.execute.return_value.fetchall.return_value = []
        sw_plan = plan_query("酱油氨基酸态氮国标是多少？", vinegar_hist, vinegar_state)
        self.assertEqual(sw_plan["intent"], "topic_switch")
        sw_ctx = extract_session_context("酱油氨基酸态氮国标是多少？", vinegar_hist, vinegar_state, sw_plan)
        self.assertFalse(sw_ctx["noncompliance"])
        self.assertEqual(sw_ctx["prior_standards"], [])
        self.assertEqual(sw_ctx["subjects"], ["酱油"])

        retrieve(conn, "酱油氨基酸态氮国标是多少？", vinegar_hist, date(2026, 12, 21), False, context_state=vinegar_state, plan=sw_plan)
        vector_input = mocked_vectors.call_args.args[0][0]
        self.assertIn("酱油", vector_input)
        self.assertNotIn("食醋", vector_input)
        self.assertNotIn("菌落总数", vector_input)

        # Updating context_state after topic_switch clears old vinegar fields & resets anchor
        new_state = update_context_state(
            vinegar_state,
            "酱油氨基酸态氮国标是多少？",
            "按 GB 2717-2018，酱油氨基酸态氮应 ≥ 0.4 g/100mL [1]。",
            [{"standard_no": "GB 2717-2018", "authority_level": "标准"}],
            plan=sw_plan,
            topic_anchor_message_id=225,
        )
        self.assertEqual(new_state["food"], ["酱油"])
        self.assertNotIn("verdict", new_state)
        self.assertEqual(new_state["standards"], ["GB 2717-2018"])
        self.assertEqual(new_state["topic_anchor_message_id"], 225)
        self.assertEqual(new_state["turn_count"], 1)

    @patch("app.search.vectors", return_value=[[0.0]])
    def test_colloquial_preservative_query_injects_formal_terms_into_retrieval(self, mocked_vectors):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (1,)
        conn.execute.return_value.fetchall.return_value = []
        retrieve(conn, "酱油里的防腐剂怎么规定？", [], date(2026, 12, 21), False)
        search_words = conn.execute.call_args_list[1].args[1][0]
        vector_input = mocked_vectors.call_args.args[0][0]
        self.assertIn("苯甲酸", search_words)
        self.assertIn("山梨酸", search_words)
        self.assertIn("苯甲酸及其钠盐", vector_input)
        self.assertIn("山梨酸及其钾盐", vector_input)

    def test_catalog_inventory_queries_documents_directly_and_excludes_literature(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [
            {
                "id": "d1", "title": "GB 2717-2018 食品安全国家标准 酱油", "standard_no": "GB 2717-2018",
                "version_label": "2018", "scope_text": "适用于酱油", "status": "现行有效",
                "publish_date": date(2018, 6, 21), "effective_date": date(2019, 12, 21), "withdrawn_date": None,
                "file_uri": "https://down.foodmate.net/1", "authority_level": "标准", "category": "国家标准",
                "filename": "seed.csv", "source_id": "s1", "source_type": "foodmate",
                "issuer": "国家卫健委", "document_kind": "国家标准", "data_issue": None,
                "category_group": "国家标准",
            },
            {
                "id": "d2", "title": "DBS14/ 008-2024 食品安全地方标准 山西陈醋", "standard_no": "DBS14/ 008-2024",
                "version_label": "2024", "scope_text": "适用于山西陈醋", "status": "现行有效",
                "publish_date": date(2024, 9, 29), "effective_date": date(2025, 3, 29), "withdrawn_date": None,
                "file_uri": "https://down.foodmate.net/2", "authority_level": "标准", "category": "地方标准",
                "filename": "seed.csv", "source_id": "s1", "source_type": "foodmate",
                "issuer": "山西省卫健委", "document_kind": "地方标准", "data_issue": None,
                "category_group": "地方标准",
            },
        ]
        inv = retrieve_catalog_inventory(conn, "我国的食品的标准有哪些？", date(2026, 12, 21))
        sql = conn.execute.call_args.args[0]
        self.assertIn("文献资料", sql)
        self.assertIn("参考信息（非规范文件）", sql)
        self.assertEqual(inv["total"], 2)
        self.assertEqual(inv["by_status"]["现行有效"], 2)

        answer = format_catalog_inventory_answer(inv, date(2026, 12, 21), "default")
        self.assertIn("GB 2717-2018", answer)
        self.assertIn("DBS14/ 008-2024", answer)
        self.assertIn("知识目录", answer)
        self.assertIn("[1]", answer)
        self.assertIn("[2]", answer)

    def test_web_fallback_whitelist_filtering_degradation_and_kb_gap_logging(self):
        # 1) Whitelist filtering & bracket-citation stripping on HTTP 200
        list_html = (
            '<html><body>'
            '<a href="https://down.foodmate.net/standard/sort/3/151263.html">GB 2760-2024 食品安全国家标准 食品添加剂使用标准</a>'
            '<a href="https://evil.example.com/standard/sort/3/999.html">Fake Standard</a>'
            '</body></html>'
        ).encode("gb18030")
        detail_html = (
            '<html><head><meta name="description" content="本标准规定了食品添加剂的使用原则及最大使用量。"></head>'
            '<body>实施日期<td>2025-02-08</td></body></html>'
        ).encode("gb18030")

        def fake_get(url, follow_redirects=False):
            resp = MagicMock()
            resp.headers = {}
            if "151263.html" in url:
                resp.status_code = 200
                resp.content = detail_html
                resp.text = detail_html.decode("gb18030")
            elif "down.foodmate.net" in url:
                resp.status_code = 200
                resp.content = list_html
                resp.text = list_html.decode("gb18030")
            else:
                resp.status_code = 200
                resp.content = b"<html></html>"
                resp.text = "<html></html>"
            return resp

        with patch("app.web_fallback.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.get.side_effect = fake_get
            res_ok = run_web_fallback(
                "XX公司生产的蚝油（批号202601）苯甲酸限量按 GB 2760-2024 是多少？",
                allowed_domains=["foodmate.net", "samr.gov.cn"],
                model_cfg=None,
            )
        self.assertEqual(res_ok["status"], "ok")
        self.assertEqual(res_ok["disclaimer"], WEB_FALLBACK_DISCLAIMER)
        self.assertNotIn("XX", res_ok["sanitized_query"])
        self.assertNotIn("202601", res_ok["sanitized_query"])
        self.assertEqual(len(res_ok["sources"]), 1)
        self.assertEqual(res_ok["sources"][0]["domain"], "down.foodmate.net")
        self.assertNotIn("[1]", res_ok["summary"])

        # 2) CAPTCHA / 403 -> zero bypass, graceful degradation
        def fake_blocked_get(url, follow_redirects=False):
            resp = MagicMock()
            resp.headers = {}
            resp.status_code = 403
            resp.content = b"Access Denied - Please complete CAPTCHA"
            resp.text = "Access Denied - Please complete CAPTCHA"
            return resp

        with patch("app.web_fallback.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.get.side_effect = fake_blocked_get
            res_deg = run_web_fallback(
                "XX公司生产的蚝油（批号202601）苯甲酸限量按 GB 2760-2024 是多少？",
                allowed_domains=["foodmate.net", "samr.gov.cn"],
                model_cfg=None,
            )
        self.assertEqual(res_deg["status"], "degraded")
        self.assertEqual(res_deg["sources"], [])
        self.assertIn("待补书单", res_deg["summary"])
        self.assertTrue(res_deg["blocked_reasons"])

        # 3) execute_chat_web_fallback persists web_fallback & marks kb_gap_log.web_fallback_used = True
        sid = uuid4()
        conn = MagicMock()
        conn.__enter__.return_value = conn
        conn.execute.return_value.fetchone.side_effect = [
            {"id": sid, "context_state": {"food": ["蚝油"]}},
            {"id": 42, "role": "assistant", "content": NO_STANDARD_EVIDENCE},
            {"id": 41, "content": "XX公司生产的蚝油（批号202601）苯甲酸限量按 GB 2760-2024 是多少？"},
        ]
        with patch("app.main.db", return_value=conn), \
             patch("app.main.run_web_fallback", return_value=res_ok), \
             patch("app.main.record_kb_gap", return_value={"id": 9, "web_fallback_used": True}) as mocked_gap:
            out = execute_chat_web_fallback(sid, 42, None)
        self.assertEqual(out["message_id"], 42)
        self.assertEqual(out["gap_id"], 9)
        self.assertNotIn("XX", out["sanitized_query"])
        mocked_gap.assert_called_once()
        self.assertTrue(mocked_gap.call_args.kwargs["web_fallback_used"])
        self.assertEqual(mocked_gap.call_args.kwargs["standard_no"], "GB 2760-2024")
        self.assertEqual(mocked_gap.call_args.kwargs["product_topic"], "蚝油")

        # 4) should_offer_web_fallback trigger boundary
        self.assertTrue(should_offer_web_fallback("GB 2760-2024 蚝油苯甲酸限量是多少？", NO_STANDARD_EVIDENCE, [], True))
        self.assertFalse(
            should_offer_web_fallback(
                "我们这款酱油氨基酸态氮测出来是 0.58 g/100mL，按质量通则算合格吗？",
                "高盐稀态二级要求 ≥ 0.55，低盐固态二级要求 ≥ 0.60，请补充确认发酵工艺类别与质量等级 [1]。",
                [{"id": "c1", "authority_level": "标准", "standard_no": "GB/T 18186-2025"}],
                True,
            )
        )
        # Complete hierarchical overview noting an empty sub-tier must NOT be misclassified as a KB gap
        self.assertFalse(
            should_offer_web_fallback(
                "酱油生产要遵守哪些规定？",
                "一、法律 [1]；二、规章 [2]；三、国家标准 [3]，行业标准本次未检索到现行文件。",
                [{"id": "c1", "authority_level": "法律"}],
                True,
                {"intent": "hierarchical_overview"},
            )
        )
        # Complete penalty answer citing Food Safety Law must NOT be misclassified as a KB gap
        self.assertFalse(
            should_offer_web_fallback(
                "那货值金额 2 万元的话依法怎么处罚？",
                "依据《食品安全法》第一百二十四条没收并处十倍以上二十倍以下罚款 [1]。",
                [{"id": "c1", "authority_level": "法律"}],
                True,
                {"intent": "follow_up"},
            )
        )
        sample, std, topic = build_gap_payload("XX公司生产的蚝油（批号202601）苯甲酸限量按 GB 2760-2024 是多少？")
        self.assertNotIn("XX", sample)
        self.assertNotIn("202601", sample)
        self.assertEqual(std, "GB 2760-2024")
        self.assertEqual(topic, "蚝油")

    def test_case_lookup_distinguishes_from_statutory_penalty_and_supports_alert_lookup_and_auto_fallback(self):
        from app.search import is_case_lookup_question, is_penalty_question, requires_standard_evidence
        from app.warning import fetch_recent_warning_alerts
        from app.web_fallback import auto_web_fallback

        # 1) Distinguish real-world penalty/inspection case queries from statutory penalty rule queries
        for case_q in (
            "最近有没有被处罚的案例",
            "近期酱油有没有抽检不合格通报？",
            "最近有没有调味品违法处罚案例？",
        ):
            self.assertTrue(is_case_lookup_question(case_q), case_q)
            self.assertFalse(requires_standard_evidence(case_q), case_q)

        for rule_q in (
            "那货值金额 2 万元的话依法怎么处罚？",
            "违法生产经营不符合食品安全标准的食品怎么处罚？",
            "抽检了一批食醋，菌落总数超标不合格，怎么处罚？",
        ):
            self.assertFalse(is_case_lookup_question(rule_q), rule_q)
            self.assertTrue(is_penalty_question(rule_q), rule_q)

        # 2) should_offer_web_fallback offers fallback on case lookup when no exact local warning alert exists,
        #    even when Food Safety Law clauses are present in local citations
        law_citations = [{"id": "c1", "authority_level": "法律", "title": "中华人民共和国食品安全法"}]
        self.assertTrue(
            should_offer_web_fallback(
                "最近有没有被处罚的案例",
                "本地标准知识库主要收录现行法规与标准，暂未收录具体企业酱油处罚案例，可参考《食品安全法》第一百二十四条 [1]。",
                law_citations,
                False,
                {"intent": "follow_up", "active_food": ["酱油"]},
                local_warning_alerts={"available": True, "exact_matches": [], "related_matches": [{"id": 23}]},
            )
        )
        # Statutory penalty rule query still suppresses web fallback when Food Safety Law is cited
        self.assertFalse(
            should_offer_web_fallback(
                "那货值金额 2 万元的话依法怎么处罚？",
                "依据《食品安全法》第一百二十四条没收并处罚款 [1]。",
                law_citations,
                True,
                {"intent": "follow_up", "active_food": ["酱油"]},
            )
        )

        # 3) sanitize_web_query preserves safe case keywords + inherited food without sensitive data
        sq = sanitize_web_query("XX公司最近有没有被处罚的案例？", {"food": ["酱油"]})
        self.assertIn("酱油", sq["sanitized_query"])
        self.assertIn("处罚", sq["sanitized_query"])
        self.assertIn("案例", sq["sanitized_query"])
        self.assertNotIn("XX", sq["sanitized_query"])

        # 4) Reverse-query warning alerts prioritizes exact food match and falls back to related seasoning cases
        mock_alerts = {
            "items": [
                {
                    "id": 23, "title": "甘肃省市场监管局发布2026年网络餐饮食品安全典型案例",
                    "published_at": "2026-12-21T02:00:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "黑胡椒酱、蜂蜜芥末酱", "region": "庆阳市环县", "company": "",
                        "factor": "超过保质期", "impact": "已被没收并处罚", "evidence": "黑胡椒酱超过保质期",
                        "summary": "网络餐饮典型案例", "seasoning": True,
                    },
                },
                {
                    "id": 1, "title": "俄罗斯通报我国出口辣椒不合格",
                    "published_at": "2026-12-21T01:28:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "辣椒", "region": "中国", "company": "",
                        "factor": "番茄褐色皱果病毒", "impact": "重约68公斤出口辣椒不合格", "evidence": "出口辣椒检出病毒",
                        "summary": "周报通报", "seasoning": False,
                    },
                },
                {
                    "id": 9, "title": "德国通报韩国出口干海藻碘含量过高",
                    "published_at": "2026-12-21T01:28:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "干海藻", "region": "韩国", "company": "",
                        "factor": "碘含量过高", "impact": "未向其他成员国分销", "evidence": "干海藻碘含量高",
                        "summary": "RASFF 通报", "seasoning": False,
                    },
                },
            ]
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_alerts
        with patch.dict(os.environ, {"WARNING_INTEGRATION_SECRET": "k" * 40}), \
             patch("app.warning.httpx.Client") as mocked_warn_client:
            mocked_warn_client.return_value.__enter__.return_value.get.return_value = mock_resp
            soy_lookup = fetch_recent_warning_alerts("11111111-1111-1111-1111-111111111111", "user", ["酱油"], question="最近有没有被处罚的案例")
            self.assertTrue(soy_lookup["available"])
            self.assertEqual(soy_lookup["exact_matches"], [])
            # Domestic seasoning penalty case (#23) is ranked first; non-seasoning overseas alert (#9) is excluded
            self.assertEqual(soy_lookup["related_matches"][0]["id"], 23)
            self.assertNotIn(9, [x["id"] for x in soy_lookup["related_matches"]])

            chili_lookup = fetch_recent_warning_alerts("11111111-1111-1111-1111-111111111111", "user", ["辣椒"], question="最近辣椒有通报吗")
            self.assertEqual([x["id"] for x in chili_lookup["exact_matches"]], [1])

        # 5) run_web_fallback in case mode enforces subject hard-filtering on news.foodmate.net & cfsn.cn
        fm_news_html = (
            '<html><head><title>调味品行业_食品资讯</title>'
            '<script>window.ic = module.init({ /* 您可以在阿里云验证码控制台找到 appkey */ appkey: "DEMO" });</script>'
            '</head><body>'
            '<a href="https://news.foodmate.net/2026/12/759711.html">四川曝光6起食品违法处罚典型案例（含酱油标签违规）</a>'
            '<a href="https://news.foodmate.net/2026/12/759712.html">无门店、借厨房，四川曝光6起幽灵外卖典型案例</a>'
            '<a href="https://evil.example.com/2026/12/999999.html">站外钓鱼酱油处罚案例</a>'
            '</body></html>'
        ).encode("utf-8")
        cfsn_html = (
            '<html><body>'
            '<a href="/news/detail/2430/385368.html">'
            '<h3>甘肃亚盛农业销售限制使用农药毒死蜱被处罚</h3>'
            '<p>监管部门查处农药经营违法典型案例。</p>'
            '</a>'
            '<a href="/news/detail/2430/385369.html">'
            '<h3>川渝联合曝光10起网络交易（直播带货）违法案件</h3>'
            '<p>2026年选取一批直播带货处罚案例予以公布。</p>'
            '</a>'
            '<a href="/news/detail/2430/385370.html">'
            '<h3>山东省市场监管局公布食品安全专项整治典型案例</h3>'
            '<p>2026年选取一批处罚案例予以公布。</p>'
            '</a>'
            '</body></html>'
        ).encode("utf-8")
        choujian_list_html = (
            '<html><body><table>'
            '<tr><td>调味品--&gt;酱油</td><td>云鹤牌土家硒酱油(酿造酱油)</td>'
            '<td>石首市天宏商贸有限公司</td><td>湖北市场监管局</td><td>不合格</td><td>2025-09-16</td>'
            '<td><a href="/choujian/gncj_show.php?id=17211610">查看</a></td></tr>'
            '<tr><td>调味品--&gt;食醋</td><td>山西风味酿造食醋</td>'
            '<td>某干菜店</td><td>贵州市场监管局</td><td>不合格</td><td>2025-09-17</td>'
            '<td><a href="/choujian/gncj_show.php?id=17123433">查看</a></td></tr>'
            '</table></body></html>'
        ).encode("utf-8")
        choujian_detail_html = (
            '<html><body><table>'
            '<tr><td>通报文号</td><td>2025年第10期</td></tr>'
            '<tr><td>生产企业名称</td><td>建始县九月青衣业发展有限责任公司</td></tr>'
            '<tr><td>不合格原因</td><td>氨基酸态氮<td>全氮(以氮计)</td></tr>'
            '<tr><td>检测结果</td><td>0.30g/100mL<td>0.555g/100mL</td></tr>'
            '<tr><td>标准/法规限值</td><td>≥0.55g/100mL<td>≥1.00g/100mL</td></tr>'
            '<tr><td>措施</td><td>湖北省市场监管局已责成属地依法启动核查处置。</td></tr>'
            '</table></body></html>'
        ).encode("utf-8")

        requested_urls = []

        def fake_case_get(url, follow_redirects=False):
            requested_urls.append(url)
            resp = MagicMock()
            resp.headers = {"content-type": "text/html; charset=utf-8"}
            resp.status_code = 200
            if "gncj_show.php" in url:
                resp.content = choujian_detail_html
                resp.text = choujian_detail_html.decode("utf-8")
            elif "db.foodmate.net/choujian/" in url:
                resp.content = choujian_list_html
                resp.text = choujian_list_html.decode("utf-8")
            elif "cfsn.cn" in url:
                resp.content = cfsn_html
                resp.text = cfsn_html.decode("utf-8")
            elif "759711.html" in url:
                detail = '<html><head><meta name="description" content="四川市场监管部门公布6起食品违法处罚典型案例（含酱油标签违规）详情。"></head></html>'.encode("utf-8")
                resp.content = detail
                resp.text = detail.decode("utf-8")
            else:
                resp.content = fm_news_html
                resp.text = fm_news_html.decode("utf-8")
            return resp

        with patch("app.web_fallback.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.get.side_effect = fake_case_get
            case_res = run_web_fallback(
                "最近有没有被处罚的案例？",
                context_state={"food": ["酱油"]},
                allowed_domains=["foodmate.net", "cfsn.cn"],
                model_cfg=None,
            )
        self.assertEqual(case_res["status"], "ok")
        self.assertEqual(case_res["mode"], "case")
        self.assertEqual(case_res["disclaimer"], WEB_FALLBACK_DISCLAIMER)
        # Only soy-sauce-relevant entries survive; pesticide / livestream / ghost-takeout / vinegar entries are dropped
        self.assertEqual(len(case_res["sources"]), 2)
        domains_hit = {s["domain"] for s in case_res["sources"]}
        self.assertEqual(domains_hit, {"news.foodmate.net", "db.foodmate.net"})
        for src in case_res["sources"]:
            combined = src["title"] + " " + src["snippet"]
            self.assertIn("酱油", combined)
            for forbidden in ("毒死蜱", "直播带货", "幽灵外卖", "食醋"):
                self.assertNotIn(forbidden, combined)
        cj_src = next(s for s in case_res["sources"] if s["domain"] == "db.foodmate.net")
        self.assertTrue(any("db.foodmate.net/choujian/" in u and "catidname=1805" in u for u in requested_urls))
        self.assertIn("2025年第10期", cj_src["title"])
        self.assertIn("氨基酸态氮（检出 0.30g/100mL，标准 ≥0.55g/100mL）", cj_src["snippet"])
        self.assertIn("全氮(以氮计)（检出 0.555g/100mL，标准 ≥1.00g/100mL）", cj_src["snippet"])
        self.assertNotIn("[1]", case_res["summary"])

        # General food-safety case query (no specific food) still surfaces clean CFSN cases with split title/excerpt
        with patch("app.web_fallback.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.get.side_effect = fake_case_get
            general_res = run_web_fallback(
                "最近有没有食品安全处罚案例？",
                context_state=None,
                allowed_domains=["cfsn.cn"],
                model_cfg=None,
            )
        self.assertEqual(general_res["status"], "ok")
        cfsn_sources = [s for s in general_res["sources"] if s["domain"] == "www.cfsn.cn"]
        self.assertEqual(len(cfsn_sources), 3)
        sd_case = next(s for s in cfsn_sources if "山东省" in s["title"])
        self.assertEqual(sd_case["title"], "山东省市场监管局公布食品安全专项整治典型案例")
        self.assertEqual(sd_case["snippet"], "2026年选取一批处罚案例予以公布。")

        # 6) AUTO_WEB_FALLBACK toggle respects ALLOW_WEB_FALLBACK master switch
        with patch.dict(os.environ, {"ALLOW_WEB_FALLBACK": "true", "AUTO_WEB_FALLBACK": "false"}):
            self.assertFalse(auto_web_fallback())
        with patch.dict(os.environ, {"ALLOW_WEB_FALLBACK": "true", "AUTO_WEB_FALLBACK": "true"}):
            self.assertTrue(auto_web_fallback())
        with patch.dict(os.environ, {"ALLOW_WEB_FALLBACK": "false", "AUTO_WEB_FALLBACK": "true"}):
            self.assertFalse(auto_web_fallback())

    def test_v2_issue_10_and_11_block_detection_subject_filter_warning_isolation_and_no_fake_premise(self):
        from app.main import EVIDENCE_RULE
        from app.warning import fetch_recent_warning_alerts
        from app.web_fallback import _detect_block_reason

        # 1) _detect_block_reason ignores JS/CSS comments (news.foodmate.net false positive) yet catches real blocks
        normal_with_script_captcha = (
            '<!doctype html><html><head><title>调味品行业_食品资讯中心</title>'
            '<style>/* cloudflare waf placeholder */</style>'
            '<script>window.ic = module.init({ /* 您可以在阿里云验证码控制台找到 appkey */ appkey: "X" });</script>'
            '<!-- 请先登录 -->'
            '</head><body><h1>调味品行业资讯</h1><p>市场监管部门发布最新食品安全抽检通告。</p></body></html>'
        )
        self.assertIsNone(_detect_block_reason(200, normal_with_script_captcha))
        self.assertIsNotNone(_detect_block_reason(200, "<html><head><title>安全验证</title></head><body>请输入验证码继续访问</body></html>"))
        self.assertIsNotNone(_detect_block_reason(200, "Access Denied - Please complete CAPTCHA"))
        self.assertIsNotNone(_detect_block_reason(403, "<html><body>OK</body></html>"))

        # 2) Specific food with zero relevant external hits degrades honestly instead of padding unrelated articles
        unrelated_only_html = (
            '<html><body>'
            '<a href="/news/detail/2430/385368.html"><h3>甘肃亚盛农业销售限制使用农药毒死蜱被处罚</h3><p>农药经营违法案例。</p></a>'
            '<a href="/news/detail/2430/385369.html"><h3>川渝联合曝光10起网络交易（直播带货）违法案件</h3><p>直播带货虚假宣传处罚案例。</p></a>'
            '<a href="https://news.foodmate.net/2026/12/759711.html">四川曝光6起幽灵外卖典型案例</a>'
            '</body></html>'
        ).encode("utf-8")

        def fake_unrelated_get(url, follow_redirects=False):
            resp = MagicMock()
            resp.headers = {"content-type": "text/html; charset=utf-8"}
            resp.status_code = 200
            resp.content = unrelated_only_html
            resp.text = unrelated_only_html.decode("utf-8")
            return resp

        with patch("app.web_fallback.httpx.Client") as mocked_client:
            mocked_client.return_value.__enter__.return_value.get.side_effect = fake_unrelated_get
            empty_res = run_web_fallback(
                "最近有没有被处罚的案例？",
                context_state={"food": ["酱油"]},
                allowed_domains=["foodmate.net", "cfsn.cn"],
                model_cfg=None,
            )
        self.assertEqual(empty_res["status"], "degraded")
        self.assertEqual(empty_res["sources"], [])
        self.assertIn("酱油", empty_res["summary"])
        self.assertIn("国家企业信用信息公示系统", empty_res["summary"])
        self.assertIn("待补书单", empty_res["summary"])

        # 3) Local warning reverse-query excludes non-seasoning foods (煎炸用油 / 盐渍贡菜) even when sharing roundup summary
        roundup_summary = (
            "甘肃省市场监管部门公布网络餐饮食品安全典型案例，其中黑胡椒酱、蜂蜜芥末酱超过保质期被处罚；"
            "甘州区某小吃店煎炸用油酸价不合格被处罚。"
        )
        jp_summary = "日本通报我国出口花生酱检出黄曲霉毒素、麻辣烫汤底微生物阳性、盐渍贡菜山梨酸钾超标。"
        mock_alerts = {
            "items": [
                {
                    "id": 24, "title": "甘肃省市场监管局发布2026年网络餐饮食品安全专项整治典型案例（第二批）",
                    "published_at": "2026-12-21T02:00:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "煎炸用油", "region": "张掖市甘州区", "company": "",
                        "factor": "极性组分、酸价超标", "impact": "煎炸用油酸败变质，已停用并销毁",
                        "evidence": "煎炸用油检验结论为不合格", "summary": roundup_summary, "seasoning": False,
                    },
                },
                {
                    "id": 23, "title": "甘肃省市场监管局发布2026年网络餐饮食品安全专项整治典型案例（第二批）",
                    "published_at": "2026-12-21T02:00:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "黑胡椒酱、蜂蜜芥末酱", "region": "庆阳市环县", "company": "",
                        "factor": "超过保质期", "impact": "超过保质期的调味酱料已被没收",
                        "evidence": "黑胡椒酱、蜂蜜芥末酱超过保质期", "summary": roundup_summary, "seasoning": True,
                    },
                },
                {
                    "id": 4, "title": "贵州省市场监管局关于16批次食品抽检不合格情况的通告（2026年第26期）",
                    "published_at": "2026-12-21T01:28:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "糍粑辣（调味品）", "region": "贵州省毕节市七星关区", "company": "",
                        "factor": "防腐剂混合使用比例之和超标", "impact": "防腐剂超标",
                        "evidence": "糍粑辣抽检不合格", "summary": "贵州省抽检通告", "seasoning": True,
                    },
                },
                {
                    "id": 14, "title": "日本通报我国出口冷冻蓝莓和盐渍贡菜等产品不合格",
                    "published_at": "2026-12-21T01:40:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "盐渍贡菜", "region": "", "company": "",
                        "factor": "山梨酸钾对象外使用", "impact": "盐渍贡菜不合格",
                        "evidence": "盐渍贡菜检出山梨酸钾", "summary": jp_summary, "seasoning": False,
                    },
                },
                {
                    "id": 10, "title": "日本通报我国出口冷冻蓝莓和盐渍贡菜等产品不合格",
                    "published_at": "2026-12-21T01:40:00Z", "alert_tier": "formal", "withdrawn": 0,
                    "payload": {
                        "food": "花生酱", "region": "", "company": "",
                        "factor": "黄曲霉毒素", "impact": "花生酱黄曲霉毒素超标",
                        "evidence": "花生酱检出黄曲霉毒素", "summary": jp_summary, "seasoning": True,
                    },
                },
            ]
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_alerts
        with patch.dict(os.environ, {"WARNING_INTEGRATION_SECRET": "k" * 40}), \
             patch("app.warning.httpx.Client") as mocked_warn_client:
            mocked_warn_client.return_value.__enter__.return_value.get.return_value = mock_resp
            soy_lookup = fetch_recent_warning_alerts("11111111-1111-1111-1111-111111111111", "user", ["酱油"], question="最近有没有被处罚的案例")
            self.assertEqual(soy_lookup["exact_matches"], [])
            rel_ids = [x["id"] for x in soy_lookup["related_matches"]]
            self.assertLessEqual(len(rel_ids), 2)
            self.assertEqual(rel_ids, [23, 4])
            self.assertNotIn(24, rel_ids)
            self.assertNotIn(14, rel_ids)

            # Roundup summary containing "花生酱" must NOT cause 盐渍贡菜 (#14) to exact-match 花生酱
            pb_lookup = fetch_recent_warning_alerts("11111111-1111-1111-1111-111111111111", "user", ["花生酱"], question="花生酱最近有通报吗")
            self.assertEqual([x["id"] for x in pb_lookup["exact_matches"]], [10])

        # 4) Generic standard Q&A + case-lookup follow-up must NOT fabricate noncompliance in session context or verdict
        std_history = [
            {"role": "user", "content": "酱油的标准是什么"},
            {"role": "assistant", "content": "酱油需执行 GB 2717-2018，若氨基酸态氮低于 0.4 g/100mL 则不符合食品安全国家标准。"},
        ]
        std_state = update_context_state(
            {},
            "酱油的标准是什么",
            std_history[1]["content"],
            [{"standard_no": "GB 2717-2018", "authority_level": "标准"}],
            topic_anchor_message_id=1,
        )
        self.assertNotIn("verdict", std_state)
        case_plan = plan_query("最近有没有被处罚的案例", std_history, std_state)
        case_ctx = extract_session_context("最近有没有被处罚的案例", std_history, std_state, case_plan)
        self.assertFalse(case_ctx["noncompliance"])
        self.assertEqual(case_ctx["subjects"], ["酱油"])

        # Asking about "抽检不合格案例" must not poison verdict with user noncompliance
        after_case_state = update_context_state(
            std_state,
            "最近有没有抽检不合格的案例？",
            "站内预警近期暂未收录酱油的个案通报；若酱油被检出不符合食品安全国家标准，通常适用《食品安全法》第一百二十四条。",
            [],
            plan=case_plan,
        )
        self.assertNotIn("verdict", after_case_state)

        # Modular intent-scoped prompt composition eliminates Pink Elephant self-defense & unsolicited lectures
        from app.main import SYSTEM, build_qa_system_prompt
        from app.search import is_case_lookup_question, wants_statutory_penalty_rules
        from app.web_fallback import summarize_web_sources_meta

        # 5) Broad colloquial case-lookup phrasings work generically without breaking statutory penalty queries
        for varied_case_q in (
            "最近有没有被处罚的案例",
            "市面上食醋最近有没有翻车或者抽检不合格的？",
            "酱油厂家最近有出过事的吗？",
            "有没有哪些蚝油品牌上过黑榜或被点名？",
            "最近酱油有没有被罚过的例子？",
            "查查国内酱油抽检记录",
        ):
            self.assertTrue(is_case_lookup_question(varied_case_q), varied_case_q)
            self.assertFalse(wants_statutory_penalty_rules(varied_case_q), varied_case_q)

        # Hybrid case + statutory rule query sets both flags
        hybrid_q = "酱油最近有没有被罚的案例？一般不合格怎么罚？"
        self.assertTrue(is_case_lookup_question(hybrid_q))
        self.assertTrue(wants_statutory_penalty_rules(hybrid_q))

        # Pure statutory penalty queries remain non-case-lookup
        for pure_rule_q in (
            "那货值金额 2 万元的话依法怎么处罚？",
            "抽检了一批食醋，菌落总数超标不合格，怎么处罚？",
            "违法生产经营不符合食品安全标准的食品罚款多少？",
        ):
            self.assertFalse(is_case_lookup_question(pure_rule_q), pure_rule_q)
            self.assertTrue(wants_statutory_penalty_rules(pure_rule_q), pure_rule_q)

        # 6) Intent-scoped prompt builder omits violation/compliance/date/hierarchy modules when irrelevant
        case_with_ext_prompt = build_qa_system_prompt(
            SYSTEM,
            case_lookup=True,
            wants_rule=False,
            has_reported_violation=False,
            is_overview=False,
            needs_compliance_judgment=False,
            needs_date_check=False,
            has_literature=False,
            external_case_has_results=True,
        )
        self.assertIn("2～3 句简洁自然", case_with_ext_prompt)
        self.assertNotIn("具体违规处罚计算", case_with_ext_prompt)
        self.assertNotIn("合规与指标判定", case_with_ext_prompt)
        self.assertNotIn("时效核验", case_with_ext_prompt)
        self.assertNotIn("层级结构", case_with_ext_prompt)
        self.assertNotIn("严禁虚构“已判定不符合", case_with_ext_prompt)  # zero Pink Elephant negative prompt

        violation_prompt = build_qa_system_prompt(
            SYSTEM,
            case_lookup=False,
            has_reported_violation=True,
            needs_compliance_judgment=True,
        )
        self.assertIn("具体违规处罚计算", violation_prompt)
        self.assertIn("合规与指标判定", violation_prompt)

        # 7) Web fallback sources_meta extracts accurate period_hint & inspection-only record_kind, and summary avoids verbatim duplication
        from app.web_fallback import _build_deterministic_summary

        sample_sources = [
            {"title": "湖北市场监管局 2025年第10期：酱油 抽检不合格（2025-09-16）", "domain": "db.foodmate.net", "snippet": "通报时间：2025-09-16；标称生产企业：建始县九月青衣业发展有限责任公司；不合格项目：氨基酸态氮"},
            {"title": "四川市场监管局 2025年13号：红烧酱油 抽检不合格（2025-08-22）", "domain": "db.foodmate.net", "snippet": "通报时间：2025-08-22；标称生产企业：四川某厂；不合格项目：菌落总数"},
        ]
        meta = summarize_web_sources_meta(sample_sources)
        self.assertEqual(meta["period_hint"], "2025年8月～9月")
        self.assertTrue(meta["is_inspection_only"])
        self.assertEqual(meta["record_kind"], "市场监管部门抽检不合格通报")
        # Deterministic summary is a concise cross-item synthesis, not a verbatim copy of per-row snippets
        det_summary = _build_deterministic_summary("酱油 处罚 案例", sample_sources, case_mode=True)
        self.assertIn("2025年8月～9月", det_summary)
        self.assertIn("2 条", det_summary)
        self.assertNotIn("建始县九月青衣业发展有限责任公司", det_summary)
        self.assertNotIn("[1]", det_summary)


if __name__ == "__main__":
    unittest.main()
