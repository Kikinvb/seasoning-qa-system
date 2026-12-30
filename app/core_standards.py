"""Reviewed table extracts for direct, current national food safety limit queries."""
import csv
import re
from pathlib import Path

from .search import METRIC_TOPIC, PRODUCT_TOPIC


with Path(__file__).with_suffix(".csv").open(encoding="utf-8-sig", newline="") as source:
    ROWS = {row["metric"]: row for row in csv.DictReader(source) if row["status"] == "现行有效"}


def lookup_limits(question, as_of, context):
    # Leave grades, specific editions, sample judgments and mixed questions to retrieval.
    q = question.strip()
    if re.search(r"[\d\n]|GB/T|等级|[特一二三]级|质量|企业|地方|检测|方法|判定|合格|超标|处罚|案例|国外|出口|进口|以前|历史|旧版|配制|复合|酱油膏", q, re.I):
        return None
    foods = set(PRODUCT_TOPIC.findall(q))
    if not foods and re.match(r"^(那|那么|还有|再问|苯甲酸|脱氢乙酸|氨基酸态氮|总酸)", q):
        foods = set(context.get("food") or [])
    metrics = list(dict.fromkeys(re.sub(r"及其钠盐$|钠$", "", m) for m in METRIC_TOPIC.findall(q)))
    if not metrics or not foods or any(m not in ROWS for m in metrics):
        return None
    if foods == {"甜醋"}:
        foods = {"食醋"}
    if {ROWS[m]["food"] for m in metrics} != foods or len(foods) != 1:
        return None
    remaining = METRIC_TOPIC.sub("", PRODUCT_TOPIC.sub("", q))
    remaining = re.sub(r"食品安全国家标准|国家标准|国家|现行|最新|目前|现在|标准|国标|强制性|我国|国内|"
                       r"酿造|要求|规定|指标|限量|限值|含量|使用量|用量|最低|最高|最大|最小|允许|添加|使用|"
                       r"能否|可以|多少|是什么|分别|请问|请查|请|那|还有|再问|不得|低于|超过|及其钠盐|"
                       r"[、，。？?,：:\s和与及的中对为是多少呢吗么有能用在]", "", remaining)
    if remaining:
        return None
    citations, lines = [], []
    for metric in metrics:
        row = ROWS[metric]
        number, position, content = row["doc_number"], row["section"], row["content"]
        effective = row["effective_at"]
        if as_of.isoformat() < effective:
            return None
        citations.append(dict(id=row["entry_id"], standard_no=number, title=row["doc_title"],
                              source_id=row["doc_id"], position=position, content=content, effective_date=effective,
                              publish_date=row["published_at"], withdrawn_date=None,
                              status=row["status"], file_uri=row["source_url"], version_label=number,
                              scope_text=row["scope"], heading_path="标准表格摘编", authority_level="国家标准"))
        lines.append(f"{content}依据 {number} {position} [{len(citations)}]。")
    return "\n\n".join(lines), citations
