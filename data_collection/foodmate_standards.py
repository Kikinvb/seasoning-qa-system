"""Collect Foodmate product-standard versions and public original documents."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import pymupdf
import requests
from bs4 import BeautifulSoup

from collector import BEIJING, STANDARDS_REVIEW_NOTE, Collector, recent_pages, write_markdown_report, write_records, write_report


PILOT_STANDARDS = {
    "GB/T 18186-2025": {
        "catalog_url": "https://down.foodmate.net/standard/sort/3/164514.html",
        "pdf_url": "https://file4.foodmate.net/foodvip/biaozhun/2025/GBT18186-2025dz.pdf",
        "section": "5.3",
        "table": "表2 理化指标",
        "graded": True,
    },
    "GB 2717-2018": {
        "catalog_url": "https://down.foodmate.net/standard/sort/3/53161.html",
        "pdf_url": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB2717-2018.pdf",
        "section": "3.3",
        "table": "表2 理化指标",
    },
}
CATALOG = "https://down.foodmate.net/standard/hangye.php?class_id=27"
DETAIL_PATH = re.compile(r"/standard/(?:sort/\d+|qiyebiaozhun)/(\d+)\.html")
CHECKPOINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS details (url TEXT PRIMARY KEY, data TEXT NOT NULL, rows TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recent_pending (url TEXT PRIMARY KEY, data TEXT NOT NULL);
"""
CRAWL_ERRORS = (requests.RequestException, OSError, ValueError, pymupdf.FileDataError)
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
    "GB/T 15691-2026": "https://file4.foodmate.net/foodvip/biaozhun/2026/GBT15691-2026dz.pdf",
    "GB/T 24399-2009": "https://i7.antpedia.com/standard/files/pdfs_ora/CN-GB/caa/GB_T%2024399-2009_0625.pdf",
    "GB/T 45352-2025": "https://file4.foodmate.net/foodvip/biaozhun/2025/GBT45352-2025dz.pdf",
    "GB/T 8967-2025": "https://file4.foodmate.net/foodvip/biaozhun/2025/GBT8967-2025dz.pdf",
    "GB/T 30391-2024": "https://file4.foodmate.net/foodvip/biaozhun/2024/GBT30391-2024dz.pdf",
    "GB 10133-2014": "https://www.ecphf.cn/upload/2015-01/A/%E6%B0%B4%E4%BA%A7%E8%B0%83%E5%91%B3%E5%93%81.pdf",
    "GB 26878-2011": "https://www.cnsalt.cn/yyxh/kbcms/ueditor/php/upload/file/20240402/1712015238839732.pdf",
    "GB 2718-2014": "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/201908/P020190801414874814022.pdf",
    "GB 2719-2018": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB2719-2018.pdf",
    "GB 2720-2015": "https://file4.foodmate.net/foodvip/biaozhun/2015/GB2720-2015.pdf",
    "GB 2721-2015": "https://file4.foodmate.net/foodvip/biaozhun/2015/GB2721-2015.pdf",
    "GB 2721-2026": "https://file4.foodmate.net/foodvip/biaozhun/2026/GB2721-2026.pdf",
    "GB 31644-2018": "https://file4.foodmate.net/foodvip/biaozhun/2018/GB31644-2018.pdf",
}
PUBLICATION_PAGES = {
    "GB 2717-2018": "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/202110/t20211009_4202552.htm",
    "GB 2719-2018": "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/202109/t20210902_4176918.htm",
    "GB 31644-2018": "https://www.fzmq.gov.cn/xjwz/zwgk/zfxxgkzdgz/spypaq/spaqbz/201909/t20190926_3047682.htm",
}
PRIORITY_ORIGINALS = (
    "GB/T 15691-2026", "GB/T 45352-2025", "GB/T 21999-2008",
    "GB/T 24399-2009", "SB/T 10416-2007", "QB/T 2020-2024",
    "GB/T 20903-2007", "GB/T 22267-2017", "GB/T 18187-2000",
)
OFFICIAL_SEARCH = "https://openstd.samr.gov.cn/bzgk/std/"
OFFICIAL_DETAILS = {
    "GB/T 15691-2026": OFFICIAL_SEARCH + "newGbInfo?hcno=5067AC73FEF1F28503DB3C570F62B1B5",
    "GB/T 45352-2025": OFFICIAL_SEARCH + "newGbInfo?hcno=C660BA34B7D32448C475D9CD43B90C85",
    "GB/T 21999-2008": OFFICIAL_SEARCH + "newGbInfo?hcno=006F9D404F89D4B594273F41FD00FAC8",
    "GB/T 24399-2009": OFFICIAL_SEARCH + "newGbInfo?hcno=C0FF2B76056543366DA69F53EB5CA47F",
    "SB/T 10416-2007": "https://std.samr.gov.cn/hb/search/stdHBDetailedCNF?id=8B1827F1C2C9BB19E05397BE0A0AB44A",
    "QB/T 2020-2024": "https://std.samr.gov.cn/hb/search/stdHBDetailedCNF?id=30984FC7D744BCE8E06397BE0A0AD6A5",
}
# These dates differ from the Foodmate catalog. The official entries remain the source of record.
OFFICIAL_DATE_CORRECTIONS = {
    "GB/T 21999-2008": {"effective_at": "2009-03-01"},
    "GB/T 24399-2009": {"published_at": "2009-09-30"},
}
FIELDS = (
    "doc_id", "doc_title", "doc_number", "doc_type", "subcategory", "version",
    "published_at", "effective_at", "status", "scope", "section", "position",
    "content", "source_url", "review_reason", "product_type", "metric",
    "comparator", "limit_value", "unit", "test_method", "issued_by", "withdrawn_at",
    "replaces", "catalog_url", "catalog_file", "evidence_url", "raw_file", "page",
    "item_text", "limit_text", "method_text", "coverage", "pdf_url", "pdf_file",
    "official_url", "text_method", "grade", "catalog_categories", "source_status", "replaced_by", "pdf_error", "review_note",
    "data_issue",
)
SPACE_YEAR_NUMBER = r"T\s*/\s*[A-Z][A-Z0-9.]*\s+\d+(?:\.\d+)*\s+\d{4}(?!\d)"
STANDARD_NUMBER = (rf"(?:(?:BJS|KJ)\s*\d{{6}}(?!\d)|{SPACE_YEAR_NUMBER}|"
                   r"[A-Z][A-Z0-9]*(?:\s*/\s*[A-Z0-9][A-Z0-9.]*)*\s*/?"
                   r"(?:\s+(?:[A-Z][A-Z0-9]*|\.[A-Z]+))?\s*\d+(?:\.\d+)*\s*[A-Z]?\s*[-—–－:：]\s*\d{4}(?!\d)"
                   r"|(?i:Standard)\s+\d+(?:\.\d+)+(?![\d.]))")
STATUS_ICONS = {"xxyx.gif": "现行有效", "jjss.gif": "即将实施", "yjfz.gif": "已废止/失效"}
ITEM = re.compile(r"(.+?)/[（(]([^()（）]+)[）)]([≥≤<>])?")
LIMIT = re.compile(r"([≥≤<>])?(\d+(?:\.\d+)?)")
METHOD = re.compile(r"(GB(?:/T)?)(\d+(?:\.\d+)+(?:-\d{4})?)")
HEADING_TRANS = str.maketrans("０１２３４５６７８９．　", "0123456789. ")
TOP_HEADING = re.compile(r"^([1-9]\d*)[ \t]*(?:\n[ \t]*)?([\u3400-\u9fff].*)$", re.M)
TABLE_HEADING = re.compile(r"^(?:续\s*)?表\s*[A-Z]?\s*\d", re.M)
OCR_REVIEW = "本条由文字识别生成，须逐字对照原件核实。"


def compact(value):
    return re.sub(r"\s+", "", value or "")


def normalized_cover(text):
    return unicodedata.normalize("NFKC", compact(text)).translate(str.maketrans("⁃—–－", "----"))


def standard_number(value):
    value = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\s+", " ", value.translate(str.maketrans("—–－", "---"))).strip()
    normalized = re.sub(r"\s*([-:])\s*", r"\1", normalized)
    normalized = re.sub(r"\s*/\s*", "/", normalized)
    return re.sub(r"^(GB(?:/T|/Z)?|SB/T|QB/T|DBS\d+/|DB\d+/T|BJS)(?=\d)", r"\1 ", normalized)


def standard_heading(page):
    heading = page.select_one(".pos a:last-child")
    text = heading.get_text(" ", strip=True) if heading else ""
    if not re.match(STANDARD_NUMBER, text) and page.title:
        text = page.title.get_text(" ", strip=True).split("_", 1)[0]
    return text


def read_catalog(page, number=None):
    title = standard_heading(page)
    prefix = re.match(STANDARD_NUMBER, title)
    if not prefix:
        raise ValueError("详情页未识别到完整标准号")
    actual = standard_number(prefix[0])
    if number and compact(actual) != compact(number):
        raise ValueError(f"详情页未确认标准 {number}")

    labels = {
        "发布日期": "published_at", "实施日期": "effective_at",
        "废止日期": "withdrawn_at", "颁发部门": "issued_by",
        "标准类别": "category", "适用范围": "scope", "代替标准": "replaces",
        "被代替标准": "replaces", "被替代标准": "replaces", "替代标准": "replaced_by",
    }
    fields = dict.fromkeys(labels.values(), "")
    source_status = ""
    for cell in page.select(".xztable th"):
        label = cell.get_text(strip=True)
        value = cell.find_next_sibling()
        if value is None or value.name != "td":
            continue
        if label in labels:
            fields[labels[label]] = value.get_text(" ", strip=True)
        elif label == "标准状态":
            icon = value.find("img")
            if icon:
                key = urlsplit(icon.get("src", "")).path.rsplit("/", 1)[-1]
                source_status = icon.get("alt") or STATUS_ICONS.get(key, key)
            else:
                source_status = value.get_text(" ", strip=True).split("关于标准有效性标注", 1)[0].strip()

    for key in ("published_at", "effective_at", "withdrawn_at"):
        try:
            fields[key] = date.fromisoformat(fields[key]).isoformat()
        except ValueError:
            fields[key] = ""

    intro = page.select_one(".bznr_box")
    description = intro.get_text(" ", strip=True) if intro else ""
    if not fields["scope"]:
        scope = re.search(r"(?:本(?:标准|文件|规范|规程)适用(?:于|范围为)|适用范围[:：])[^。]+", description)
        fields["scope"] = scope[0] if scope else ""
    relations = {
        "replaces": r"本(?:标准|文件|规范|规程)(?:于\s*\d{4}-\d{2}-\d{2}\s*)?(?:代替|替代)",
        "replaced_by": r"本(?:标准|文件|规范|规程)(?:于\s*\d{4}-\d{2}-\d{2}\s*)?被",
    }
    for key, action in relations.items():
        end = r"(?=本(?:标准|文件|规范|规程)|[。；;]|$)"
        parts = [fields[key], *[match[1] for match in re.finditer(action + r"\s*(.+?)" + end, description)]]
        fields[key] = "；".join(dict.fromkeys(
            standard_number(match[0]) for part in parts for match in re.finditer(STANDARD_NUMBER, part)
        ))

    today = datetime.now(BEIJING).date().isoformat()
    status = "页面未明示"
    if source_status in STATUS_ICONS.values():
        status = source_status
    elif re.search(r"废止|作废|失效|已被代替", source_status):
        status = "已废止/失效"
    elif source_status in {"有效", "现行"}:
        status = "现行有效"
    if fields["withdrawn_at"] and fields["withdrawn_at"] <= today:
        status = "已废止/失效"
    elif status == "页面未明示" and fields["effective_at"] > today:
        status = "即将实施"
    return {
        **fields, "doc_number": actual, "doc_title": title[prefix.end():].strip(),
        "status": status, "source_status": source_status,
    }


def write_evidence_file(destination, data):
    if destination.is_file() and destination.read_bytes() == data:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staged = Path(temporary, destination.name)
        staged.write_bytes(data)
        staged.replace(destination)


def save_evidence(output, doc_id, raw, extension):
    digest = hashlib.sha256(raw).hexdigest()
    path = Path("raw", doc_id, f"{digest}{extension}")
    write_evidence_file(output / path, raw)
    return path.as_posix()


def read_archived_pdf(output, pdf_file):
    raw_path = (output / pdf_file).resolve()
    if not raw_path.is_relative_to((output / "raw").resolve()) or raw_path.suffix != ".pdf":
        raise ValueError("原件路径不是 raw 目录中的 PDF")
    pdf = raw_path.read_bytes()
    if not pdf.startswith(b"%PDF-") or hashlib.sha256(pdf).hexdigest() != raw_path.stem:
        raise ValueError("原件与采集时记录的 PDF 哈希不符")
    return pdf


def previous_pdf_results(output, section):
    try:
        report = json.loads((output / "run_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = report.get(section) if isinstance(report, dict) else None
    return items if isinstance(items, dict) else {}


def fetch_standard_pdf(collector, evidence, previous=None):
    url = evidence["pdf_url"]
    stored = {}
    if previous and previous.get("pdf_status") == "verified_cover" and previous.get("pdf_url") == url:
        stored = previous.get("pdf_validators") or {}
    conditions = {
        request_header: stored[response_header]
        for request_header, response_header in (
            ("If-None-Match", "ETag"), ("If-Modified-Since", "Last-Modified")
        )
        if stored.get(response_header)
    }
    response, pdf = collector.fetch(url, conditions)
    evidence["pdf_fetch"] = "downloaded"
    if response.status_code == 304:
        try:
            pdf = read_archived_pdf(collector.output, previous["pdf_file"])
        except (KeyError, OSError, ValueError):
            response, pdf = collector.fetch(url)
        else:
            evidence["pdf_fetch"] = "reused"
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("公开原文链接未返回 PDF")
    validators = dict(stored) if evidence["pdf_fetch"] == "reused" else {}
    validators.update({header: response.headers[header] for header in ("ETag", "Last-Modified")
                       if response.headers.get(header)})
    if validators:
        evidence["pdf_validators"] = validators
    return pdf


def export_verified_pdfs(output, standards):
    for number, evidence in standards.items():
        if evidence.get("pdf_status") != "verified_cover":
            continue
        evidence.pop("delivery_file", None)
        evidence.pop("delivery_error", None)
        try:
            pdf = read_archived_pdf(output, evidence["pdf_file"])
            host = urlsplit(evidence["pdf_url"]).hostname
            if not host:
                raise ValueError("缺少 PDF 下载来源")
            source = "食品伙伴网" if host == "foodmate.net" or host.endswith(".foodmate.net") else host
            name = f"{number}_{evidence['doc_title']}_{source}"
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).rstrip(" .")
            relative = Path("documents", f"{name}.pdf")
            write_evidence_file(output / relative, pdf)
            evidence["delivery_file"] = relative.as_posix()
        except (OSError, KeyError, ValueError) as exc:
            evidence["delivery_error"] = str(exc)


def catalog_url(base, href):
    target = urlsplit(urljoin(base, href))
    query = parse_qs(target.query, keep_blank_values=True)
    if (target.hostname != "down.foodmate.net" or target.path != "/standard/hangye.php"
            or not query.keys() <= {"class_id", "parentid", "page"}
            or "class_id" not in query
            or not all(len(values) == 1 and values[0].isdecimal() for values in query.values())):
        return ""
    return target._replace(scheme="https", fragment="").geturl()


def child_catalogs(page, url):
    parent = parse_qs(urlsplit(url).query)["class_id"]
    for link in page.select(".pnav-box .box-list a[href]"):
        child = catalog_url(url, link["href"])
        if child and parse_qs(urlsplit(child).query).get("parentid") == parent:
            yield link.get_text(" ", strip=True), child


def following_catalog_page(page, url):
    pager = page.select_one(".fl_r .pages")
    if pager is None:
        return ""
    current = parse_qs(urlsplit(url).query).get("page", ["1"])[0]
    active = pager.find("strong")
    if active and active.get_text(strip=True) != current:
        raise ValueError("返回的列表页码与请求不符")
    total = re.search(r"/\s*(\d+)\s*页", pager.get_text(" ", strip=True))
    if total and int(current) >= int(total[1]):
        return ""
    for link in pager.select("a[href]"):
        if "下一页" not in link.get_text(strip=True):
            continue
        next_url = catalog_url(url, link["href"])
        query = parse_qs(urlsplit(next_url).query)
        previous_query = parse_qs(urlsplit(url).query)
        previous_query["page"] = [str(int(current) + 1)]
        if query == previous_query:
            return next_url
        raise ValueError(f"下一页链接不属于当前栏目或页码不连续：{link['href']}")
    if total and int(current) < int(total[1]):
        raise ValueError("栏目还有后续页，但缺少下一页链接")
    return ""


def archived_html(output, relative):
    if not relative:
        return b""
    path = (output / relative).resolve()
    if path.suffix != ".html" or not path.is_relative_to((output / "raw").resolve()):
        return b""
    try:
        raw = path.read_bytes()
    except OSError:
        return b""
    return raw if hashlib.sha256(raw).hexdigest() == path.stem else b""


def legacy_progress(output, preview):
    paths = [output / "run_summary.json", *sorted(
        (output / "reports").glob("*/run_summary.json"), key=lambda path: path.stat().st_mtime, reverse=True,
    )]
    for path in paths:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if report.get("status") == "running" or report.get("incremental") or bool(report.get("preview")) != preview:
            continue
        if report.get("snapshot_updated"):
            break
        if not report.get("catalogs"):
            continue
        pages = {
            item["url"]: item["raw_file"]
            for category in report["catalogs"]
            for item in [*category.get("pages", []), *category.get("failures", [])]
            if item.get("raw_file") and item.get("url")
        }
        details = {}
        for item in report.get("standards", {}).values():
            url = item.get("catalog_url")
            if not url or not (path_match := DETAIL_PATH.fullmatch(urlsplit(url).path)):
                continue
            hashes = list((output / "raw" / f"standard-{path_match[1]}").glob("*.html"))
            raw_file = item.get("catalog_file") or (hashes[0].relative_to(output).as_posix() if len(hashes) == 1 else "")
            details[url] = {**item, "catalog_file": raw_file}
        return {"pages": pages, "details": details}
    return {"pages": {}, "details": {}}


def parse_catalog_page(raw, url, first_page, root):
    page = BeautifulSoup(raw, "html.parser")
    links = page.select(".fl_r .bz_list .bz_listl a[href]:has(b)")
    if not links:
        raise ValueError("右侧列表没有可识别的标准条目")
    records = []
    for link in links:
        target = urlsplit(urljoin(url, link["href"]))
        if target.hostname != "down.foodmate.net" or not DETAIL_PATH.fullmatch(target.path):
            raise ValueError(f"列表出现无法识别的标准详情链接：{link['href']}")
        detail = target._replace(scheme="https", query="", fragment="").geturl()
        title = link.b.get_text(" ", strip=True)
        prefix = re.match(STANDARD_NUMBER, title)
        icon = link.find("img")
        info = link.find_parent(class_="bz_listl").select_one(".ls_bq")
        dates = dict(re.findall(r"(发布日期|实施日期)\s*[:：]\s*(\d{4}-\d{2}-\d{2})",
                                info.get_text(" ", strip=True) if info else ""))
        records.append({"catalog_url": detail, "list_title": title,
                        "listed_number": standard_number(prefix[0]) if prefix else "",
                        "listed_status": STATUS_ICONS.get(urlsplit(icon.get("src", "")).path.rsplit("/", 1)[-1], "") if icon else "",
                        "listed_published_at": dates.get("发布日期", ""), "listed_effective_at": dates.get("实施日期", "")})
    children = list(child_catalogs(page, url)) if first_page else []
    if root and first_page and not children:
        raise ValueError("未识别到调味品分类树的子栏目")
    return {"url": url, "next_url": following_catalog_page(page, url),
            "entries": len(links), "children": children, "records": records}


def load_catalog_page(collector, url, first_page, root, legacy_file, evidence):
    if raw := archived_html(collector.output, legacy_file):
        try:
            data = parse_catalog_page(raw, url, first_page, root)
        except ValueError:
            pass
        else:
            return {**data, "raw_file": legacy_file}
    _, raw = collector.fetch(url)
    evidence["raw_file"] = save_evidence(collector.output, "catalog-pages", raw, ".html")
    return {**parse_catalog_page(raw, url, first_page, root), **evidence}


def discover_standards(collector, report, checkpoint, legacy_pages, preview=False):
    standards = {}
    categories = [("调味品总列表", CATALOG)]
    known = {CATALOG}
    for name, entry in categories:
        stats = {"name": name, "url": entry, "pages": [], "failures": [], "detail_urls": [], "resume_url": entry}
        report["catalogs"].append(stats)
        url = entry
        visited = set()
        detail_urls = {}
        max_pages = 2 if entry == CATALOG else 1
        while url and (not preview or len(stats["pages"]) < max_pages):
            evidence = {"url": url}
            try:
                if url in visited:
                    raise ValueError("列表翻页形成循环")
                visited.add(url)
                saved = checkpoint.execute("SELECT data FROM pages WHERE url = ?", (url,)).fetchone()
                if saved:
                    data = json.loads(saved[0])
                else:
                    data = load_catalog_page(collector, url, not stats["pages"], entry == CATALOG,
                                             legacy_pages.get(url), evidence)
                    with checkpoint:
                        checkpoint.execute("INSERT INTO pages VALUES (?, ?)", (url, json.dumps(data, ensure_ascii=False)))
                    origin = "复用上轮网页" if data["raw_file"] == legacy_pages.get(url) else "新采集"
                    print(f"[{name}] 列表第 {len(stats['pages']) + 1} 页，发现 {data['entries']} 条标准（{origin}）。", flush=True)
                for record in data["records"]:
                    detail = record["catalog_url"]
                    source = standards.setdefault(detail, {**record, "catalog_categories": [], "discovery_urls": []})
                    if name not in source["catalog_categories"]:
                        source["catalog_categories"].append(name)
                    if url not in source["discovery_urls"]:
                        source["discovery_urls"].append(url)
                    detail_urls[detail] = None
                children = data["children"]
                if preview:
                    children = children[:1] if entry == CATALOG else []
                for child_name, child in children:
                    if child not in known:
                        known.add(child)
                        prefix = "调味品" if entry == CATALOG else name
                        categories.append((f"{prefix}/{child_name}", child))
                stats["pages"].append({k: data[k] for k in ("url", "next_url", "entries", "raw_file")})
                stats["detail_urls"] = list(detail_urls)
                url = stats["resume_url"] = data["next_url"]
            except CRAWL_ERRORS as exc:
                stats["failures"].append({**evidence, "stage": "列表", "error": str(exc)})
                break
        if preview and len(stats["pages"]) == max_pages:
            stats["resume_url"] = ""
    return standards


def preview_standards(standards):
    # Exercise a newly included standard, a public PDF and an edition from the subtree.
    families = {number for numbers in PRODUCT_FAMILIES.values() for number in numbers}
    selected = {}
    for predicate in (
        lambda item: bool(item["listed_number"]) and item["listed_number"].rsplit("-", 1)[0] not in families,
        lambda item: item["listed_number"] in PUBLIC_PDFS or item["listed_number"] in PILOT_STANDARDS,
        lambda item: any(name != "调味品总列表" for name in item["catalog_categories"]) and item["listed_number"].startswith("T/"),
    ):
        for url, source in standards.items():
            if url not in selected and predicate(source):
                selected[url] = source
                break
    return selected


def read_text_clauses(page, textpage=None):
    text = "\n".join(line.strip() for line in page.get_text(sort=True, textpage=textpage).splitlines())
    headings = list(TOP_HEADING.finditer(text.translate(HEADING_TRANS)))
    # Require the next heading on the same page so each extracted clause has a clear end.
    for heading, following in zip(headings, headings[1:]):
        number, title = heading.groups()
        body = text[heading.end():following.start()].strip()
        matched_body = body.translate(HEADING_TRANS)
        if not body or TABLE_HEADING.search(matched_body):
            continue
        if (number, compact(title)) == ("1", "范围"):
            yield number, "范围", body
        elif compact(title) in {"术语和定义", "术语与定义"}:
            term_heading = re.compile(
                rf"^({number}(?:\.\d+)+)[ \t]*(?:\n[ \t]*)?[“”\"]?([\u3400-\u9fffA-Za-z].*)$", re.M
            )
            terms = list(term_heading.finditer(matched_body))
            if not terms:
                yield number, title, body
            else:
                ends = [term.start() for term in terms[1:]] + [len(body)]
                for index, (term, end) in enumerate(zip(terms, ends)):
                    definition = body[term.end():end].strip()
                    if textpage is not None:
                        if not re.search(r"[\u3400-\u9fff]", term[2]):
                            continue
                        group, suffix = term[1].rsplit(".", 1)
                        if index + 1 < len(terms):
                            next_group, next_suffix = terms[index + 1][1].rsplit(".", 1)
                            if next_group == group and int(next_suffix) > int(suffix) + 1:
                                continue
                    if definition:
                        yield term[1], term[2].strip(), definition


def ocr_page(page):
    return page.get_textpage_ocr(
        language="chi_sim+eng", dpi=350, full=True, tessdata=os.environ.get("TESSDATA_PREFIX")
    )


def document_text_rows(document, source, diagnostics):
    native = [(page.number + 1, clause) for page in document for clause in read_text_clauses(page)]
    if native:
        selected = native
        method = "原生文字"
    else:
        selected = []
        method = "OCR"
        for page_number in range(1, min(len(document), 8)):
            page = document[page_number]
            try:
                textpage = ocr_page(page)
            except (RuntimeError, ValueError) as exc:
                diagnostics["ocr_error"] = str(exc)
                break
            selected.extend((page_number + 1, clause) for clause in read_text_clauses(page, textpage))
            if selected:
                break
    for page_number, (section_number, title, body) in selected:
        yield {
            "section": f"{section_number} {title}",
            "position": f"第 {section_number} 条 / PDF 第 {page_number} 页",
            "page": page_number, "content": " ".join(body.split()), "coverage": "原文条款",
            "evidence_url": f"{source['pdf_url']}#page={page_number}", "text_method": method,
            "review_reason": OCR_REVIEW if method == "OCR" else "",
        }


def read_graded_table(rows, position):
    grades = ["特级", "一级", "二级", "三级"]
    if (len(rows) < 4 or any(len(row) != 9 for row in rows)
            or [compact(cell) for cell in rows[0][:2]] != ["项目", "指标"]
            or [index for index, cell in enumerate(rows[1]) if cell] != [1, 5]
            or [compact(cell) for cell in rows[2][1:]] != grades * 2):
        raise ValueError("理化指标表的产品类别和等级表头无法可靠对应")
    products = [compact(rows[1][1])] * 4 + [compact(rows[1][5])] * 4
    for row_index, (item_text, *cells) in enumerate(rows[3:], start=1):
        item = ITEM.fullmatch(compact(item_text))
        if not item:
            raise ValueError(f"理化指标表第 {row_index} 条无法确认指标或单位")
        record = {
            **position, "position": f"{position['position']} / 第 {row_index} 条",
            "metric": item[1], "item_text": item_text,
        }
        # A merged cell can express one requirement for all product types and grades.
        relative = re.fullmatch(r"不应超过氨基酸态氮含量的\d+(?:\.\d+)?%", compact(cells[0]))
        if relative and not any(cells[1:]):
            yield {**record, "limit_text": cells[0],
                   "content": f"{item[1]}：{cells[0]}。"}
            continue
        if not item[3] or not all(re.fullmatch(r"\d+(?:\.\d+)?", compact(cell)) for cell in cells):
            raise ValueError(f"理化指标表第 {row_index} 条无法按等级确认数值")
        for product, grade, cell in zip(products, grades * 2, cells):
            value = compact(cell)
            yield {
                **record, "product_type": product, "grade": grade, "unit": item[2],
                "comparator": item[3], "limit_value": value, "limit_text": cell,
                "content": f"{product}，{grade}，{item[1]} {item[3]}{value} {item[2]}。",
            }


def verify_pdf_cover(document, metadata, diagnostics):
    if not document.is_pdf or document.needs_pass or not len(document):
        raise ValueError("标准原文无法作为文字版 PDF 读取")
    cover_page = document[0]
    cover = normalized_cover(cover_page.get_text())
    # These glyph mappings occur in legacy editions of the national standards.
    legacy = "犌犅" in cover and "\ue011" in cover
    if legacy:
        cover = cover.replace("犌犅", "GB").replace("\ue011", "-")
    number = metadata["doc_number"]
    expected = re.escape(normalized_cover(number))
    if re.fullmatch(SPACE_YEAR_NUMBER, number):
        expected = expected[:-4] + "-?" + expected[-4:]
    expected += r"(?!\d)"
    if not re.search(expected, cover):
        cover = normalized_cover(cover_page.get_text(sort=True))
        # Some covers draw the date dashes separately from the digits.
        cover = re.sub(r"(\d{4})\){3}(\d{2})\){3}(\d{2})--(?=发布|实施)", r"\1-\2-\3", cover)
    cover_ocr = not re.search(expected, cover) and not re.search(STANDARD_NUMBER, cover)
    if cover_ocr:
        try:
            cover = normalized_cover(cover_page.get_text(textpage=ocr_page(cover_page), sort=True))
        except RuntimeError as exc:
            raise ValueError(f"扫描封面无法识别：{exc}") from exc
    if re.search(r"征求意见稿|送审稿|报批稿", cover):
        raise ValueError("PDF 为标准草案，需补正式发布的原文")
    if not re.search(expected, cover):
        raise ValueError("PDF 封面编号与目录不一致")
    date_pattern = r"\d{4}-\d{2}-\d{2}"
    labels = (("published_at", "发布"), ("effective_at", "实施"))
    labeled_dates = [re.search(rf"({date_pattern}){label}", cover) for _, label in labels]
    cover_dates = [match[1] if match else "" for match in labeled_dates]
    if legacy and not cover_ocr and not any(cover_dates):
        # Some legacy PDFs encode the labels as punctuation. Check both cover dates in order.
        cover_dates = (re.findall(date_pattern, cover) + ["", ""])[:2]
    elif cover_ocr:
        detected_dates = re.findall(date_pattern, cover)
        expected_dates = [metadata[field] for field, _ in labels]
        if len(detected_dates) != 2 or detected_dates != expected_dates:
            raise ValueError("扫描封面无法同时核对发布日期和实施日期")
        cover_dates = detected_dates
    for (field, label), value in zip(labels, cover_dates):
        if metadata[field] and value != metadata[field]:
            raise ValueError(f"PDF 封面与目录的{label}日期不一致或缺失")
    if cover_ocr:
        diagnostics["cover_method"] = "OCR"


def read_pdf_rows(pdf, metadata, source, diagnostics):
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        verify_pdf_cover(document, metadata, diagnostics)

        yield from document_text_rows(document, source, diagnostics)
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
                if rows and (source.get("graded") or
                             [compact(v) for v in rows[0]] == ["项目", "指标", "检验方法"]):
                    matches.append((page.number + 1, rows))
        if len(matches) != 1 or not matches[0][1]:
            raise ValueError(f"无法唯一识别 {source['table']} 的项目、指标和方法列")
        page_number, rows = matches[0]

    if source.get("graded"):
        yield from read_graded_table(rows, {
            "section": source["section"], "page": page_number, "coverage": "原文表格",
            "position": f"第 {source['section']} 条 / {source['table']} / PDF 第 {page_number} 页",
            "evidence_url": f"{source['pdf_url']}#page={page_number}",
        })
        return

    for index, (item_text, limit_text, method_text) in enumerate(rows[1:], start=1):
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


def publication_pdf(page_url, html, number):
    page = BeautifulSoup(html, "html.parser")
    title = page.title.get_text(" ", strip=True) if page.title else ""
    if not any(standard_number(match[0]) == number for match in re.finditer(STANDARD_NUMBER, title)):
        raise ValueError("政府公开页的标题未确认标准编号")
    matches = set()
    for link in page.select("a[href]"):
        url = urljoin(page_url, link["href"])
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != urlsplit(page_url).netloc:
            continue
        if not target.path.lower().endswith(".pdf"):
            continue
        label = link.get_text(" ", strip=True) + " " + unquote(target.path.rsplit("/", 1)[-1])
        if any(standard_number(match[0]) == number for match in re.finditer(STANDARD_NUMBER, label)):
            matches.add(target._replace(fragment="").geturl())
    if len(matches) != 1:
        raise ValueError("政府公开页未找到唯一匹配的标准 PDF 附件")
    return next(iter(matches))


def foodmate_file_url(base, href):
    target = urlsplit(urljoin(base, href))
    host = target.hostname or ""
    if target.scheme in {"http", "https"} and (host == "foodmate.net" or host.endswith(".foodmate.net")):
        return target._replace(scheme="https", fragment="").geturl()
    return ""


def preview_pdf(collector, url):
    _, raw = collector.fetch(url)
    page = BeautifulSoup(raw, "html.parser")
    frame = page.select_one("iframe#PdfIframe[src]")
    viewer = foodmate_file_url(url, frame["src"]) if frame else ""
    if viewer:
        files = parse_qs(urlsplit(viewer).query).get("file", [])
        if len(files) == 1 and (target := foodmate_file_url(viewer, files[0])):
            return target
    raise ValueError("公开预览页没有可识别的原文链接")


def collect_product_original(collector, metadata, source, evidence, previous):
    candidates = [(source.get("pdf_url"), "download"),
                  (PUBLICATION_PAGES.get(metadata["doc_number"]), "publication"),
                  *source.get("catalog_pdf_links", [])]
    if source.get("reuse_archived_pdf") and previous and previous.get("pdf_status") == "verified_cover":
        candidates.insert(0, (previous.get("pdf_url"), "archived"))
    attempts = []
    tried = set()
    for url, kind in candidates:
        if not url or (url, kind) in tried:
            continue
        tried.add((url, kind))
        attempt = {"source_url": url}
        attempts.append(attempt)
        try:
            selected = {}
            pdf_url = url
            if kind == "publication":
                _, raw = collector.fetch(url)
                attempt["publication_file"] = save_evidence(collector.output, metadata["doc_id"], raw, ".html")
                pdf_url = publication_pdf(url, raw, metadata["doc_number"])
            elif kind == "preview":
                pdf_url = preview_pdf(collector, url)
            selected["pdf_url"] = attempt["pdf_url"] = pdf_url
            if kind == "archived":
                pdf = read_archived_pdf(collector.output, previous.get("pdf_file", ""))
                selected["pdf_fetch"] = "reused"
                if previous.get("pdf_validators"):
                    selected["pdf_validators"] = previous["pdf_validators"]
            else:
                pdf = fetch_standard_pdf(collector, selected, previous)
            original_rows = list(read_pdf_rows(pdf, metadata, {**source, "pdf_url": pdf_url}, selected))
            pdf_file = save_evidence(collector.output, metadata["doc_id"], pdf, ".pdf")
        except (requests.RequestException, OSError, ValueError, RuntimeError, pymupdf.FileDataError) as exc:
            attempt.update(status="failed", error=str(exc))
            continue

        attempt["status"] = "verified_cover"
        metadata.update(pdf_url=pdf_url, pdf_file=pdf_file, source_url=pdf_url)
        clause_rows = sum(row["coverage"] == "原文条款" for row in original_rows)
        evidence.update(
            selected, pdf_file=pdf_file, pdf_status="verified_cover", pdf_attempts=attempts,
            table_rows=sum(row["coverage"] == "原文表格" for row in original_rows),
            clause_rows=clause_rows,
            ocr_rows=sum(row.get("text_method") == "OCR" for row in original_rows),
        )
        if kind == "publication":
            evidence["publication_url"] = url
        if not clause_rows:
            evidence["text_review_reason"] = "无法可靠分离适用范围或术语条款，需回查原件。"
        return original_rows
    if attempts:
        evidence.update(pdf_status="needs_review", pdf_attempts=attempts, pdf_error=attempts[-1]["error"])
    else:
        evidence["pdf_error"] = source.get("pdf_unavailable") or "详情页没有公开的 PDF 下载或预览链接"
    return []


def collect_standard(collector, source, previous, seen_numbers, legacy=None):
    catalog = source["catalog_url"]
    archived = archived_html(collector.output, (legacy or {}).get("catalog_file"))
    raw = archived
    if not raw:
        _, raw = collector.fetch(catalog)
    detail_id = DETAIL_PATH.fullmatch(urlsplit(catalog).path)[1]
    catalog_file = save_evidence(collector.output, f"standard-{detail_id}", raw, ".html")
    page = BeautifulSoup(raw, "html.parser")
    try:
        parsed = read_catalog(page, source["listed_number"])
    except ValueError:
        if not archived:
            raise
        _, raw = collector.fetch(catalog)
        catalog_file = save_evidence(collector.output, f"standard-{detail_id}", raw, ".html")
        page = BeautifulSoup(raw, "html.parser")
        parsed = read_catalog(page, source["listed_number"])
    number = parsed["doc_number"]
    doc_id = re.sub(r"[^a-z0-9.\-]+", "-", number.lower())
    if number in seen_numbers:
        doc_id += f"-{detail_id}"
    product = next((name.split("/")[-1] for name in source["catalog_categories"] if "/" in name), "调味品")
    category = parsed.pop("category") or "食品标准"
    links = []
    for anchor in page.select("a[href]"):
        target = foodmate_file_url(catalog, anchor["href"])
        path = urlsplit(target).path
        if path == "/standard/yulan.php":
            links.append((target, "preview"))
        elif path == "/standard/down.php" or path.lower().endswith(".pdf"):
            links.append((target, "download"))
    preset = {key: value for key, value in PILOT_STANDARDS.get(number, {}).items() if key != "catalog_url"}
    pdf_source = {
        **preset, "pdf_url": PUBLIC_PDFS.get(number, preset.get("pdf_url")),
        "catalog_pdf_links": links, "product_type": product,
        "reuse_archived_pdf": bool(archived),
        "pdf_unavailable": "详情页标注暂无下载文本" if page.select_one(".zwwb") else "",
    }
    metadata = {
        **parsed, "doc_id": doc_id, "version": number,
        "doc_type": "标准", "subcategory": f"{category}/{product}", "product_type": product,
        "catalog_url": catalog, "catalog_file": catalog_file,
        "source_url": catalog, "review_note": STANDARDS_REVIEW_NOTE, "official_url": OFFICIAL_DETAILS.get(number, ""),
        "catalog_categories": json.dumps(source["catalog_categories"], ensure_ascii=False),
    }
    corrections = {}
    for field, value in OFFICIAL_DATE_CORRECTIONS.get(number, {}).items():
        if metadata[field] != value:
            corrections[field] = {"catalog": metadata[field], "official": value}
            metadata[field] = value
    version_evidence = metadata["official_url"] if corrections else catalog
    metadata["source_url"] = version_evidence
    dates = f"{number}《{metadata['doc_title']}》。"
    if metadata["published_at"]:
        dates += f"发布日期为 {metadata['published_at']}。"
    if metadata["effective_at"]:
        dates += f"实施日期为 {metadata['effective_at']}。"
    if metadata["replaces"]:
        dates += f"代替 {metadata['replaces']}。"
    if metadata["replaced_by"]:
        dates += f"被 {metadata['replaced_by']} 替代。"
    if metadata["withdrawn_at"]:
        dates += f"废止日期为 {metadata['withdrawn_at']}。"
    if metadata["scope"]:
        dates += f"{metadata['scope']}。"
    sources = {
        "catalog_url": catalog, "catalog_file": catalog_file, "product_type": product,
        "doc_title": metadata["doc_title"], "doc_number": number,
        "catalog_categories": source["catalog_categories"], "standard_status": metadata["status"],
        "discovery_urls": source.get("discovery_urls", []),
        "pdf_status": "metadata_only", "table_rows": 0, "clause_rows": 0,
        "missing_dates": [key for key in ("published_at", "effective_at") if not metadata[key]],
    }
    if metadata["official_url"]:
        sources["official_url"] = metadata["official_url"]
    if corrections:
        sources["date_corrections"] = corrections
    original_rows = collect_product_original(
        collector, metadata, pdf_source, sources, legacy or previous.get(catalog) or previous.get(number),
    )
    metadata["pdf_error"] = sources.get("pdf_error", "")
    metadata["data_issue"] = sources.get("text_review_reason", "")
    records = [{
        **metadata, "section": "版本信息",
        "position": "日期以全国标准信息公开平台为准" if corrections else "食品伙伴网标准详情与标准介绍",
        "evidence_url": version_evidence, "raw_file": "" if corrections else catalog_file,
        "content": dates, "coverage": "目录信息",
    }]
    records.extend({**metadata, **row, "raw_file": metadata["pdf_file"]} for row in original_rows)
    return records, sources


def original_follow_up(records, evidence, today):
    versions = {row["doc_number"]: row for row in records if row["coverage"] == "目录信息"}
    upcoming = {
        number: row["effective_at"] for number, row in versions.items() if row["effective_at"] > today
    }
    historical = {
        number for number, row in versions.items() if row["withdrawn_at"] and row["withdrawn_at"] <= today
    }
    for number, row in versions.items():
        if row["effective_at"] and row["effective_at"] <= today and evidence[number]["pdf_status"] == "verified_cover":
            historical.update(old for old in row["replaces"].split("；")
                              if old in versions and old.rsplit("-", 1)[0] == number.rsplit("-", 1)[0])
    missing = [
        number for number in PRIORITY_ORIGINALS
        if number not in upcoming and number not in historical
        and evidence.get(number, {}).get("pdf_status") != "verified_cover"
    ]
    return {"priority_missing": missing, "upcoming": upcoming, "historical": sorted(historical)}


def write_standards_brief(output, report):
    standards = report["standards"]
    follow_up = report.get("original_follow_up", {})
    priority = set(follow_up.get("priority_missing", []))
    upcoming = follow_up.get("upcoming", {})
    historical = set(follow_up.get("historical", []))
    covered = sum(result["status"] == "collected" for result in standards.values())
    originals = sum(result.get("pdf_status") == "verified_cover" for result in standards.values())
    summary = (f"本轮查到 **{covered} 个标准版本**，取得 **{originals} 份已核对封面的原文**，"
               f"另有 **{covered - originals} 个版本待取得或核验原文**。")
    if copies := sum(bool(item.get("delivery_file")) for item in standards.values()):
        summary += f"已在 `documents/` 整理 {copies} 份可读文件名的 PDF。"
    if priority:
        summary += f"其中 **{len(priority)} 份优先核对或补齐**。"
    if failed := len(standards) - covered:
        summary += f"另有 {failed} 个版本的详情采集遇到问题。"

    rows = []
    for number in sorted(standards, key=lambda number: (number not in priority, number)):
        result = standards[number]
        source = "—"
        notes = []
        if result["status"] == "failed":
            status = "详情采集遇到问题"
        elif result.get("pdf_status") == "verified_cover":
            status = "已取得原文"
            source = urlsplit(result["pdf_url"]).hostname or "—"
            if result.get("publication_url"):
                notes.append("政府公开页补齐")
            if result.get("pdf_fetch") == "reused":
                notes.append("网站确认未更新，复用本地原文")
            if result.get("ocr_rows"):
                notes.append("OCR 条款待核对")
            if result.get("text_review_reason"):
                notes.append("条款待整理")
        elif result.get("pdf_status") == "needs_review":
            status = "原文待核验"
        else:
            status = "仅有目录信息"
        if number in priority:
            notes.append("优先补齐")
        if number in upcoming:
            notes.append(f"{upcoming[number]} 实施")
        if number in historical:
            notes.append("历史版本")
        if result.get("delivery_error"):
            notes.append("文件导出遇到问题，详见运行明细")
        rows.append((number, result.get("doc_title", "—"), status, source, "，".join(notes)))
    return write_markdown_report(output, "产品标准采集简报", report, summary,
                                 ("标准号", "标准名称", "本轮结果", "原文来源", "说明"), rows)


def catalog_failure_summary(report):
    catalogs = report["catalogs"]
    standards = report["standards"].values()
    list_failures = {
        failure["url"] for catalog in catalogs for failure in catalog["failures"]
        if failure["stage"] == "列表"
    }
    detail_failures = sum(item["status"] == "failed" for item in standards)
    by_catalog = [
        {failure["url"] for failure in catalog["failures"] if failure["stage"] == "PDF"}
        for catalog in catalogs
    ]
    unique_pdf_links = len(set().union(*by_catalog))
    listed_pdf_links = sum(map(len, by_catalog))
    pending_originals = sum(item.get("pdf_status") == "needs_review" for item in standards)
    metadata_only = sum(item.get("pdf_status") == "metadata_only" for item in standards)
    reasons = Counter(
        attempt["error"] for item in standards for attempt in item.get("pdf_attempts", [])
        if attempt["status"] == "failed"
    )

    paragraphs = [f"列表页失败 **{len(list_failures):,} 个**，标准详情失败 **{detail_failures:,} 条**。"]
    if listed_pdf_links:
        paragraphs.append(
            f"表中按栏目列出 **{listed_pdf_links:,} 条 PDF 失败链接**，跨栏目去重后有 **{unique_pdf_links:,} 个链接**。"
            "同一标准可能有下载和预览等多个入口，同一链接也可能同时列在总列表和子栏目。"
        )
    if reasons:
        common = "、".join(f"{reason}（{count:,} 次）" for reason, count in reasons.most_common(3))
        paragraphs.append(f"按全站 PDF 尝试次数统计，最常见的失败原因包括{common}。")
    paragraphs.append(
        f"**{pending_originals:,} 份标准**原文待获取或核验，另有 **{metadata_only:,} 份**没有找到公开 PDF 入口。"
        "这些标准的详情信息可写入 CSV，CSV 是否已更新见本轮状态。"
    )
    return "\n\n".join(paragraphs)


def collect_recent_standards(collector, checkpoint, page_limit):
    output = collector.output
    started_at = datetime.now(BEIJING)
    report = {"status": "running", "started_at": started_at.isoformat(timespec="seconds"),
              "catalogs": [], "standards": {}, "preview": False, "incremental": True,
              "snapshot_updated": False, "checkpoint": "crawl_state.sqlite3"}
    baseline = {}
    by_number = {}
    for url, data, rows in checkpoint.execute("SELECT url,data,rows FROM details ORDER BY rowid"):
        key, result = json.loads(data)
        baseline[url] = (key, result, json.loads(rows))
        by_number.setdefault(result["doc_number"], []).append(url)
    if not baseline or not (output / "records.csv").is_file():
        raise ValueError("缺少完整采集基线，请先完成一次产品标准全量采集。")

    destinations = [("调味品总列表", CATALOG)]
    visited = {CATALOG}
    candidates = {}
    for name, entry in destinations:
        stats = {"name": name, "url": entry, "pages": [], "failures": [], "detail_urls": []}
        report["catalogs"].append(stats)
        evidence = {}
        def load(url, first):
            evidence["url"] = url
            return load_catalog_page(collector, url, first, entry == CATALOG, "", evidence)

        try:
            for page in recent_pages(entry, load, baseline.keys(), "catalog_url", page_limit):
                stats["pages"].append({key: page[key] for key in ("url", "next_url", "raw_file", "entries")})
                print(f"[{name}] 已检查第 {len(stats['pages'])} 页更新。", flush=True)
                stats["detail_urls"].extend(item["catalog_url"] for item in page["records"])
                for child_name, child in page["children"]:
                    if child not in visited:
                        visited.add(child)
                        prefix = "调味品" if entry == CATALOG else name
                        destinations.append((f"{prefix}/{child_name}", child))
                for item in page["records"]:
                    url = item["catalog_url"]
                    source = candidates.setdefault(url, {**item, "catalog_categories": [], "discovery_urls": []})
                    if name not in source["catalog_categories"]:
                        source["catalog_categories"].append(name)
                    if page["url"] not in source["discovery_urls"]:
                        source["discovery_urls"].append(page["url"])
        except CRAWL_ERRORS as exc:
            stats["failures"].append({**evidence, "stage": "列表", "error": str(exc)})
        stats["detail_urls"] = list(dict.fromkeys(stats["detail_urls"]))
        stats.update(visited_pages=len(stats["pages"]), listed=len(stats["detail_urls"]), collected=0)

    def enqueue(url, source):
        checkpoint.execute("INSERT INTO recent_pending VALUES (?,?) ON CONFLICT DO NOTHING",
                           (url, json.dumps(source, ensure_ascii=False)))

    if not any(item["failures"] for item in report["catalogs"]):
        with checkpoint:
            for url, source in candidates.items():
                if url not in baseline:
                    enqueue(url, source)
                    continue
                _, old, rows = baseline[url]
                previous_listing = old.get("listing", {})
                changes = {"listed_number": old["doc_number"], "listed_status": old["standard_status"],
                           "listed_effective_at": rows[0]["effective_at"],
                           "listed_published_at": rows[0]["published_at"]}
                if any(source.get(field) and source[field] != previous_listing.get(field, value)
                       for field, value in changes.items()):
                    enqueue(url, source)
            for url, (_, old, rows) in baseline.items():
                if (old["standard_status"] == "即将实施" and (effective := rows[0]["effective_at"])
                        and effective <= started_at.date().isoformat() and old.get("checked_on") != started_at.date().isoformat()):
                    enqueue(url, {"catalog_url": url, "listed_number": old["doc_number"],
                                  "catalog_categories": old["catalog_categories"]})

    updated = {}
    errors = []
    interrupted = False
    list_failed = any(item["failures"] for item in report["catalogs"])
    try:
        attempted = set()
        while not list_failed:
            pending = [(url, raw) for url, raw in checkpoint.execute("SELECT url,data FROM recent_pending ORDER BY rowid")
                       if url not in attempted]
            if not pending:
                break
            for url, raw in pending:
                attempted.add(url)
                source = json.loads(raw)
                previous = baseline.get(url)
                if previous:
                    source["catalog_categories"] = list(dict.fromkeys(previous[1]["catalog_categories"] + source["catalog_categories"]))
                try:
                    rows, evidence = collect_standard(collector, source, {url: previous[1]} if previous else {}, set(by_number))
                    if previous and evidence["doc_number"] != previous[1]["doc_number"]:
                        raise ValueError("同一详情链接的标准编号变化，请核对旧版与新版归属。")
                except CRAWL_ERRORS as exc:
                    errors.append({"url": url, "stage": "详情", "error": str(exc)})
                    continue
                number = evidence["doc_number"]
                if previous:
                    key = previous[0]
                    for row in rows:
                        row["doc_id"] = previous[2][0]["doc_id"]
                else:
                    key = f"{number} ({url})" if number in by_number else number
                result = {"status": "collected", **evidence, "checked_on": started_at.date().isoformat(),
                          "listing": {field: value for field, value in source.items() if field.startswith("listed_")}}
                baseline[url] = (key, result, rows)
                updated[key] = result
                with checkpoint:
                    checkpoint.execute("INSERT INTO details VALUES (?,?,?) ON CONFLICT(url) DO UPDATE SET data=excluded.data, rows=excluded.rows",
                                       (url, json.dumps((key, result), ensure_ascii=False), json.dumps(rows, ensure_ascii=False)))
                    checkpoint.execute("DELETE FROM recent_pending WHERE url=?", (url,))
                    if not previous:
                        for related in rows[0]["replaces"].split("；"):
                            for old_url in by_number.get(related, []):
                                if old_url not in attempted:
                                    old = baseline[old_url][1]
                                    enqueue(old_url, {"catalog_url": old_url, "listed_number": related,
                                                      "catalog_categories": old["catalog_categories"]})
                        by_number.setdefault(number, []).append(url)
                print(f"{number} 更新详情，PDF 状态 {result['pdf_status']}。", flush=True)
    except KeyboardInterrupt:
        interrupted = True

    for stats in report["catalogs"]:
        stats["collected"] = sum(url in baseline for url in stats["detail_urls"])
        stats["failures"].extend(error for error in errors if error["url"] in stats["detail_urls"])
    report["standards"] = {key: item for key, item, _ in baseline.values()}
    report["errors"] = errors
    complete = not (interrupted or list_failed or errors)
    if complete:
        report["import_manifest"] = write_records(output, FIELDS, (row for _, _, rows in baseline.values() for row in rows), incremental=True)
        export_verified_pdfs(output, updated)
    report.update(status="paused" if interrupted else "completed" if complete else "failed", snapshot_updated=bool(report.get("import_manifest")),
                  records=sum(len(rows) for _, _, rows in baseline.values()), finished_at=datetime.now(BEIJING).isoformat(timespec="seconds"))
    write_report(output, report)
    summary = f"本轮增量检查更新了 {len(updated):,} 条详情。详情失败 {len(errors):,} 条。"
    if complete and not report["import_manifest"]:
        summary += "没有需要提交知识库的变更。"
    rows = [(item["name"], item["visited_pages"], item["listed"], item["collected"],
             " ".join(failure["url"] for failure in item["failures"]) or "—") for item in report["catalogs"]]
    brief = write_markdown_report(output, "产品标准栏目采集简报", report, summary,
                                  ("栏目", "检查页数", "发现条数", "已有详情数", "失败链接"), rows)
    print(f"采集简报 {brief}")
    return 130 if interrupted else int(not complete)


def collect(output, preview=False, *, rebuild=False, page_limit=20):
    collector = Collector(output)
    with collector.session, closing(sqlite3.connect(output / "crawl_state.sqlite3", timeout=0)) as checkpoint:
        checkpoint.execute("PRAGMA locking_mode = EXCLUSIVE")
        checkpoint.executescript("BEGIN EXCLUSIVE; " + CHECKPOINT_SCHEMA + "COMMIT;")
        state = dict(checkpoint.execute("SELECT key, data FROM state"))
        if state.get("mode") not in (None, str(int(preview))):
            raise ValueError("此目录已有不同采集模式的进度")
        if "complete" in state and not preview and not rebuild:
            return collect_recent_standards(collector, checkpoint, page_limit)
        if "complete" in state:
            with checkpoint:
                checkpoint.execute("DELETE FROM pages")
                checkpoint.execute("DELETE FROM details")
                checkpoint.execute("DELETE FROM state")
                checkpoint.execute("DELETE FROM recent_pending")
            state = {}
        if not state:
            legacy = legacy_progress(output, preview)
            with checkpoint:
                checkpoint.executemany("INSERT INTO state VALUES (?, ?)", (
                    ("mode", str(int(preview))), ("legacy", json.dumps(legacy, ensure_ascii=False)),
                ))
        else:
            legacy = json.loads(state["legacy"])
        return collect_with_checkpoint(collector, checkpoint, legacy, preview)


def collect_with_checkpoint(collector, checkpoint, legacy, preview):
    output = collector.output
    previous = previous_pdf_results(output, "standards")
    previous.update({item["catalog_url"]: item for item in tuple(previous.values()) if item.get("catalog_url")})
    report = {
        "status": "running", "started_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "snapshot_updated": False, "catalogs": [], "standards": {}, "preview": preview,
        "checkpoint": "crawl_state.sqlite3",
    }
    records = []
    results = {}
    seen_numbers = set()
    for url, data, rows in checkpoint.execute("SELECT url, data, rows FROM details ORDER BY rowid"):
        key, evidence = json.loads(data)
        results[url] = report["standards"][key] = evidence
        records.extend(json.loads(rows))
        seen_numbers.add(evidence["doc_number"])
    pages_saved, = checkpoint.execute("SELECT COUNT(*) FROM pages").fetchone()
    if pages_saved or results:
        print(f"从断点继续，已保存 {pages_saved} 个列表页、{len(results)} 个标准详情。", flush=True)
    elif legacy["pages"]:
        print(f"复用上一轮保存的最多 {len(legacy['pages'])} 个列表页。", flush=True)

    interrupted = False
    try:
        discovered = discover_standards(collector, report, checkpoint, legacy["pages"], preview)
        standards = preview_standards(discovered) if preview else discovered
        if not any(stats["failures"] for stats in report["catalogs"]):
            for url, source in standards.items():
                if url in results:
                    continue
                try:
                    rows, evidence = collect_standard(collector, source, previous, seen_numbers, legacy["details"].get(url))
                except CRAWL_ERRORS as exc:
                    results[url] = report["standards"][url] = {
                        "status": "failed", **source, "error": str(exc),
                    }
                    print(f"详情采集失败，详见运行报告。{url}", flush=True)
                    continue

                number = evidence["doc_number"]
                key = f"{number} ({url})" if number in seen_numbers else number
                result = {"status": "collected", **evidence}
                with checkpoint:
                    checkpoint.execute("INSERT INTO details VALUES (?, ?, ?)", (
                        url, json.dumps((key, result), ensure_ascii=False), json.dumps(rows, ensure_ascii=False),
                    ))
                seen_numbers.add(number)
                records.extend(rows)
                results[url] = report["standards"][key] = result
                print(f"{number} 已采详情，PDF 状态 {evidence['pdf_status']}。", flush=True)
    except KeyboardInterrupt:
        interrupted = True

    # PDF failures are reported separately and do not make the catalog snapshot incomplete.
    incomplete_lists = any(stats["failures"] for stats in report["catalogs"])
    for stats in report["catalogs"]:
        stats["visited_pages"] = len(stats["pages"])
        stats["listed"] = len(stats["detail_urls"])
        stats["collected"] = 0
        for url in stats["detail_urls"]:
            result = results.get(url)
            if not result:
                continue
            if result["status"] == "failed":
                stats["failures"].append({"url": url, "stage": "详情", "error": result["error"]})
                continue
            stats["collected"] += 1
            for attempt in result.get("pdf_attempts", []):
                if attempt["status"] == "failed":
                    stats["failures"].append({
                        "url": attempt.get("pdf_url") or attempt["source_url"], "stage": "PDF",
                        "detail_url": url, "error": attempt["error"],
                    })

    failed = incomplete_lists or not records or any(item["status"] == "failed" for item in results.values())
    complete = not interrupted and not failed
    if complete:
        report["import_manifest"] = write_records(output, FIELDS, records)
        export_verified_pdfs(output, report["standards"])
        report["original_follow_up"] = original_follow_up(
            records, report["standards"], datetime.now(BEIJING).date().isoformat(),
        )
    report.update(
        status="paused" if interrupted else "completed" if complete else "failed", snapshot_updated=complete,
        records=len(records), finished_at=datetime.now(BEIJING).isoformat(timespec="seconds"),
    )
    write_report(output, report)
    catalogs_table = [
        (item["name"], item["visited_pages"], item["listed"], item["collected"],
         " ".join(dict.fromkeys(error["url"] for error in item["failures"])) or "—")
        for item in report["catalogs"]
    ]
    context = ["各栏目按详情链接统计。"]
    if preview:
        context.append("验证模式仅下载少量样本详情。")
    if not complete:
        context.append("采集进度已保存，本轮未更新 records.csv。")
    context.append(catalog_failure_summary(report))
    write_standards_brief(output, report)
    brief = write_markdown_report(
        output, "产品标准栏目采集简报", report, "\n\n".join(context),
        ("栏目", "已访问页数", "发现条数", "已采详情数", "失败链接"), catalogs_table,
    )
    if complete:
        with checkpoint:
            checkpoint.execute("INSERT INTO state VALUES ('complete', '1')")
    print(f"采集简报 {brief}")
    return 130 if interrupted else int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-preview", "--pilot", action="store_true",
                        help="验证总列表前两页、第一个子栏目和若干标准详情")
    parser.add_argument("--rebuild", action="store_true", help="重新遍历完整栏目")
    parser.add_argument("--update-page-limit", type=int, default=20, help="增量模式每个栏目最多扫描的列表页数")
    args = parser.parse_args()
    if args.update_page_limit < 2:
        parser.error("--update-page-limit 至少为 2")
    output = Path("output/foodmate-standards" if args.catalog_preview else "output/foodmate-product-standards")
    try:
        return collect(output, args.catalog_preview, rebuild=args.rebuild, page_limit=args.update_page_limit)
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
            parser.exit(1, "同一目录已有产品标准采集进程。\n")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
