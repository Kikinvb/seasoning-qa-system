import re
import unicodedata

from .ingest import STANDARD, standard_key
from .search import METRIC_TOPIC, PRODUCT_TOPIC

VALID_GAP_STATUSES = ("open", "resolved", "ignored")
GAP_STATUS_LABELS = {
    "open": "待补齐",
    "resolved": "已补齐",
    "ignored": "已忽略",
}


def _clean_text(value: str | None, max_len: int = 500) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    return re.sub(r"\s+", " ", text)[:max_len]


def _normalize_question_token(question: str) -> str:
    text = unicodedata.normalize("NFKC", question or "").lower()
    text = re.sub(r"[\s，。！？、；：“”‘’\"'()（）\[\]【】<>《》?!/\\|·—–－-]+", "", text)
    return text[:120]


def extract_gap_fields(question: str, *, standard_no: str | None = None, product_topic: str | None = None):
    cleaned_question = _clean_text(question, 1000) or ""
    std = _clean_text(standard_no, 200)
    if not std and cleaned_question:
        match = STANDARD.search(cleaned_question)
        if match:
            std = match.group().strip()

    topic = _clean_text(product_topic, 200)
    if not topic and cleaned_question:
        topics = list(dict.fromkeys(PRODUCT_TOPIC.findall(cleaned_question)))
        if topics:
            topic = "、".join(topics[:3])[:200]

    return cleaned_question, std, topic


def normalize_gap_key(
    question: str,
    *,
    standard_no: str | None = None,
    product_topic: str | None = None,
) -> str:
    cleaned_question, std, topic = extract_gap_fields(
        question, standard_no=standard_no, product_topic=product_topic
    )
    if std:
        return f"std:{standard_key(std)}"
    metrics = list(dict.fromkeys(m.strip().lower() for m in METRIC_TOPIC.findall(cleaned_question)))
    if topic and metrics:
        return f"topic:{topic}:{'+'.join(metrics[:2])}"[:180]
    norm_q = _normalize_question_token(cleaned_question)
    if topic:
        return f"topic:{topic}:{norm_q[:80]}"[:180]
    return f"q:{norm_q or 'unknown'}"[:180]


def record_kb_gap(
    conn,
    question: str,
    *,
    standard_no: str | None = None,
    product_topic: str | None = None,
    web_fallback_used: bool = False,
    increment_hit: bool = True,
    normalized_key: str | None = None,
):
    """Idempotently record or update a missing-knowledge gap entry in kb_gap_log."""
    cleaned_question, std, topic = extract_gap_fields(
        question, standard_no=standard_no, product_topic=product_topic
    )
    if not cleaned_question and not normalized_key and not std:
        return None
    if not std and not topic and cleaned_question == "脱氢乙酸 保质期 过期":
        return None
    key = (normalized_key or "").strip()[:180] or normalize_gap_key(
        cleaned_question, standard_no=std, product_topic=topic
    )
    sample = cleaned_question or std or topic or key
    hit_delta = 1 if increment_hit else 0
    return conn.execute(
        """INSERT INTO kb_gap_log (
               normalized_key, sample_question, standard_no, product_topic,
               hit_count, web_fallback_used, status
           )
           VALUES (%s, %s, %s, %s, 1, %s, 'open')
           ON CONFLICT (normalized_key) DO UPDATE SET
               hit_count = kb_gap_log.hit_count + %s,
               sample_question = COALESCE(NULLIF(kb_gap_log.sample_question, ''), EXCLUDED.sample_question),
               standard_no = COALESCE(kb_gap_log.standard_no, EXCLUDED.standard_no),
               product_topic = COALESCE(kb_gap_log.product_topic, EXCLUDED.product_topic),
               web_fallback_used = kb_gap_log.web_fallback_used OR EXCLUDED.web_fallback_used,
               status = CASE
                   WHEN %s > 0 AND kb_gap_log.status = 'resolved' THEN 'open'
                   ELSE kb_gap_log.status
               END,
               last_seen_at = now()
           RETURNING id, normalized_key, sample_question, standard_no, product_topic,
                     hit_count, web_fallback_used, status, first_seen_at, last_seen_at""",
        (key, sample, std, topic, bool(web_fallback_used), hit_delta, hit_delta),
    ).fetchone()


def list_kb_gaps(conn, *, status: str = "", q: str = ""):
    status_filter = (status or "").strip().lower()
    if status_filter == "all":
        status_filter = ""
    if status_filter and status_filter not in VALID_GAP_STATUSES:
        raise ValueError("无效的待补书单状态筛选参数。")
    keyword = re.sub(r"\s+", "", (q or "").strip().lower()).translate(str.maketrans("—–－", "---"))

    count_rows = conn.execute(
        "SELECT status, count(*) AS cnt FROM kb_gap_log GROUP BY status"
    ).fetchall()
    counts = {"total": 0, "open": 0, "resolved": 0, "ignored": 0}
    for row in count_rows:
        st = row["status"]
        cnt = int(row["cnt"] or 0)
        counts["total"] += cnt
        if st in counts:
            counts[st] = cnt

    rows = conn.execute(
        """SELECT id, normalized_key, sample_question, standard_no, product_topic,
                  hit_count, web_fallback_used, status, first_seen_at, last_seen_at
           FROM kb_gap_log
           WHERE (%s = '' OR status = %s)
             AND (%s = '' OR strpos(
                 translate(regexp_replace(lower(
                     COALESCE(standard_no, '') || ' ' || COALESCE(product_topic, '') || ' ' ||
                     COALESCE(sample_question, '') || ' ' || COALESCE(normalized_key, '')
                 ), '[[:space:]]', '', 'g'), '—–－', '---'),
                 %s
             ) > 0)
           ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'resolved' THEN 1 ELSE 2 END,
                    hit_count DESC, last_seen_at DESC, id DESC
           LIMIT 200""",
        (status_filter, status_filter, keyword, keyword),
    ).fetchall()
    return {"items": rows, "counts": counts}


def update_kb_gap_status(conn, gap_id: int, status: str):
    next_status = (status or "").strip().lower()
    if next_status not in VALID_GAP_STATUSES:
        raise ValueError("无效的待补书单状态，可选值：open、resolved、ignored。")
    return conn.execute(
        """UPDATE kb_gap_log
           SET status=%s
           WHERE id=%s
           RETURNING id, normalized_key, sample_question, standard_no, product_topic,
                     hit_count, web_fallback_used, status, first_seen_at, last_seen_at""",
        (next_status, gap_id),
    ).fetchone()


def delete_kb_gap(conn, gap_id: int):
    return conn.execute(
        """DELETE FROM kb_gap_log
           WHERE id=%s
           RETURNING id, normalized_key, sample_question, standard_no, product_topic""",
        (gap_id,),
    ).fetchone()
