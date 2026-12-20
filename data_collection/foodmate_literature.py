"""Collect and package public seasoning technology and food-science literature for knowledge base import."""

import argparse
from datetime import date, datetime
import hashlib
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment, NavigableString

from collector import (
    BEIJING,
    LITERATURE_REVIEW_NOTE,
    Collector,
    write_markdown_report,
    write_records,
    write_report,
)


DEFAULT_ENTRY = "https://www.foodmate.net/tech/jiagong/jiagong12/"
ALLOWED_HOSTS = {"www.foodmate.net", "tech.foodmate.net", "news.foodmate.net"}
ARTICLE_PATH = re.compile(r"/(?:tech|20\d{2})/.+?/(\d+)\.html$", re.I)
LIST_PAGE = re.compile(r"^(.*?/)(?:index|list)_?(\d+)\.html$", re.I)
DATE_PATTERN = re.compile(r"(20\d{2}|19\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")
SECTION_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]\s*\S+|（[一二三四五六七八九十]+）\s*\S+|\d+(?:\.\d+){0,2}\s+[\u4e00-\u9fff]\S*)"
)
BLOCKS = {"p", "div", "li", "section", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
CHROME = (
    "script, style, noscript, iframe, form, .gg_adko, .adxx, .share-component, "
    ".social-share, .bdsharebuttonbox, .fxsc, .qrcode, #hits, .related, .comment"
)

SEASONING_KEYWORDS = {
    "酱油": ("酱油", "生抽", "老抽", "豉油", "氨基酸态氮"),
    "食醋": ("食醋", "陈醋", "香醋", "米醋", "甜醋", "熏醋", "果醋", "酿造醋"),
    "酿造酱": ("黄豆酱", "豆瓣酱", "甜面酱", "大豆酱", "腐乳", "豆豉", "辣椒酱", "蘸料"),
    "调味料酒": ("料酒", "烹调料酒", "调味黄酒"),
    "香辛料": ("香辛料", "花椒", "胡椒", "八角", "桂皮", "孜然", "辣椒", "生姜", "大蒜", "咖喱", "卤料"),
    "复合调味料": ("调味品", "调味料", "复合调味", "火锅底料", "鸡精", "鸡粉", "蚝油", "鱼露", "虾酱", "调味油", "调味汁", "调味粉"),
    "食用盐": ("食用盐", "食盐", "低钠盐", "风味盐", "碘盐"),
    "味精": ("味精", "谷氨酸钠", "呈味核苷酸"),
}

FIELDS = (
    "doc_id",
    "doc_title",
    "content",
    "source_url",
    "doc_number",
    "doc_type",
    "subcategory",
    "section",
    "published_at",
    "effective_at",
    "version",
    "status",
    "position",
    "scope",
    "issuer",
    "document_kind",
    "matched_products",
    "review_reason",
    "review_note",
)


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def label(node) -> str:
    return clean(node.get_text(" ", strip=True)) if node is not None else ""


def normalize_date(raw: str) -> str:
    match = DATE_PATTERN.search(raw or "")
    if not match:
        return ""
    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def http_url(base: str, href: str) -> str:
    if not href or not href.strip() or href.strip().startswith(("#", "javascript:")):
        return ""
    parts = urlsplit(urljoin(base, href.strip()))
    if parts.scheme in {"http", "https"} and parts.hostname:
        return urlunsplit(parts._replace(fragment=""))
    return ""


def match_seasoning_products(text: str) -> list[str]:
    haystack = (text or "").lower()
    matched = []
    for family, terms in SEASONING_KEYWORDS.items():
        if any(term.lower() in haystack for term in terms):
            matched.append(family)
    return matched


def is_seasoning_literature(title: str, summary: str = "", tags=(), category: str = "") -> bool:
    combined = " ".join([title or "", summary or "", " ".join(tags or ()), category or ""])
    return bool(match_seasoning_products(combined))


def listing(page: BeautifulSoup, subcategory: str, url: str, issues: list | None = None) -> list[dict]:
    records = []
    seen = set()
    containers = page.select(".catlist_li, .catlist li, .list_li, .bzlist .bz_listl, article, li")
    candidates = containers if containers else [page]
    base_host = urlsplit(url).hostname

    for item in candidates:
        anchors = item.select("a[href]") if item is not page else page.select("a[href]")
        for anchor in anchors:
            target = http_url(url, anchor.get("href", ""))
            if not target:
                continue
            parsed = urlsplit(target)
            if parsed.hostname not in ALLOWED_HOSTS and parsed.hostname != base_host:
                continue
            if not ARTICLE_PATH.search(parsed.path):
                continue
            if target in seen:
                continue
            title = label(anchor) or clean(anchor.get("title", ""))
            if len(title) < 4 or title in {"详情", "阅读全文", "更多", "查看详情"}:
                continue
            seen.add(target)
            published_at = normalize_date(label(item)) if item is not page else ""
            records.append({
                "source_url": target,
                "subcategory": subcategory,
                "list_title": title,
                "published_at": published_at,
            })

    if not records:
        reason = f"未识别到文献列表记录：{url}"
        if issues is None:
            raise ValueError(reason)
        issues.append({"url": url, "reason": reason})
    return records


def next_page(page: BeautifulSoup, current_url: str) -> str:
    pager = page.select_one(".pages, .pagination, .page")
    if pager is None:
        return ""
    current_path = urlsplit(current_url).path
    current_match = LIST_PAGE.fullmatch(current_path)
    current_no = int(current_match[2]) if current_match else 1

    for anchor in pager.select("a[href]"):
        text = label(anchor)
        if "下一页" in text or text in {"›", "»", "Next"}:
            target = http_url(current_url, anchor.get("href", ""))
            if not target or target == current_url:
                return ""
            target_path = urlsplit(target).path
            target_match = LIST_PAGE.fullmatch(target_path)
            if current_no > 1 and (
                target_path.rstrip("/") == current_path.rsplit("/", 1)[0]
                or (target_match and int(target_match[2]) == 1)
            ):
                return ""
            if target_match and int(target_match[2]) <= current_no:
                return ""
            return target
    return ""


def _table_html(table) -> str:
    for node in [table, *table.find_all(True)]:
        node.attrs = {key: node[key] for key in ("rowspan", "colspan") if node.has_attr(key)}
    return str(table)


def body_blocks(body) -> list[tuple[str, str]]:
    """Extract (tag_name, text) blocks in reading order."""
    blocks = []
    inline = []
    current_tag = "p"

    def flush(tag_hint="p"):
        text = clean("".join(inline))
        if text:
            blocks.append((tag_hint, text))
        inline.clear()

    def walk(node, active_tag="p"):
        nonlocal current_tag
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            inline.append(str(node))
            return
        if node.name == "table":
            flush(current_tag)
            if label(node):
                blocks.append(("table", _table_html(node)))
            return
        if node.name == "br":
            flush(current_tag)
            return
        boundary = node.name in BLOCKS
        next_tag = node.name if boundary else active_tag
        if boundary:
            flush(current_tag)
            current_tag = next_tag
        for child in node.children:
            walk(child, next_tag)
        if boundary:
            flush(next_tag)
            current_tag = active_tag

    walk(body)
    flush(current_tag)
    return blocks


def literature_chunks(blocks: list[tuple[str, str]], max_chars: int = 900) -> list[tuple[str, str, str]]:
    """Group article blocks into (section, position, content) chunks."""
    section = "正文"
    buffer = []
    chunks = []
    seq = 0

    def emit():
        nonlocal seq
        if not buffer:
            return
        text = "\n".join(buffer).strip()
        buffer.clear()
        while text:
            end = len(text)
            if end > max_chars:
                split_at = max(text.rfind("\n", 350, max_chars), text.rfind("。", 350, max_chars))
                end = split_at + 1 if split_at > 0 else max_chars
            seq += 1
            chunks.append((section, f"第 {seq} 段", text[:end].strip()))
            text = text[end:].lstrip()

    for tag, text in blocks:
        is_heading = tag in {"h1", "h2", "h3", "h4"} or (len(text) <= 60 and bool(SECTION_HEADING.match(text)))
        if is_heading:
            emit()
            section = text
            continue
        projected = sum(len(line) for line in buffer) + len(text) + len(buffer)
        if buffer and projected > max_chars:
            emit()
        buffer.append(text)
    emit()
    return chunks


def _doc_identifier(source_url: str) -> str:
    path = urlsplit(source_url).path
    match = ARTICLE_PATH.search(path)
    if match:
        prefix = "fm-news" if "news.foodmate.net" in source_url else "fm-tech"
        return f"{prefix}-{match.group(1)}"
    digest = hashlib.sha1(source_url.encode("utf-8")).hexdigest()[:12]
    return f"fm-lit-{digest}"


def read_literature(page: BeautifulSoup, record: dict) -> tuple[dict, list[tuple[str, str, str]]]:
    url = record["source_url"]
    title_node = page.select_one("h1#title, h1.title, .article-title, .art_title, h1")
    title = label(title_node) or record.get("list_title", "")
    body = page.select_one("#article, #content, .article-content, .art_con, article")
    if not title or body is None:
        raise ValueError(f"文献详情页缺少标题或正文容器：{url}")

    info_node = page.select_one(".info, .art_info, .meta, .article-meta")
    info_text = label(info_node)
    published_at = normalize_date(info_text) or record.get("published_at") or ""
    source_match = re.search(r"来源\s*[:：]\s*([^\s|｜]+)", info_text)
    issuer = clean(source_match.group(1)) if source_match else "食品伙伴网"

    summary_node = page.select_one(".introduce, .summary, .abstract")
    summary = re.sub(r"^(?:核心提示|摘要|导读)\s*[:：]\s*", "", label(summary_node))

    for noisy in body.select(CHROME):
        if noisy.parent is not None:
            noisy.decompose()

    blocks = body_blocks(body)
    chunks = literature_chunks(blocks)
    if not chunks and summary:
        chunks = [("摘要", "第 1 段", summary)]
    if not chunks:
        raise ValueError(f"文献正文为空：{url}")

    full_text = " ".join([title, summary, *(text for _, _, text in chunks)])
    products = match_seasoning_products(full_text)
    subcategory = record.get("subcategory") or "调味品技术文章"
    scope = summary[:300] if summary else (f"涉及调味品类别：{'、'.join(products)}" if products else "调味品加工工艺与安全参考资料")

    document = {
        "doc_id": record.get("doc_id") or _doc_identifier(url),
        "doc_title": title,
        "source_url": url,
        "doc_number": "",
        "doc_type": "文献资料",
        "subcategory": subcategory,
        "published_at": published_at,
        "effective_at": "",
        "version": "",
        "status": "参考信息（非规范文件）",
        "scope": scope,
        "issuer": issuer,
        "document_kind": "调味品技术文献",
        "matched_products": "、".join(products),
        "review_reason": "",
        "review_note": LITERATURE_REVIEW_NOTE,
    }
    return document, chunks


def documents_to_rows(documents_with_chunks) -> list[dict]:
    rows = []
    for document, chunks in documents_with_chunks:
        for section, position, content in chunks:
            rows.append({
                field: document.get(field, "")
                for field in FIELDS
                if field not in {"section", "position", "content"}
            } | {
                "section": section,
                "position": position,
                "content": content,
            })
    return rows


def package_literature_documents(output: Path, documents_with_chunks, *, incremental: bool = False) -> str | None:
    output = Path(output)
    if output.name != "foodmate-literature":
        output = output / "foodmate-literature"
    output.mkdir(parents=True, exist_ok=True)
    rows = documents_to_rows(documents_with_chunks)
    if not rows:
        raise ValueError("没有可打包的调味品文献记录。")
    return write_records(output, FIELDS, rows, incremental=incremental)


def collect_from_html_dir(html_dir: Path, subcategory: str = "调味品技术文章") -> list[tuple[dict, list]]:
    results = []
    for path in sorted(Path(html_dir).glob("*.html")):
        soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser")
        canonical = soup.select_one('link[rel="canonical"][href]')
        source_url = canonical["href"].strip() if canonical else f"https://www.foodmate.net/tech/jiagong/jiagong12/{path.stem}.html"
        doc, chunks = read_literature(soup, {"source_url": source_url, "subcategory": subcategory})
        if is_seasoning_literature(doc["doc_title"], doc["scope"], category=subcategory):
            results.append((doc, chunks))
    return results


def collect_online(output: Path, entry_url: str = DEFAULT_ENTRY, max_pages: int = 2, subcategory: str = "调味品技术文章", *, incremental: bool = False):
    target_dir = output if output.name == "foodmate-literature" else output / "foodmate-literature"
    collector = Collector(target_dir)
    started_at = datetime.now(BEIJING).isoformat()
    documents = []
    failures = []
    url = entry_url
    visited = 0

    while url and visited < max_pages:
        visited += 1
        try:
            _, raw = collector.fetch(url)
            soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
            items = listing(soup, subcategory, url, issues=failures)
            for item in items:
                if not is_seasoning_literature(item["list_title"], category=subcategory):
                    continue
                try:
                    _, detail_raw = collector.fetch(item["source_url"])
                    detail_soup = BeautifulSoup(detail_raw.decode("utf-8", errors="replace"), "html.parser")
                    documents.append(read_literature(detail_soup, item))
                except Exception as exc:
                    failures.append({"url": item["source_url"], "reason": str(exc)})
            url = next_page(soup, url)
        except Exception as exc:
            failures.append({"url": url, "reason": str(exc)})
            break

    manifest = package_literature_documents(target_dir, documents, incremental=incremental) if documents else None
    finished_at = datetime.now(BEIJING).isoformat()
    report = {
        "started_at": started_at,
        "finished_at": finished_at,
        "status": "failed" if failures and not documents else "ok",
        "snapshot_updated": bool(manifest),
        "import_manifest": manifest,
        "documents": len(documents),
        "failures": failures,
    }
    write_report(target_dir, report)
    write_markdown_report(
        target_dir,
        "调味品技术文献采集报告",
        report,
        f"共整理 {len(documents)} 篇调味品相关文献，异常 {len(failures)} 项。",
        ("文档编号", "标题", "栏目", "发布日期", "涉及品类"),
        [(doc["doc_id"], doc["doc_title"], doc["subcategory"], doc["published_at"] or "-", doc["matched_products"] or "-") for doc, _ in documents],
    )
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="调味品相关技术与行业文献采集及导入快照打包工具。")
    parser.add_argument("--output", type=Path, default=Path("output/foodmate-literature"), help="输出目录（默认 output/foodmate-literature）。")
    parser.add_argument("--entry-url", default=DEFAULT_ENTRY, help="公开文献栏目列表页入口 URL。")
    parser.add_argument("--subcategory", default="调味品技术文章", help="文献子分类名称。")
    parser.add_argument("--max-pages", type=int, default=2, help="在线采集最大列表页数。")
    parser.add_argument("--from-html-dir", type=Path, default=None, help="离线模式：从本地 HTML 目录解析并打包为标准采集快照。")
    parser.add_argument("--incremental", action="store_true", help="生成相对上次 records.csv 的增量 delta 快照。")
    args = parser.parse_args(argv)

    if args.from_html_dir:
        docs = collect_from_html_dir(args.from_html_dir, subcategory=args.subcategory)
        manifest = package_literature_documents(args.output, docs, incremental=args.incremental)
        print(manifest or "无新增变更")
        return 0

    report = collect_online(
        args.output,
        entry_url=args.entry_url,
        max_pages=args.max_pages,
        subcategory=args.subcategory,
        incremental=args.incremental,
    )
    print(report.get("import_manifest") or "未生成新快照")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
