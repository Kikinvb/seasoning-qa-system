"""Collect Foodmate product-standard versions and public original documents."""

import argparse
import hashlib
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf
import requests
from bs4 import BeautifulSoup

from collector import BEIJING, Collector, write_records, write_report


PILOT_STANDARDS = {
    "GB/T 18186-2025": {
        "catalog_url": "https://down.foodmate.net/standard/sort/3/164514.html",
    },
    "GB 2717-2018": {
        "catalog_url": "https://down.foodmate.net/standard/sort/3/53161.html",
        "pdf_url": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB2717-2018.pdf",
        "section": "3.3",
        "table": "表2 理化指标",
    },
}
CATALOGS = (
    "https://down.foodmate.net/info/sort/5/5105.html",
    "https://down.foodmate.net/info/sort/5/15386.html",
    "https://down.foodmate.net/standard/hangye.php?class_id=27",
)
ADDITIONAL_CATALOGS = {
    "GB/T 8967-2025": "https://down.foodmate.net/standard/sort/3/169918.html",
}
PRODUCT_FAMILIES = {
    "酱油": ("GB 2717", "GB/T 18186", "GB/T 48086"),
    "食醋": ("GB 2719", "GB/T 18187"),
    "酿造酱": ("GB 2718", "GB/T 24399", "GB/T 48079"),
    "调味料酒": ("SB/T 10416", "GB/T 48085"),
    "香辛料": ("GB/T 15691", "GB/T 30391", "GB/T 22267", "GB/T 48087"),
    "调味料": ("GB 10133", "GB 31644", "GB/T 21999", "GB/T 45352",
             "GB/T 48080", "GB/T 48081", "GB/T 48083"),
    "食盐": ("GB 26878", "GB 2721", "QB/T 2020"),
    "味精": ("GB 2720", "GB/T 8967"),
    "通用分类": ("GB/T 20903",),
}
PUBLIC_PDFS = {
    "GB 2718-2014": "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/201908/P020190801414874814022.pdf",
    "GB 2719-2018": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB2719-2018.pdf",
    "GB 2720-2015": "https://file4.foodmate.net/foodvip/biaozhun/2015/GB2720-2015.pdf",
    "GB 2721-2015": "https://file4.foodmate.net/foodvip/biaozhun/2015/GB2721-2015.pdf",
    "GB 2721-2026": "https://file4.foodmate.net/foodvip/biaozhun/2026/GB2721-2026.pdf",
    "GB 31644-2018": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB31644-2018.pdf",
}
FIELDS = (
    "doc_id", "doc_title", "doc_number", "doc_type", "subcategory", "version",
    "published_at", "effective_at", "status", "scope", "section", "position",
    "content", "source_url", "review_reason", "product_type", "metric",
    "comparator", "limit_value", "unit", "test_method", "issued_by", "withdrawn_at",
    "replaces", "catalog_url", "catalog_file", "evidence_url", "raw_file", "page",
    "item_text", "limit_text", "method_text", "coverage", "pdf_url", "pdf_file",
)
STANDARD_NUMBER = r"(?:GB(?:/T)?|SB/T|QB/T)\s*\d+(?:\.\d+)?\s*[-—–]\s*\d{4}(?!\d)"
REPLACEMENT = re.compile(rf"本(?:标准|文件)(?:于\s*\d{{4}}-\d{{2}}-\d{{2}}\s*)?代替\s*({STANDARD_NUMBER})")
ITEM = re.compile(r"(.+?)/[（(]([^()（）]+)[）)]([≥≤<>])?")
LIMIT = re.compile(r"([≥≤<>])?(\d+(?:\.\d+)?)")
METHOD = re.compile(r"(GB(?:/T)?)(\d+(?:\.\d+)+(?:-\d{4})?)")
REVIEW = "待审核人员对照正式标准原文和发布公告核实。"


def compact(value):
    return re.sub(r"\s+", "", value or "")


def standard_number(value):
    normalized = compact(value).replace("—", "-").replace("–", "-")
    return re.sub(r"^(GB(?:/T)?|SB/T|QB/T)(?=\d)", r"\1 ", normalized)


def read_catalog(page, number):
    title = page.title.get_text(" ", strip=True).split("_", 1)[0] if page.title else ""
    prefix = re.match(STANDARD_NUMBER, title)
    intro = page.select_one(".bznr_box")
    if not prefix or standard_number(prefix[0]) != number or not intro:
        raise ValueError(f"详情页未确认标准 {number}")

    labels = {
        "发布日期": "published_at", "实施日期": "effective_at",
        "废止日期": "withdrawn_at", "颁发部门": "issued_by",
    }
    fields = {}
    for cell in page.find_all("th"):
        key = labels.get(cell.get_text(strip=True))
        value = cell.find_next_sibling()
        if key and value and value.name == "td":
            text = value.get_text(" ", strip=True)
            if key in fields and fields[key] != text:
                raise ValueError(f"详情页有多个不同的 {cell.get_text(strip=True)}")
            fields[key] = text
    for key in ("published_at", "effective_at", "withdrawn_at"):
        value = fields.get(key, "")
        fields[key] = "" if value in ("暂无", "", "-", "—") else date.fromisoformat(value).isoformat()
    if fields["effective_at"] and fields["published_at"] and fields["effective_at"] < fields["published_at"]:
        raise ValueError("实施日期早于发布日期")
    if fields["withdrawn_at"] and fields["effective_at"] and fields["withdrawn_at"] < fields["effective_at"]:
        raise ValueError("废止日期早于实施日期")

    description = intro.get_text("\n", strip=True)
    replaces = REPLACEMENT.search(description)
    scope = re.search(r"本(?:标准|文件)适用于[^\n。]+", description)
    today = datetime.now(BEIJING).date().isoformat()
    status = "页面未明示"
    if fields["withdrawn_at"] and fields["withdrawn_at"] <= today:
        status = "已废止/失效"
    elif fields["effective_at"] > today:
        status = "即将实施"
    return {
        **fields,
        "doc_title": title[prefix.end():].strip(),
        "scope": scope[0] if scope else "",
        "replaces": standard_number(replaces[1]) if replaces else "",
        "status": status,
    }


def save_evidence(output, doc_id, raw, extension):
    digest = hashlib.sha256(raw).hexdigest()
    path = Path("raw", doc_id, f"{digest}{extension}")
    destination = output / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        destination.write_bytes(raw)
    return path.as_posix()


def discover_standards(collector, report):
    categories = {number: group for group, items in PRODUCT_FAMILIES.items() for number in items}
    standards = {number: dict(source) for number, source in PILOT_STANDARDS.items()}
    standards.update({number: {"catalog_url": url} for number, url in ADDITIONAL_CATALOGS.items()})
    for index, url in enumerate(CATALOGS, start=1):
        try:
            _, raw = collector.fetch(url)
            page = BeautifulSoup(raw, "html.parser")
            links = {}
            for link in page.select("a[href]"):
                prefix = re.match(STANDARD_NUMBER, link.get_text(" ", strip=True))
                if not prefix:
                    continue
                number = standard_number(prefix[0])
                if number.rsplit("-", 1)[0] not in categories:
                    continue
                target = urlsplit(link["href"])
                if target.netloc not in ("", "down.foodmate.net"):
                    continue
                path = "/" + target.path.lstrip("/")
                if re.fullmatch(r"/standard/sort/\d+/\d+\.html", path):
                    links.setdefault(number, "https://down.foodmate.net" + path)
            if not links:
                raise ValueError("目录中未找到任何匹配的产品标准链接")
        except (requests.RequestException, ValueError) as exc:
            report["catalogs"].append({"url": url, "error": str(exc)})
            continue
        raw_path = save_evidence(collector.output, f"catalog-{index}", raw, ".html")
        report["catalogs"].append({"url": url, "raw_file": raw_path, "matches": len(links)})
        for number, link in links.items():
            standard = standards.setdefault(number, {"catalog_url": link})
            standard.setdefault("discovery_urls", []).append(url)

    families = set()
    for number, source in standards.items():
        family = number.rsplit("-", 1)[0]
        families.add(family)
        source["product_type"] = categories[family]
        if number in PUBLIC_PDFS:
            source["pdf_url"] = PUBLIC_PDFS[number]
    report["missing_families"] = sorted(set(categories) - families)
    return dict(sorted(standards.items(), key=lambda item: (item[1]["product_type"], item[0])))


def read_pdf_rows(pdf, metadata, source):
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not document.is_pdf or document.needs_pass or not len(document):
            raise ValueError("标准原文无法作为文字版 PDF 读取")
        cover = unicodedata.normalize("NFKC", compact(document[0].get_text()))
        # These glyph mappings occur in legacy editions of the national standards.
        legacy = "犌犅" in cover and "\ue011" in cover
        cover = cover.replace("犌犅", "GB").replace("\ue011", "-").replace("⁃", "-")
        number = re.search(STANDARD_NUMBER, cover)
        if not number or standard_number(number[0]) != metadata["doc_number"]:
            raise ValueError("PDF 封面编号与目录不一致")
        date_pattern = r"\d{4}-\d{2}-\d{2}"
        labels = (("published_at", "发布"), ("effective_at", "实施"))
        labeled_dates = [re.search(rf"({date_pattern}){label}", cover) for _, label in labels]
        cover_dates = [match[1] if match else "" for match in labeled_dates]
        if legacy and not any(cover_dates):
            # Some legacy PDFs encode the labels as punctuation. Check both cover dates in order.
            cover_dates = (re.findall(date_pattern, cover) + ["", ""])[:2]
        for (field, label), value in zip(labels, cover_dates):
            if metadata[field] and value != metadata[field]:
                raise ValueError(f"PDF 封面与目录的{label}日期不一致或缺失")

        original_rows = []
        for page in document:
            # Capture only the scope paragraph before the next numbered heading.
            text = page.get_text(sort=True)
            scope = re.search(r"(?:^|\n)\s*1\s*范围\s*\n(.+?)(?=\n\s*2\s*[^\d.])", text, re.S)
            if scope:
                page_number = page.number + 1
                scope_text = " ".join(scope[1].split())
                original_rows.append({
                    "section": "1 范围", "position": f"第 1 条 / PDF 第 {page_number} 页",
                    "page": page_number, "content": scope_text, "coverage": "原文条款",
                    "evidence_url": f"{source['pdf_url']}#page={page_number}",
                })
                break
        yield from original_rows
        if "table" not in source:
            return

        caption = compact(source["table"])
        matches = []
        for page in document:
            if caption not in compact(page.get_text()):
                continue
            for table in page.find_tables().tables:
                # The caption sits immediately above the ruled cells.
                top = table.bbox[1]
                above = pymupdf.Rect(0, max(0, top - 42), page.rect.width, top)
                if caption not in compact(page.get_text(clip=above)):
                    continue
                rows = table.extract()
                if rows and [compact(v) for v in rows[0]] == ["项目", "指标", "检验方法"]:
                    matches.append((page.number + 1, rows[1:]))
        if len(matches) != 1 or not matches[0][1]:
            raise ValueError(f"无法唯一识别 {source['table']} 的项目、指标和方法列")
        page_number, rows = matches[0]

    for index, (item_text, limit_text, method_text) in enumerate(rows, start=1):
        item = ITEM.fullmatch(compact(item_text))
        limit = LIMIT.fullmatch(compact(limit_text))
        method = METHOD.fullmatch(compact(method_text))
        if not item or not limit or not method or (item[3] and limit[1] and item[3] != limit[1]):
            raise ValueError(f"{source['table']} 第 {index} 条的数值、单位或方法须回表核对")
        comparator = item[3] or limit[1] or ""
        test_method = f"{method[1]} {method[2]}"
        position = f"第 {source['section']} 条 / {source['table']} / 第 {index} 条 / PDF 第 {page_number} 页"
        yield {
            "section": source["section"], "position": position, "page": page_number,
            "metric": item[1], "unit": item[2], "limit_value": limit[2],
            "comparator": comparator, "test_method": test_method,
            "item_text": item_text, "limit_text": limit_text, "method_text": method_text,
            "evidence_url": f"{source['pdf_url']}#page={page_number}",
            "content": f"{item[1]} {comparator}{limit[2]} {item[2]}。检验方法为 {test_method}。",
            "coverage": "原文表格",
        }


def collect_standard(collector, number, source):
    doc_id = number.lower().replace("/", "-").replace(" ", "-")
    catalog = source["catalog_url"]
    _, raw = collector.fetch(catalog)
    catalog_file = save_evidence(collector.output, doc_id, raw, ".html")
    product = source.get("product_type", "酱油")
    category = "国家标准" if number.startswith("GB") else "行业标准"
    metadata = {
        **read_catalog(BeautifulSoup(raw, "html.parser"), number),
        "doc_id": doc_id, "doc_number": number, "version": number,
        "doc_type": "标准", "subcategory": f"{category}/{product}", "product_type": product,
        "catalog_url": catalog, "catalog_file": catalog_file,
        "source_url": catalog, "review_reason": REVIEW,
    }
    dates = f"{number}《{metadata['doc_title']}》。"
    if metadata["published_at"]:
        dates += f"发布日期为 {metadata['published_at']}。"
    if metadata["effective_at"]:
        dates += f"实施日期为 {metadata['effective_at']}。"
    if metadata["replaces"]:
        dates += f"代替 {metadata['replaces']}。"
    if metadata["withdrawn_at"]:
        dates += f"废止日期为 {metadata['withdrawn_at']}。"
    if metadata["scope"]:
        dates += f"{metadata['scope']}。"
    sources = {
        "catalog_url": catalog, "catalog_file": catalog_file, "product_type": product,
        "discovery_urls": source.get("discovery_urls", []),
        "pdf_status": "metadata_only", "table_rows": 0, "clause_rows": 0,
        "missing_dates": [key for key in ("published_at", "effective_at") if not metadata[key]],
    }
    original_rows = []
    if pdf_url := source.get("pdf_url"):
        sources["pdf_url"] = pdf_url
        try:
            _, pdf = collector.fetch(pdf_url)
            if not pdf.startswith(b"%PDF-"):
                raise ValueError("公开原文链接未返回 PDF")
            pdf_file = save_evidence(collector.output, doc_id, pdf, ".pdf")
            sources["pdf_file"] = pdf_file
            original_rows = list(read_pdf_rows(pdf, metadata, source))
        except (requests.RequestException, ValueError, pymupdf.FileDataError) as exc:
            sources.update(pdf_status="needs_review", pdf_error=str(exc))
        else:
            metadata.update(pdf_url=pdf_url, pdf_file=pdf_file, source_url=pdf_url)
            sources.update(
                pdf_status="verified_cover",
                table_rows=sum(row["coverage"] == "原文表格" for row in original_rows),
                clause_rows=sum(row["coverage"] == "原文条款" for row in original_rows),
            )
    records = [{
        **metadata, "section": "版本信息", "position": "食品伙伴网标准详情与标准介绍",
        "evidence_url": catalog, "raw_file": catalog_file, "content": dates, "coverage": "目录信息",
    }]
    records.extend({**metadata, **row, "raw_file": metadata["pdf_file"]} for row in original_rows)
    return records, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="Run only the two original soy sauce samples.")
    args = parser.parse_args()
    output = Path("output/foodmate-standards" if args.pilot else "output/foodmate-product-standards")
    collector = Collector(output)
    report = {
        "status": "running", "started_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "snapshot_updated": False, "catalogs": [], "missing_families": [], "standards": {},
    }
    write_report(output, report)
    records = []
    with collector.session:
        standards = PILOT_STANDARDS if args.pilot else discover_standards(collector, report)
        write_report(output, report)
        for number, source in standards.items():
            try:
                rows, evidence = collect_standard(collector, number, source)
            except (requests.RequestException, ValueError, pymupdf.FileDataError) as exc:
                report["standards"][number] = {"status": "failed", **source, "error": str(exc)}
                print(f"{number} 采集失败，请查看运行报告。", flush=True)
            else:
                records.extend(rows)
                report["standards"][number] = {"status": "collected", **evidence}
                print(f"{number} 已采目录信息，PDF 状态 {evidence['pdf_status']}。", flush=True)
            write_report(output, report)
    failed = (any("error" in item for item in report["catalogs"]) or bool(report["missing_families"])
              or any(item["status"] == "failed" or (args.pilot and item.get("pdf_status") == "needs_review")
                     for item in report["standards"].values()))
    if not failed:
        write_records(output, FIELDS, records)
    report.update(
        status="failed" if failed else "completed", snapshot_updated=not failed,
        records=len(records), finished_at=datetime.now(BEIJING).isoformat(timespec="seconds"),
    )
    write_report(output, report)
    print(f"采集报告 {output / 'run_summary.json'}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
