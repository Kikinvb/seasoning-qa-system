from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .ingest import CATEGORY_GROUPS, CATEGORY_GROUP_SQL, DOCUMENT_KIND_SQL


HEALTH_QUERY = f"""
SELECT d.id::text AS id, d.source_id::text AS source_id, d.external_doc_id,
       d.title, d.standard_no, d.authority_level,
       COALESCE(NULLIF(d.category, ''), s.category) AS category,
       {CATEGORY_GROUP_SQL} AS category_group,
       d.version_label, d.scope_text, d.status,
       d.publish_date, d.effective_date, d.withdrawn_date, d.file_uri,
       s.filename, s.publication, s.source_type,
       d.extra->>'issuer' AS issuer,
       {DOCUMENT_KIND_SQL} AS document_kind,
       d.extra->>'data_issue' AS data_issue,
       (SELECT count(*) FROM kb_chunk c WHERE c.document_id=d.id) AS chunks,
       (SELECT count(*) FROM kb_chunk c WHERE c.document_id=d.id AND c.review_reason IS NOT NULL) AS review_chunks,
       ARRAY(SELECT DISTINCT c.review_reason FROM kb_chunk c
             WHERE c.document_id=d.id AND c.review_reason IS NOT NULL
             ORDER BY c.review_reason LIMIT 3) AS review_reasons
FROM kb_document d
JOIN kb_source s ON s.id=d.source_id
WHERE s.parse_status='ok' AND s.archived_at IS NULL
  AND (%s::text IS NULL OR s.publication=%s)
  AND NOT (s.source_type='foodmate' AND EXISTS (
      SELECT 1 FROM kb_document split JOIN kb_source split_source ON split_source.id=split.source_id
      WHERE split.external_doc_id='classified:' || d.external_doc_id
        AND split_source.parse_status='ok' AND split_source.archived_at IS NULL
  ))
ORDER BY COALESCE(d.standard_no, d.title), d.id
"""


def _to_date(value):
    if value is None or isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        return date.fromisoformat(value.strip())
    return None


def classify_document_health(doc, as_of: date):
    c_issues = []
    b_issues = []
    codes = []

    review_chunks = int(doc.get("review_chunks") or 0)
    data_issue = (doc.get("data_issue") or "").strip()
    if review_chunks > 0:
        codes.append("review_chunks")
        reasons = "；".join(doc.get("review_reasons") or ())
        suffix = f"（{reasons}）" if reasons else ""
        c_issues.append(f"含 {review_chunks} 个待核对片段{suffix}")
    if data_issue:
        codes.append("data_issue")
        c_issues.append(f"数据问题：{data_issue}")

    publish_date = _to_date(doc.get("publish_date"))
    effective_date = _to_date(doc.get("effective_date"))
    withdrawn_date = _to_date(doc.get("withdrawn_date"))
    status = (doc.get("status") or "页面未明示").strip()
    authority_level = (doc.get("authority_level") or "").strip()

    if publish_date and effective_date and publish_date > effective_date:
        codes.append("invalid_date_order")
        b_issues.append("发布日期晚于实施日期")
    if publish_date and withdrawn_date and publish_date > withdrawn_date:
        if "invalid_date_order" not in codes:
            codes.append("invalid_date_order")
        b_issues.append("发布日期晚于废止日期")
    if effective_date and withdrawn_date and effective_date > withdrawn_date:
        if "invalid_date_order" not in codes:
            codes.append("invalid_date_order")
        b_issues.append("实施日期晚于废止日期")

    if status == "即将实施" and effective_date is not None and effective_date <= as_of:
        codes.append("stale_upcoming_status")
        b_issues.append(f"已到实施日期（{effective_date}），状态仍为即将实施")
    if status == "已废止/失效" and withdrawn_date is None:
        codes.append("missing_withdrawn_date")
        b_issues.append("状态为已废止/失效，但缺少废止日期")
    if status == "现行有效" and withdrawn_date is not None and withdrawn_date <= as_of:
        codes.append("stale_active_status")
        b_issues.append(f"已过废止日期（{withdrawn_date}），状态仍为现行有效")

    is_reference = authority_level == "文献资料" or status == "参考信息（非规范文件）"
    if not is_reference:
        if status == "页面未明示":
            codes.append("unknown_status")
            b_issues.append("效力状态为页面未明示")
        if publish_date is None:
            codes.append("missing_publish_date")
            b_issues.append("缺少发布日期")
        if effective_date is None:
            codes.append("missing_effective_date")
            b_issues.append("缺少实施日期")

    grade = "C" if c_issues else "B" if b_issues else "A"
    return {
        "grade": grade,
        "issues": [*c_issues, *b_issues],
        "issue_codes": codes,
    }


def summarize_documents_health(rows, as_of: date, *, include_documents=False):
    by_grade = {"A": 0, "B": 0, "C": 0}
    by_publication = {"published": 0, "draft": 0, "disabled": 0}
    by_category_group = {
        group: {"total": 0, "A": 0, "B": 0, "C": 0}
        for group in CATEGORY_GROUPS
    }
    issue_counts = Counter()
    evaluated = []
    total_review_chunks = 0

    for row in rows:
        health = classify_document_health(row, as_of)
        grade = health["grade"]
        by_grade[grade] += 1
        pub = row.get("publication") or "draft"
        by_publication[pub] = by_publication.get(pub, 0) + 1
        group = row.get("category_group") or "其他业务资料"
        bucket = by_category_group.setdefault(group, {"total": 0, "A": 0, "B": 0, "C": 0})
        bucket["total"] += 1
        bucket[grade] += 1
        total_review_chunks += int(row.get("review_chunks") or 0)
        for code in health["issue_codes"]:
            issue_counts[code] += 1

        item = {
            **row,
            "publish_date": str(row["publish_date"]) if row.get("publish_date") else None,
            "effective_date": str(row["effective_date"]) if row.get("effective_date") else None,
            "withdrawn_date": str(row["withdrawn_date"]) if row.get("withdrawn_date") else None,
            "grade": grade,
            "issues": health["issues"],
            "issue_codes": health["issue_codes"],
        }
        evaluated.append(item)

    grade_order = {"C": 0, "B": 1, "A": 2}
    attention_items = sorted(
        (item for item in evaluated if item["grade"] != "A"),
        key=lambda item: (grade_order[item["grade"]], -(item.get("review_chunks") or 0), item.get("standard_no") or item["title"]),
    )

    report = {
        "as_of": str(as_of),
        "total_documents": len(evaluated),
        "total_review_chunks": total_review_chunks,
        "by_grade": by_grade,
        "by_publication": by_publication,
        "by_category_group": {k: v for k, v in by_category_group.items() if v["total"] > 0},
        "issue_counts": dict(issue_counts),
        "attention_count": len(attention_items),
        "attention_items": attention_items,
    }
    if include_documents:
        report["documents"] = evaluated
    return report


def audit_knowledge_base(conn, as_of: date | None = None, *, publication: str | None = None, include_documents=False):
    target_date = as_of or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    pub_filter = None if publication in (None, "", "all") else publication
    rows = conn.execute(HEALTH_QUERY, (pub_filter, pub_filter)).fetchall()
    return summarize_documents_health(rows, target_date, include_documents=include_documents)


ISSUE_LABELS = {
    "review_chunks": "含待核对异常表格/片段",
    "data_issue": "原始采集数据异常标记",
    "invalid_date_order": "发布/实施/废止日期顺序冲突",
    "stale_upcoming_status": "已到实施日但状态仍为即将实施",
    "missing_withdrawn_date": "已废止文档缺少废止日期",
    "stale_active_status": "已过废止日但状态仍为现行有效",
    "unknown_status": "规范性文件效力状态未明示",
    "missing_publish_date": "规范性文件缺少发布日期",
    "missing_effective_date": "规范性文件缺少实施日期",
}


def render_health_markdown(report):
    lines = [
        "# 知识库健康体检与分级报告",
        "",
        f"- **体检基准日期**：`{report['as_of']}`",
        f"- **入库文档总数**：`{report['total_documents']}` 份（已发布 `{report['by_publication'].get('published', 0)}` / 草稿 `{report['by_publication'].get('draft', 0)}` / 已停用 `{report['by_publication'].get('disabled', 0)}`）",
        f"- **待核对切片总数**：`{report['total_review_chunks']}` 条",
        f"- **质量分级汇总**：",
        f"  - **A 级（干净可发布）**：`{report['by_grade']['A']}` 份",
        f"  - **B 级（缺日期或状态需核对）**：`{report['by_grade']['B']}` 份",
        f"  - **C 级（含待核对异常片段）**：`{report['by_grade']['C']}` 份",
        "",
        "## 一、按知识目录分类统计",
        "",
        "| 分类组 | 总数 | A 级（干净） | B 级（元数据待核） | C 级（片段待核） |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for group, counts in report["by_category_group"].items():
        lines.append(f"| {group} | {counts['total']} | {counts['A']} | {counts['B']} | {counts['C']} |")

    lines.extend(["", "## 二、问题类型分布", ""])
    if not report["issue_counts"]:
        lines.append("当前未发现任何 B/C 级质量问题。")
    else:
        lines.extend(["| 问题编码 | 说明 | 涉及文档数 |", "| --- | --- | ---: |"])
        for code, count in sorted(report["issue_counts"].items(), key=lambda pair: (-pair[1], pair[0])):
            lines.append(f"| `{code}` | {ISSUE_LABELS.get(code, code)} | {count} |")

    lines.extend(["", "## 三、需关注/待治理文档明细（C 级优先）", ""])
    if not report["attention_items"]:
        lines.append("全部文档均达到 A 级标准。")
    else:
        lines.extend(["| 分级 | 分类组 | 文号/标准号 | 标题 | 当前状态 | 发布/实施/废止日期 | 具体问题 |",
                      "| --- | --- | --- | --- | --- | --- | --- |"])
        for item in report["attention_items"]:
            dates = " / ".join([
                item.get("publish_date") or "-",
                item.get("effective_date") or "-",
                item.get("withdrawn_date") or "-",
            ])
            issues = "；".join(item["issues"]).replace("|", r"\|")
            title = (item["title"] or "").replace("|", r"\|")
            std = (item.get("standard_no") or "-").replace("|", r"\|")
            lines.append(
                f"| **{item['grade']}** | {item['category_group']} | {std} | {title} | {item['status']} | {dates} | {issues} |"
            )
    lines.append("")
    return "\n".join(lines)
