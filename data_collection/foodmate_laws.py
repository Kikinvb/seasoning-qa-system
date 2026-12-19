"""Collect public regulations from Foodmate's four published-law sections."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup, Comment, NavigableString

from collector import BEIJING, LAWS_REVIEW_NOTE, Collector, recent_pages, write_markdown_report, write_records, write_report
from foodmate_standards import PRODUCT_FAMILIES, save_evidence


SITE = "https://law.foodmate.net/"
CATEGORIES = ("国家法规", "地方法规", "其他法规", "国外法规")
DETAIL = re.compile(r"/show-(\d+)\.html")
LIST_PAGE = re.compile(r"(.*/)list_(\d+)\.html")
DATE = r"\d{4}-\d{2}-\d{2}"
NUMERAL = r"[〇零一二三四五六七八九十百千万两0-9０-９]+"
ARTICLE = re.compile(rf"^(第\s*{NUMERAL}\s*条(?:\s*之\s*{NUMERAL})?)")
HEADING = re.compile(rf"^第\s*{NUMERAL}\s*[章节编]")
TABLE_FIELDS = {
    "发布单位": "issuer", "发布文号": "doc_number", "发布日期": "published_at",
    "生效日期": "effective_at", "废止日期": "withdrawn_at", "属性": "attribute",
    "专业属性": "professional_attribute", "备注": "remarks",
}
BADGES = {"xxyx.gif": "现行有效", "jjss.gif": "即将实施", "yjfz.gif": "已经废止", "jdxwj.gif": "阶段性文件"}
STATUS = {
    "现行有效": "现行有效", "即将实施": "即将实施", "已经废止": "已废止/失效",
    "已废止": "已废止/失效", "已失效": "已废止/失效", "已废止/失效": "已废止/失效",
    "参考信息（非规范文件）": "参考信息（非规范文件）", "页面未明示": "页面未明示",
}
FIELDS = (
    "doc_id", "doc_title", "content", "source_url", "doc_number", "doc_type",
    "subcategory", "version", "published_at", "effective_at", "status", "section",
    "position", "review_reason", "issuer", "withdrawn_at", "raw_file",
    "source_published_at", "source_effective_at", "source_withdrawn_at", "category", "list_title", "updated_at",
    "tags", "list_status", "list_status_badge", "detail_status", "detail_status_badge",
    "attribute", "professional_attribute", "remarks", "page_time", "page_source",
    "page_source_url", "summary", "attachments",
    "matched_products", "match_basis", "site_regions", "review_note",
)
PRODUCT_ALIASES = {
    "酱油": ("酿造酱油", "老抽", "生抽", "soy sauce"),
    "食醋": ("酿造醋", "陈醋", "香醋", "米醋", "vinegar"),
    "酿造酱": ("黄豆酱", "豆瓣酱", "甜面酱", "大豆酱", "豆豉", "姜豉", "腐乳"),
    "调味料酒": ("烹调料酒", "调味黄酒", "cooking wine"),
    "香辛料": ("香辛料调味品", "孜然", "花椒", "胡椒", "spices"),
    "调味料": ("复合调味料", "鸡精", "鸡粉", "蚝油", "鱼露", "虾酱", "虾油", "火锅底料", "水产调味品",
             "seasoning", "seasonings", "condiment", "condiments"),
    "食盐": ("食用盐", "风味食用盐", "碘盐", "盐业体制改革", "碘缺乏病", "edible salt"),
    "味精": ("谷氨酸钠", "monosodium glutamate"),
    "通用分类": ("调味品",),
}
GENERAL_TOPICS = re.compile(
    r"食品安全法|食品生产许可(?:管理办法|审查通则|管理规定|管理工作|工作|制度|相关事项|有关事项|$)|"
    r"食品经营许可(?:和备案管理|管理办法|审查通则|审查规则|管理规定|有关事项|$)|"
    r"食品生产通用卫生规范|食品生产经营监督管理|"
    r"食品安全主体责任|预包装食品.{0,6}标签|食品标识|食品生产企业.{0,20}标签标识|"
    r"食品添加剂.{0,8}(?:使用|新品种|带入)|"
    r"食品中.{0,8}(?:限量|残留)|食品召回|食品安全标准管理|食品进出口安全"
)
WIDE_NOTICES = re.compile(
    r"食品安全(?:国家|地方)?标准|食品添加剂|食品生产许可|食品经营许可|三新食品|新食品原料|食品相关产品新品种|"
    r"关于.{0,35}(?:发布|修订|废止).{0,35}(?:标准|标准目录)|"
    r"(?:食品|食用农产品).{0,15}(?:抽检|进出口|监管|生产经营|监督管理|安全风险)"
)
BLOCKS = {"p", "div", "li", "section", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
FILE_SUFFIX = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?|wps|et|zip|rar|7z|od[ts]|rtf|csv|txt|jpe?g|png)$", re.I)
CHROME = (
    "script, style, noscript, iframe, form, .gg_adko, .adxx, .share-component, "
    ".social-share, .bdsharebuttonbox, .fxsc, .qrcode, #hits"
)


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def label(node):
    return clean(node.get_text(" ", strip=True)) if node is not None else ""


def product_matches(text):
    matches = []
    for product, standards in PRODUCT_FAMILIES.items():
        for term in dict.fromkeys((product, *PRODUCT_ALIASES.get(product, ()))):
            if term == "通用分类":
                continue
            pattern = rf"\b{re.escape(term)}\b" if term.isascii() else re.escape(term)
            if re.search(pattern, text, re.IGNORECASE):
                matches.append((product, term))
        for standard in standards:
            prefix, number = standard.split()
            prefix_pattern = prefix.replace("/", r"\s*/\s*")
            if re.search(rf"(?<![A-Z0-9]){prefix_pattern}\s*{number}(?![0-9])", text, re.I | re.ASCII):
                matches.append((product, standard))
    return matches


def list_relevance(record):
    text = " ".join([record["list_title"], *record["tags"]])
    return product_matches(text) or GENERAL_TOPICS.search(text) or WIDE_NOTICES.search(text)


def seasoning_metadata(document, chunks):
    fields = {
        "标题": document["doc_title"], "标签": " ".join(document["tags"]), "摘要": document["summary"],
        "正文": "\n".join(content for _, _, content in chunks),
        "附件名": " ".join(item["name"] for item in document["attachments"]),
    }
    matches = [(field, product, term) for field, text in fields.items() for product, term in product_matches(text)]
    basis = list(dict.fromkeys(f"{field}：{term}" for field, _, term in matches))
    products = list(dict.fromkeys(product for _, product, _ in matches))
    general = GENERAL_TOPICS.search(fields["标题"])
    if general and document["category"] != "国外法规":
        basis.append(f"通用要求：{general[0]}")
    return products, basis


def http_url(base, href):
    parts = urlsplit(urljoin(base, href.strip()))
    if parts.scheme in {"http", "https"} and parts.hostname:
        return urlunsplit(parts._replace(fragment=""))
    return ""


def site_url(base, href):
    if not href.strip() or href.strip().startswith("#"):
        return ""
    url = http_url(base, href)
    if url and urlsplit(url).hostname == urlsplit(SITE).hostname:
        return url
    return ""


def category_links(page):
    links = {}
    for heading in page.select(".jk_t2"):
        category = label(heading.select_one(".col_nav_title"))
        if category not in CATEGORIES:
            continue
        for link in heading.select("a[href]"):
            if label(link).replace("＋", "+") == "更多+":
                if url := site_url(SITE, link["href"]):
                    links[category] = url
                break
    return links


def badge(node, url):
    if node is None:
        return "", ""
    icon = node if node.name == "img" else node.find("img")
    icon_url = http_url(url, icon["src"]) if icon is not None and icon.get("src") else ""
    name = Path(urlsplit(icon_url).path).name.lower()
    icon_text = (icon.get("title") or icon.get("alt") or "") if icon is not None else ""
    return label(node) or clean(icon_text) or BADGES.get(name, name), icon_url


def listing(page, category, url, issues=None):
    records = []
    items = page.select(".bzlist .bz_listl")
    for item in items:
        title = item.select_one("a[href] > b")
        href = title.parent["href"] if title else ""
        detail = site_url(url, href)
        if not detail or not DETAIL.fullmatch(urlsplit(detail).path):
            reason = f"无法识别列表详情链接 {href}" if href else "列表记录缺少标题或详情链接"
            if issues is None:
                raise ValueError(reason)
            issues.append({"title": label(title) or label(item), "href": href, "reason": reason})
            continue
        meta = item.select_one(".ls_bq")
        updated = re.search(rf"更新日期\s*[:：]\s*({DATE})", label(meta))
        icon = title.parent.select_one("img.bz_xxzt")
        status, badge_url = badge(icon, url)
        records.append({
            "source_url": urljoin(SITE, urlsplit(detail).path),
            "category": category, "list_title": label(title),
            "updated_at": updated[1] if updated else "",
            "tags": [label(link) for link in meta.select("a[href]")] if meta else [],
            "list_status": status, "list_status_badge": badge_url,
        })
    if not items:
        raise ValueError("未识别到法规列表记录")
    return records


def next_page(page, url):
    pager = page.select_one(".pages")
    if pager is None:
        return ""
    path = urlsplit(url).path
    requested = LIST_PAGE.fullmatch(path)
    base, current = (requested[1], int(requested[2])) if requested else (path, 1)
    total = re.search(r"/\s*(\d+)\s*页", label(pager.find("cite")))
    # Destoon links the final page back to page one.
    if total and current >= int(total[1]):
        return ""
    for anchor in pager.select("a[href]"):
        if "下一页" in label(anchor):
            target = site_url(url, anchor["href"])
            target_path = urlsplit(target).path
            page_link = LIST_PAGE.fullmatch(target_path)
            if current > 1 and (target_path == base or (page_link and page_link[1] == base and page_link[2] == "1")):
                return ""
            if target and page_link and page_link[1] == base and int(page_link[2]) == current + 1:
                return target
            raise ValueError(f"下一页链接不属于当前栏目的下一页 {anchor['href']}")
    if total and current < int(total[1]):
        raise ValueError("列表仍有后续页，但缺少下一页链接")
    return ""


def attachments_in(body, url):
    attachments = {}
    for anchor in body.select("a[href]"):
        target = http_url(url, anchor["href"])
        if not target or not anchor["href"].strip() or anchor["href"].startswith("#"):
            continue
        path = unquote(urlsplit(target).path)
        name = label(anchor) or clean(anchor.get("download", "") or anchor.get("title", ""))
        if (anchor.has_attr("download") or FILE_SUFFIX.search(path)
                or re.search(r"/(?:file/upload|download)(?:/|\.php$)", path, re.I)
                or re.search(r"\.(?:pdf|docx?|xlsx?|zip|rar|wps)$", name, re.I)
                or name.startswith(("附件下载", "下载附件"))):
            attachments.setdefault(target, name or path.rsplit("/", 1)[-1] or "附件")
    return [{"name": name, "url": target} for target, name in attachments.items()]


def table_html(table):
    # Keep cell boundaries, captions and merged cells without presentational markup.
    for node in [table, *table.find_all(True)]:
        node.attrs = {key: node[key] for key in ("rowspan", "colspan") if node.has_attr(key)}
    return str(table)


def body_blocks(body):
    blocks = []
    inline = []

    def flush():
        if text := clean("".join(inline)):
            blocks.append(text)
        inline.clear()

    def walk(node):
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            inline.append(str(node))
        elif node.name == "table":
            flush()
            if label(node):
                blocks.append(table_html(node))
        elif node.name == "br":
            flush()
        else:
            boundary = node.name in BLOCKS
            if boundary:
                flush()
            for child in node.children:
                walk(child)
            if boundary:
                flush()

    walk(body)
    flush()
    return blocks


def law_chunks(blocks):
    heading = "正文"
    position = ""
    article = []
    for index, block in enumerate(blocks, 1):
        match = ARTICLE.match(block)
        chapter = HEADING.match(block)
        if (match or chapter) and article:
            yield heading, position, "\n".join(article)
            article = []
        if chapter:
            heading = block
        if match:
            position = re.sub(r"\s+", "", match[1])
            article = [block]
        elif article:
            article.append(block)
        else:
            yield heading, f"第{index}段", block
    if article:
        yield heading, position, "\n".join(article)


def iso_date(value):
    if re.fullmatch(DATE, value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return ""


def read_law(page, record):
    url = record["source_url"]
    title = label(page.select_one("h1#title"))
    body = page.select_one("#article")
    if not title or body is None:
        raise ValueError("法规详情页缺少标题或正文容器")

    cells = {}
    for field in page.select("table.xztable th"):
        if cell := field.find_next_sibling("td"):
            # The issuer tooltip repeats the visible issuer.
            for tooltip in cell.select(".abc"):
                tooltip.decompose()
            cells[label(field)] = cell
    values = {key: label(cells.get(field)) for field, key in TABLE_FIELDS.items()}
    for key in ("published_at", "effective_at", "withdrawn_at"):
        values[f"source_{key}"] = values[key]
        values[key] = iso_date(values[key])
    detail_status, detail_badge = badge(cells.get("有效性状态"), url)
    raw_statuses = dict.fromkeys(filter(None, (detail_status, record["list_status"])))
    review = [f"网站状态「{state}」待核对" for state in raw_statuses if state not in STATUS]
    if values["source_withdrawn_at"] not in {"", "暂无", "无", "-", "—"} and not values["withdrawn_at"]:
        review.append("网站废止日期无法识别，待核对")
    if len({STATUS.get(state, state) for state in raw_statuses}) > 1:
        review.append("列表与详情的状态标注不一致，待核对")
    status = STATUS.get(next(iter(raw_statuses), ""), "")

    info = page.select_one("h1#title ~ .info")
    info_text = label(info)
    timestamp = re.match(rf"{DATE}(?:\s+\d{{2}}:\d{{2}}(?::\d{{2}})?)?", info_text)
    source = re.search(r"来源\s*[:：]\s*(.*?)(?:\s*浏览次数\s*[:：]|$)", info_text)
    source_link = info.select_one("a[href]") if info is not None else None
    summary = re.sub(r"^核心提示\s*[:：]\s*", "", label(page.select_one("h1#title ~ .introduce")))
    site_regions = [label(link) for link in page.select('.biaoqian a[href*="/area_"]')]

    for node in body.select(CHROME):
        if node.parent is not None:
            node.decompose()
    attachments = attachments_in(body, url)
    chunks = list(law_chunks(body_blocks(body)))
    if not chunks and attachments:
        chunks = [("附件", "附件", "\n".join(item["name"] for item in attachments))]
    if not chunks:
        raise ValueError("法规正文为空，且未识别到附件")
    identifier = DETAIL.fullmatch(urlsplit(url).path)[1]
    doc_type = values["attribute"] if values["attribute"] in {"法律", "行政法规", "规章"} else ""
    return {
        **record, **values, "doc_id": f"fm-law-{identifier}", "doc_title": title,
        "doc_type": doc_type, "subcategory": record["category"],
        "version": title.partition("|")[2].strip(), "status": status,
        "detail_status": detail_status, "detail_status_badge": detail_badge,
        "review_reason": "；".join(review), "page_time": timestamp[0] if timestamp else "",
        "page_source": clean(source[1]) if source else "",
        "page_source_url": http_url(url, source_link["href"]) if source_link else "",
        "summary": summary, "attachments": attachments, "site_regions": list(dict.fromkeys(site_regions)),
    }, chunks


CHECKPOINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS homepage (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    evidence TEXT NOT NULL,
    entries TEXT NOT NULL,
    preview INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    category TEXT NOT NULL,
    url TEXT NOT NULL,
    evidence TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category, url)
);
CREATE TABLE IF NOT EXISTS documents (
    url TEXT PRIMARY KEY,
    metadata TEXT NOT NULL,
    chunks TEXT NOT NULL,
    chunk_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS screened (
    url TEXT PRIMARY KEY,
    evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recent_seen (url TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS failures (
    category TEXT NOT NULL,
    stage TEXT NOT NULL,
    url TEXT NOT NULL,
    reason TEXT NOT NULL,
    record TEXT,
    PRIMARY KEY (category, stage, url)
);
"""
CRAWL_ERRORS = (requests.RequestException, OSError, ValueError)


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def record_rows(checkpoint):
    for metadata, chunks in checkpoint.execute("SELECT metadata, chunks FROM documents ORDER BY rowid"):
        document = json.loads(metadata)
        for key in ("tags", "attachments", "matched_products", "match_basis", "site_regions"):
            document[key] = dump(document[key]) if document.get(key) else ""
        for section, position, content in json.loads(chunks):
            yield {**document, "section": section, "position": position, "content": content}


def fetch(collector, url, evidence_key):
    _, raw = collector.fetch(url)
    path = save_evidence(collector.output, evidence_key, raw, ".html")
    return BeautifulSoup(raw, "html.parser"), path


def note_failure(checkpoint, category, stage, url, reason, record=None):
    with checkpoint:
        checkpoint.execute(
            "INSERT OR REPLACE INTO failures VALUES (?, ?, ?, ?, ?)",
            (category, stage, url, str(reason), dump(record) if record is not None else None),
        )


def load_entries(collector, checkpoint, mode):
    saved = checkpoint.execute("SELECT entries FROM homepage").fetchone()
    entries = json.loads(saved[0]) if saved else {}
    if len(entries) == len(CATEGORIES):
        return entries

    try:
        page, raw_file = fetch(collector, SITE, "homepage")
    except CRAWL_ERRORS as exc:
        note_failure(checkpoint, "", "首页", SITE, exc)
        return entries

    for category, url in category_links(page).items():
        entries.setdefault(category, url)
    with checkpoint:
        checkpoint.execute("INSERT OR REPLACE INTO homepage VALUES (1, ?, ?, ?)", (
            dump({"raw_file": raw_file}), dump(entries), mode,
        ))
        if missing := [name for name in CATEGORIES if name not in entries]:
            note_failure(checkpoint, "", "首页", SITE, f"未识别到「{'、'.join(missing)}」的更多＋链接")
        else:
            checkpoint.execute("DELETE FROM failures WHERE stage = '首页'")
    return entries


def pending_page(checkpoint, category, entry, preview):
    last = checkpoint.execute(
        "SELECT evidence, done FROM pages WHERE category = ? ORDER BY rowid DESC LIMIT 1",
        (category,),
    ).fetchone()
    if last is None:
        return entry
    evidence, done = json.loads(last[0]), last[1]
    if not done:
        return evidence["url"]
    return "" if preview else evidence["next_url"]


def repair_wrapped_checkpoint(checkpoint, entries):
    for category, entry in entries.items():
        base = urlsplit(entry).path
        items = checkpoint.execute(
            "SELECT url, evidence FROM pages WHERE category = ? AND done = 1 ORDER BY rowid DESC LIMIT 2",
            (category,),
        ).fetchall()
        if len(items) != 2:
            continue
        (repeated_url, repeated_raw), (last_url, last_raw) = items
        if urlsplit(repeated_url).path != base + "list_1.html":
            continue
        repeated, last = json.loads(repeated_raw), json.loads(last_raw)
        following = repeated["next_url"]
        if (last["next_url"] != repeated_url or urlsplit(following).path != base + "list_2.html"
                or not checkpoint.execute(
                    "SELECT 1 FROM pages WHERE category = ? AND url = ? AND done = 1", (category, following),
                ).fetchone()):
            continue
        last["next_url"] = repeated["next_url"] = ""
        repeated["duplicate_first_page"] = True
        with checkpoint:
            checkpoint.executemany("UPDATE pages SET evidence = ? WHERE category = ? AND url = ?", (
                (dump(last), category, last_url), (dump(repeated), category, repeated_url),
            ))
            checkpoint.execute("DELETE FROM failures WHERE category = ? AND stage = '翻页' AND url = ?",
                               (category, following))
        print(f"[{category}] 已修正末页回跳的旧断点。", flush=True)


def load_list(collector, checkpoint, category, url):
    saved = checkpoint.execute(
        "SELECT evidence, done FROM pages WHERE category = ? AND url = ?", (category, url),
    ).fetchone()
    if saved:
        if saved[1]:
            note_failure(checkpoint, category, "翻页", url, "翻页链接形成循环")
            return None
        return json.loads(saved[0])

    raw_file = ""
    issues = []
    stage = "列表"
    try:
        page, raw_file = fetch(collector, url, "lists")
        records = listing(page, category, url, issues)
        stage = "翻页"
        following = next_page(page, url)
    except CRAWL_ERRORS as exc:
        note_failure(checkpoint, category, stage, url, exc, {"raw_file": raw_file})
        return None

    evidence = {"url": url, "raw_file": raw_file, "records": records, "next_url": following}
    if issues:
        evidence["listing_issues"] = issues
        print(f"[{category}] 列表发现 {len(issues)} 条异常链接，详见报告。{url}", flush=True)
    with checkpoint:
        checkpoint.execute("INSERT INTO pages (category, url, evidence) VALUES (?, ?, ?)",
                           (category, url, dump(evidence)))
        checkpoint.execute("DELETE FROM failures WHERE category = ? AND url = ?", (category, url))
    return evidence


def collect_detail(collector, checkpoint, record, attempted, seasoning=False, refresh=False):
    url = record["source_url"]
    if url in attempted or (not refresh and checkpoint.execute("SELECT 1 FROM documents WHERE url = ?", (url,)).fetchone()):
        return
    if seasoning and not refresh and (not list_relevance(record)
                      or checkpoint.execute("SELECT 1 FROM screened WHERE url = ?", (url,)).fetchone()):
        return
    attempted.add(url)
    raw_file = ""
    try:
        identifier = DETAIL.fullmatch(urlsplit(url).path)[1]
        page, raw_file = fetch(collector, url, f"fm-law-{identifier}")
        document, chunks = read_law(page, record)
        document["raw_file"] = raw_file
    except CRAWL_ERRORS as exc:
        note_failure(checkpoint, "", "详情", url, exc, {**record, "raw_file": raw_file})
        return
    with checkpoint:
        include = True
        if seasoning:
            products, basis = seasoning_metadata(document, chunks)
            document.update(matched_products=products, match_basis=basis)
            document["review_note"] = LAWS_REVIEW_NOTE
            include = bool(basis) or refresh
        if include:
            checkpoint.execute("INSERT INTO documents VALUES (?, ?, ?, ?) ON CONFLICT(url) DO UPDATE SET "
                               "metadata=excluded.metadata, chunks=excluded.chunks, chunk_count=excluded.chunk_count",
                               (url, dump(document), dump(chunks), len(chunks)))
        else:
            document["screening_reason"] = (
                "正文和附件名称未命中，需人工检查附件内容" if document["attachments"] else
                "详情未找到调味品或适用通用要求的依据"
            )
            checkpoint.execute("INSERT INTO screened VALUES (?, ?)", (url, dump(document)))
        checkpoint.execute("DELETE FROM failures WHERE stage = '详情' AND url = ?", (url,))


def crawl(collector, checkpoint, entries, preview, page_budget, attempted, seasoning=False):
    pages_used = 0
    for category, entry in entries.items():
        url = pending_page(checkpoint, category, entry, preview)
        completed_pages, = checkpoint.execute(
            "SELECT COUNT(*) FROM pages WHERE category = ? AND done = 1", (category,),
        ).fetchone()
        while url and (page_budget is None or pages_used < page_budget):
            pages_used += 1
            evidence = load_list(collector, checkpoint, category, url)
            if evidence is None:
                print(f"[{category}] 第 {completed_pages + 1} 页处理失败，详见运行报告。{url}", flush=True)
                break
            detail_urls = set()
            successful = 0
            failed = 0
            for record in evidence["records"]:
                detail = record["source_url"]
                if detail in detail_urls:
                    continue
                detail_urls.add(detail)
                collect_detail(collector, checkpoint, record, attempted, seasoning)
                if checkpoint.execute("SELECT 1 FROM documents WHERE url = ?", (detail,)).fetchone():
                    successful += 1
                if checkpoint.execute("SELECT 1 FROM failures WHERE stage = '详情' AND url = ?", (detail,)).fetchone():
                    failed += 1
            with checkpoint:
                checkpoint.execute("UPDATE pages SET done = 1 WHERE category = ? AND url = ?", (category, url))
            completed_pages += 1
            filtered = f"，筛除或待核对 {len(detail_urls) - successful - failed} 篇" if seasoning else ""
            print(f"[{category}] 第 {completed_pages} 页处理完毕，详情可用 {successful} 篇，"
                  f"失败 {failed} 篇{filtered}。", flush=True)
            url = "" if preview else evidence["next_url"]


def refresh_recent_laws(collector, checkpoint, entries, attempted, seasoning, limit):
    known = {url for (url,) in checkpoint.execute("SELECT url FROM recent_seen")}
    for (evidence,) in checkpoint.execute("SELECT evidence FROM pages WHERE done=1"):
        known.update(item["source_url"] for item in json.loads(evidence)["records"])
    scanned = {}
    for category, entry in entries.items():
        pages = scanned[category] = []
        current = entry
        def load(url, _first):
            nonlocal current
            current = url
            page, raw_file = fetch(collector, url, "lists")
            issues = []
            records = listing(page, category, url, issues)
            if issues:
                raise ValueError(f"列表包含无法识别的详情链接：{issues[0]['href']}")
            return {"url": url, "raw_file": raw_file, "records": records, "next_url": next_page(page, url)}

        try:
            for page in recent_pages(entry, load, known, "source_url", limit):
                pages.append(page)
                for record in page["records"]:
                    saved = checkpoint.execute("SELECT metadata FROM documents WHERE url=?", (record["source_url"],)).fetchone()
                    if saved:
                        previous = json.loads(saved[0])
                        if not any(record[field] and record[field] != previous.get(field)
                                   for field in ("updated_at", "list_status", "list_title")):
                            continue
                    collect_detail(collector, checkpoint, record, attempted, seasoning, refresh=bool(saved))
                print(f"[{category}] 已检查第 {len(pages)} 页更新。", flush=True)
        except CRAWL_ERRORS as exc:
            note_failure(checkpoint, category, "增量列表", current, exc)
    if not checkpoint.execute("SELECT 1 FROM failures WHERE stage='增量列表' LIMIT 1").fetchone():
        with checkpoint:
            checkpoint.executemany("INSERT OR IGNORE INTO recent_seen VALUES (?)", (
                (record["source_url"],) for pages in scanned.values() for page in pages for record in page["records"]
            ))
    return scanned


def export_progress(output, checkpoint, entries, preview, page_budget, started_at, interrupted, seasoning,
                    recent=None, incremental=False):
    homepage = checkpoint.execute("SELECT evidence FROM homepage").fetchone()
    documents = {}
    row_count = 0
    category_counts = dict.fromkeys(CATEGORIES, 0)
    for metadata, count in checkpoint.execute("SELECT metadata, chunk_count FROM documents ORDER BY rowid"):
        document = json.loads(metadata)
        documents[document["source_url"]] = {**document, "records": count}
        row_count += count
        category_counts[document["category"]] += 1

    categories = {}
    errors = {}
    detail_errors = {}
    screened = {url: json.loads(item) for url, item in checkpoint.execute("SELECT * FROM screened")}
    for category, stage, url, reason, raw in checkpoint.execute("SELECT * FROM failures ORDER BY rowid"):
        evidence = json.loads(raw) if raw else {}
        failure = {"url": url, "stage": stage, "reason": reason}
        if evidence.get("raw_file"):
            failure["raw_file"] = evidence["raw_file"]
        errors.setdefault(url, []).append(failure)
        if stage == "详情":
            detail_errors[url] = failure
        if category:
            failure["category"] = category

    for category in CATEGORIES:
        entry = entries.get(category, "")
        pages = [
            {**json.loads(item), "done": bool(done)}
            for item, done in checkpoint.execute(
                "SELECT evidence, done FROM pages WHERE category = ? ORDER BY rowid", (category,),
            )
        ] if recent is None else [{**page, "done": True} for page in recent.get(category, [])]
        urls = {record["source_url"] for page in pages for record in page["records"]}
        listed_pages = [page for page in pages if not page.get("duplicate_first_page")]
        issues = [{**issue, "page_url": page["url"]} for page in listed_pages
                  for issue in page.get("listing_issues", [])]
        failures = [failure for group in errors.values() for failure in group
                    if failure.get("category") == category]
        failures.extend(detail_errors[url] for url in sorted(urls & detail_errors.keys()))
        categories[category] = {
            "entry_url": entry, "pages": listed_pages, "documents": len(urls & documents.keys()),
            "new_documents": category_counts[category], "failures": failures,
            "listing_issues": issues,
            "resume_url": pending_page(checkpoint, category, entry, preview) if entry else "",
        }
        if seasoning:
            completed_urls = {record["source_url"] for page in pages if page["done"] for record in page["records"]}
            categories[category].update(
                listed=len(urls),
                skipped_from_list=len(completed_urls - documents.keys() - screened.keys() - detail_errors.keys()),
                screened_after_detail=len(urls & screened.keys()),
            )

    snapshot_updated = bool(row_count or seasoning) and (not incremental or not (errors or interrupted))
    manifest = write_records(output, FIELDS, record_rows(checkpoint), incremental=incremental) if snapshot_updated else None
    if incremental:
        snapshot_updated = bool(manifest)
    pending = any(stats["resume_url"] for stats in categories.values())
    status = "failed" if errors else "paused" if interrupted or pending else "completed"
    report = {
        "status": status, "started_at": started_at,
        "finished_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "snapshot_updated": snapshot_updated, "interrupted": interrupted, "pages_per_run": page_budget,
        "incremental": incremental,
        "checkpoint": "crawl_state.sqlite3", "import_manifest": manifest,
        "homepage": json.loads(homepage[0]) if homepage else {},
        "categories": categories, "errors": errors, "records": row_count,
        "documents": {doc["doc_id"]: doc for doc in documents.values()},
        "seasoning_only": seasoning, "screened_after_detail": screened,
    }
    write_report(output, report)
    table = [
        (name, len(stats["pages"]), stats["documents"], stats["new_documents"], len(stats["listing_issues"]),
         stats["resume_url"] or "—", " ".join(dict.fromkeys(item["url"] for item in stats["failures"])) or "—")
        for name, stats in categories.items()
    ]
    progress = "已中断，可继续采集。" if interrupted else "还有待采列表页。" if pending else ""
    if incremental and status == "completed" and not manifest:
        progress += "增量检查未发现需要导入的变化。"
    print(write_markdown_report(
        output, "政策法规采集简报", report,
        f"累计采到 {len(documents)} 篇法规，共 {row_count} 条记录。{progress}",
        ("栏目", "已保存列表页数", "成功篇数", "全局去重后归入本栏篇数", "异常列表条目", "续采入口", "失败链接"), table,
    ))
    return 130 if interrupted else int(bool(errors))


def recheck_saved_lists(collector, checkpoint, attempted):
    known = {url for (url,) in checkpoint.execute("SELECT url FROM documents UNION SELECT url FROM screened")}
    candidates = {}
    for (raw,) in checkpoint.execute("SELECT evidence FROM pages ORDER BY rowid"):
        for record in json.loads(raw)["records"]:
            url = record["source_url"]
            if url not in known and url not in candidates and list_relevance(record):
                candidates[url] = record
    print(f"已存列表补查 {len(candidates)} 条候选详情。", flush=True)
    for record in candidates.values():
        collect_detail(collector, checkpoint, record, attempted, seasoning=True)


def collect(output, preview=False, page_budget=None, seasoning=False, recheck_lists=False, update_page_limit=20):
    collector = Collector(output)
    started_at = datetime.now(BEIJING).isoformat(timespec="seconds")
    with collector.session, closing(sqlite3.connect(output / "crawl_state.sqlite3", timeout=0)) as checkpoint:
        # Retain the database lock across commits so a second process cannot crawl or export here.
        checkpoint.execute("PRAGMA locking_mode = EXCLUSIVE")
        checkpoint.executescript("BEGIN EXCLUSIVE; " + CHECKPOINT_SCHEMA + "COMMIT;")
        # The existing column's values 0 and 1 retain their full-collection meanings.
        mode = int(preview) + 2 * int(seasoning)
        saved = checkpoint.execute("SELECT preview FROM homepage").fetchone()
        if saved and saved[0] != mode:
            raise ValueError("输出目录内已有不同采集模式的进度，请使用另一输出目录")

        interrupted = False
        incremental = False
        recent = None
        entries = {}
        attempted = set()
        # Snapshot old failures before crawling so new failures are retried on the next invocation.
        old_failures = checkpoint.execute(
            "SELECT record FROM failures WHERE stage = '详情' ORDER BY rowid"
        ).fetchall()
        try:
            entries = load_entries(collector, checkpoint, mode)
            repair_wrapped_checkpoint(checkpoint, entries)
            if recheck_lists:
                recheck_saved_lists(collector, checkpoint, attempted)
            entries = {name: entries[name] for name in CATEGORIES if name in entries}
            incremental = (not preview and not recheck_lists and len(entries) == len(CATEGORIES)
                           and all(not pending_page(checkpoint, name, url, False) for name, url in entries.items())
                           and (output / "records.csv").is_file())
            if incremental:
                with checkpoint:
                    checkpoint.execute("DELETE FROM failures WHERE stage='增量列表'")
                try:
                    homepage, raw_file = fetch(collector, SITE, "homepage")
                    current_entries = category_links(homepage)
                    if any(name not in current_entries for name in CATEGORIES):
                        raise ValueError("更新检查未找到全部四个法规栏目入口。")
                except CRAWL_ERRORS as exc:
                    recent = {}
                    note_failure(checkpoint, "", "增量列表", SITE, exc)
                else:
                    entries = {name: current_entries[name] for name in CATEGORIES}
                    with checkpoint:
                        checkpoint.execute("UPDATE homepage SET evidence=?, entries=? WHERE id=1",
                                           (dump({"raw_file": raw_file}), dump(entries)))
                    recent = refresh_recent_laws(collector, checkpoint, entries, attempted, seasoning, update_page_limit)
            else:
                crawl(collector, checkpoint, entries, preview, page_budget, attempted, seasoning)
            # A list page currently holds up to 20 entries. Keep retries bounded in batched runs.
            retry_limit = page_budget * 20 if page_budget is not None else None
            for (record,) in old_failures[:retry_limit]:
                record = json.loads(record)
                refresh = bool(incremental and checkpoint.execute("SELECT 1 FROM documents WHERE url=?", (record["source_url"],)).fetchone())
                collect_detail(collector, checkpoint, record, attempted, seasoning, refresh=refresh)
        except KeyboardInterrupt:
            interrupted = True
        return export_progress(output, checkpoint, entries, preview, page_budget, started_at, interrupted, seasoning,
                               recent=recent, incremental=incremental)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-page", action="store_true", help="每个栏目只采第一页及其详情")
    parser.add_argument("--seasoning", action="store_true", help="仅导出调味品相关法规和适用的通用要求")
    parser.add_argument("--pages-per-run", type=int, help="全量采集或续采时，四个栏目合计最多处理的列表页数")
    parser.add_argument("--recheck-lists", action="store_true", help="用当前调味品规则补查已保存的列表")
    parser.add_argument("--output", type=Path, help="输出目录，同一目录自动续采")
    parser.add_argument("--update-page-limit", type=int, default=20, help="增量模式每个栏目最多扫描的列表页数")
    args = parser.parse_args()
    if args.pages_per_run is not None and args.pages_per_run < 1:
        parser.error("--pages-per-run 必须是正整数")
    if args.update_page_limit < 2:
        parser.error("--update-page-limit 至少为 2")
    if args.recheck_lists and not args.seasoning:
        parser.error("--recheck-lists 须与 --seasoning 一起使用")
    suffix = ("-seasoning" if args.seasoning else "") + ("-preview" if args.first_page else "")
    output = args.output or Path("output/foodmate-laws" + suffix)
    try:
        return collect(output, args.first_page, args.pages_per_run, args.seasoning, args.recheck_lists, args.update_page_limit)
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
            parser.exit(1, "采集进度数据库正在使用，请等待同目录的采集进程结束。\n")
        raise
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
