import re

from .ingest import CLAUSE, STANDARD, keyword_text, standard_key, vector_literal, vectors

IMPLEMENTATION_QUESTION = re.compile(
    r"(?:实施|生效)(?:日期|时间|了[吗么]|[了吗呢]|没有)|"
    r"(?:是否(?:已经?)?|有无|何时|几时|什么时候|哪[天日]|已经|开始)(?:正式)?(?:实施|生效)"
)
OTHER_STANDARD_QUESTIONS = re.compile(r"限量|最低|最高|指标|检验|检测|要求|适用|区别|替代|替换|废止")
REGULATORY_QUESTION = re.compile(
    r"国家标准|国标|食品安全标准|强制性标准|哪[个条]标准|法定|法规|是否合规|按\S{0,30}标准|"
    r"(?:最低|最高).{0,12}(?:限量|含量|指标|总酸)|(?:限量|含量|指标|总酸).{0,12}(?:最低|最高)"
)

SEARCH = """
WITH query AS (
    SELECT to_tsquery('simple', %s) AS words, %s::vector AS embedding
),
eligible AS MATERIALIZED (
    SELECT c.id, c.embedding, c.keywords, c.clause_no, d.standard_no
    FROM kb_chunk c
    JOIN kb_document d ON d.id=c.document_id
    JOIN kb_source s ON s.id=d.source_id
    WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
      AND c.review_reason IS NULL
      AND (NOT %s OR (coalesce(d.authority_level, '') <> '文献资料'
                     AND d.status <> '参考信息（非规范文件）'))
      AND (d.publish_date IS NULL OR d.publish_date <= %s)
      AND (
        (d.status NOT IN ('已废止/失效', '即将实施') AND (d.effective_date IS NULL OR d.effective_date <= %s))
        OR (%s AND d.effective_date <= %s)
        OR (d.status='即将实施' AND d.effective_date <= %s)
      )
      AND (cardinality(%s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM unnest(%s::text[]) AS wanted(pattern)
          WHERE translate(regexp_replace(upper(coalesce(d.standard_no, '')), '[[:space:]]', '', 'g'), '—–－', '---')
              SIMILAR TO wanted.pattern
             OR (coalesce(d.standard_no, '') = '' AND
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
    ) matches GROUP BY id ORDER BY score DESC, id LIMIT 8
)
SELECT c.id, c.content, c.position, c.clause_no, c.heading_path,
       d.title, d.standard_no, d.version_label, d.scope_text, d.status,
       d.effective_date, d.file_uri, d.authority_level, s.filename, s.id AS source_id,
       (1 - (c.embedding <=> q.embedding)) AS similarity, c.keywords @@ q.words AS keyword_match
FROM ranked r
JOIN kb_chunk c ON c.id=r.id
JOIN kb_document d ON d.id=c.document_id
JOIN kb_source s ON s.id=d.source_id CROSS JOIN query q
ORDER BY r.score DESC, c.id
"""


def retrieve(conn, question, prior, as_of, historical):
    if not conn.execute(
        "SELECT 1 FROM kb_source WHERE parse_status='ok' LIMIT 1"
    ).fetchone():
        return []
    tokens = list(dict.fromkeys(keyword_text(question).split()))[:80]
    words = " | ".join("'" + token + "'" for token in tokens)
    references = list(dict.fromkeys(standard_key(match.group()) for match in STANDARD.finditer(question)))
    patterns = [re.escape(code).replace(r"\-", "-") + ("" if "-" in code else "(-[0-9]{4})?")
                for code in references]
    clause = CLAUSE.search(question)
    clause = clause.group() if clause else ""
    context = f"{prior[-1]}\n{question}" if prior else question
    embedding = vector_literal(vectors(["为这个句子生成表示以用于检索相关文章：" + context[-1000:]])[0])
    rows = conn.execute(SEARCH, (
        words, embedding, requires_standard_evidence(question), as_of, as_of, historical, as_of, as_of,
        patterns, patterns, clause, clause,
    )).fetchall()
    return [
        {key: value for key, value in row.items() if key not in {"similarity", "keyword_match"}}
        for row in rows if row["similarity"] >= 0.52 or (row["keyword_match"] and (references or row["similarity"] >= 0.40))
    ]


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
        """SELECT d.id, d.title, d.standard_no, d.version_label, d.scope_text, d.status,
                  d.publish_date, d.effective_date, d.file_uri, d.authority_level,
                  s.filename, s.id AS source_id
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
    expired = any(item["status"] == "已废止/失效" for item in rows)
    status = "即将实施" if row["effective_date"] > as_of else "已废止/失效" if expired else row["status"]
    if status == "即将实施" and row["effective_date"] <= as_of:
        status = "已实施"
    return {
        **row, "status": status, "position": "标准发布日期与实施日期",
        "heading_path": None, "clause_no": None,
        "content": f'{row["standard_no"]}《{row["title"].removeprefix(row["standard_no"]).strip()}》'
                   f'于 {row["publish_date"]} 发布，实施日期为 {row["effective_date"]}。',
    }

