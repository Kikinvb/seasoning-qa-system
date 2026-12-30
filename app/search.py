import json
import logging
import os
import re
from itertools import zip_longest
from urllib.parse import urlsplit

import httpx

from .ingest import (CATEGORY_GROUP_SQL, CLAUSE, DOCUMENT_KIND_SQL, STANDARD,
                     keyword_text, standard_category_from_no, standard_key, vector_literal, vectors)

log = logging.getLogger(__name__)

IMPLEMENTATION_QUESTION = re.compile(
    r"(?:实施|生效|废止|失效)(?:日期|时间|状态|情况|了[吗么]?|[吗呢]|没有)|"
    r"(?:是否(?:已经?|仍|还|现行)?|有无|何时|几时|什么时候|哪[天日]|已经|开始|还|仍)(?:正式|现行)?(?:实施|生效|有效|废止|失效)|"
    r"(?:现行有效|效力(?:状态|如何|情况)?|有效[吗么呢])"
)
OTHER_STANDARD_QUESTIONS = re.compile(r"限量|最低|最高|指标|检验|检测|要求|适用|区别|替代|替换")
REGULATORY_QUESTION = re.compile(
    r"国家标准|国标|行业标准|行标|地方标准|地标|食品安全标准|强制性标准|哪[个条]标准|法定|法律|法规|规章|是否合规|按\S{0,30}标准|"
    r"处罚|怎么罚|如何罚|罚款|没收|法律责任|质量通则|"
    r"(?:最低|最高).{0,12}(?:限量|含量|指标|总酸)|(?:限量|含量|指标|总酸).{0,12}(?:最低|最高)"
)
STRICT_LIMIT_ONLY_QUESTION = re.compile(
    r"(?:最低|最高|最大|允许).{0,12}(?:限量|含量|残留)|(?:限量|含量|残留).{0,12}(?:最低|最高|最大)"
)
LITERATURE_OPEN_QUESTION = re.compile(
    r"文献|工艺|酿造|发酵|制曲|风味|技术(?:要求|资料|规范|要点|背景)?|风险|机理|原因|"
    r"效力层级|按层级|分层|梳理|体系|哪些.*(?:法律|法规|规章|标准)"
)
HIERARCHICAL_OVERVIEW_QUESTION = re.compile(
    r"效力层级|按.{0,6}层级|分层.{0,6}(?:梳理|说明|列出|组织)|法规.{0,6}标准.{0,6}体系|"
    r"(?:有哪些|哪些|涉及哪些).{0,20}(?:法律法规|法律|法规).{0,16}(?:规章|标准)"
)
NATURAL_HIERARCHICAL_QUESTION = re.compile(
    r"(?:生产|经营|做|办|开|加工|制造|监管|合规).{0,10}(?:要|需|需要|应当|必须|应该)?(?:遵守|满足|符合|执行|遵循|注意).{0,8}(?:哪些|什么).{0,10}(?:规定|要求|法规|标准|制度|规范|条例)|"
    r"(?:管|管理|监管|规范).{0,10}(?:要求|规定|法规|制度|规范).{0,4}(?:有哪些|有什么|是什么)|"
    r"(?:哪些|什么).{0,6}(?:规定|要求|规范|法规).{0,6}(?:管|约束|适用于).{0,10}(?:生产|经营|酱油|食醋|食盐|调味品|调味料)"
)
CATALOG_INVENTORY_QUESTION = re.compile(
    r"(?:我国|国内|中国|目前|现在|当前|系统|知识库|库里|库内|本库|已收录|已有).{0,12}"
    r"(?:食品|食品安全|调味品|调味料|酱油|食醋|食盐|食用盐|蚝油|料酒|味精|鸡精|豆瓣酱|香辛料)?(?:的)?"
    r"(?:国家|行业|地方|企业|强制性|推荐性)?(?:标准|国标|行标|地标|企标|法规|法律法规|规章|资料|文档)(?:都|主要|总共|一共)?(?:有哪些|有什么|清单|列表|目录|全览|盘点|汇总|一共多少|有多少)|"
    r"(?:目前|现在|当前|系统|知识库|库里|库内|本库).{0,8}(?:收录|入库|已有|存有|包含|有哪些).{0,14}"
    r"(?:标准|国家标准|国标|行业标准|地方标准|企业标准|法规|规章|资料|文档)|"
    r"^(?:我国|中国|国内)?(?:的)?(?:食品|食品安全|调味品|酱油|食醋|食盐|食用盐)?(?:的)?(?:国家|行业|地方|企业)?标准(?:都)?有哪些[？?]?$|"
    r"(?:列出|列举|盘点|汇总|查看).{0,12}(?:全部|所有|库内|库里|现行|已收录).{0,10}(?:标准|法规|规章|文档|资料)"
)
CATALOG_EXCLUDE_SIGNALS = re.compile(
    r"指标|限量|合格|达标|超标|处罚|罚款|没收|检验方法|怎么规定|如何规定|遵守|效力层级|按.{0,4}层级|分层|技术要求|生产经营|实测"
)
PENALTY_QUESTION = re.compile(
    r"处罚|怎么罚|如何罚|罚款|没收|吊销.{0,6}许可证|法律责任|违法.{0,10}(?:责任|后果|处理|处罚)|行政处罚|追责|赔偿"
)
STATUTORY_PENALTY_RULE_RE = re.compile(
    r"怎么罚|如何罚|怎么处罚|如何处罚|罚多少|罚款多少|处罚标准|处罚依据|适用哪[条个]|法律责任|货值|十倍|三倍|赔偿"
)
EXPLICIT_CASE_NOUN_RE = re.compile(
    r"案例|实例|案件|通报|通告|曝光|黑榜|上黑榜|抽检记录|抽检结果|不合格记录|翻车|出过?事|点名|爆雷|召回|例子|被罚过|被查处过|被通报过|被曝光过"
)
CASE_LOOKUP_QUESTION = re.compile(
    r"(?:处罚|违法|违规|抽检|不合格|监管|食安|食品安全|典型|执法|查处|召回|下架).{0,8}(?:案例|实例|案件|通报|通告|曝光|事件|记录|情况|结果|名单|黑榜)|"
    r"(?:典型案例|处罚案例|抽检通报|不合格通报|曝光案例|黑榜|上黑榜|抽检结果|抽检记录|不合格记录)|"
    r"(?:有没有|有无|有哪些|查查|看看|市面上|国内|全国).{0,14}(?:被处罚|被罚|处罚|抽检|不合格|召回|曝光|查处|点名|翻车|出过?事|爆雷|违规).{0,8}(?:案例|实例|案件|事件|通报|通告|新闻|记录|例子|吗|呢|的)?|"
    r"(?:最近|近期|今年|本月|上周|近来|市面上).{0,12}(?:被处罚|被罚|处罚|抽检|不合格|查处|曝光|召回|通报|违规|出过?事|翻车|上黑榜|点名|爆雷)"
)
INDICATOR_CHECK_QUESTION = re.compile(
    r"合格|达标|超标|符合|判定|判断|质量通则|等级|特级|一级|二级|三级|理化指标|食品安全指标|哪些.{0,6}指标|"
    r"\d+(?:\.\d+)?\s*(?:g/100\s*mL|g/100\s*g|mg/kg|μg/kg|ug/kg|CFU)"
    r"|(?:氨基酸态氮|总酸|全氮|可溶性无盐固形物|铵盐|氯化钾|氯化钠).{0,16}\d+(?:\.\d+)?",
    re.I,
)
BRACKETED_TERM = re.compile(r"([\u3400-\u9fff]{2})\s*[\[［]([a-zA-Z0-9]{1,4})[\]］]\s*([\u3400-\u9fff])")
DOTTED_CLAUSE = re.compile(r"第\s*(\d+(?:\s*\.\s*\d+)+)\s*条")
PROVINCE = re.compile(
    r"北京|天津|河北|山西|内蒙古|辽宁|吉林|黑龙江|上海|江苏|浙江|安徽|福建|"
    r"江西|山东|河南|湖北|湖南|广东|广西|海南|重庆|四川|贵州|云南|西藏|"
    r"陕西|甘肃|青海|宁夏|新疆"
)
PRODUCT_TOPIC = re.compile(
    r"香辣海带丝|海带丝|海带|肥牛卷|牛肉卷|羊肉卷|牛肉|羊肉|猪肉|鸡肉|鱼肉|豆腐|大米|牛奶|面包|糕点|"
    r"香辛料|火锅底料|低钠盐|茶卡盐|加碘盐|食用盐|食盐|熏醋|陈醋|甜醋|香醋|米醋|白醋|食醋|"
    r"酱油|蚝油|料酒|味精|鸡精|鸡粉|鸡汁|豆瓣酱|辣椒酱|甜面酱|黄豆酱|芝麻酱|花生酱|番茄酱|"
    r"腐乳|鱼露|虾油|花椒|八角|胡椒|孜然|桂皮|复合调味料|复合调味酱|调味料|调味粉|调味酱|调味油"
)
METRIC_TOPIC = re.compile(
    r"氨基酸态氮|可溶性无盐固形物|全氮|铵盐|总酸|不挥发酸|游离矿酸|冰乙酸|氯化钾|氯化钠|碘|"
    r"水分|总灰分|酸不溶性灰分|净含量|感官|菌落总数|大肠菌群|沙门氏菌|金黄色葡萄球菌|副溶血性弧菌|致病菌|"
    r"苯并\s*[\[［]a[\]］]\s*芘|苯并芘|黄曲霉毒素|脱氧雪腐镰刀菌烯醇|T-2毒素|铅|总砷|无机砷|镉|总汞|"
    r"谷氨酸钠|呈味核苷酸二钠|3-氯-1,2-丙二醇|三氯丙醇|乙二胺四乙酸铁钠|食品添加剂|防腐剂|"
    r"苯甲酸及其钠盐|苯甲酸钠|苯甲酸|山梨酸及其钾盐|山梨酸钾|山梨酸|脱氢乙酸钠|脱氢乙酸|"
    r"甜味剂|三氯蔗糖|安赛蜜|糖精钠|甜蜜素|阿斯巴甜|焦糖色|柠檬黄|日落黄|二氧化硫|"
    r"特丁基对苯二酚|TBHQ|黄原胶|农药残留|兽药残留|邻苯二甲酸酯|过氧化值|酸价",
    re.I,
)
COLLOQUIAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "防腐剂": ("苯甲酸及其钠盐", "山梨酸及其钾盐", "脱氢乙酸", "食品添加剂"),
    "提鲜剂": ("谷氨酸钠", "呈味核苷酸二钠", "氨基酸态氮", "增味剂"),
    "增鲜剂": ("谷氨酸钠", "呈味核苷酸二钠", "氨基酸态氮", "增味剂"),
    "鲜味剂": ("谷氨酸钠", "呈味核苷酸二钠", "氨基酸态氮", "增味剂"),
    "甜味剂": ("三氯蔗糖", "安赛蜜", "糖精钠", "甜蜜素"),
    "代糖": ("三氯蔗糖", "安赛蜜", "糖精钠", "甜味剂"),
    "重金属": ("铅", "总砷", "无机砷", "镉", "总汞"),
    "霉菌毒素": ("黄曲霉毒素", "脱氧雪腐镰刀菌烯醇", "T-2毒素", "真菌毒素"),
    "真菌毒素": ("黄曲霉毒素", "脱氧雪腐镰刀菌烯醇", "T-2毒素"),
    "微生物": ("菌落总数", "大肠菌群", "沙门氏菌", "致病菌"),
    "细菌": ("菌落总数", "大肠菌群", "沙门氏菌", "致病菌"),
    "致病菌": ("沙门氏菌", "金黄色葡萄球菌", "副溶血性弧菌"),
    "勾兑醋": ("冰乙酸", "游离矿酸", "配制食醋", "食醋"),
    "色素": ("焦糖色", "柠檬黄", "日落黄", "着色剂"),
    "着色剂": ("焦糖色", "柠檬黄", "日落黄"),
    "漂白剂": ("二氧化硫", "亚硫酸盐", "焦亚硫酸钠"),
    "抗氧化剂": ("特丁基对苯二酚", "TBHQ", "丁基羟基茴香醚"),
    "增稠剂": ("黄原胶", "羧甲基纤维素钠", "瓜尔胶"),
    "农残": ("农药残留", "最大残留限量"),
    "兽残": ("兽药残留", "最大残留限量"),
    "塑化剂": ("邻苯二甲酸酯", "DEHP", "DBP"),
    "氯丙醇": ("3-氯-1,2-丙二醇", "三氯丙醇", "3-MCPD"),
    "鲜度": ("氨基酸态氮", "全氮", "谷氨酸钠"),
    "鲜味": ("氨基酸态氮", "谷氨酸钠", "呈味核苷酸二钠"),
    "酸度": ("总酸", "不挥发酸", "游离矿酸"),
    "盐分": ("氯化钠", "钠", "食盐"),
    "咸度": ("氯化钠", "钠", "食盐"),
    "固形物": ("可溶性无盐固形物", "总固形物"),
    "酸败": ("过氧化值", "酸价"),
    "哈喇味": ("过氧化值", "酸价"),
    "标签": ("预包装食品标签", "配料表", "营养标签", "GB 7718"),
    "配料表": ("预包装食品标签", "复合配料", "食品添加剂", "GB 7718"),
    "保质期": ("保质期", "生产日期", "贮存条件"),
    "过期": ("超过保质期", "保质期", "生产日期"),
    "召回": ("食品召回", "不安全食品", "停止经营"),
    "下架": ("食品召回", "停止经营", "不安全食品"),
    "罚款": ("没收违法所得", "罚款", "货值金额", "法律责任"),
    "处罚": ("没收违法所得", "罚款", "货值金额", "法律责任"),
}
FOOD_FAMILY_MAP = {
    "熏醋": "食醋", "陈醋": "食醋", "甜醋": "食醋", "香醋": "食醋", "米醋": "食醋", "白醋": "食醋", "食醋": "食醋",
    "低钠盐": "食盐", "茶卡盐": "食盐", "加碘盐": "食盐", "食用盐": "食盐", "食盐": "食盐",
    "鸡精": "鸡精调味料", "鸡粉": "鸡精调味料", "鸡汁": "鸡精调味料",
}
INDEPENDENT_TOPIC_RE = re.compile(
    r"预包装食品标签|食品标签|营养标签|配料表|标签通则|GB\s*7718|GB\s*28050|"
    r"抽样检验管理办法|食品召回管理办法|委托生产|生产许可",
    re.I,
)
JUMP_FOLLOW_UP_RE = re.compile(
    r"(?:那|那么|如果|要是|假如|换成|改为)?.*?"
    r"(?:出口|进口|欧盟|美国|日本|韩国|港澳|海外|国外|境外|线上|网售|电商|散装|餐饮|儿童|有机|零添加|"
    r"特级|一级|二级|三级|低盐固态|高盐稀态|当时|那批|这批|该批|上述|刚才)"
    r".{0,16}(?:呢|吗|么|怎么|如何|要求|标准|限量|规定|合格|达标|行吗|可以吗|怎么办|咋办|适用)[？?]?$"
)
EXPORT_JUMP_RE = re.compile(r"出口|欧盟|美国|日本|韩国|港澳|海外|国外|境外|进口国")
PROCESS_GRADE_RE = re.compile(
    r"高盐稀态发酵酱油|高盐稀态|低盐固态发酵酱油|低盐固态|固稀发酵|固态发酵|液态发酵|"
    r"酿造酱油|酿造食醋|配制酱油|配制食醋|特级|一级|二级|三级"
)
PRODUCT_DATE_BEFORE_RE = re.compile(
    r"(?:(?<!截至)(?<!截止)(?<!查阅日期))"
    r"((?:19|20)\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?\s*"
    r"(?:生产|出厂|制造|灌装|抽检|检验|采样|购进|批次)"
)
PRODUCT_DATE_AFTER_RE = re.compile(
    r"(?:生产日期|出厂日期|抽检日期|检验日期|批次日期|生产于|出厂于|生产时间)[：:\s为是]*"
    r"((?:19|20)\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?"
)
GOODS_VALUE_RE = re.compile(
    r"(?:货值金额|货值|涉案金额|案值|销售额)[：:\s为是约达]*(\d+(?:\.\d+)?\s*(?:万?元|块))"
)
METRIC_MEASUREMENT_RE = re.compile(
    r"(氨基酸态氮|可溶性无盐固形物|全氮|铵盐|总酸|不挥发酸|游离矿酸|氯化钾|氯化钠|碘|"
    r"水分|总灰分|菌落总数|大肠菌群|沙门氏菌|铅|总砷|无机砷|镉|总汞|苯甲酸(?:及其钠盐)?|山梨酸(?:及其钾盐)?|"
    r"脱氢乙酸|谷氨酸钠|呈味核苷酸二钠|三氯丙醇|黄曲霉毒素|苯并\s*[\[［]a[\]］]\s*芘|苯并芘)"
    r"[^\n，。；！？]{0,12}?"
    r"(\d+(?:\.\d+)?\s*(?:g/100\s*mL|g/100\s*g|mg/kg|μg/kg|ug/kg|g/kg|CFU/mL|CFU/g|%|克/100毫升|克/100克|毫克/千克|微克/千克)?)",
    re.I,
)
PLANNER_LLM_TIMEOUT_SECONDS = 3.0
PLANNER_VALID_INTENTS = frozenset({
    "follow_up",
    "topic_switch",
    "hierarchical_overview",
    "catalog_inventory",
    "standard_lookup",
})
UNIT_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:g/100\s*mL|g/100\s*g|mg/kg|μg/kg|ug/kg|g/kg|CFU/mL|CFU/g|%|克/100毫升|克/100克|毫克/千克|微克/千克)",
    re.I,
)
NONCOMPLIANCE_SIGNAL = re.compile(
    r"不合格|不达标|不符合.{0,12}(?:食品安全|国家标准|标准|规定|要求)|超标|超过.{0,14}限量|低于.{0,14}(?:最低|要求|标准)|违法生产经营"
)
PROCESS_TOPIC = re.compile(r"出厂检验|必检|抽检|组批|留样|标签标识|审核机制|主体责任")
FOLLOW_UP = re.compile(
    r"^(?:那|那么|如果|要是|假如)[，、\s]*|"
    r"(?:上述|刚才|上一[轮问]|前[面文]|另外[一二两三几]项|[这那该][一二两三几批款种]?[项批款产品批次食品]*|抽检了一批产品|企业生产经营)"
)
CONTINUATION_INTENT = re.compile(
    r"合格|达标|超标|符合|违规|违法|处罚|怎么罚|如何罚|罚款|没收|法律责任|赔偿|实测|检测|抽检"
)
SAMPLING_FREQUENCY = re.compile(r"(?:多久|多长时间|几批).{0,6}抽(?:样|查|检|[一1]次)")
LEXICAL_STOPWORDS = frozenset({
    "的", "了", "吗", "呢", "吧", "啊", "是", "有", "在", "和", "与", "或", "及", "对", "把", "被", "于",
    "多少", "什么", "哪些", "怎样", "怎么", "如何", "请问", "一下", "是否", "能否", "可以", "应该", "应当",
    "这个", "那个", "这些", "那些", "我们", "你们", "他们", "这款", "这批", "该批", "要求", "规定",
})

SEARCH = f"""
WITH query AS (
    SELECT to_tsquery('simple', %s) AS words, %s::vector AS embedding
),
eligible AS MATERIALIZED (
    SELECT c.id, c.document_id, c.embedding, c.keywords, c.clause_no, d.standard_no, d.authority_level,
           (%s AND c.content ~ '(^|[\n\r])[[:blank:]]*1[[:blank:]　]*范围') AS scope_hit,
           (%s <> '' AND c.content ~ %s) AS clause_hit,
           CASE WHEN EXISTS (
                    SELECT 1 FROM unnest(%s::text[]) AS subject(term)
                    WHERE strpos(d.title, term) > 0 OR strpos(coalesce(d.category, ''), term) > 0
                ) THEN (SELECT count(*) FROM unnest(%s::text[]) AS topic(term) WHERE strpos(c.content, term) > 0)
                ELSE 0 END AS context_hits,
           EXISTS (SELECT 1 FROM unnest(%s::text[]) AS focus(term)
                   WHERE strpos(lower(translate(regexp_replace(c.content, '[[:space:]]', '', 'g'), '［］', '[]')), term) > 0) AS term_hit
    FROM kb_chunk c
    JOIN kb_document d ON d.id=c.document_id
    JOIN kb_source s ON s.id=d.source_id
    WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
      AND c.review_reason IS NULL
      AND (NOT %s OR (coalesce(d.authority_level, '') <> '文献资料'
                     AND d.status <> '参考信息（非规范文件）'))
      AND (d.publish_date IS NULL OR d.publish_date <= %s)
      AND (d.withdrawn_date IS NULL OR d.withdrawn_date > %s)
      AND (
        (d.status NOT IN ('已废止/失效', '即将实施') AND (d.effective_date IS NULL OR d.effective_date <= %s))
        OR (%s AND d.status='已废止/失效' AND d.withdrawn_date IS NOT NULL AND d.effective_date <= %s)
        OR (d.status='即将实施' AND d.effective_date <= %s)
      )
      AND (cardinality(%s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM unnest(%s::text[]) AS wanted(pattern)
          WHERE translate(regexp_replace(upper(coalesce(d.standard_no, '')), '[[:space:]]', '', 'g'), '—–－', '---')
              SIMILAR TO wanted.pattern
             OR (%s AND coalesce(d.standard_no, '') = '' AND
                 translate(regexp_replace(upper(d.title || ' ' || c.content), '[[:space:]]', '', 'g'), '—–－', '---')
                   ~ (wanted.pattern || '(?:[^0-9-]|$)'))
      ))
),
semantic AS (
    SELECT e.id,
           (1 - (e.embedding <=> q.embedding)) AS sim,
           row_number() OVER (ORDER BY e.embedding <=> q.embedding, e.id) AS rank
    FROM eligible e CROSS JOIN query q ORDER BY rank LIMIT 36
),
lexical AS (
    SELECT e.id, row_number() OVER (
        ORDER BY (coalesce(e.clause_no, '') = %s) DESC, ts_rank_cd(e.keywords, q.words) DESC, e.id
    ) AS rank
    FROM eligible e CROSS JOIN query q
    WHERE e.keywords @@ q.words OR e.clause_no = %s
    ORDER BY rank LIMIT 36
),
ranked AS (
    SELECT id, sum(score) AS score FROM (
        SELECT id, 1.0 / (30 + rank) + GREATEST(0.0, sim - 0.55) * 0.15 AS score FROM semantic
        UNION ALL
        SELECT id, 1.0 / (30 + rank) AS score FROM lexical
        UNION ALL
        SELECT id, CASE WHEN clause_hit THEN 2.0 WHEN term_hit THEN 1.0 ELSE 0.5 END
        FROM eligible WHERE clause_hit OR term_hit OR scope_hit
        UNION ALL
        SELECT id, 0.15 + context_hits * 0.05 FROM eligible WHERE context_hits > 0
        UNION ALL
        SELECT id, CASE authority_level
            WHEN '法律' THEN 0.008
            WHEN '行政法规' THEN 0.007
            WHEN '规章' THEN 0.006
            WHEN '标准' THEN 0.008
            ELSE 0.0 END
        FROM eligible
        WHERE id IN (SELECT id FROM semantic UNION SELECT id FROM lexical)
    ) matches GROUP BY id ORDER BY score DESC, id LIMIT 20
)
SELECT c.id, c.document_id, c.content, c.position, c.clause_no, c.heading_path,
       d.title, d.standard_no, d.version_label, d.scope_text, d.status,
       d.publish_date, d.effective_date, d.withdrawn_date, d.file_uri, d.authority_level, s.filename, s.id AS source_id, s.source_type,
       d.extra->>'issuer' AS issuer, {DOCUMENT_KIND_SQL} AS document_kind, d.extra->>'data_issue' AS data_issue,
       (1 - (c.embedding <=> q.embedding)) AS similarity, c.keywords @@ q.words AS keyword_match,
       e.scope_hit, e.term_hit, e.clause_hit, e.context_hits
FROM ranked r
JOIN kb_chunk c ON c.id=r.id
JOIN eligible e ON e.id=c.id
JOIN kb_document d ON d.id=c.document_id
JOIN kb_source s ON s.id=d.source_id CROSS JOIN query q
ORDER BY r.score DESC, c.id
"""

ELIGIBLE_DOC_FILTER_SQL = """
s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
AND c.review_reason IS NULL
AND (d.publish_date IS NULL OR d.publish_date <= %(as_of)s)
AND (d.withdrawn_date IS NULL OR d.withdrawn_date > %(as_of)s)
AND (
  (d.status NOT IN ('已废止/失效', '即将实施') AND (d.effective_date IS NULL OR d.effective_date <= %(as_of)s))
  OR (%(historical)s AND d.status='已废止/失效' AND d.withdrawn_date IS NOT NULL AND d.effective_date <= %(as_of)s)
  OR (d.status='即将实施' AND d.effective_date <= %(as_of)s)
)
"""

CHUNK_COLUMNS_SQL = f"""
SELECT c.id, c.document_id, c.content, c.position, c.clause_no, c.heading_path,
       d.title, d.standard_no, d.version_label, d.scope_text, d.status,
       d.publish_date, d.effective_date, d.withdrawn_date, d.file_uri, d.authority_level,
       s.filename, s.id AS source_id, s.source_type,
       d.extra->>'issuer' AS issuer, {DOCUMENT_KIND_SQL} AS document_kind,
       d.extra->>'data_issue' AS data_issue,
       d.id AS _doc_id, {CATEGORY_GROUP_SQL} AS _category_group
FROM kb_chunk c
JOIN kb_document d ON d.id=c.document_id
JOIN kb_source s ON s.id=d.source_id
"""


def normalize_history(prior):
    if not prior:
        return []
    messages = []
    for entry in prior:
        if isinstance(entry, dict):
            content = (entry.get("content") or "").strip()
            role = entry.get("role") or "user"
            if content:
                messages.append({"role": role, "content": content})
        elif isinstance(entry, str) and entry.strip():
            messages.append({"role": "user", "content": entry.strip()})
    return messages


def standard_references(question):
    return list(dict.fromkeys(standard_key(match.group()) for match in STANDARD.finditer(question)))


def focus_terms(question):
    return list(dict.fromkeys(f"{left}[{marker.lower()}]{right}"
                             for left, marker, right in BRACKETED_TERM.findall(question)))


def operational_subjects(question):
    regions = PROVINCE.findall(question) if re.search(r"当地|地方|监管|通知", question) else []
    return list(dict.fromkeys(regions or PRODUCT_TOPIC.findall(question)))


def operational_context(question, previous_question=""):
    topics = list(dict.fromkeys(PROCESS_TOPIC.findall(question)))
    if "抽检" not in topics and SAMPLING_FREQUENCY.search(question):
        topics.append("抽检")
    subjects = operational_subjects(question)
    history = normalize_history(previous_question if isinstance(previous_question, list) else ([previous_question] if previous_question else []))
    if not subjects and history and (
        (topics and FOLLOW_UP.search(question))
        or FOLLOW_UP.search(question)
        or CONTINUATION_INTENT.search(question)
    ):
        for msg in reversed(history):
            if msg["role"] == "user":
                found = operational_subjects(msg["content"])
                if found:
                    subjects = found
                    break
        if not subjects:
            for msg in reversed(history):
                if msg["role"] == "assistant":
                    found = list(dict.fromkeys(PRODUCT_TOPIC.findall(msg["content"])))
                    if found:
                        subjects = found[:2]
                        break
    return subjects, topics


def expand_colloquial_terms(question: str) -> tuple[list[str], dict[str, list[str]]]:
    text = (question or "").strip()
    if not text:
        return [], {}
    matched: dict[str, list[str]] = {}
    expansions: list[str] = []
    for colloquial, formal_terms in COLLOQUIAL_SYNONYMS.items():
        if colloquial in text:
            picked = list(formal_terms[:4])
            matched[colloquial] = picked
            for term in picked:
                if term not in expansions and term != colloquial:
                    expansions.append(term)
    return expansions[:12], matched


def food_family_key(food: str) -> str:
    cleaned = (food or "").strip()
    return FOOD_FAMILY_MAP.get(cleaned, cleaned)


def _extract_product_date(text: str) -> str | None:
    from datetime import date as _date

    for pattern in (PRODUCT_DATE_AFTER_RE, PRODUCT_DATE_BEFORE_RE):
        match = pattern.search(text or "")
        if not match:
            continue
        year, month, day = (int(part) for part in match.groups())
        try:
            return _date(year, month, day).isoformat()
        except ValueError:
            continue
    return None


def _extract_measurements(text: str) -> list[str]:
    cleaned = STANDARD.sub(" ", text or "")
    found = []
    for metric, value in METRIC_MEASUREMENT_RE.findall(cleaned):
        cleaned_val = re.sub(r"\s+", " ", value.strip())
        if not cleaned_val:
            continue
        item = f"{metric.strip()} {cleaned_val}".strip()
        if item not in found:
            found.append(item)
    if re.search(r"菌落总数.{0,12}(?:超标|超过|不合格)", cleaned) and not any("菌落总数" in x for x in found):
        found.append("菌落总数超标")
    if re.search(r"大肠菌群.{0,12}(?:超标|超过|不合格)", cleaned) and not any("大肠菌群" in x for x in found):
        found.append("大肠菌群超标")
    return found[:6]


def _extract_verdict(question: str, answer: str) -> str | None:
    if NONCOMPLIANCE_SIGNAL.search(question or "") and not is_case_lookup_question(question or ""):
        return "不合格（不符合食品安全国家标准）"
    ans = (answer or "").strip()
    if not ans:
        return None
    # Check conclusion sentences without mistaking conditional "若/如果...则不合格" sentences
    for sentence in re.split(r"[。！？\n]", ans):
        s = sentence.strip()
        if not s or re.search(r"^(?:如果|若|假如|假设|当)", s):
            continue
        if re.search(r"(?:该批|这批|此批|本批|涉事|该产品|该酱油|该食醋).{0,16}(?:判定为?|属于|为)?(?:不合格|不符合食品安全国家标准|超标)", s):
            return "不合格（不符合食品安全国家标准）"
        if re.search(r"(?:判定为?|结论为?)[：:\s]*(?:不合格|不符合食品安全国家标准)", s):
            return "不合格（不符合食品安全国家标准）"
        if re.search(r"(?:尚不能|无法直接|暂无法).{0,8}(?:判定|确定).{0,6}(?:合格|达标)", s):
            return "待补充工艺或质量等级后判定"
        if re.search(r"(?:该批|这批|此批|本批).{0,14}(?:判定为?|属于|为)(?:合格|达标)(?:[，。；！]|$)", s):
            return "合格（符合对应标准要求）"
    return None


def update_context_state(
    prev_state: dict | None,
    question: str,
    answer: str = "",
    citations: list[dict] | None = None,
    *,
    plan: dict | None = None,
    topic_anchor_message_id: int | None = None,
) -> dict:
    """Update persistent session context_state card across multi-turn conversations."""
    reset = bool(plan and plan.get("reset_context"))
    state = {} if reset else dict(prev_state or {})
    q = (question or "").strip()

    # 1) Food subject(s)
    direct_foods = list(dict.fromkeys(PRODUCT_TOPIC.findall(q)))
    if direct_foods:
        state["food"] = direct_foods[:3]
    elif reset:
        state.pop("food", None)
    elif plan and plan.get("active_food") and not state.get("food"):
        state["food"] = list(dict.fromkeys(plan["active_food"]))[:3]

    # 2) Process & quality grade (e.g. 高盐稀态, 二级)
    found_pg = list(dict.fromkeys(PROCESS_GRADE_RE.findall(q)))
    if found_pg:
        existing_pg = list(state.get("process_grade") or [])
        grade_set = {"特级", "一级", "二级", "三级"}
        craft_set = {
            "高盐稀态发酵酱油", "高盐稀态", "低盐固态发酵酱油", "低盐固态",
            "固稀发酵", "固态发酵", "液态发酵", "酿造酱油", "酿造食醋", "配制酱油", "配制食醋",
        }
        new_grades = [x for x in found_pg if x in grade_set]
        new_crafts = [x for x in found_pg if x in craft_set]
        if new_grades:
            existing_pg = [x for x in existing_pg if x not in grade_set]
        if new_crafts:
            existing_pg = [x for x in existing_pg if x not in craft_set]
        for item in found_pg:
            if item not in existing_pg:
                existing_pg.append(item)
        state["process_grade"] = existing_pg[-6:]

    # 3) Product / sampling date mentioned by user (independent from query as_of date)
    pdate = _extract_product_date(q)
    if pdate:
        state["product_date"] = pdate

    # 4) Measurements
    new_measurements = _extract_measurements(q)
    if new_measurements:
        existing_meas = list(state.get("measurements") or [])
        for m in new_measurements:
            if m not in existing_meas:
                existing_meas.append(m)
        state["measurements"] = existing_meas[-8:]

    # 5) Goods value
    gv_match = GOODS_VALUE_RE.search(q)
    if gv_match:
        state["goods_value"] = re.sub(r"\s+", "", gv_match.group(1))

    # 6) Verdict
    verdict = _extract_verdict(q, answer)
    if verdict:
        state["verdict"] = verdict

    # 7) Core standards referenced in question or citations
    existing_stds = list(state.get("standards") or [])
    new_stds = []
    for m in STANDARD.finditer(q):
        val = re.sub(r"\s+", " ", m.group().strip())
        if val not in new_stds:
            new_stds.append(val)
    for cite in (citations or []):
        std_no = (cite.get("standard_no") or "").strip() if isinstance(cite, dict) else ""
        if std_no and cite.get("authority_level") != "文献资料" and std_no not in new_stds:
            new_stds.append(std_no)
    for s in new_stds:
        if s not in existing_stds:
            existing_stds.append(s)
    if existing_stds:
        state["standards"] = existing_stds[-6:]

    # 8) Topic domain & anchor
    if state.get("food"):
        state["topic_domain"] = state["food"][0]
    elif (topic_m := INDEPENDENT_TOPIC_RE.search(q)):
        state["topic_domain"] = topic_m.group().strip()
    elif reset:
        state.pop("topic_domain", None)

    if topic_anchor_message_id is not None and (reset or not state.get("topic_anchor_message_id")):
        state["topic_anchor_message_id"] = int(topic_anchor_message_id)

    state["turn_count"] = 1 if reset else int(state.get("turn_count") or 0) + 1
    return state


def _prev_foods_from_state_or_history(history: list[dict], context_state: dict | None) -> list[str]:
    if isinstance(context_state, dict):
        ctx_foods = context_state.get("food")
        if isinstance(ctx_foods, list) and ctx_foods:
            return [str(x).strip() for x in ctx_foods if str(x).strip()]
        if isinstance(ctx_foods, str) and ctx_foods.strip():
            return [ctx_foods.strip()]
    for msg in reversed(history):
        if msg["role"] == "user":
            found = operational_subjects(msg["content"])
            if found:
                return found
    for msg in reversed(history):
        if msg["role"] == "assistant":
            found = list(dict.fromkeys(PRODUCT_TOPIC.findall(msg["content"])))
            if found:
                return found[:2]
    return []


def _prev_standards_from_state_or_history(history: list[dict], context_state: dict | None) -> list[str]:
    stds = []
    if isinstance(context_state, dict):
        for s in (context_state.get("standards") or []):
            k = standard_key(str(s))
            if k and k not in stds:
                stds.append(k)
    for msg in reversed(history):
        for s in standard_references(msg["content"]):
            if s not in stds:
                stds.append(s)
    return stds[:6]


def _call_lightweight_planner_llm(
    question: str,
    history: list[dict],
    context_state: dict | None,
    model_cfg: tuple,
    rule_plan: dict,
) -> tuple[dict | None, str | None]:
    """Optional low-latency LLM query rewriter with strict 3-second timeout and instant fallback."""
    key, base_url, model = model_cfg
    if not key or not base_url or not model:
        return None, "model_unconfigured"
    recent_turns = [
        {"role": m["role"], "content": m["content"][:180]}
        for m in history[-4:]
    ]
    system_prompt = (
        "你是调味品食品安全检索规划器。仅输出一行合法 JSON，不要额外解释。"
        "字段：intent（只能取 follow_up / topic_switch / hierarchical_overview / catalog_inventory / standard_lookup 之一），"
        "rewritten_query（补全省略主语后的简短中文检索词，不超过48字），"
        "topic_switched（布尔值，明确切换至新食品或无关新主题时为 true），"
        "case_lookup（布尔值，用户询问现实中近期有没有处罚案例、抽检不合格记录、曝光/翻车/黑榜通报等外部事实时为 true；仅询问法条怎么罚或标准限量时为 false）。"
    )
    user_payload = json.dumps(
        {
            "question": question,
            "context_state": context_state or {},
            "recent_turns": recent_turns,
            "rule_hint": {
                "intent": rule_plan["intent"],
                "rewritten_query": rule_plan["rewritten_query"],
            },
        },
        ensure_ascii=False,
    )
    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        "max_tokens": 160,
    }
    try:
        host = (urlsplit(base_url).hostname or "").lower()
        if host == "api.deepseek.com":
            payload["thinking"] = {"type": "disabled"}
    except ValueError:
        pass
    try:
        with httpx.Client(timeout=PLANNER_LLM_TIMEOUT_SECONDS) as client:
            resp = client.post(
                base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
            resp.raise_for_status()
            raw_content = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
        if not raw_content:
            return None, "empty_response"
        m = re.search(r"\{.*\}", raw_content, re.S)
        parsed = json.loads(m.group(0) if m else raw_content)
        if not isinstance(parsed, dict):
            return None, "invalid_json"
        intent = str(parsed.get("intent") or "").strip()
        if intent not in PLANNER_VALID_INTENTS:
            return None, "invalid_intent"
        rewritten = str(parsed.get("rewritten_query") or "").strip()[:120] or rule_plan["rewritten_query"]
        switched = bool(parsed.get("topic_switched")) or (intent == "topic_switch")
        llm_case_lookup = bool(parsed.get("case_lookup"))
        return {
            "intent": intent,
            "rewritten_query": rewritten,
            "topic_switched": switched,
            "case_lookup": llm_case_lookup,
        }, None
    except httpx.TimeoutException:
        return None, "timeout"
    except Exception as exc:
        log.warning("Lightweight query planner LLM fallback triggered: %s", type(exc).__name__)
        return None, type(exc).__name__


def plan_query(question: str, history=None, context_state: dict | None = None, model_cfg=None) -> dict:
    """Unified pre-retrieval intent classifier and query rewriter (rule-first, <=3s LLM assist on ambiguity)."""
    q = (question or "").strip()
    norm_history = normalize_history(history)
    ctx_state = context_state if isinstance(context_state, dict) else {}
    has_prior = bool(norm_history or ctx_state.get("food") or ctx_state.get("standards") or ctx_state.get("topic_domain"))

    direct_foods = list(dict.fromkeys(PRODUCT_TOPIC.findall(q)))
    direct_regions = PROVINCE.findall(q) if re.search(r"当地|地方|监管|通知", q) else []
    direct_subjects = direct_regions or direct_foods
    direct_standards = standard_references(q)
    direct_metrics = list(dict.fromkeys(METRIC_TOPIC.findall(q)))
    colloquial_exp, colloquial_matches = expand_colloquial_terms(q)

    prev_foods = _prev_foods_from_state_or_history(norm_history, ctx_state) if has_prior else []
    prev_standards = _prev_standards_from_state_or_history(norm_history, ctx_state) if has_prior else []
    prev_domain = str(ctx_state.get("topic_domain") or "").strip()

    has_referential_pronoun = bool(re.search(
        r"这批|该批|那批|上述|刚才|前[面文]|上一[轮问]|这款|该款|这个产品|该产品|它|同批|按当时|最开始|前面说",
        q,
    ))

    # 1) Detect topic_switch (strictly prevent cross-topic bleed in the same chat session)
    topic_switched = False
    if has_prior:
        if direct_foods and prev_foods:
            cur_families = {food_family_key(f) for f in direct_foods}
            prev_families = {food_family_key(f) for f in prev_foods}
            if cur_families.isdisjoint(prev_families):
                topic_switched = True
        elif not direct_foods and not has_referential_pronoun:
            indep_m = INDEPENDENT_TOPIC_RE.search(q)
            if indep_m:
                cur_indep = indep_m.group().strip()
                prev_is_same_indep = bool(prev_domain and (cur_indep in prev_domain or prev_domain in cur_indep))
                if not prev_is_same_indep and not is_penalty_question(q):
                    topic_switched = True
            elif direct_standards and prev_standards and set(direct_standards).isdisjoint(set(prev_standards)):
                if not FOLLOW_UP.search(q) and not is_penalty_question(q):
                    topic_switched = True

    # 2) Determine primary intent among the 5 core intents
    catalog_scope = None
    confidence = 0.90
    if is_catalog_inventory_question(q):
        intent = "catalog_inventory"
        catalog_scope = catalog_inventory_scope(q)
        confidence = 0.95
    elif is_hierarchical_overview_question(q):
        intent = "hierarchical_overview"
        confidence = 0.93
    elif topic_switched:
        intent = "topic_switch"
        confidence = 0.94
    elif has_prior and (
        FOLLOW_UP.search(q)
        or CONTINUATION_INTENT.search(q)
        or JUMP_FOLLOW_UP_RE.search(q)
        or is_penalty_question(q)
        or is_case_lookup_question(q)
        or (not direct_subjects and not direct_standards and len(q) <= 28)
        or (
            direct_foods and prev_foods
            and not {food_family_key(f) for f in direct_foods}.isdisjoint({food_family_key(f) for f in prev_foods})
        )
    ):
        intent = "follow_up"
        # Short vague follow-ups without explicit markers get slightly lower confidence so optional LLM can refine
        explicit_signal = bool(
            FOLLOW_UP.search(q) or CONTINUATION_INTENT.search(q) or JUMP_FOLLOW_UP_RE.search(q)
            or direct_foods or direct_metrics or direct_standards or is_penalty_question(q)
            or is_case_lookup_question(q)
        )
        confidence = 0.92 if explicit_signal else 0.65
    else:
        intent = "standard_lookup"
        confidence = 0.90 if (direct_subjects or direct_standards or direct_metrics or colloquial_exp) else (0.68 if has_prior and len(q) <= 24 else 0.85)

    reset_context = bool(topic_switched)
    inherited_food: list[str] = []
    active_food: list[str] = list(direct_subjects)

    if intent == "follow_up" and not topic_switched:
        if not active_food and prev_foods:
            inherited_food = prev_foods[:2]
            active_food = list(inherited_food)
    elif topic_switched:
        inherited_food = []
        active_food = list(direct_subjects)

    # 3) Build rewritten_query (subject completion for jump follow-ups + colloquial expansions + card slots)
    rewritten_parts: list[str] = []
    if intent == "follow_up" and inherited_food:
        core = re.sub(r"^(?:那|那么|如果|要是|假如)[，、\s]*", "", q).strip()
        core = re.sub(r"(?:的)?[呢吗么？?]+$", "", core).strip() or q
        rewritten_parts.append(" ".join(inherited_food))
        rewritten_parts.append(core)
        if EXPORT_JUMP_RE.search(q):
            rewritten_parts.append("出口食品 进口国 标准 限量 合同要求")
        else:
            rewritten_parts.append("标准 要求")
        if ctx_state.get("process_grade") and (
            INDICATOR_CHECK_QUESTION.search(q) or re.search(r"工艺|等级|当时|最低|限值|标准|合格|达标", q)
        ):
            rewritten_parts.append(" ".join(ctx_state["process_grade"][:3]))
    else:
        rewritten_parts.append(q)

    if colloquial_exp:
        rewritten_parts.append(" ".join(colloquial_exp[:8]))

    rewritten_query = re.sub(r"\s+", " ", " ".join(part for part in rewritten_parts if part)).strip()

    rule_plan = {
        "intent": intent,
        "rewritten_query": rewritten_query,
        "colloquial_expansions": colloquial_exp,
        "colloquial_matches": colloquial_matches,
        "active_food": active_food,
        "inherited_food": inherited_food,
        "topic_switched": topic_switched,
        "reset_context": reset_context,
        "catalog_scope": catalog_scope,
        "case_lookup": is_case_lookup_question(q),
        "used_llm": False,
        "llm_fallback_reason": None,
        "confidence": confidence,
    }

    # 4) Optional lightweight LLM assist ONLY when rule confidence is low (< 0.75) and model_cfg is supplied
    if confidence < 0.75 and model_cfg and has_prior:
        llm_override, fallback_reason = _call_lightweight_planner_llm(
            q, norm_history, ctx_state, model_cfg, rule_plan
        )
        if llm_override:
            rule_plan["used_llm"] = True
            rule_plan["intent"] = llm_override["intent"]
            rule_plan["rewritten_query"] = llm_override["rewritten_query"]
            if llm_override.get("case_lookup") and not wants_statutory_penalty_rules(q):
                rule_plan["case_lookup"] = True
            if llm_override["topic_switched"]:
                rule_plan["topic_switched"] = True
                rule_plan["reset_context"] = True
                rule_plan["inherited_food"] = []
                rule_plan["active_food"] = list(direct_subjects)
            if rule_plan["intent"] == "catalog_inventory" and not rule_plan["catalog_scope"]:
                rule_plan["catalog_scope"] = catalog_inventory_scope(q)
        else:
            rule_plan["llm_fallback_reason"] = fallback_reason

    return rule_plan


def extract_session_context(question, prior, context_state=None, plan=None):
    history = normalize_history(prior)
    ctx_state = context_state if isinstance(context_state, dict) else {}
    topic_switched = bool(plan and plan.get("topic_switched"))
    direct_subjects = operational_subjects(question)

    if topic_switched:
        return {
            "subjects": direct_subjects,
            "inherited_subjects": [],
            "metrics": list(dict.fromkeys(METRIC_TOPIC.findall(question))),
            "prior_metrics": [],
            "prior_standards": [],
            "prior_measurements": [],
            "noncompliance": bool(NONCOMPLIANCE_SIGNAL.search(question)),
            "context_card": {},
            "topic_switched": True,
        }

    inherited_subjects = []
    if not direct_subjects:
        if plan and plan.get("inherited_food"):
            inherited_subjects = list(plan["inherited_food"])
        elif (history or ctx_state.get("food")) and (
            FOLLOW_UP.search(question) or CONTINUATION_INTENT.search(question) or JUMP_FOLLOW_UP_RE.search(question)
        ):
            if ctx_state.get("food"):
                inherited_subjects = list(ctx_state["food"])[:2]
            else:
                for msg in reversed(history):
                    if msg["role"] == "user":
                        found = operational_subjects(msg["content"])
                        if found:
                            inherited_subjects = found
                            break
                if not inherited_subjects:
                    for msg in reversed(history):
                        if msg["role"] == "assistant":
                            found = list(dict.fromkeys(PRODUCT_TOPIC.findall(msg["content"])))
                            if found:
                                inherited_subjects = found[:2]
                                break

    subjects = direct_subjects or inherited_subjects
    metrics = list(dict.fromkeys(METRIC_TOPIC.findall(question)))
    prior_metrics = []
    prior_standards = []
    prior_measurements = []
    noncompliance = bool(NONCOMPLIANCE_SIGNAL.search(question)) and not is_case_lookup_question(question)

    # Hydrate persistent slots from context_state card (survives 10-20+ turns beyond LIMIT 10)
    for m_entry in (ctx_state.get("measurements") or []):
        for m in METRIC_TOPIC.findall(str(m_entry)):
            if m not in metrics and m not in prior_metrics:
                prior_metrics.append(m)
        if str(m_entry) not in prior_measurements:
            prior_measurements.append(str(m_entry))
    for s in (ctx_state.get("standards") or []):
        sk = standard_key(str(s))
        if sk and sk not in prior_standards:
            prior_standards.append(sk)
    if ctx_state.get("verdict") and NONCOMPLIANCE_SIGNAL.search(str(ctx_state.get("verdict"))):
        noncompliance = True

    for msg in reversed(history):
        text = msg["content"]
        for m in METRIC_TOPIC.findall(text):
            if m not in metrics and m not in prior_metrics:
                prior_metrics.append(m)
        for s in standard_references(text):
            if s not in prior_standards:
                prior_standards.append(s)
        for u in UNIT_PATTERN.findall(text):
            cleaned = re.sub(r"\s+", " ", u.strip())
            if cleaned not in prior_measurements:
                prior_measurements.append(cleaned)
        if msg["role"] == "user":
            if NONCOMPLIANCE_SIGNAL.search(text) and not is_case_lookup_question(text):
                noncompliance = True
        else:
            verdict_from_reply = _extract_verdict("", text)
            if verdict_from_reply and NONCOMPLIANCE_SIGNAL.search(verdict_from_reply):
                noncompliance = True

    return {
        "subjects": subjects,
        "inherited_subjects": inherited_subjects,
        "metrics": metrics or prior_metrics[:5],
        "prior_metrics": prior_metrics[:5],
        "prior_standards": prior_standards[:4],
        "prior_measurements": prior_measurements[:5],
        "noncompliance": noncompliance,
        "context_card": ctx_state,
        "topic_switched": False,
    }


def normalize_document_status(status, effective_date, withdrawn_date, as_of):
    if not status:
        return status
    if status == "参考信息（非规范文件）":
        return status
    if withdrawn_date and as_of >= withdrawn_date:
        return "已废止/失效"
    if effective_date and as_of < effective_date:
        return "即将实施"
    if status == "即将实施" and effective_date and effective_date <= as_of:
        return "现行有效"
    if status == "已废止/失效" and withdrawn_date and as_of < withdrawn_date:
        return "现行有效"
    return status


def hierarchy_tier_label(authority_level, document_kind=None, standard_no=None):
    auth = (authority_level or "").strip()
    kind = (document_kind or "").strip()
    std = (standard_no or "").strip()
    if auth in {"法律", "行政法规"}:
        return "食品法律法规"
    if auth == "规章":
        return "部门规章"
    if auth == "文献资料":
        return "调味品相关文献资料（非规范性技术参考）"
    if kind in {"地方标准", "行业标准", "企业标准", "国家标准"}:
        return kind
    if std_cat := standard_category_from_no(std):
        return std_cat
    if auth == "标准":
        return "国家标准"
    return None


def reranker_config():
    enabled = os.getenv("RERANKER_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    base_url = os.getenv("RERANKER_BASE_URL", "").strip().rstrip("/")
    model_name = os.getenv("RERANKER_MODEL", "").strip()
    api_key = os.getenv("RERANKER_API_KEY", "").strip()
    raw_timeout = os.getenv("RERANKER_TIMEOUT", "5.0").strip()
    try:
        timeout = max(0.5, float(raw_timeout))
    except ValueError:
        timeout = 5.0
    return {
        "enabled": enabled,
        "base_url": base_url,
        "model": model_name,
        "api_key": api_key,
        "timeout": timeout,
    }


def rerank_candidates(question, candidates, *, top_k=None):
    if not candidates:
        return []
    cfg = reranker_config()
    if not cfg["enabled"] or not cfg["base_url"] or not cfg["model"] or len(candidates) <= 1:
        return candidates[:top_k] if top_k is not None else list(candidates)

    endpoint = cfg["base_url"] if cfg["base_url"].endswith("/rerank") else cfg["base_url"] + "/rerank"
    documents = [
        " ".join(filter(None, [
            item.get("standard_no"),
            item.get("title"),
            item.get("heading_path"),
            (item.get("content") or "")[:1200],
        ]))
        for item in candidates
    ]
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    payload = {
        "model": cfg["model"],
        "query": question,
        "documents": documents,
        "top_n": min(top_k, len(candidates)) if top_k is not None else len(candidates),
    }
    try:
        with httpx.Client(timeout=cfg["timeout"]) as client:
            response = client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        raw_results = data.get("results") if isinstance(data, dict) else data
        if not isinstance(raw_results, list) or not raw_results:
            return candidates[:top_k] if top_k is not None else list(candidates)
        scored = []
        seen = set()
        for entry in raw_results:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("index")
            score = entry.get("relevance_score", entry.get("score"))
            if isinstance(idx, int) and 0 <= idx < len(candidates) and idx not in seen:
                seen.add(idx)
                scored.append((float(score) if score is not None else 0.0, idx))
        if not scored:
            return candidates[:top_k] if top_k is not None else list(candidates)
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        reordered = [candidates[idx] for _, idx in scored]
        for idx, item in enumerate(candidates):
            if idx not in seen:
                reordered.append(item)
        return reordered[:top_k] if top_k is not None else reordered
    except Exception:
        log.warning("Reranker call failed; falling back to hybrid retrieval ranking", exc_info=True)
        return candidates[:top_k] if top_k is not None else list(candidates)


def finalize_evidence_item(row, as_of, extra_drop=()):
    drop_keys = {"similarity", "keyword_match", "term_hit", "scope_hit", "clause_hit", "context_hits",
                 "_doc_id", "_category_group", *extra_drop}
    item = {key: value for key, value in row.items() if key not in drop_keys}
    if "status" in item:
        item["status"] = normalize_document_status(
            item.get("status"), item.get("effective_date"), item.get("withdrawn_date"), as_of
        )
    if "authority_level" in item:
        tier = hierarchy_tier_label(item.get("authority_level"), item.get("document_kind"), item.get("standard_no"))
        if tier:
            item["hierarchy_tier"] = tier
    return item


def is_penalty_question(question):
    return bool(PENALTY_QUESTION.search(question))


def wants_statutory_penalty_rules(question):
    return bool(STATUTORY_PENALTY_RULE_RE.search((question or "").strip()))


def is_case_lookup_question(question):
    q = (question or "").strip()
    if not q:
        return False
    if STATUTORY_PENALTY_RULE_RE.search(q) and not EXPLICIT_CASE_NOUN_RE.search(q):
        return False
    return bool(CASE_LOOKUP_QUESTION.search(q))


def is_catalog_inventory_question(question):
    q = (question or "").strip()
    if not q or STANDARD.search(q):
        return False
    if CATALOG_EXCLUDE_SIGNALS.search(q):
        return False
    return bool(CATALOG_INVENTORY_QUESTION.search(q))


def catalog_inventory_scope(question: str) -> dict:
    q = (question or "").strip()
    wants_law = bool(re.search(r"法律法规|法律|行政法规|法规", q))
    wants_reg = bool(re.search(r"部门规章|规章", q))
    wants_std = bool(re.search(r"标准|国标|行标|地标|企标", q))
    wants_all_docs = bool(re.search(r"全部资料|所有资料|哪些资料|哪些文档|全部文档", q)) and not wants_std

    groups: list[str] = []
    if wants_all_docs:
        groups = ["法律法规", "部门规章", "国家标准", "行业标准", "地方标准", "企业标准"]
    else:
        if wants_law:
            groups.append("法律法规")
        if wants_reg:
            groups.append("部门规章")
        if wants_std or not groups:
            specific_std_groups = []
            if re.search(r"国家标准|国标", q):
                specific_std_groups.append("国家标准")
            if re.search(r"行业标准|行标", q):
                specific_std_groups.append("行业标准")
            if re.search(r"地方标准|地标", q):
                specific_std_groups.append("地方标准")
            if re.search(r"企业标准|企标", q):
                specific_std_groups.append("企业标准")
            if specific_std_groups:
                for g in specific_std_groups:
                    if g not in groups:
                        groups.append(g)
            else:
                for g in ("国家标准", "行业标准", "地方标准", "企业标准"):
                    if g not in groups:
                        groups.append(g)

    raw_foods = list(dict.fromkeys(PRODUCT_TOPIC.findall(q)))
    generic_foods = {"调味品", "调味料", "复合调味料"}
    subjects = [f for f in raw_foods if f not in generic_foods]
    return {
        "groups": groups,
        "subjects": subjects,
        "include_literature_count": wants_all_docs,
    }


def retrieve_catalog_inventory(conn, question: str, as_of, subjects: list[str] | None = None, scope: dict | None = None) -> dict:
    """Directly query published kb_document catalog for inventory questions (excludes literature from standards)."""
    resolved_scope = scope or catalog_inventory_scope(question)
    groups = resolved_scope["groups"]
    subject_terms = list(subjects) if subjects is not None else list(resolved_scope["subjects"])

    rows = conn.execute(
        f"""SELECT d.id, d.title, d.standard_no, d.version_label, d.scope_text, d.status,
                   d.publish_date, d.effective_date, d.withdrawn_date, d.file_uri,
                   d.authority_level, d.category,
                   s.filename, s.id AS source_id, s.source_type,
                   d.extra->>'issuer' AS issuer,
                   {DOCUMENT_KIND_SQL} AS document_kind,
                   d.extra->>'data_issue' AS data_issue,
                   {CATEGORY_GROUP_SQL} AS category_group
            FROM kb_document d
            JOIN kb_source s ON s.id = d.source_id
            WHERE s.parse_status = 'ok'
              AND s.publication = 'published'
              AND s.archived_at IS NULL
              AND NOT (s.source_type = 'foodmate' AND d.external_doc_id IS NOT NULL AND EXISTS (
                  SELECT 1 FROM kb_document split
                  JOIN kb_source split_source ON split_source.id = split.source_id
                  WHERE split.external_doc_id = 'classified:' || d.external_doc_id
                    AND split_source.parse_status = 'ok'
                    AND split_source.archived_at IS NULL
              ))
              AND ({CATEGORY_GROUP_SQL}) = ANY(%(groups)s)
              AND coalesce(d.authority_level, '') <> '文献资料'
              AND d.status <> '参考信息（非规范文件）'
              AND (cardinality(%(subjects)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term)
                  WHERE strpos(d.title, s_term.term) > 0
                     OR strpos(coalesce(d.scope_text, ''), s_term.term) > 0
              ))
            ORDER BY CASE ({CATEGORY_GROUP_SQL})
                WHEN '法律法规' THEN 1
                WHEN '部门规章' THEN 2
                WHEN '国家标准' THEN 3
                WHEN '行业标准' THEN 4
                WHEN '地方标准' THEN 5
                WHEN '企业标准' THEN 6
                ELSE 7 END,
                COALESCE(NULLIF(d.standard_no, ''), d.title), d.id""",
        {"groups": groups, "subjects": subject_terms},
    ).fetchall()

    status_rank = {"现行有效": 0, "即将实施": 1, "页面未明示": 2, "已废止/失效": 3}
    normalized_items = []
    for row in rows:
        dyn_status = normalize_document_status(
            row.get("status"), row.get("effective_date"), row.get("withdrawn_date"), as_of
        )
        normalized_items.append({**row, "status": dyn_status})

    group_order = {name: idx for idx, name in enumerate(groups)}
    normalized_items.sort(
        key=lambda item: (
            group_order.get(item.get("category_group"), 99),
            status_rank.get(item.get("status"), 9),
            (item.get("standard_no") or item.get("title") or ""),
        )
    )

    citations = []
    for item in normalized_items:
        meta_parts = [f"分类：{item.get('category_group')}", f"状态：{item.get('status')}"]
        if item.get("publish_date"):
            meta_parts.append(f"发布日期：{item['publish_date']}")
        if item.get("effective_date"):
            meta_parts.append(f"实施日期：{item['effective_date']}")
        if item.get("withdrawn_date"):
            meta_parts.append(f"废止日期：{item['withdrawn_date']}")
        if item.get("scope_text"):
            meta_parts.append(f"适用范围：{str(item['scope_text'])[:180]}")
        citations.append({
            "id": item["id"],
            "document_id": item["id"],
            "title": item["title"],
            "standard_no": item.get("standard_no"),
            "version_label": item.get("version_label"),
            "position": "知识库文档目录",
            "status": item["status"],
            "publish_date": item.get("publish_date"),
            "effective_date": item.get("effective_date"),
            "withdrawn_date": item.get("withdrawn_date"),
            "file_uri": item.get("file_uri"),
            "source_id": item.get("source_id"),
            "source_type": item.get("source_type"),
            "authority_level": item.get("authority_level"),
            "document_kind": item.get("document_kind"),
            "issuer": item.get("issuer"),
            "data_issue": item.get("data_issue"),
            "heading_path": item.get("category_group"),
            "scope_text": item.get("scope_text"),
            "content": "；".join(meta_parts),
        })

    by_status = {"现行有效": 0, "即将实施": 0, "已废止/失效": 0, "页面未明示": 0}
    for item in normalized_items:
        st = item.get("status") or "页面未明示"
        by_status[st] = by_status.get(st, 0) + 1

    return {
        "groups": groups,
        "subjects": subject_terms,
        "total": len(normalized_items),
        "by_status": by_status,
        "items": normalized_items,
        "citations": citations,
    }


def format_catalog_inventory_answer(inventory: dict, as_of, date_source: str = "default") -> str:
    groups = inventory["groups"]
    subjects = inventory["subjects"]
    items = inventory["items"]
    by_status = inventory["by_status"]
    subject_label = f"「{'、'.join(subjects)}」相关" if subjects else ""
    date_prefix = f"按你在问题中指定的日期 {as_of}" if date_source == "question" else f"本次按 {as_of} 查询"

    if not items:
        scope_text = "、".join(groups)
        return (
            f"{date_prefix}，本地已发布知识库中暂未收录符合{subject_label}条件的{scope_text}文档。"
            "建议通过下方「联网补充参考」查询权威公开目录，或由资料维护员在后台补录后发布。"
        )

    lines = [
        f"{date_prefix}，本地已发布知识库共收录 **{len(items)}** 份{subject_label}规范类文档"
        f"（其中现行有效 **{by_status.get('现行有效', 0)}** 份、即将实施 **{by_status.get('即将实施', 0)}** 份、"
        f"已废止/失效 **{by_status.get('已废止/失效', 0)}** 份"
        + (f"、页面未明示 **{by_status.get('页面未明示', 0)}** 份" if by_status.get("页面未明示", 0) else "")
        + "；已排除文献资料等非规范性技术参考文件）。",
        "",
    ]

    index_map = {item["id"]: idx for idx, item in enumerate(items, 1)}
    for group in groups:
        group_items = [item for item in items if item.get("category_group") == group]
        lines.append(f"### {group}（共 {len(group_items)} 份）")
        if not group_items:
            lines.append(f"- 当前本地知识库暂未收录{subject_label}{group}。")
            lines.append("")
            continue
        active_items = [i for i in group_items if i.get("status") == "现行有效"]
        upcoming_items = [i for i in group_items if i.get("status") == "即将实施"]
        other_items = [i for i in group_items if i.get("status") not in {"现行有效", "即将实施"}]

        for label, bucket in (("现行有效", active_items), ("即将实施", upcoming_items), ("已废止/失效及其他", other_items)):
            if not bucket:
                continue
            if len(group_items) > 3 and (active_items and (upcoming_items or other_items)):
                lines.append(f"**{label}（{len(bucket)} 份）**")
            for item in bucket:
                num = index_map[item["id"]]
                std_no = (item.get("standard_no") or "").strip()
                title = (item.get("title") or "").strip()
                display = title if (not std_no or std_no in title) else f"{std_no} {title}"
                dates = []
                if item.get("effective_date"):
                    dates.append(f"实施：{item['effective_date']}")
                if item.get("withdrawn_date"):
                    dates.append(f"废止：{item['withdrawn_date']}")
                date_str = f"（{'，'.join(dates)}）" if dates else ""
                lines.append(f"- **{display}** — {item['status']}{date_str} [{num}]")
        lines.append("")

    lines.append(
        "> 提示：如需按文号、效力状态、适用范围筛选或查阅全部明细与原文件，请前往后台 **「开发者工作台 → 知识库维护 → 知识目录」**。"
    )
    return "\n".join(lines).strip()


def is_hierarchical_overview_question(question):
    if STANDARD.search(question):
        return False
    if HIERARCHICAL_OVERVIEW_QUESTION.search(question):
        return True
    if NATURAL_HIERARCHICAL_QUESTION.search(question):
        narrow_signals = (
            METRIC_TOPIC.search(question)
            or is_penalty_question(question)
            or UNIT_PATTERN.search(question)
            or PROCESS_TOPIC.search(question)
            or SAMPLING_FREQUENCY.search(question)
            or EXPORT_JUMP_RE.search(question)
            or bool(re.search(r"合格|达标|超标|防腐剂|添加剂|标签|配料表", question))
        )
        if not narrow_signals:
            return True
    tier_mentions = sum((
        bool(re.search(r"法律法规|法律|行政法规|法规", question)),
        bool(re.search(r"部门规章|规章|管理办法|监督管理规定", question)),
        bool(re.search(r"国家标准|行业标准|地方标准|标准", question)),
        bool(re.search(r"文献|技术要求|技术资料|工艺", question)),
    ))
    return tier_mentions >= 3 or (tier_mentions >= 2 and bool(re.search(r"哪些|梳理|体系|层级|依据", question)))


def exclude_non_normative_literature(question):
    if STANDARD.search(question):
        return True
    if is_hierarchical_overview_question(question) or LITERATURE_OPEN_QUESTION.search(question):
        return False
    if STRICT_LIMIT_ONLY_QUESTION.search(question):
        return True
    return False


def requires_standard_evidence(question):
    if is_case_lookup_question(question) and not STANDARD.search(question):
        return False
    return bool(
        STANDARD.search(question)
        or REGULATORY_QUESTION.search(question)
        or is_hierarchical_overview_question(question)
        or is_penalty_question(question)
    )


def penalty_expansion_terms(question, session_ctx):
    terms = [
        "中华人民共和国食品安全法", "法律责任", "第一百二十四条",
        "食品安全法实施条例", "情节严重", "第六十七条",
        "违法生产经营", "不符合食品安全标准", "没收违法所得", "罚款", "货值金额", "吊销许可证",
    ]
    combined = question + " " + " ".join(session_ctx.get("metrics", []))
    if re.search(r"标签|标识|说明书|生产日期|保质期", combined):
        terms.extend(["第一百二十五条", "标签", "瑕疵"])
    if re.search(r"赔偿|消费者|价款|十倍|三倍", question):
        terms.extend(["第一百四十八条", "赔偿金"])
    if re.search(r"非食品原料|化学物质|病死|毒死", combined):
        terms.extend(["第一百二十三条"])
    return " ".join(terms)


def retrieve_export_evidence(conn, embedding, as_of, historical):
    rows = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.authority_level IN ('法律', '行政法规', '规章')
              AND (
                  (strpos(d.title, '中华人民共和国食品安全法') > 0 AND coalesce(c.clause_no, '') IN ('第九十九条', '第九十一条'))
                  OR (strpos(d.title, '中华人民共和国标准化法') > 0 AND coalesce(c.clause_no, '') = '第二十六条')
                  OR (strpos(d.title, '进出口商品检验法') > 0 AND coalesce(c.clause_no, '') IN ('第一条', '第五条'))
              )
            ORDER BY
              (strpos(d.title, '中华人民共和国食品安全法') > 0 AND coalesce(c.clause_no, '') = '第九十九条') DESC,
              (strpos(d.title, '中华人民共和国标准化法') > 0 AND coalesce(c.clause_no, '') = '第二十六条') DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.id
            LIMIT 4""",
        {"as_of": as_of, "historical": historical, "embedding": embedding},
    ).fetchall()
    return [finalize_evidence_item(row, as_of) for row in rows]


def retrieve_penalty_evidence(conn, embedding, as_of, historical, question, session_ctx):
    prefer_clauses = ["第一百二十四条", "第六十七条"]
    combined = question + " " + " ".join(session_ctx.get("metrics", []))
    if re.search(r"标签|标识|说明书", combined):
        prefer_clauses.insert(0, "第一百二十五条")
    if re.search(r"赔偿|消费者|十倍|三倍", question):
        prefer_clauses.insert(0, "第一百四十八条")
    rows = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.authority_level IN ('法律', '行政法规', '规章')
              AND (strpos(d.title, '中华人民共和国食品安全法') > 0
                   OR strpos(d.title, '食品') > 0)
              AND (coalesce(c.heading_path, '') ~ '法律责任'
                   OR coalesce(c.clause_no, '') = ANY(%(clauses)s)
                   OR c.content ~ '没收违法所得|并处.*罚款|货值金额|情节严重')
            ORDER BY
              (strpos(d.title, '中华人民共和国食品安全法') > 0) DESC,
              (coalesce(c.clause_no, '') = ANY(%(clauses)s)) DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.id
            LIMIT 6""",
        {"as_of": as_of, "historical": historical, "clauses": prefer_clauses, "embedding": embedding},
    ).fetchall()
    return [finalize_evidence_item(row, as_of) for row in rows]


def pick_distinct_docs(rows, limit, max_per_doc=1):
    chosen = []
    counts = {}
    for row in rows:
        doc_id = row.get("_doc_id") or row.get("standard_no") or row.get("title")
        if counts.get(doc_id, 0) >= max_per_doc:
            continue
        counts[doc_id] = counts.get(doc_id, 0) + 1
        chosen.append(row)
        if len(chosen) >= limit:
            break
    return chosen


def retrieve_hierarchical_evidence(conn, question, subjects, embedding, as_of, historical):
    subject_terms = subjects or list(dict.fromkeys(PRODUCT_TOPIC.findall(question)))
    params = {
        "as_of": as_of,
        "historical": historical,
        "embedding": embedding,
        "subjects": subject_terms,
    }

    laws = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.authority_level IN ('法律', '行政法规')
              AND strpos(d.title, '中华人民共和国') > 0
            ORDER BY
              (d.title IN ('中华人民共和国食品安全法', '中华人民共和国食品安全法实施条例 (国务院令 第721号)')) DESC,
              (strpos(d.title, '食品安全法') > 0) DESC,
              (coalesce(c.clause_no, '') IN ('第一条', '第二条', '第三十三条', '第三十四条')) DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.seq ASC
            LIMIT 12""",
        params,
    ).fetchall()

    regulations = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.authority_level = '规章'
              AND (strpos(d.title, '食品') > 0 OR strpos(coalesce(d.standard_no, ''), '市场监督管理总局') > 0)
            ORDER BY
              (strpos(d.title, '食品生产经营') > 0 OR strpos(d.title, '抽样检验') > 0 OR strpos(d.title, '食品召回') > 0
               OR strpos(d.title, '委托生产') > 0) DESC,
              (coalesce(c.clause_no, '') IN ('第一条', '第二条', '第三条')) DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.seq ASC
            LIMIT 12""",
        params,
    ).fetchall()

    national_standards = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND ({CATEGORY_GROUP_SQL}) = '国家标准'
              AND (cardinality(%(subjects)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term)
                  WHERE strpos(d.title, s_term.term) > 0
                     OR strpos(coalesce(d.scope_text, ''), s_term.term) > 0
              ))
            ORDER BY
              (coalesce(d.standard_no, '') !~ '^GB\\s*5009\\.' AND coalesce(d.standard_no, '') !~ '^GB\\s*4789\\.') DESC,
              (EXISTS (SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term) WHERE strpos(d.title, s_term.term) > 0)) DESC,
              (strpos(d.title, '食品安全国家标准') > 0) DESC,
              (coalesce(c.heading_path, '') ~ '^(1\\s*范围|2\\s*术语|3\\s*技术要求|4\\s*产品分类|5\\s*技术要求|3\\.3|5\\.3)') DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.seq ASC
            LIMIT 20""",
        params,
    ).fetchall()

    industry_standards = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND ({CATEGORY_GROUP_SQL}) = '行业标准'
              AND (cardinality(%(subjects)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term)
                  WHERE strpos(d.title, s_term.term) > 0
                     OR strpos(coalesce(d.category, ''), s_term.term) > 0
                     OR strpos(c.content, s_term.term) > 0
              ))
            ORDER BY (c.embedding <=> %(embedding)s::vector) ASC, c.seq ASC
            LIMIT 6""",
        params,
    ).fetchall()

    local_standards = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND ({CATEGORY_GROUP_SQL}) = '地方标准'
              AND (cardinality(%(subjects)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term)
                  WHERE strpos(d.title, s_term.term) > 0
                     OR strpos(coalesce(d.category, ''), s_term.term) > 0
                     OR strpos(coalesce(d.scope_text, ''), s_term.term) > 0
                     OR strpos(c.content, s_term.term) > 0
              ))
            ORDER BY
              (coalesce(c.heading_path, '') ~ '术语|技术要求|理化指标|范围') DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.seq ASC
            LIMIT 10""",
        params,
    ).fetchall()

    literature = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.authority_level = '文献资料'
              AND (cardinality(%(subjects)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term)
                  WHERE strpos(d.title, s_term.term) > 0
                     OR strpos(c.content, s_term.term) > 0
              ))
            ORDER BY
              (EXISTS (SELECT 1 FROM unnest(%(subjects)s::text[]) AS s_term(term) WHERE strpos(d.title, s_term.term) > 0)) DESC,
              (d.category = '调味品技术文章') DESC,
              (c.embedding <=> %(embedding)s::vector) ASC,
              c.seq ASC
            LIMIT 12""",
        params,
    ).fetchall()

    tiered = (
        pick_distinct_docs(laws, 2)
        + pick_distinct_docs(regulations, 2)
        + pick_distinct_docs(national_standards, 4)
        + pick_distinct_docs(industry_standards, 1)
        + pick_distinct_docs(local_standards, 2)
        + pick_distinct_docs(literature, 2)
    )
    return [finalize_evidence_item(row, as_of) for row in tiered][:12]


def expand_indicator_table_chunks(conn, selected, question, session_ctx, as_of, historical):
    if not selected or not any(isinstance(item, dict) and item.get("standard_no") for item in selected):
        return selected
    subjects = session_ctx.get("subjects", [])
    wants_quality_rule = "质量通则" in question
    candidate_items = sorted(
        [item for item in selected if item.get("standard_no") and item.get("authority_level") in {"标准", "用户上传", None}],
        key=lambda item: (
            not (wants_quality_rule and "质量通则" in (item.get("title") or "")),
            not any(subj in (item.get("title") or "") for subj in subjects),
        ),
    )
    standard_nos = list(dict.fromkeys(item["standard_no"] for item in candidate_items))[:2]
    if not standard_nos:
        return selected
    metrics = list(dict.fromkeys(METRIC_TOPIC.findall(question)))
    existing_ids = {item["id"] for item in selected if "id" in item}
    rows = conn.execute(
        f"""{CHUNK_COLUMNS_SQL}
            WHERE {ELIGIBLE_DOC_FILTER_SQL}
              AND d.standard_no = ANY(%(standards)s)
              AND (coalesce(c.heading_path, '') ~ '理化指标|污染物限量|微生物限量|表\\s*[A-Z]?\\s*\\d+|^4\\s*产品分类'
                   OR c.content ~ '[≥≤]|g/100\\s*mL|g/100\\s*g|mg/kg')
              AND (cardinality(%(metrics)s::text[]) = 0 OR EXISTS (
                  SELECT 1 FROM unnest(%(metrics)s::text[]) AS m_term(term)
                  WHERE strpos(c.content, m_term.term) > 0
                     OR coalesce(c.heading_path, '') ~ '^4\\s*产品分类'
              ))
            ORDER BY
              (%(wants_quality)s AND strpos(d.title, '质量通则') > 0) DESC,
              (c.content ~ '[≥≤]\\s*[0-9]') DESC,
              c.seq ASC
            LIMIT 12""",
        {
            "as_of": as_of,
            "historical": historical,
            "standards": standard_nos,
            "metrics": metrics,
            "wants_quality": wants_quality_rule,
        },
    ).fetchall()
    if not rows:
        return selected
    supplements = [
        finalize_evidence_item(row, as_of)
        for row in rows
        if row["id"] not in existing_ids
    ]
    primary_selected = [
        item for item in selected
        if item.get("standard_no") in standard_nos and re.search(r"[≥≤]\s*\d|微生物限量|污染物限量", item.get("content", ""))
    ]
    other_selected = [item for item in selected if item not in primary_selected]
    merged = primary_selected + supplements + other_selected
    deduped = []
    seen = set()
    for item in merged:
        cid = item.get("id")
        if cid in seen:
            continue
        seen.add(cid)
        deduped.append(item)
    return deduped[:12]


def lexical_query_tokens(text):
    raw = list(dict.fromkeys(keyword_text(text).split()))
    meaningful = [tok for tok in raw if tok not in LEXICAL_STOPWORDS and (len(tok) > 1 or tok.isdigit())]
    if not meaningful:
        meaningful = [tok for tok in raw if tok not in LEXICAL_STOPWORDS]
    return (meaningful or raw)[:96]


def retrieve(conn, question, prior, as_of, historical, *, context_state=None, plan=None):
    if not conn.execute(
        "SELECT 1 FROM kb_source WHERE parse_status='ok' LIMIT 1"
    ).fetchone():
        return []

    raw_history = normalize_history(prior)
    query_plan = plan or plan_query(question, raw_history, context_state)
    topic_switched = bool(query_plan.get("topic_switched"))
    history = [] if topic_switched else raw_history
    effective_context_state = {} if topic_switched else (context_state if isinstance(context_state, dict) else {})

    user_turns = [msg["content"] for msg in history if msg["role"] == "user"]
    previous_question = user_turns[-1] if user_turns else ""
    session_ctx = extract_session_context(question, history, effective_context_state, query_plan)
    case_mode = (bool(query_plan.get("case_lookup")) or is_case_lookup_question(question)) and not STANDARD.search(question)
    wants_rule = wants_statutory_penalty_rules(question)
    penalty_mode = is_penalty_question(question) and (not case_mode or wants_rule)
    overview_mode = (query_plan.get("intent") == "hierarchical_overview") or is_hierarchical_overview_question(question)
    colloquial_exp = query_plan.get("colloquial_expansions") or []

    lexical_parts = [question]
    if query_plan.get("intent") == "follow_up" and query_plan.get("rewritten_query"):
        lexical_parts.append(query_plan["rewritten_query"])
    if colloquial_exp:
        lexical_parts.append(" ".join(colloquial_exp))
    if session_ctx["inherited_subjects"]:
        lexical_parts.append(" ".join(session_ctx["inherited_subjects"]))
    if query_plan.get("intent") == "follow_up" and EXPORT_JUMP_RE.search(question):
        lexical_parts.append("出口食品 进口国 标准 合同要求 第九十九条 第二十六条 进出口商品检验")
    if penalty_mode:
        lexical_parts.append(penalty_expansion_terms(question, session_ctx))
        if session_ctx["metrics"]:
            lexical_parts.append(" ".join(session_ctx["metrics"][:3]))

    tokens = lexical_query_tokens(" ".join(lexical_parts))
    words = " | ".join("'" + token + "'" for token in tokens)
    references = standard_references(question)
    patterns = [re.escape(code).replace(r"\-", "-") + ("" if "-" in code else "(-[0-9]{4})?")
                for code in references]
    clause = CLAUSE.search(question)
    clause = clause.group() if clause else ""

    # Strictly isolate embeddings on topic_switch; only concatenate recent turns in follow_up mode
    if topic_switched:
        semantic_turns = [question]
    elif query_plan.get("intent") == "follow_up":
        semantic_turns = user_turns[-3:] + [question]
        if query_plan.get("rewritten_query") and query_plan["rewritten_query"] != question:
            semantic_turns.append(query_plan["rewritten_query"])
        if effective_context_state.get("process_grade"):
            semantic_turns.append("工艺与等级：" + "、".join(effective_context_state["process_grade"][:3]))
    else:
        semantic_turns = [question]

    if colloquial_exp:
        semantic_turns.append("相关专业指标：" + "、".join(colloquial_exp[:8]))
    if not topic_switched and session_ctx["inherited_subjects"] and not any(
        subj in question for subj in session_ctx["inherited_subjects"]
    ):
        semantic_turns.append("涉事食品：" + "、".join(session_ctx["inherited_subjects"]))
    if penalty_mode:
        semantic_turns.append("食品安全法 法律责任 第一百二十四条 食品安全法实施条例 第六十七条 没收违法所得 罚款 货值金额")
    context = "\n".join(part for part in semantic_turns if part)
    embedding = vector_literal(vectors(["为这个句子生成表示以用于检索相关文章：" + context[-1200:]])[0])

    if overview_mode and not patterns:
        stratified = retrieve_hierarchical_evidence(
            conn, question, session_ctx["subjects"], embedding, as_of, historical
        )
        if stratified:
            return stratified

    multi = len(patterns) > 1
    terms = focus_terms(question) if multi else []
    if not patterns:
        if topic_switched:
            subjects, topics = operational_context(question, [])
        else:
            subjects, topics = operational_context(question, history or previous_question)
            if not subjects and session_ctx["inherited_subjects"]:
                subjects = list(session_ctx["inherited_subjects"])
    else:
        subjects, topics = ([], [])

    dotted = {re.sub(r"\s", "", match) for match in DOTTED_CLAUSE.findall(question)}
    clause_pattern = ""
    if len(patterns) == len(dotted) == 1 and not re.search(r"比较|区别|对照|还有哪些|分别", question):
        number = "[[:blank:]]*[.][[:blank:]]*".join(dotted.pop().split("."))
        clause_pattern = r"(?m)^[[:blank:]　]*" + number + r"([[:blank:]　]|$)"
    groups = []
    exclude_lit = exclude_non_normative_literature(question)
    for group in ([pattern] for pattern in patterns) if multi else (patterns,):
        rows = conn.execute(SEARCH, (
            words, embedding, multi, clause_pattern, clause_pattern, subjects, topics, terms,
            exclude_lit,
            as_of, as_of, as_of, historical, as_of, as_of, group, group, not multi, clause, clause,
        )).fetchall()
        rows = [row for row in rows if row.get("clause_hit")] or rows
        selected = []
        for row in rows:
            relevant = row["similarity"] >= 0.52 or (row["keyword_match"] and (references or row["similarity"] >= 0.40))
            if not (row.get("clause_hit") or row.get("context_hits") or row["term_hit"] or row["scope_hit"]
                    or (not terms and relevant)):
                continue
            item = finalize_evidence_item(row, as_of)
            if multi:
                item["evidence_role"] = "术语命中" if row["term_hit"] else "标准范围" if row["scope_hit"] else "相关片段"
            selected.append(item)
        groups.append(selected)

    merged = [item for batch in zip_longest(*groups) for item in batch if item is not None]

    if penalty_mode and not patterns:
        penalty_items = retrieve_penalty_evidence(conn, embedding, as_of, historical, question, session_ctx)
        seen = set()
        combined = []
        for item in penalty_items + merged:
            cid = item.get("id")
            if cid in seen:
                continue
            seen.add(cid)
            combined.append(item)
        return rerank_candidates(question, combined, top_k=10)

    if EXPORT_JUMP_RE.search(question) and not patterns:
        export_items = retrieve_export_evidence(conn, embedding, as_of, historical)
        if export_items:
            seen = set()
            combined = []
            for item in export_items + merged:
                cid = item.get("id")
                if cid in seen:
                    continue
                seen.add(cid)
                combined.append(item)
            return rerank_candidates(question, combined, top_k=10)

    metric_requirement = METRIC_TOPIC.search(question) and re.search(r"标准要求|限量|限值|最低|最高", question)
    if not terms and (INDICATOR_CHECK_QUESTION.search(question) or metric_requirement) and not case_mode:
        merged = expand_indicator_table_chunks(conn, merged, question, session_ctx, as_of, historical)
        return rerank_candidates(question, merged, top_k=12)

    if case_mode and not wants_rule:
        return rerank_candidates(question, merged, top_k=3)

    return rerank_candidates(question, merged, top_k=8)


def implementation_standard(question):
    references = {standard_key(match.group()) for match in STANDARD.finditer(question)}
    if len(references) == 1 and IMPLEMENTATION_QUESTION.search(question) and not OTHER_STANDARD_QUESTIONS.search(question):
        standard = references.pop()
        if "-" in standard:
            return standard
    return None


def implementation_evidence(conn, standard, as_of):
    rows = conn.execute(
        f"""SELECT d.id, d.title, d.standard_no, d.version_label, d.scope_text, d.status,
                  d.publish_date, d.effective_date, d.withdrawn_date, d.file_uri, d.authority_level,
                  s.filename, s.id AS source_id, s.source_type, d.extra->>'issuer' AS issuer,
                  {DOCUMENT_KIND_SQL} AS document_kind, d.extra->>'data_issue' AS data_issue
           FROM kb_document d JOIN kb_source s ON s.id=d.source_id
           WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
             AND d.publish_date <= %s AND d.effective_date IS NOT NULL
             AND translate(regexp_replace(upper(d.standard_no), '[[:space:]]', '', 'g'), '—–－', '---')=%s
           ORDER BY (d.file_uri IS NULL), d.id""",
        (as_of, standard),
    ).fetchall()
    if not rows or len({row["effective_date"] for row in rows}) != 1:
        return None
    row = rows[0]
    withdrawn_dates = [item["withdrawn_date"] for item in rows if item.get("withdrawn_date")]
    withdrawn_date = withdrawn_dates[0] if withdrawn_dates else None
    expired = any((item["withdrawn_date"] <= as_of if item["withdrawn_date"] else item["status"] == "已废止/失效")
                  for item in rows)
    if row["effective_date"] > as_of:
        status = "即将实施"
    elif expired:
        status = "已废止/失效"
    else:
        status = "现行有效" if row["status"] in {"即将实施", "已废止/失效"} else row["status"]
    title = row["title"].removeprefix(row["standard_no"]).strip()
    summary = f'{row["standard_no"]}《{title}》于 {row["publish_date"]} 发布，实施日期为 {row["effective_date"]}'
    if withdrawn_date:
        summary += f'，废止日期为 {withdrawn_date}。'
    else:
        summary += '。'
    return {
        **row,
        "document_id": row["id"],
        "withdrawn_date": withdrawn_date,
        "status": status,
        "position": "标准发布日期与实施日期",
        "heading_path": None,
        "clause_no": None,
        "content": summary,
    }
