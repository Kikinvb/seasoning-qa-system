import csv
import hashlib
import io
import os
import re
from datetime import date
from functools import lru_cache
from itertools import batched, groupby
from pathlib import Path
from urllib.parse import urlsplit

import jieba
from psycopg.types.json import Jsonb

from .table_import import NUMBER, docx_table_grid, pdf_table_grid, table_records

FORMATS = {".pdf", ".docx", ".xlsx", ".csv"}
SEED_FILE = Path(os.getenv("SEED_FILE", "/seed/食品安全知识库_知识条目.csv"))
PDF_DASHES = str.maketrans("—–－‐‑−⁃", "-------")
STANDARD = re.compile(
    r"(?<![a-z0-9/])(?:"
    r"GB\s*(?:/\s*T\s*)?\d+(?:\.\d+)?(?:\s*[-—–－‐‑−⁃]\s*\d{4})?"
    r"|DBS\s*\d{2,4}\s*/\s*\d+(?:\.\d+)?(?:\s*[-—–－‐‑−⁃]\s*\d{4})?"
    r"|DB\s*\d{2,4}\s*/\s*(?:T\s*)?\d+(?:\.\d+)?(?:\s*[-—–－‐‑−⁃]\s*\d{4})?"
    r"|(?:(?:SB|QB|NY)\s*(?:/\s*T\s*)?|(?:SC|GH|LS|SN)\s*/\s*T\s*)\d+(?:\.\d+)?(?:\s*[-—–－‐‑−⁃]\s*\d{4})?"
    r"|Q\s*/\s*(?:[A-Z0-9]{2,16}\s+\d+(?:\.\d+)?[A-Z]?|[A-Z]{2,12}\d{2,}(?:\.\d+)?[A-Z]?)(?:\s*[-—–－‐‑−⁃]\s*\d{4})?"
    r")(?![a-z0-9])",
    re.I,
)
CLAUSE = re.compile(r"第(?:[零一二三四五六七八九十百千]+|\d+(?:\.\d+)*)条")
LAW_AUTHORITY_LEVELS = {"法律", "行政法规", "规章"}
_TRAILING_ORPHAN_HEADING_CORE = (
    r"第[零一二三四五六七八九十百千0-9]+[编章节]"
    r"(?!(?:的|中|有关|所|规定|第|及|和|与|至|到|或者|或))"
    r"(?:[ \t\u3000]*[\u4e00-\u9fffA-Za-z0-9、·\-—/《》]{1,36}"
    r"(?:[ \t\u3000]+[\u4e00-\u9fffA-Za-z0-9、·\-—/《》]{1,20}){0,3})?"
)
_TRAILING_NEWLINE_ORPHAN_HEADING = re.compile(
    rf"(?:\r?\n)+[ \t\u3000]*({_TRAILING_ORPHAN_HEADING_CORE})[ \t\u3000]*$"
)
_TRAILING_INLINE_ORPHAN_HEADING = re.compile(
    rf"(?<=[。；！？!?…」』”’）\)])[ \t\u3000]*({_TRAILING_ORPHAN_HEADING_CORE})[ \t\u3000]*$"
)


def strip_trailing_orphan_headings(text: str) -> str:
    """Strip isolated next-chapter/section/book headings stuck at the tail of a legal clause.

    Preserves legitimate sentences mentioning a chapter (e.g. '依照本法第五章有关规定处罚。')
    and avoids wiping standalone heading-only snippets.
    """
    if not text:
        return ""
    cleaned = text.rstrip()
    while True:
        matched = _TRAILING_NEWLINE_ORPHAN_HEADING.search(cleaned)
        if matched and len(matched.group(1).strip()) <= 64:
            prefix = cleaned[:matched.start()].rstrip()
            if len(prefix) >= 6:
                cleaned = prefix
                continue
        matched_inline = _TRAILING_INLINE_ORPHAN_HEADING.search(cleaned)
        if matched_inline and len(matched_inline.group(1).strip()) <= 64:
            prefix = cleaned[:matched_inline.start()].rstrip()
            if len(prefix) >= 6:
                cleaned = prefix
                continue
        break
    return cleaned
TABLE_CAPTION = re.compile(r"^(?:续\s*)?表\s*[A-Z]?\s*\d+(?:[.-]\d+)?(?:\s|[\u4e00-\u9fff]|$)")
SECTION_START = re.compile(r"^\d+(?:\.\d+)+\s+[\u4e00-\u9fff]")
JOINED_TABLE_VALUE = re.compile(r"(?:[≥≤]|[<>]=)\s*[0-9]+(?:\.[0-9]+)?(?:\.[0-9]+\.[0-9]+|GB\s*[0-9])", re.I)
TABLE_REVIEW = "表格单元格无法可靠分离，需对照原表核对。"
STANDARD_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})\s*(发布|实施)")
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"
DEFAULT_EMBEDDING_DEVICE = "cpu"
DEFAULT_CHUNK_MAX_CHARS = 420
DEFAULT_CHUNK_OVERLAP_CHARS = 50
COLLECTION_FIELDS = (
    "doc_id", "doc_title", "content", "source_url", "doc_number", "doc_type",
    "subcategory", "section", "published_at", "effective_at", "version", "status",
)
COLLECTION_DETAIL_FIELDS = (
    "position", "scope", "review_reason", "metric", "product_type", "grade",
    "comparator", "limit_value", "unit", "test_method", "issuer", "issued_by", "attribute",
    "document_kind", "data_issue", "pdf_error", "review_note", "withdrawn_at", "replaces", "replaced_by",
)
COLLECTION_STATES = {"现行有效", "即将实施", "已废止/失效", "页面未明示", "参考信息（非规范文件）"}
AUTHORITY_LEVELS = ("法律", "行政法规", "规章", "标准", "文献资料", "用户上传")
CATEGORY_GROUPS = ("法律法规", "部门规章", "国家标准", "行业标准", "地方标准", "企业标准", "文献资料", "其他业务资料")
DOCUMENT_KIND_SQL = """coalesce(nullif(d.extra->>'document_kind', ''),
    CASE WHEN d.category IN ('国家标准','地方标准','行业标准','企业标准','团体标准') THEN d.category
         WHEN COALESCE(d.standard_no, '') ~* '^(?:DBS|DB\\s*\\d+)' THEN '地方标准'
         WHEN COALESCE(d.standard_no, '') ~* '^GB(?:\\s*/\\s*T|\\s|\\d)' THEN '国家标准'
         WHEN COALESCE(d.standard_no, '') ~* '^(?:QB|SB|NY|SC|GH|LS|WM|SN|YC)(?:\\s*/\\s*T|\\s|\\d)' THEN '行业标准'
         WHEN COALESCE(d.standard_no, '') ~* '^Q\\s*/' THEN '企业标准'
         WHEN d.authority_level IN ('标准','法律','行政法规','规章','文献资料') THEN d.authority_level END)"""
CATEGORY_GROUP_SQL = """CASE
    WHEN d.authority_level IN ('法律', '行政法规') THEN '法律法规'
    WHEN d.authority_level = '规章' THEN '部门规章'
    WHEN d.authority_level = '文献资料' THEN '文献资料'
    WHEN strpos(COALESCE(d.category, ''), '国家标准') > 0 OR COALESCE(NULLIF(d.category, ''), s.category) = '国家标准' THEN '国家标准'
    WHEN strpos(COALESCE(d.category, ''), '行业标准') > 0 OR COALESCE(NULLIF(d.category, ''), s.category) = '行业标准' THEN '行业标准'
    WHEN strpos(COALESCE(d.category, ''), '地方标准') > 0 OR COALESCE(NULLIF(d.category, ''), s.category) = '地方标准' THEN '地方标准'
    WHEN strpos(COALESCE(d.category, ''), '企业标准') > 0 OR COALESCE(NULLIF(d.category, ''), s.category) = '企业标准' OR COALESCE(d.standard_no, '') ~* '^Q\\s*/' THEN '企业标准'
    WHEN COALESCE(NULLIF(d.category, ''), s.category) = '法律法规' OR strpos(COALESCE(d.category, ''), '法律') > 0 OR strpos(COALESCE(d.category, ''), '行政法规') > 0 THEN '法律法规'
    WHEN COALESCE(NULLIF(d.category, ''), s.category) = '部门规章' OR strpos(COALESCE(d.category, ''), '规章') > 0 THEN '部门规章'
    WHEN COALESCE(NULLIF(d.category, ''), s.category) = '文献资料' OR strpos(COALESCE(d.category, ''), '文献') > 0 OR strpos(COALESCE(d.category, ''), '技术文章') > 0 OR strpos(COALESCE(d.category, ''), '行业资讯') > 0 THEN '文献资料'
    WHEN COALESCE(d.standard_no, '') ~* '^(?:DBS|DB\\s*\\d+)' THEN '地方标准'
    WHEN COALESCE(d.standard_no, '') ~* '^GB(?:\\s*/\\s*T|\\s|\\d)' THEN '国家标准'
    WHEN COALESCE(d.standard_no, '') ~* '^(?:QB|SB|NY|SC|GH|LS|WM|SN|YC)(?:\\s*/\\s*T|\\s|\\d)' THEN '行业标准'
    ELSE '其他业务资料'
END"""


def standard_key(text):
    return re.sub(r"\s+", "", (text or "").upper()).translate(PDF_DASHES).replace("／", "/")


def standard_base_key(text):
    return re.sub(r"-\d{4}$", "", standard_key(text))


def standard_category_from_no(standard_no):
    key = standard_key(standard_no)
    if not key:
        return None
    if re.match(r"^(?:DBS|DB\d+)", key):
        return "地方标准"
    if re.match(r"^GB(?:/T|\d)", key):
        return "国家标准"
    if re.match(r"^(?:QB|SB|NY|SC|GH|LS|WM|SN|YC)(?:/T|\d)", key):
        return "行业标准"
    if key.startswith("Q/"):
        return "企业标准"
    return None


def normalize_archived_standard_text(text):
    text = (text or "").translate(PDF_DASHES).replace("／", "/")
    text = re.sub(
        r"(?<![a-z0-9])(GB|SB|QB|NY|SC|GH|LS|SN)\s*[-_]\s*T(?:\s*[-_]\s*|\s*)(?=\d)",
        r"\1/T ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"(?<![a-z0-9])(GB|SB|QB|NY)\s*_\s*(?=\d+(?:\.\d+)?(?:\s*-\s*\d{4})?(?![a-z0-9]))",
        r"\1 ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"(?<![a-z0-9])(DBS\s*\d{2,4})\s*[-_]\s*(?=\d+(?:\.\d+)?(?:\s*-\s*\d{4})?(?![a-z0-9]))",
        r"\1/",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"(?<![a-z0-9])(DB\s*\d{2,4})\s*[-_]\s*(T(?:\s*[-_]\s*|\s*))?(?=\d+(?:\.\d+)?(?:\s*-\s*\d{4})?(?![a-z0-9]))",
        lambda m: f"{m.group(1)}/{'T ' if m.group(2) else ''}",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"(?<![a-z0-9])Q\s*[-_]\s*([A-Z0-9]{2,16})[\s_]+(\d+(?:\.\d+)?[A-Z]?(?:\s*-\s*\d{4})?)",
        r"Q/\1 \2",
        text,
        flags=re.I,
    )
    return text


def classify_category_group(authority_level=None, doc_category=None, source_category=None, standard_no=None):
    auth = (authority_level or "").strip()
    cat = (doc_category or "").strip()
    effective_cat = cat or (source_category or "").strip()
    std = (standard_no or "").strip()
    if auth in {"法律", "行政法规"}:
        return "法律法规"
    if auth == "规章":
        return "部门规章"
    if auth == "文献资料":
        return "文献资料"
    if "国家标准" in cat or effective_cat == "国家标准":
        return "国家标准"
    if "行业标准" in cat or effective_cat == "行业标准":
        return "行业标准"
    if "地方标准" in cat or effective_cat == "地方标准":
        return "地方标准"
    if "企业标准" in cat or effective_cat == "企业标准" or re.match(r"^Q\s*/", std, re.I):
        return "企业标准"
    if effective_cat == "法律法规" or "法律" in cat or "行政法规" in cat:
        return "法律法规"
    if effective_cat == "部门规章" or "规章" in cat:
        return "部门规章"
    if effective_cat == "文献资料" or any(token in cat for token in ("文献", "技术文章", "行业资讯")):
        return "文献资料"
    if std_cat := standard_category_from_no(std):
        return std_cat
    return "其他业务资料"


def chunk_max_chars():
    raw = os.getenv("CHUNK_MAX_CHARS", str(DEFAULT_CHUNK_MAX_CHARS)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = DEFAULT_CHUNK_MAX_CHARS
    return max(100, value)


def chunk_overlap_chars(max_chars=None):
    limit = max(100, int(max_chars)) if max_chars is not None else chunk_max_chars()
    raw = os.getenv("CHUNK_OVERLAP_CHARS", str(DEFAULT_CHUNK_OVERLAP_CHARS)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = DEFAULT_CHUNK_OVERLAP_CHARS
    return max(0, min(value, limit // 3))


def embedding_model_name():
    return os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL).strip() or DEFAULT_EMBEDDING_MODEL


def embedding_device():
    return os.getenv("EMBEDDING_DEVICE", DEFAULT_EMBEDDING_DEVICE).strip() or DEFAULT_EMBEDDING_DEVICE


def keyword_text(text):
    return " ".join(token.lower() for token in jieba.cut_for_search(text) if token.isalnum())


@lru_cache(maxsize=2)
def _load_embedding_model(model_name, device):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name, device=device)


def model():
    return _load_embedding_model(embedding_model_name(), embedding_device())


def vectors(texts):
    return model().encode(texts, batch_size=32, normalize_embeddings=True).tolist()


def vector_literal(vector):
    return "[" + ",".join(map(str, vector)) + "]"


def parts(text, position, *, max_chars=None, overlap_chars=None, **fields):
    text = (text or "").strip()
    if not text:
        return
    limit = max(100, int(max_chars)) if max_chars is not None else chunk_max_chars()
    overlap = (
        max(0, min(int(overlap_chars), limit // 3))
        if overlap_chars is not None
        else chunk_overlap_chars(limit)
    )
    if len(text) <= limit:
        yield {"content": text, "position": position, **fields}
        return

    min_cut = max(limit // 2, limit - 160)
    start = 0
    length = len(text)
    while start < length:
        if length - start <= limit:
            piece = text[start:].strip()
            if piece:
                yield {"content": piece, "position": position, **fields}
            break
        window_end = start + limit
        cut_floor = start + min_cut
        end = -1
        for sep in ("\n", "。", "；", "！", "？"):
            pos = text.rfind(sep, cut_floor, window_end)
            if pos > end:
                end = pos
        if end >= cut_floor:
            end += 1
        else:
            soft = -1
            for sep in ("，", ",", " "):
                pos = text.rfind(sep, cut_floor, window_end)
                if pos > soft:
                    soft = pos
            end = soft + 1 if soft >= cut_floor else window_end
        if end <= start:
            end = window_end
        piece = text[start:end].strip()
        if piece:
            yield {"content": piece, "position": position, **fields}
        if end >= length or not text[end:].strip():
            break
        if overlap > 0:
            next_start = max(start + 1, end - overlap)
            while next_start < length and text[next_start].isspace():
                next_start += 1
            if next_start <= start:
                next_start = end
        else:
            next_start = end
            while next_start < length and text[next_start].isspace():
                next_start += 1
        start = next_start


def _emit_table_cell(context, value, position, max_chars, **metadata):
    combined = f"{context} | {value}"
    if len(combined) <= max_chars:
        yield {"content": combined, "position": position, **metadata}
        return
    col_head, sep, col_body = value.partition("：")
    if not sep:
        col_head, sep, col_body = value.partition(": ")
    if sep and col_head.strip() and len(col_head) <= 48:
        prefix = f"{context} | {col_head}{sep}"
        body = col_body.strip()
    else:
        prefix = f"{context} | "
        body = value
    available = max_chars - len(prefix)
    if available >= 100 and body:
        sub_overlap = min(chunk_overlap_chars(max_chars), available // 3)
        for piece in parts(body, position, max_chars=available, overlap_chars=sub_overlap, **metadata):
            yield {**piece, "content": prefix + piece["content"]}
    else:
        yield from parts(combined, position, max_chars=max_chars, **metadata)


def packed_table_record(fields, position, **metadata):
    max_chars = chunk_max_chars()
    context, *values = fields
    if not values:
        yield from parts(context, position, max_chars=max_chars, **metadata)
        return
    if len(values) > 1 and all(" / " in cell.partition("：")[0] and
                               NUMBER.fullmatch(cell.partition("：")[2]) for cell in values):
        for value in values:
            yield from _emit_table_cell(context, value, position, max_chars, **metadata)
        return
    text = context
    for value in values:
        if len(text) + len(value) + 3 > max_chars and text != context:
            yield from parts(text, position, max_chars=max_chars, **metadata)
            text = context
        if text == context and len(context) + len(value) + 3 > max_chars:
            yield from _emit_table_cell(context, value, position, max_chars, **metadata)
            continue
        text += " | " + value
    if text != context:
        yield from parts(text, position, max_chars=max_chars, **metadata)


def positioned_pdf_lines(page, textpage=None, table_boxes=()):
    words = page.get_text("words", textpage=textpage)
    lines = []
    for _, group in groupby(words, key=lambda word: (word[5], word[6])):
        visible = [word for word in group if not any(
            x0 <= (word[0] + word[2]) / 2 <= x1 and y0 <= (word[1] + word[3]) / 2 <= y1
            for x0, y0, x1, y1 in table_boxes
        )]
        if visible:
            lines.append((min(word[1] for word in visible), min(word[0] for word in visible),
                          " ".join(word[4] for word in visible)))
    return sorted(lines)


def pdf_page_chunks(page):
    number = page.number + 1
    position = f"第 {number} 页"
    textpage = None
    if not page.get_text().strip():
        try:
            textpage = page.get_textpage_ocr(language="chi_sim+eng", dpi=300, full=True)
        except RuntimeError as exc:
            raise ValueError(f"第 {number} 页需要 OCR，但识别失败。请确认已安装 Tesseract 及中英文语言包。") from exc

    captions = [(y, text) for y, _, text in positioned_pdf_lines(page, textpage) if TABLE_CAPTION.match(text)]
    confirmed = set()
    boxes = []
    tables = page.find_tables(strategy="lines_strict").tables if textpage is None else []
    for index, table in enumerate(tables, 1):
        x0, y0, x1, y1 = table.bbox
        nearby = [(y, title) for y, title in captions if 0 < y0 - y < 88 and y not in confirmed]
        grid = pdf_table_grid(page, table)
        if not nearby and not (
            grid and any(cell and re.fullmatch(r"项\s*目|指\s*标|类别|序号|名称|检验方法", cell.text.strip())
                         for cell in grid[0])
        ):
            continue
        records = list(table_records(grid))
        if not records:
            continue
        if nearby:
            caption_y, title = nearby[-1]
            confirmed.add(caption_y)
        else:
            title = f"表格 {index}"
        boxes.append((x0, y0, x1, y1))
        for row, fields in records:
            yield from packed_table_record(fields, f"{position} · {title} · 表格第 {row} 行",
                                           page_no=number, heading_path=title)

    if not boxes and not captions:
        yield from parts(page.get_text(sort=True, textpage=textpage), position, page_no=number)
        return
    missing = {y for y, _ in captions} - confirmed
    text = []
    review = False
    for y, _, line in positioned_pdf_lines(page, textpage, boxes):
        next_review = True if y in missing else False if SECTION_START.match(line) else review
        if next_review != review:
            yield from parts("\n".join(text), position, page_no=number, review_reason=TABLE_REVIEW if review else None)
            text = []
            review = next_review
        text.append(line)
    yield from parts("\n".join(text), position, page_no=number, review_reason=TABLE_REVIEW if review else None)


def pdf_cover_metadata(data, filename):
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        if not len(pdf):
            return {}
        cover = pdf[0].get_text(sort=True).translate(PDF_DASHES)
    candidates = (STANDARD.fullmatch(line.strip()) for line in cover.splitlines()[:20])
    no = next((match for match in candidates if match), None)
    if no is None or "-" not in standard_key(no.group()):
        return {}
    filename = normalize_archived_standard_text(filename)
    filename_code = STANDARD.search(filename)
    if filename_code and standard_key(filename_code.group()) != standard_key(no.group()):
        return {}
    dates = {kind: set() for kind in ("发布", "实施")}
    for value, kind in STANDARD_DATE.findall(cover):
        dates[kind].add(date_or_none(value))
    metadata = {
        "standard_no": no.group(),
        "category": standard_category_from_no(no.group()) or "国家标准",
    }
    if all(len(values) == 1 for values in dates.values()):
        published, = dates["发布"]
        effective, = dates["实施"]
        if published and effective and published <= effective:
            metadata.update(publish_date=published, effective_date=effective)
    return metadata


def csv_text(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV 编码不是 UTF-8，请转换为 UTF-8 后重新上传。") from exc


def file_chunks(data, suffix):
    if suffix == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            for page in pdf:
                yield from pdf_page_chunks(page)
    elif suffix == ".docx":
        from docx import Document
        from docx.table import Table

        heading = ""
        for index, block in enumerate(Document(io.BytesIO(data)).iter_inner_content(), 1):
            if isinstance(block, Table):
                grid, marked = docx_table_grid(block)
                for row, fields in table_records(grid, marked):
                    yield from packed_table_record(fields, f"第 {index} 个内容块 · 表格第 {row} 行", heading_path=heading)
            else:
                if block.style and re.search(r"heading|标题", block.style.name, re.I):
                    heading = block.text
                yield from parts(block.text, f"第 {index} 个内容块", heading_path=heading)
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                yield from table_chunks(sheet.values, sheet.title)
        finally:
            book.close()
    else:
        yield from table_chunks(csv.reader(io.StringIO(csv_text(data))), "CSV")


def table_chunks(rows, label):
    headers = None
    max_chars = chunk_max_chars()
    for index, row in enumerate(rows, 1):
        values = [str(value) if value is not None else "" for value in row]
        if not any(value.strip() for value in values):
            continue
        if headers is None:
            headers = values
        cells = [
            f"{headers[column] or f'列 {column + 1}'}: {value}" if column < len(headers) else value
            for column, value in enumerate(values) if value.strip()
        ]
        if not cells:
            continue
        line = " | ".join(cells)
        if len(line) <= max_chars or len(cells) == 1:
            yield from parts(line, f"{label} · 第 {index} 行", heading_path=label)
        else:
            yield from packed_table_record(cells, f"{label} · 第 {index} 行", heading_path=label)


def date_or_none(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def seed_rows(data):
    documents = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=None)):
        documents.setdefault(row["doc_id"], []).append(row)
    return documents


def crawl_documents(rows_by_document):
    max_chars = chunk_max_chars()
    overlap = chunk_overlap_chars(max_chars)
    for rows in rows_by_document.values():
        row = rows[0]
        document = {
            "external_doc_id": row["doc_id"], "title": row["doc_title"],
            "authority_level": row["doc_type"], "category": row["subcategory"],
            "standard_no": row["doc_number"], "version_label": row["version"],
            "scope_text": row["scope"], "status": row["status"] or "页面未明示",
            "effective_date": date_or_none(row["effective_at"]),
            "publish_date": date_or_none(row["published_at"]),
            "source_format": "csv", "file_uri": row["source_url"],
            "extra": Jsonb({"scope_status": row["scope_status"]}),
        }
        chunks = []
        seq = 0
        is_law_doc = document["authority_level"] in LAW_AUTHORITY_LEVELS
        for item in rows:
            content = (item["content"] or "").strip()
            if is_law_doc:
                content = strip_trailing_orphan_headings(content)
            if not content:
                continue
            entry_id = item["entry_id"]
            position = f"条目 {entry_id}"
            parent_clause = CLAUSE.search(content[:40])
            inherited_clause = parent_clause.group() if parent_clause else None
            pieces = list(parts(
                content,
                position,
                max_chars=max_chars,
                overlap_chars=overlap,
                heading_path=item["section"],
            ))
            for idx, piece in enumerate(pieces, 1):
                seq += 1
                piece_clause = CLAUSE.search(piece["content"][:40])
                piece["external_entry_id"] = entry_id if idx == 1 else f"{entry_id}#p{idx}"
                piece["clause_no"] = piece_clause.group() if piece_clause else inherited_clause
                piece["seq"] = seq
                chunks.append(piece)
        yield document, chunks


def knowledge_filename(collection_name, version_date, revision):
    return f"{collection_name}_{version_date:%Y%m%d}_第{revision:02d}版.csv"


def normalize_collection_snapshot(data):
    fields, rows = collection_rows(data)
    return write_collection_rows(fields, rows)


def collection_rows(data):
    reader = csv.DictReader(io.StringIO(csv_text(data), newline=None))
    columns = set(reader.fieldnames or ())
    identifier = "doc_id" if "doc_id" in columns else "record_id"
    if not {identifier, "doc_title", "content", "source_url"}.issubset(columns):
        raise ValueError("采集 CSV 需要 doc_id（或 record_id）、doc_title、content 和 source_url 四列。")
    fields = COLLECTION_FIELDS + tuple(field for field in COLLECTION_DETAIL_FIELDS if field in columns)
    rows = []
    for row in reader:
        normalized = {column: (row.get(column) or "").strip() for column in fields}
        normalized["doc_id"] = (row.get(identifier) or "").strip()
        if any(normalized.values()):
            rows.append(normalized)
    if not rows:
        raise ValueError("采集快照没有文档。")
    return fields, rows


def write_collection_rows(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: row["doc_id"]))
    return stream.getvalue().encode("utf-8-sig")


def combine_collection_parts(parts, manifest=None):
    if manifest is None and len(parts) == 1:
        fields, rows = collection_rows(parts[0][1])
        return fields, rows, "full"
    if not isinstance(manifest, dict) or manifest.get("version") != 1 or manifest.get("mode") not in {"full", "delta"}:
        raise ValueError("请选择采集脚本生成的 manifest.json 和本批全部 CSV 分卷。")
    files = manifest.get("files")
    if not isinstance(files, list) or not files or any(not isinstance(entry, dict) or
            not isinstance(entry.get("name"), str) for entry in files):
        raise ValueError("导入清单未列出有效的 CSV 分卷。")
    submitted = dict(parts)
    expected = {entry["name"] for entry in files}
    missing = sorted(expected - submitted.keys())
    if missing:
        raise ValueError(f"缺少分卷：{'、'.join(missing)}。")
    if len(submitted) != len(parts) or len(expected) != len(files) or submitted.keys() != expected:
        raise ValueError("本批文件有重复或混入了其他批次的分卷。")
    previous = manifest.get("previous_batch")
    if previous is not None and (not isinstance(previous, str) or not re.fullmatch(r"[a-f0-9]{64}", previous)):
        raise ValueError("导入清单的上一个批次标识无效。")
    documents = set()
    rows = []
    fields = None
    for entry in files:
        name = entry["name"]
        data = submitted[name]
        if len(data) != entry.get("bytes") or hashlib.sha256(data).hexdigest() != entry.get("sha256"):
            raise ValueError(f"分卷 {name} 与导入清单中的校验信息不符。")
        columns, records = collection_rows(data)
        if fields is not None and fields != columns:
            raise ValueError(f"分卷 {name} 的列与本批其他文件不一致。")
        fields = columns
        ids = {row["doc_id"] for row in records}
        if shared := ids & documents:
            raise ValueError(f"文档 {min(shared)} 分布在多个分卷中。")
        documents.update(ids)
        rows.extend(records)
    if len(documents) != manifest.get("documents") or len(rows) != manifest.get("rows"):
        raise ValueError("本批文档数或记录数与导入清单不一致。")
    batch_id = hashlib.sha256((manifest["mode"] + (previous or "") + "".join(entry["sha256"] for entry in files)).encode()).hexdigest()
    if batch_id != manifest.get("batch_id"):
        raise ValueError("导入清单的批次校验值无效。")
    return fields, rows, manifest["mode"]


def merge_collection_upload(fields, rows, previous, mode):
    from collections import defaultdict

    incoming = defaultdict(list)
    for row in rows:
        incoming[row["doc_id"]].append(row)
    if "" in incoming:
        raise ValueError("采集快照包含缺少 doc_id 的记录。")
    baseline = defaultdict(list)
    if previous:
        old_fields, old_rows = collection_rows(previous)
        fields = COLLECTION_FIELDS + tuple(field for field in COLLECTION_DETAIL_FIELDS
                                           if field in fields or field in old_fields)
        for row in old_rows:
            baseline[row["doc_id"]].append(row)
    if mode == "delta" and not baseline:
        raise ValueError("请先导入并发布该资料集的完整快照，再提交日常更新。")
    def comparable(records):
        return [tuple(row.get(field, "") for field in fields) for row in records]

    summary = {"added": len(incoming.keys() - baseline.keys()),
               "changed": sum(comparable(baseline[key]) != comparable(incoming[key])
                              for key in incoming.keys() & baseline.keys()),
               "removed": len(baseline.keys() - incoming.keys()) if mode == "full" else 0}
    merged = {**baseline, **incoming} if mode == "delta" else incoming
    summary.update(documents=len(merged), rows=sum(map(len, merged.values())))
    return write_collection_rows(fields, (row for group in merged.values() for row in group)), summary


def uploaded_csv_documents(data, *, collection=False):
    reader = csv.DictReader(io.StringIO(csv_text(data), newline=None))
    required = {"doc_id", "doc_title", "content"}
    required.add("source_url" if collection else "doc_number")
    if not required.issubset(reader.fieldnames or ()):
        if collection:
            raise ValueError("采集 CSV 需要 doc_id、doc_title、content 和 source_url 四列。")
        return None
    documents = {}
    for number, row in enumerate(reader, 2):
        document_id, title, standard_no, content = (str(row.get(key) or "").strip()
                                                   for key in ("doc_id", "doc_title", "doc_number", "content"))
        if not any((document_id, title, standard_no, content)):
            continue
        if not all((document_id, title, content)) or (not collection and not standard_no):
            raise ValueError(f"CSV 第 {number} 条记录缺少文档标识、名称、内容或必填的标准号。")
        category = (row.get("subcategory") or "").strip()
        if not category and STANDARD.fullmatch(standard_no):
            category = standard_category_from_no(standard_no) or "国家标准"
        metadata = {"title": title, "standard_no": standard_no or None, "source_format": "csv",
                    "category": category, "authority_level": "用户上传"}
        extra = {}
        for key, aliases in {
            "issuer": ("issuer", "issued_by"), "document_kind": ("document_kind", "attribute", "doc_type"),
            "data_issue": ("data_issue", "pdf_error"), "review_note": ("review_note",),
        }.items():
            value = next((item for column in aliases if (item := (row.get(column) or "").strip())), "")
            if value:
                extra[key] = value
        if collection:
            doc_type = (row.get("doc_type") or "").strip()
            status = (row.get("status") or "").strip() or "页面未明示"
            if status not in COLLECTION_STATES:
                raise ValueError(f"CSV 第 {number} 条记录的时效状态无法识别。")
            if doc_type in {"标准", "法律", "行政法规", "规章"}:
                metadata["authority_level"] = doc_type
            else:
                if doc_type == "文献资料":
                    metadata["authority_level"] = "文献资料"
                status = "参考信息（非规范文件）"
            metadata["status"] = status
            source_url = (row.get("source_url") or "").strip()
            try:
                url = urlsplit(source_url)
                if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
                    raise ValueError()
            except ValueError as exc:
                raise ValueError(f"CSV 第 {number} 条记录需要有效的公开来源链接。") from exc
            metadata["file_uri"] = source_url
            metadata["version_label"] = (row.get("version") or "").strip() or None
            metadata["scope_text"] = (row.get("scope") or "").strip() or None
            extra["collection_document_id"] = document_id
            for column, key in (("published_at", "publish_date"), ("effective_at", "effective_date"),
                                ("withdrawn_at", "withdrawn_date")):
                value = (row.get(column) or "").strip()
                if value and (parsed := date_or_none(value)) is None:
                    raise ValueError(f"CSV 第 {number} 条记录的日期应使用 YYYY-MM-DD 格式。")
                metadata[key] = parsed if value else None
            for column in ("replaces", "replaced_by"):
                if value := (row.get(column) or "").strip():
                    extra[column] = value
        if extra:
            metadata["extra"] = extra
        document, chunks = documents.setdefault(document_id, (metadata, []))
        if document != metadata:
            raise ValueError(f"CSV 第 {number} 条记录的文档信息与同一文档的其他记录不一致。")
        position = (row.get("position") or "").strip() or f"CSV 第 {number} 条记录"
        review = (row.get("review_reason") or "").strip() or None
        chunk_content = (
            strip_trailing_orphan_headings(content)
            if metadata.get("authority_level") in LAW_AUTHORITY_LEVELS
            else content
        )
        chunks.extend(parts(chunk_content, position, heading_path=row.get("section"), review_reason=review))
    for document, _ in documents.values():
        if "extra" in document:
            document["extra"] = Jsonb(document["extra"])
    return documents.values()


def queue_source(conn, filename, data, source_type="upload"):
    digest = hashlib.sha256(data).hexdigest()
    row = conn.execute(
        """INSERT INTO kb_source (filename, original_bytes, content_hash, source_type)
           VALUES (%s, %s, %s, %s) ON CONFLICT (content_hash) DO NOTHING RETURNING id""",
        (filename, data, digest, source_type),
    ).fetchone()
    if row is not None:
        return row["id"], False
    return conn.execute("SELECT id FROM kb_source WHERE content_hash=%s", (digest,)).fetchone()["id"], True


def index_source(conn, source):
    data = source["original_bytes"]
    filename = source["filename"]
    suffix = Path(filename).suffix.lower()
    if source["source_type"] == "foodmate":
        documents = crawl_documents(seed_rows(data))
    else:
        metadata = pdf_cover_metadata(data, filename) if suffix == ".pdf" else {}
        documents = uploaded_csv_documents(data, collection=source["source_type"] == "collection") if suffix == ".csv" else None
        if documents is None:
            documents = [({"title": filename, "source_format": suffix[1:], **metadata}, file_chunks(data, suffix))]

    with conn.transaction(), conn.cursor() as cursor:
        cursor.execute("DELETE FROM kb_document WHERE source_id=%s", (source["id"],))
        reuse_from = source.get("replaces_id") if source["source_type"] == "collection" else None
        if not index_documents(cursor, source["id"], documents, reuse_from=reuse_from):
            raise ValueError("未提取到文字。请检查文件内容；扫描版 PDF 经 OCR 后仍未识别到文字。")
        cursor.execute("UPDATE kb_source SET parse_status='ok' WHERE id=%s", (source["id"],))


def refresh_seed(conn, data):
    digest = hashlib.sha256(data).hexdigest()
    with conn.transaction(), conn.cursor() as cursor:
        sources = cursor.execute(
            "SELECT id, content_hash, original_bytes, parse_status FROM kb_source WHERE source_type='foodmate' AND archived_at IS NULL FOR UPDATE"
        ).fetchall()
        if len(sources) != 1:
            return
        source = sources[0]
        if source["content_hash"] == digest or source["parse_status"] != "ok":
            return
        old_rows = seed_rows(source["original_bytes"])
        new_rows = seed_rows(data)
        if not new_rows or old_rows.keys() - new_rows.keys():
            raise ValueError("更新首批资料时缺少原有文档。")
        changed = {doc_id: rows for doc_id, rows in new_rows.items() if rows != old_rows.get(doc_id)}
        if changed:
            cursor.execute(
                "DELETE FROM kb_document WHERE source_id=%s AND external_doc_id=ANY(%s)",
                (source["id"], list(changed)),
            )
            index_documents(cursor, source["id"], crawl_documents(changed))
        cursor.execute("UPDATE kb_source SET original_bytes=%s, content_hash=%s WHERE id=%s", (data, digest, source["id"]))


def embedding_text(document, chunk):
    return " ".join(filter(None, [document.get("standard_no"), document["title"],
                                  chunk.get("heading_path"), chunk["content"]]))


def index_documents(cursor, source_id, documents, *, reuse_from=None):
    indexed = 0
    previous_ids = {}
    if reuse_from:
        previous_ids = {item["external_id"]: item["id"] for item in cursor.execute(
            "SELECT id, extra->>'collection_document_id' AS external_id FROM kb_document WHERE source_id=%s",
            (reuse_from,),
        ).fetchall()}
    for document, chunks in documents:
        reused = {}
        if reuse_from and document.get("extra"):
            external_id = document["extra"].obj.get("collection_document_id")
            if previous_id := previous_ids.get(external_id):
                for old in cursor.execute(
                    """SELECT d.title,d.standard_no,c.heading_path,c.content,c.embedding::text AS vector
                       FROM kb_chunk c JOIN kb_document d ON d.id=c.document_id WHERE d.id=%s""",
                    (previous_id,),
                ).fetchall():
                    reused[embedding_text(old, old)] = old["vector"]
        columns = ", ".join(document)
        placeholders = ", ".join(["%s"] * len(document))
        doc_id = cursor.execute(
            f"INSERT INTO kb_document (source_id, {columns}) VALUES (%s, {placeholders}) RETURNING id",
            (source_id, *document.values()),
        ).fetchone()["id"]
        for batch in batched(enumerate(chunks, 1), 64):
            texts = [embedding_text(document, chunk) for _, chunk in batch]
            missing = list(dict.fromkeys(text for text in texts if text not in reused))
            if missing:
                reused.update((text, vector_literal(vector)) for text, vector in zip(missing, vectors(missing), strict=True))
            rows = []
            for (index, chunk), text in zip(batch, texts, strict=True):
                clause = CLAUSE.search(chunk["content"][:40])
                rows.append((
                    doc_id, chunk.get("external_entry_id"), chunk.get("clause_no") or (clause.group() if clause else None),
                    chunk.get("heading_path"), chunk["content"], chunk.get("page_no"),
                    chunk["position"], chunk.get("seq", index), keyword_text(text),
                    reused[text], chunk.get("review_reason") or (TABLE_REVIEW if JOINED_TABLE_VALUE.search(chunk["content"]) else None),
                ))
            cursor.executemany(
                """INSERT INTO kb_chunk
                   (document_id, external_entry_id, clause_no, heading_path, content, page_no,
                    position, seq, keywords, embedding, review_reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s::vector,%s)""", rows
            )
            indexed += len(rows)
    return indexed

