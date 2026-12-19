"""Collect Foodmate's publicly listed standards data for seasonings."""

import argparse
import csv
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pymupdf
import requests
from bs4 import BeautifulSoup

from collector import BEIJING, LIMITS_REVIEW_NOTE, Collector, write_markdown_report, write_records, write_report
from foodmate_standards import (
    export_verified_pdfs, fetch_standard_pdf, previous_pdf_results, read_catalog, save_evidence,
    standard_number, verify_pdf_cover,
)


SOURCES = {
    "2760": ("2024", "食品添加剂使用标准", "/category.html", "最大使用量"),
    "2761": ("2017", "食品中真菌毒素限量", "/category/index.html", "限量"),
    "2762": ("2025", "食品中污染物限量", "/category/index.html", "限量"),
    "2763": ("2026", "食品中农药最大残留限量", "/category.html", "最大残留"),
    "31650": ("2019", "食品中兽药最大残留限量", "/veterinary/species/lists.html", "最大残留"),
}
PUBLIC_ORIGINALS = {
    "2760": ("https://gdgrain.gd.gov.cn/attachment/0/561/561845/4506199.pdf", "2024-02-08", "2025-02-08"),
    "2761": ("https://www.weihai.gov.cn/attach/0/5c1ee92d06494af48d50aaf74f7daea6.pdf", "2017-03-17", "2017-09-17"),
    "2762": (
        "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/202511/P020251117337010015987.pdf",
        "2025-09-02", "2026-09-02",
    ),
    "2763": ("https://news.foodmate.net/file/upload/202602/26/11-43-12-51-564860.pdf", "2026-02-12", "2026-03-01"),
    "31650": (
        "https://nyj.ezhou.gov.cn/xxgk/zc/qtzdgkwj12/202309/P020230920426244176713.pdf",
        "2019-09-06", "2020-04-01",
    ),
}
ORIGINAL_NOTES = {"2763": "公开发布附件的封面标注「参考件」"}
STANDARD_INDEX = "https://down.foodmate.net/standard/index.html"
STANDARD_CATALOG = "https://down.foodmate.net/info/sort/5/15386.html"
AMENDMENT_NAME = r"第[0-9一二三四五六七八九十]+号修改单"
AMENDMENT = re.compile(
    rf"(\d{{4}}-\d{{2}}-\d{{2}})[，,][^。]{{0,160}}?({AMENDMENT_NAME})发布"
    r"[^。]{0,60}?自(\d{4}-\d{2}-\d{2})日起实施"
)
FIELDS = (
    "doc_id", "doc_title", "doc_number", "doc_type", "subcategory", "version",
    "published_at", "effective_at", "status", "scope", "section", "position",
    "content", "source_url", "review_reason", "product_type", "metric",
    "comparator", "limit_value", "unit", "test_method", "query_category",
    "standard_food_code", "rule_context", "limit_text", "conditions",
    "function", "cns", "ins", "sample_part", "residue", "adi",
    "category_url", "detail_url", "raw_file", "collected_at", "review_note",
)
NUMBER = r"[0-9]+(?:\.[0-9]+)?"
SEPARATE_LIMIT = re.compile(
    rf"(≤|≥|<|>|=)?\s*({NUMBER})\s*(mg/kg|g/kg|[µμu]g/kg|mg/L|g/L|[µμu]g/L)?\s*(\*)?"
)


def read_text(node):
    return node.get_text(" ", strip=True)


def cells_by_row(table):
    for row in table.find_all("tr"):
        if row.find_parent("table") is table:
            cells = row.find_all(["td", "th"], recursive=False)
            if cells:
                yield cells


def same_site_url(base, href):
    url = urljoin(base, href)
    if urlsplit(url).netloc != urlsplit(base).netloc or urlsplit(url).scheme != "https":
        raise ValueError(f"发现非同站 HTTPS 链接 {url}")
    return url


def category_links(source, page):
    if source == "2760":
        categories = {}
        for link in page.select('table a[href^="/category/limit/"]'):
            code, name = map(read_text, link.find_parent("tr").find_all("td", recursive=False))
            if code == "12.0" or code.startswith("12."):
                categories[link["href"]] = (name, code)
        if ("调味品", "12.0") in categories.values():
            return categories
    elif source in ("2761", "2762"):
        kind = "catno" if source == "2761" else "catid"
        pattern = re.compile(rf"/category/lists/{kind}/(\d+)\.html")
        root = next((a for a in page.find_all("a", href=pattern) if read_text(a) == "调味品"), None)
        if root and root.find_parent("li") and root.find_parent("li").find("ul"):
            categories = {}
            for link in root.find_parent("li").find_all("a", href=pattern):
                category_id = pattern.fullmatch(link["href"])[1]
                href = f"/index/additive/lists.html?catid={category_id}&type=1"
                categories[href] = (read_text(link), category_id if source == "2761" else "")
            return categories
    elif source == "2763":
        links = {a["href"]: read_text(a) for a in page.select('table a[href^="/category/limit/"]')}
        names = list(links.values())
        # The public catalog lists this complete branch in order, without indentation.
        if names.count("调味料") == names.count("药用植物") == 1:
            start, end = names.index("调味料"), names.index("药用植物")
            if start < end and {"干辣椒", "花椒"} <= set(names[start:end]):
                return {href: (name, "") for href, name in list(links.items())[start:end]}
    else:
        names = {read_text(a) for a in page.select('ul a[href^="/veterinary/species/lists.html?asid="]')}
        if {"食品动物", "水产动物", "家禽"} <= names and not any("调味" in name for name in names):
            return {}
    raise ValueError("未识别预期的食品分类目录")


def page_metadata(tables):
    fields = {}
    for table in tables:
        for cells in cells_by_row(table):
            if len(cells) == 2 and cells[0].name == "th":
                fields[read_text(cells[0])] = read_text(cells[1])
    return fields


def rule_rows(tables, first_column):
    for table in tables:
        rows = iter(cells_by_row(table))
        headers = next(rows, [])
        columns = [re.sub(r"\s+", "", read_text(cell)) for cell in headers]
        if not columns or columns[0] != first_column or len(columns) < 4:
            continue
        heading = table.find_previous_sibling(["div"])
        context = read_text(heading) if heading and heading.get("class") in (
            ["right_dhb"], ["boxTitle", "boxTitle2"]
        ) else ""
        for line, cells in enumerate(rows, 2):
            if len(cells) == 1:
                context = read_text(cells[0])
                continue
            if len(cells) != len(columns):
                raise ValueError(f"第 {line} 行列数与表头不符")
            yield context, line, dict(zip(columns, cells))


def column(row, *labels):
    for label in labels:
        cells = [cell for key, cell in row.items() if key == label or key.startswith(label + "(") or key.startswith(label + "（")]
        if len(cells) == 1:
            return cells[0]
    raise ValueError(f"未找到预期列 {labels[0]}")


def parse_rules(source, page, category, code, url):
    tables = page.find_all("table")
    fields = page_metadata(tables)
    category_label = {"2760": "食品名称", "2763": "食品类别/名称"}.get(source, "中文名称")
    if fields.get(category_label) != category or (source == "2760" and fields.get("食品分类号") != code):
        raise ValueError(f"分类页与目录中的「{category}」不符")
    first_column = {
        "2760": "添加剂", "2761": "真菌毒素中文名称", "2762": "污染物中文名称", "2763": "农药中文名称"
    }[source]
    rule = SOURCES[source][3]
    default_unit = {"2760": "g/kg", "2763": "mg/kg"}.get(source, "")
    for context, line, row in rule_rows(tables, first_column):
        if source == "2763" and "豁免农药清单" in context:
            continue
        metric = read_text(column(row, first_column))
        limit = read_text(column(row, rule if default_unit else "限量要求"))
        conditions = read_text(column(row, "备注"))
        if not metric or not limit:
            raise ValueError(f"第 {line} 行缺少指标或限量原值")

        method = ""
        detail = column(row, first_column).find("a", href=True)
        food = category
        if source in ("2761", "2762"):
            food = read_text(column(row, "食品类别名称", "食品中文名称"))
            method = read_text(column(row, "检验方法"))
            detail = column(row, "详情").find("a", href=True)
        elif source == "2763":
            if not context:
                raise ValueError(f"第 {line} 行缺少农残适用范围")
            food = re.split(r"\s*[-－—]\s*(?:本级分类|继承上级分类)", context, maxsplit=1)[0]
            method = read_text(column(row, "检测方法"))
        if not food:
            raise ValueError(f"第 {line} 行缺少适用食品")

        data = {}
        if source in ("2760", "2763"):
            data["function"] = read_text(column(row, "功能"))
        if source == "2760":
            data.update(cns=read_text(column(row, "CNS")), ins=read_text(column(row, "INS")))
        if source == "2763":
            data.update(sample_part=fields.get("测定部位", ""), residue=read_text(column(row, "残留物")),
                        adi=read_text(column(row, "ADI")))

        match = SEPARATE_LIMIT.fullmatch(limit)
        comparator = value = unit = ""
        if match and (match[3] or default_unit):
            comparator = match[1] or ("≤" if default_unit else "")
            value = match[2]
            unit = match[3] or default_unit
        original = f"{limit} {default_unit}" if default_unit and match and not match[3] else limit
        content = [
            f"查询食品类别：{category}" + (f"（{code}）" if code else ""),
            f"适用范围：{food}",
            f"{metric}，{rule}：{original}",
        ]
        for label, text in (
            ("页面规则分组", context), ("适用条件", conditions), ("检验方法", method),
            ("查询类别测定部位", data.get("sample_part")), ("残留物定义", data.get("residue")),
        ):
            if text:
                content.append(f"{label}：{text.rstrip('。')}")
        yield {
            **data, "query_category": category, "standard_food_code": code,
            "product_type": food, "metric": metric, "limit_text": limit, "conditions": conditions,
            "comparator": comparator, "limit_value": value, "unit": unit, "test_method": method,
            "rule_context": context, "section": rule, "position": f"{category} / {context or rule} / 表内第 {line} 行",
            "content": "。".join(content) + "。", "category_url": url,
            "detail_url": same_site_url(url, detail["href"]) if detail else "",
        }


def collect_page(collector, url, number):
    _, raw = collector.fetch(url, {"Accept-Language": "zh-CN,zh;q=0.9"})
    page = BeautifulSoup(raw, "html.parser")
    digest = hashlib.sha256(raw).hexdigest()
    path = Path("raw", number.lower().replace(" ", "-"), f"{digest}.html")
    destination = collector.output / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        destination.write_bytes(raw)
    if not page.title or not re.search(rf"\b{re.escape(number)}(?!\d)", read_text(page.title)):
        raise ValueError(f"页面标题未确认标准版本 {number}")
    return page, path.as_posix()


def collect_source(collector, source):
    version, title, index_path, _ = SOURCES[source]
    number = f"GB {source}-{version}"
    index = f"https://{source}.foodmate.net{index_path}"
    index_page, index_raw = collect_page(collector, index, number)
    categories = category_links(source, index_page)
    records = []
    summary = {"source_url": index, "index_raw_file": index_raw, "categories": [], "errors": []}
    for href, (category, code) in categories.items():
        url = same_site_url(index, href)
        try:
            page, raw_file = collect_page(collector, url, number)
            rows = list(parse_rules(source, page, category, code, url))
        except (requests.RequestException, ValueError) as exc:
            summary["errors"].append({"category": category, "url": url, "error": str(exc)})
            continue
        collected_at = datetime.now(BEIJING).isoformat(timespec="seconds")
        records.extend({
            **row, "doc_id": f"gb-{source}-{version}", "doc_number": number, "version": number,
            "doc_title": f"食品安全国家标准 {title}", "doc_type": "标准", "subcategory": "国家标准/调味品",
            "status": "页面未明示", "scope": "食品伙伴网公开调味品分类", "source_url": index,
            "review_note": LIMITS_REVIEW_NOTE, "raw_file": raw_file, "collected_at": collected_at,
        } for row in rows)
        summary["categories"].append({"category": category, "url": url, "raw_file": raw_file, "rows": len(rows)})
    if categories and not records and not summary["errors"]:
        summary["errors"].append({"url": index, "error": "未提取到任何规则，需检查页面结构"})
    summary["records"] = len(records)
    summary["status"] = "failed" if summary["errors"] else "collected"
    if not categories:
        summary["status"] = "no_matching_categories"
        summary["reason"] = "专项库目录按动物分类，未发现调味品分类。"
    return records, summary


def collect_limit_originals(collector, sources, previous=None):
    previous = previous or {}
    originals = {}
    for source in sources:
        version, title, _, _ = SOURCES[source]
        number = f"GB {source}-{version}"
        url, published_at, effective_at = PUBLIC_ORIGINALS[source]
        evidence = {
            "doc_number": number, "doc_title": f"食品安全国家标准 {title}", "pdf_url": url,
            "published_at": published_at, "effective_at": effective_at,
        }
        if source in ORIGINAL_NOTES:
            evidence["note"] = ORIGINAL_NOTES[source]
        originals[number] = evidence
        try:
            pdf = fetch_standard_pdf(collector, evidence, previous.get(number))
            with pymupdf.open(stream=pdf, filetype="pdf") as document:
                verify_pdf_cover(document, evidence, evidence)
                if len(document) < 2:
                    raise ValueError("原文只有封面")
                evidence["page_count"] = len(document)
            evidence["pdf_file"] = save_evidence(collector.output, f"gb-{source}-{version}", pdf, ".pdf")
        except (requests.RequestException, OSError, ValueError, pymupdf.FileDataError) as exc:
            evidence.update(pdf_status="needs_review", pdf_error=str(exc))
        else:
            evidence["pdf_status"] = "verified_cover"
        print(f"{number} 原文状态 {evidence['pdf_status']}。", flush=True)
    export_verified_pdfs(collector.output, originals)
    return originals


def monitored_links(page, sources):
    links = {}
    for anchor in page.select("a[href]"):
        match = re.match(r"GB\s*(\d+)\s*[-—–]\s*(\d{4})(?!\d)", anchor.get_text(" ", strip=True))
        if not match or match[1] not in sources or match[2] < SOURCES[match[1]][0]:
            continue
        target = urlsplit(urljoin(STANDARD_INDEX, anchor["href"]))
        path = "/" + target.path.lstrip("/")
        if target.netloc == "down.foodmate.net" and re.fullmatch(r"/standard/sort/\d+/\d+\.html", path):
            links.setdefault(standard_number(match[0]), "https://down.foodmate.net" + path)
    return links


def collect_standard_updates(collector, sources):
    links, errors, details, raw_files = {}, {}, {}, {}
    for address in (STANDARD_CATALOG, STANDARD_INDEX):
        try:
            _, raw = collector.fetch(address)
            raw_files[address] = save_evidence(collector.output, "standard-updates", raw, ".html")
            for number, url in monitored_links(BeautifulSoup(raw, "html.parser"), sources).items():
                links.setdefault(number, url)
        except (requests.RequestException, OSError, ValueError) as exc:
            errors[address] = str(exc)
    for number, address in links.items():
        try:
            _, raw = collector.fetch(address)
            page = BeautifulSoup(raw, "html.parser")
            fields = read_catalog(page, number)
            description = page.select_one(".bznr_box").get_text("", strip=True)
            amendments = [{"title": item[2], "published_at": date.fromisoformat(item[1]).isoformat(),
                           "effective_at": date.fromisoformat(item[3]).isoformat()} for item in AMENDMENT.finditer(description)]
            dated = {item["title"] for item in amendments}
            amendments.extend({"title": title, "published_at": "", "effective_at": ""}
                              for title in sorted(set(re.findall(AMENDMENT_NAME, fields["doc_title"])) - dated))
            fields.update(source_url=address, raw_file=save_evidence(collector.output, "standard-updates", raw, ".html"),
                          amendments=amendments)
            details[number] = fields
        except (requests.RequestException, OSError, ValueError) as exc:
            errors[address] = str(exc)
    missing = [f"GB {source}" for source in sources
               if not any(number.startswith(f"GB {source}-") for number in details)]
    return {"standards": details, "errors": errors, "raw_files": raw_files, "missing": missing,
            "checked_at": datetime.now(BEIJING).isoformat(timespec="seconds")}


def write_limits_brief(output, report):
    labels = {"collected": "已采集", "no_matching_categories": "无匹配分类", "failed": "采集遇到问题"}
    rows = []
    total = 0
    originals = report.get("originals", {})
    updates = report.get("standard_updates", {})
    for source, result in report["sources"].items():
        version, title, _, _ = SOURCES[source]
        number = f"GB {source}-{version}"
        count = result.get("records", 0)
        total += count
        note = result.get("reason", "")
        if errors := result.get("errors"):
            note = f"{len(errors)} 项遇到问题，详见运行明细"
        original = originals.get(number, {})
        pdf = "待补齐"
        if original.get("delivery_file"):
            pdf = f"已保存 PDF（{original['page_count']} 页）"
            if pdf_note := original.get("note"):
                note = "。".join(filter(None, (note, pdf_note)))
            if original.get("pdf_fetch") == "reused":
                note = "。".join(filter(None, (note, "网站确认未更新，复用本地原文")))
        elif original.get("pdf_status") == "verified_cover":
            pdf = "原件已核验，副本待整理"
        changes = []
        for watched, item in sorted(updates.get("standards", {}).items()):
            if not watched.startswith(f"GB {source}-"):
                continue
            if watched != number:
                changes.append(f"{watched}（{item['effective_at'] or '实施日期待核对'}）")
            for amendment in item["amendments"]:
                effective = amendment["effective_at"]
                changes.append(f"{amendment['title']}（{effective + ' 实施' if effective else '实施日期待核对'}）")
        if changes:
            note = "。".join(filter(None, (note, "、".join(changes))))
        rows.append((number, title, labels[result["status"]], count, pdf, note))
    summary = (f"共 {len(rows)} 项食品伙伴网专项库，当前有 {total:,} 条限量记录。"
               if report.get("incremental") else f"本轮查询 {len(rows)} 项食品伙伴网专项库，提取 {total:,} 条限量记录。")
    if report.get("incremental"):
        refreshed = [f"GB {source}" for source in report["refreshed_sources"]]
        summary += f"本轮重新获取分类表：{'、'.join(refreshed) if refreshed else '无'}。"
    if originals:
        count = sum(bool(item.get("delivery_file")) for item in originals.values())
        summary += f"已在 `documents/` 保存 {count} 份标准原文。"
    if checked_at := report.get("originals_checked_at"):
        summary += f"原文补采时间 {checked_at.replace('T', ' ')}。"
    if updates:
        summary += f"标准栏目核对 {len(updates['standards'])} 个版本。"
        if checked_at := updates.get("checked_at"):
            summary += f"栏目核对时间 {checked_at.replace('T', ' ')}。"
        if updates["errors"] or updates["missing"]:
            summary += "部分标准更新未确认，详见运行明细。"
    return write_markdown_report(output, "专项限量采集简报", report, summary,
                                 ("标准号", "标准名称", "查询结果", "记录数", "标准原文", "说明"), rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=SOURCES, help="Collect one standard into its own output folder.")
    parser.add_argument("--rebuild", action="store_true", help="重新采集所选专项的全部限量表")
    args = parser.parse_args()
    sources = [args.source] if args.source else SOURCES
    output = Path("output", f"foodmate-{args.source}" if args.source else "foodmate")
    collector = Collector(output)
    previous = previous_pdf_results(output, "originals")
    try:
        prior = json.loads((output / "run_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prior = {}
    incremental = not args.rebuild and (output / "records.csv").is_file() and bool(prior.get("sources"))
    report = {"status": "running", "started_at": datetime.now(BEIJING).isoformat(timespec="seconds"), "sources": {},
              "incremental": incremental, "refreshed_sources": []}
    records = {}
    if incremental:
        with (output / "records.csv").open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                records.setdefault(row["doc_id"], []).append(row)
    def observed_versions(updates, source):
        return {number: {field: item.get(field) for field in ("status", "published_at", "effective_at", "withdrawn_at", "amendments")}
                for number, item in updates.get("standards", {}).items() if number.startswith(f"GB {source}-")}

    with collector.session:
        report["standard_updates"] = collect_standard_updates(collector, sources)
        for source in sources:
            changes = observed_versions(report["standard_updates"], source)
            previous_changes = observed_versions(prior.get("standard_updates", {}), source)
            old_source = prior.get("sources", {}).get(source, {})
            if incremental and old_source.get("status") in {"collected", "no_matching_categories"} and (not changes or changes == previous_changes):
                report["sources"][source] = old_source
                print(f"GB {source} 未发现版本或修改单变化，复用限量表。", flush=True)
                continue
            report["refreshed_sources"].append(source)
            print(f"正在更新 GB {source} 的分类和规则", flush=True)
            try:
                rows, summary = collect_source(collector, source)
                number = f"gb-{source}-{SOURCES[source][0]}"
                if summary["status"] != "failed":
                    records[number] = rows
            except (requests.RequestException, ValueError) as exc:
                summary = {"status": "failed", "errors": [{"error": str(exc)}]}
            report["sources"][source] = summary
            print(f"GB {source} {summary['status']}，{summary.get('records', 0)} 条", flush=True)
        report["originals"] = {**previous, **collect_limit_originals(collector, report["refreshed_sources"], previous)}

    failed = any(source["status"] == "failed" for source in report["sources"].values())
    snapshot_updated = any(records.values()) and not failed and bool(report["refreshed_sources"])
    if snapshot_updated:
        report["import_manifest"] = write_records(output, FIELDS, (row for group in records.values() for row in group), incremental=incremental)
        snapshot_updated = bool(report["import_manifest"])
    report.update(status="failed" if failed else "completed", snapshot_updated=snapshot_updated,
                  finished_at=datetime.now(BEIJING).isoformat(timespec="seconds"))
    write_report(output, report)
    print(f"采集简报 {write_limits_brief(output, report)}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
