"""Collect Foodmate product-standard versions and public original documents."""

import argparse
import hashlib
import json
import os
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit

import pymupdf
import requests
from bs4 import BeautifulSoup

from collector import BEIJING, Collector, write_markdown_report, write_records, write_report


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
CATALOGS = (
    "https://down.foodmate.net/info/sort/5/5105.html",
    "https://down.foodmate.net/info/sort/5/15386.html",
    "https://down.foodmate.net/standard/hangye.php?class_id=27",
)
ADDITIONAL_CATALOGS = {
    "GB/T 15691-2026": "https://down.foodmate.net/standard/sort/3/175546.html",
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
    "official_url", "text_method", "grade",
)
STANDARD_NUMBER = r"(?:GB(?:/T)?|SB/T|QB/T)\s*\d+(?:\.\d+)?\s*[-—–]\s*\d{4}(?!\d)"
REPLACEMENT = re.compile(rf"本(?:标准|文件)(?:于\s*\d{{4}}-\d{{2}}-\d{{2}}\s*)?代替\s*({STANDARD_NUMBER})")
ITEM = re.compile(r"(.+?)/[（(]([^()（）]+)[）)]([≥≤<>])?")
LIMIT = re.compile(r"([≥≤<>])?(\d+(?:\.\d+)?)")
METHOD = re.compile(r"(GB(?:/T)?)(\d+(?:\.\d+)+(?:-\d{4})?)")
HEADING_TRANS = str.maketrans("０１２３４５６７８９．　", "0123456789. ")
TOP_HEADING = re.compile(r"^([1-9]\d*)[ \t]*(?:\n[ \t]*)?([\u3400-\u9fff].*)$", re.M)
TABLE_HEADING = re.compile(r"^(?:续\s*)?表\s*[A-Z]?\s*\d", re.M)
REVIEW = "待审核人员对照正式标准原文和发布公告核实。"
OCR_REVIEW = "本条由文字识别生成，须逐字对照原件核实。"


def compact(value):
    return re.sub(r"\s+", "", value or "")


def normalized_cover(text):
    return unicodedata.normalize("NFKC", compact(text)).replace("⁃", "-")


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
        if number in OFFICIAL_DETAILS:
            source["official_url"] = OFFICIAL_DETAILS[number]
    report["missing_families"] = sorted(set(categories) - families)
    return dict(sorted(standards.items(), key=lambda item: (item[1]["product_type"], item[0])))


def find_official_references(collector, standards, report):
    families = {}
    for number, source in standards.items():
        if number.startswith("GB/T ") and not (source.get("pdf_url") or source.get("official_url")):
            families.setdefault(number.rsplit("-", 1)[0], set()).add(number)
    for family, numbers in families.items():
        url = OFFICIAL_SEARCH + "std_list?" + urlencode({"p.p1": 0, "p.p2": family})
        try:
            _, raw = collector.fetch(url)
            page = BeautifulSoup(raw, "html.parser")
        except (requests.RequestException, ValueError) as exc:
            report["official_lookup_errors"][family] = str(exc)
            continue
        for link in page.select("a[onclick]"):
            number = standard_number(link.get_text(" ", strip=True))
            match = re.fullmatch(r"showInfo\('([a-fA-F0-9]{32})'\);?", link["onclick"].strip())
            if number in numbers and match:
                standards[number]["official_url"] = OFFICIAL_SEARCH + f"newGbInfo?hcno={match[1]}"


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
            "review_reason": OCR_REVIEW if method == "OCR" else REVIEW,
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
    if not re.search(STANDARD_NUMBER, cover):
        cover = normalized_cover(cover_page.get_text(sort=True))
        # Some covers draw the date dashes separately from the digits.
        cover = re.sub(r"(\d{4})\){3}(\d{2})\){3}(\d{2})--(?=发布|实施)", r"\1-\2-\3", cover)
    cover_ocr = not re.search(STANDARD_NUMBER, cover)
    if cover_ocr:
        try:
            cover = normalized_cover(cover_page.get_text(textpage=ocr_page(cover_page), sort=True))
        except RuntimeError as exc:
            raise ValueError(f"扫描封面无法识别：{exc}") from exc
    if re.search(r"征求意见稿|送审稿|报批稿", cover):
        raise ValueError("PDF 为标准草案，需补正式发布的原文")
    number = re.search(STANDARD_NUMBER, cover)
    if not number or standard_number(number[0]) != metadata["doc_number"]:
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


def collect_standard(collector, number, source, previous=None):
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
        "source_url": catalog, "review_reason": REVIEW, "official_url": source.get("official_url", ""),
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
    if metadata["withdrawn_at"]:
        dates += f"废止日期为 {metadata['withdrawn_at']}。"
    if metadata["scope"]:
        dates += f"{metadata['scope']}。"
    sources = {
        "catalog_url": catalog, "catalog_file": catalog_file, "product_type": product,
        "doc_title": metadata["doc_title"],
        "discovery_urls": source.get("discovery_urls", []),
        "pdf_status": "metadata_only", "table_rows": 0, "clause_rows": 0,
        "missing_dates": [key for key in ("published_at", "effective_at") if not metadata[key]],
    }
    if metadata["official_url"]:
        sources["official_url"] = metadata["official_url"]
    if corrections:
        sources["date_corrections"] = corrections
    original_rows = []
    if pdf_url := source.get("pdf_url"):
        sources["pdf_url"] = pdf_url
        try:
            pdf = fetch_standard_pdf(collector, sources, previous)
            pdf_file = save_evidence(collector.output, doc_id, pdf, ".pdf")
            sources["pdf_file"] = pdf_file
            original_rows = list(read_pdf_rows(pdf, metadata, source, sources))
        except (requests.RequestException, OSError, ValueError, pymupdf.FileDataError) as exc:
            sources.update(pdf_status="needs_review", pdf_error=str(exc))
        else:
            metadata.update(pdf_url=pdf_url, pdf_file=pdf_file, source_url=pdf_url)
            clause_rows = sum(row["coverage"] == "原文条款" for row in original_rows)
            sources.update(
                pdf_status="verified_cover",
                table_rows=sum(row["coverage"] == "原文表格" for row in original_rows),
                clause_rows=clause_rows,
                ocr_rows=sum(row.get("text_method") == "OCR" for row in original_rows),
            )
            if not clause_rows:
                sources["text_review_reason"] = "无法可靠分离适用范围或术语条款，需回查原件。"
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
        old = row["replaces"]
        if (old in versions and old.rsplit("-", 1)[0] == number.rsplit("-", 1)[0]
                and row["effective_at"] and row["effective_at"] <= today
                and evidence[number]["pdf_status"] == "verified_cover"):
            historical.add(old)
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
    if missing := report.get("missing_families"):
        summary += f"目录未覆盖的标准系列有 {'、'.join(missing)}。"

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="Run only the two original soy sauce samples.")
    args = parser.parse_args()
    output = Path("output/foodmate-standards" if args.pilot else "output/foodmate-product-standards")
    collector = Collector(output)
    previous = previous_pdf_results(output, "standards")
    report = {
        "status": "running", "started_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "snapshot_updated": False, "catalogs": [], "missing_families": [],
        "official_lookup_errors": {}, "standards": {},
    }
    write_report(output, report)
    records = []
    with collector.session:
        standards = PILOT_STANDARDS if args.pilot else discover_standards(collector, report)
        if not args.pilot:
            find_official_references(collector, standards, report)
        write_report(output, report)
        for number, source in standards.items():
            try:
                rows, evidence = collect_standard(collector, number, source, previous.get(number))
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
        export_verified_pdfs(output, report["standards"])
        if not args.pilot:
            report["original_follow_up"] = original_follow_up(
                records, report["standards"], datetime.now(BEIJING).date().isoformat()
            )
    report.update(
        status="failed" if failed else "completed", snapshot_updated=not failed,
        records=len(records), finished_at=datetime.now(BEIJING).isoformat(timespec="seconds"),
    )
    write_report(output, report)
    print(f"采集简报 {write_standards_brief(output, report)}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
