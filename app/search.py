import logging
import os
import re
from itertools import zip_longest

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
PENALTY_QUESTION = re.compile(
    r"处罚|怎么罚|如何罚|罚款|没收|吊销.{0,6}许可证|法律责任|违法.{0,10}(?:责任|后果|处理|处罚)|行政处罚|追责|赔偿"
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
    r"香辛料|火锅底料|低钠盐|茶卡盐|加碘盐|食用盐|食盐|熏醋|陈醋|甜醋|香醋|米醋|白醋|食醋|"
    r"酱油|蚝油|料酒|味精|鸡精|鸡粉|鸡汁|豆瓣酱|辣椒酱|甜面酱|黄豆酱|芝麻酱|花生酱|番茄酱|"
    r"腐乳|鱼露|虾油|花椒|八角|胡椒|孜然|桂皮|复合调味料|复合调味酱|调味料|调味粉|调味酱|调味油"
)
METRIC_TOPIC = re.compile(
    r"氨基酸态氮|可溶性无盐固形物|全氮|铵盐|总酸|不挥发酸|游离矿酸|氯化钾|氯化钠|碘|"
    r"水分|总灰分|酸不溶性灰分|净含量|感官|菌落总数|大肠菌群|沙门氏菌|金黄色葡萄球菌|副溶血性弧菌|致病菌|"
    r"苯并\s*[\[［]a[\]］]\s*芘|苯并芘|黄曲霉毒素|脱氧雪腐镰刀菌烯醇|T-2毒素|铅|总砷|无机砷|镉|总汞|"
    r"谷氨酸钠|呈味核苷酸二钠|三氯丙醇|乙二胺四乙酸铁钠|食品添加剂|防腐剂|苯甲酸|山梨酸|甜味剂",
    re.I,
)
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
SELECT c.id, c.content, c.position, c.clause_no, c.heading_path,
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
SELECT c.id, c.content, c.position, c.clause_no, c.heading_path,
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


def extract_session_context(question, prior):
    history = normalize_history(prior)
    direct_subjects = operational_subjects(question)
    inherited_subjects = []
    if not direct_subjects and history and (FOLLOW_UP.search(question) or CONTINUATION_INTENT.search(question)):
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
    noncompliance = bool(NONCOMPLIANCE_SIGNAL.search(question))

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
        if NONCOMPLIANCE_SIGNAL.search(text):
            noncompliance = True

    return {
        "subjects": subjects,
        "inherited_subjects": inherited_subjects,
        "metrics": metrics or prior_metrics[:5],
        "prior_metrics": prior_metrics[:5],
        "prior_standards": prior_standards[:4],
        "prior_measurements": prior_measurements[:5],
        "noncompliance": noncompliance,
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


def is_hierarchical_overview_question(question):
    if STANDARD.search(question):
        return False
    if HIERARCHICAL_OVERVIEW_QUESTION.search(question):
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
                     OR strpos(coalesce(d.category, ''), s_term.term) > 0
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
    if not supplements:
        return selected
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


def retrieve(conn, question, prior, as_of, historical):
    if not conn.execute(
        "SELECT 1 FROM kb_source WHERE parse_status='ok' LIMIT 1"
    ).fetchone():
        return []

    history = normalize_history(prior)
    user_turns = [msg["content"] for msg in history if msg["role"] == "user"]
    previous_question = user_turns[-1] if user_turns else ""
    session_ctx = extract_session_context(question, history)
    penalty_mode = is_penalty_question(question)
    overview_mode = is_hierarchical_overview_question(question)

    lexical_parts = [question]
    if session_ctx["inherited_subjects"]:
        lexical_parts.append(" ".join(session_ctx["inherited_subjects"]))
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

    semantic_turns = user_turns[-3:] + [question]
    if session_ctx["inherited_subjects"] and not any(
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
    subjects, topics = operational_context(question, history or previous_question) if not patterns else ([], [])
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

    if not multi and INDICATOR_CHECK_QUESTION.search(question):
        merged = expand_indicator_table_chunks(conn, merged, question, session_ctx, as_of, historical)
        return rerank_candidates(question, merged, top_k=12)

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
        "withdrawn_date": withdrawn_date,
        "status": status,
        "position": "标准发布日期与实施日期",
        "heading_path": None,
        "clause_no": None,
        "content": summary,
    }
