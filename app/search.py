import re
from itertools import zip_longest

from .ingest import CLAUSE, DOCUMENT_KIND_SQL, STANDARD, keyword_text, standard_key, vector_literal, vectors

IMPLEMENTATION_QUESTION = re.compile(
    r"(?:实施|生效)(?:日期|时间|了[吗么]|[了吗呢]|没有)|"
    r"(?:是否(?:已经?)?|有无|何时|几时|什么时候|哪[天日]|已经|开始)(?:正式)?(?:实施|生效)"
)
OTHER_STANDARD_QUESTIONS = re.compile(r"限量|最低|最高|指标|检验|检测|要求|适用|区别|替代|替换|废止")
REGULATORY_QUESTION = re.compile(
    r"国家标准|国标|食品安全标准|强制性标准|哪[个条]标准|法定|法规|是否合规|按\S{0,30}标准|"
    r"(?:最低|最高).{0,12}(?:限量|含量|指标|总酸)|(?:限量|含量|指标|总酸).{0,12}(?:最低|最高)"
)
BRACKETED_TERM = re.compile(r"([\u3400-\u9fff]{2})\s*[\[［]([a-zA-Z0-9]{1,4})[\]］]\s*([\u3400-\u9fff])")
DOTTED_CLAUSE = re.compile(r"第\s*(\d+(?:\s*\.\s*\d+)+)\s*条")
PROVINCE = re.compile(
    r"北京|天津|河北|山西|内蒙古|辽宁|吉林|黑龙江|上海|江苏|浙江|安徽|福建|"
    r"江西|山东|河南|湖北|湖南|广东|广西|海南|重庆|四川|贵州|云南|西藏|"
    r"陕西|甘肃|青海|宁夏|新疆"
)
PRODUCT_TOPIC = re.compile(r"香辛料|火锅底料|低钠盐|食用盐|食醋|熏醋|酱油|调味料|调味粉")
PROCESS_TOPIC = re.compile(r"出厂检验|必检|抽检|组批|留样|标签标识|审核机制|主体责任")
FOLLOW_UP = re.compile(r"^(?:那|那么)[，、\s]*|(?:上述|刚才|上一[轮问]|另外[一二两三几]项|[这那][一二两三几]?项)")
SAMPLING_FREQUENCY = re.compile(r"(?:多久|多长时间|几批).{0,6}抽(?:样|查|检|[一1]次)")

SEARCH = f"""
WITH query AS (
    SELECT to_tsquery('simple', %s) AS words, %s::vector AS embedding
),
eligible AS MATERIALIZED (
    SELECT c.id, c.embedding, c.keywords, c.clause_no, d.standard_no,
           (%s AND c.content ~ '(^|[\n\r])[[:blank:]]*1[[:blank:]　]*范围') AS scope_hit,
           (%s <> '' AND c.content ~ %s) AS clause_hit,
           CASE WHEN EXISTS (
                    SELECT 1 FROM unnest(%s::text[]) AS subject(term) WHERE strpos(d.title, term) > 0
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
    SELECT e.id, row_number() OVER (ORDER BY e.embedding <=> q.embedding, e.id) AS rank
    FROM eligible e CROSS JOIN query q ORDER BY rank LIMIT 30
),
lexical AS (
    SELECT e.id, row_number() OVER (
        ORDER BY (coalesce(e.clause_no, '') = %s) DESC, ts_rank_cd(e.keywords, q.words) DESC, e.id
    ) AS rank
    FROM eligible e CROSS JOIN query q
    WHERE e.keywords @@ q.words OR e.clause_no = %s
    ORDER BY rank LIMIT 30
),
ranked AS (
    SELECT id, sum(score) AS score FROM (
        SELECT id, 1.0 / (30 + rank) AS score FROM semantic
        UNION ALL
        SELECT id, 1.0 / (30 + rank) AS score FROM lexical
        UNION ALL
        SELECT id, CASE WHEN clause_hit THEN 2.0 WHEN term_hit THEN 1.0 ELSE 0.5 END
        FROM eligible WHERE clause_hit OR term_hit OR scope_hit
        UNION ALL
        SELECT id, 0.15 + context_hits * 0.05 FROM eligible WHERE context_hits > 0
    ) matches GROUP BY id ORDER BY score DESC, id LIMIT 8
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


def standard_references(question):
    return list(dict.fromkeys(standard_key(match.group()) for match in STANDARD.finditer(question)))


def focus_terms(question):
    return list(dict.fromkeys(f"{left}[{marker.lower()}]{right}"
                             for left, marker, right in BRACKETED_TERM.findall(question)))


def operational_context(question, previous_question=""):
    topics = list(dict.fromkeys(PROCESS_TOPIC.findall(question)))
    if "抽检" not in topics and SAMPLING_FREQUENCY.search(question):
        topics.append("抽检")
    subjects = operational_subjects(question)
    if topics and not subjects and previous_question and FOLLOW_UP.search(question):
        subjects = operational_subjects(previous_question)
    return subjects, topics


def operational_subjects(question):
    regions = PROVINCE.findall(question) if re.search(r"当地|地方|监管|通知", question) else []
    return list(dict.fromkeys(regions or PRODUCT_TOPIC.findall(question)))


def retrieve(conn, question, prior, as_of, historical):
    if not conn.execute(
        "SELECT 1 FROM kb_source WHERE parse_status='ok' LIMIT 1"
    ).fetchone():
        return []
    tokens = list(dict.fromkeys(keyword_text(question).split()))[:80]
    words = " | ".join("'" + token + "'" for token in tokens)
    references = standard_references(question)
    patterns = [re.escape(code).replace(r"\-", "-") + ("" if "-" in code else "(-[0-9]{4})?")
                for code in references]
    clause = CLAUSE.search(question)
    clause = clause.group() if clause else ""
    previous_question = prior[-1] if prior else ""
    context = f"{previous_question}\n{question}" if previous_question else question
    embedding = vector_literal(vectors(["为这个句子生成表示以用于检索相关文章：" + context[-1000:]])[0])
    multi = len(patterns) > 1
    terms = focus_terms(question) if multi else []
    subjects, topics = operational_context(question, previous_question) if not patterns else ([], [])
    dotted = {re.sub(r"\s", "", match) for match in DOTTED_CLAUSE.findall(question)}
    clause_pattern = ""
    if len(patterns) == len(dotted) == 1 and not re.search(r"比较|区别|对照|还有哪些|分别", question):
        number = "[[:blank:]]*[.][[:blank:]]*".join(dotted.pop().split("."))
        clause_pattern = r"(?m)^[[:blank:]　]*" + number + r"([[:blank:]　]|$)"
    groups = []
    for group in ([pattern] for pattern in patterns) if multi else (patterns,):
        rows = conn.execute(SEARCH, (
            words, embedding, multi, clause_pattern, clause_pattern, subjects, topics, terms,
            requires_standard_evidence(question),
            as_of, as_of, as_of, historical, as_of, as_of, group, group, not multi, clause, clause,
        )).fetchall()
        rows = [row for row in rows if row.get("clause_hit")] or rows
        selected = []
        for row in rows:
            relevant = row["similarity"] >= 0.52 or (row["keyword_match"] and (references or row["similarity"] >= 0.40))
            if not (row.get("clause_hit") or row.get("context_hits") or row["term_hit"] or row["scope_hit"]
                    or (not terms and relevant)):
                continue
            item = {key: value for key, value in row.items()
                    if key not in {"similarity", "keyword_match", "term_hit", "scope_hit", "clause_hit", "context_hits"}}
            if multi:
                item["evidence_role"] = "术语命中" if row["term_hit"] else "标准范围" if row["scope_hit"] else "相关片段"
            selected.append(item)
        groups.append(selected)
    return [item for batch in zip_longest(*groups) for item in batch if item is not None][:8]


def requires_standard_evidence(question):
    return bool(STANDARD.search(question) or REGULATORY_QUESTION.search(question))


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
    expired = any((item["withdrawn_date"] <= as_of if item["withdrawn_date"] else item["status"] == "已废止/失效")
                  for item in rows)
    status = "即将实施" if row["effective_date"] > as_of else "已废止/失效" if expired else row["status"]
    if status == "已废止/失效" and not expired:
        status = "已实施"
    if status == "即将实施" and row["effective_date"] <= as_of:
        status = "已实施"
    return {
        **row, "status": status, "position": "标准发布日期与实施日期",
        "heading_path": None, "clause_no": None,
        "content": f'{row["standard_no"]}《{row["title"].removeprefix(row["standard_no"]).strip()}》'
                   f'于 {row["publish_date"]} 发布，实施日期为 {row["effective_date"]}。',
    }

