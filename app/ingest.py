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
STANDARD = re.compile(r"(?<![a-z0-9])GB\s*(?:/\s*T\s*)?\d+(?:\.\d+)?(?:\s*[-—–－]\s*\d{4})?", re.I)
CLAUSE = re.compile(r"第(?:[零一二三四五六七八九十百千]+|\d+(?:\.\d+)*)条")
TABLE_CAPTION = re.compile(r"^(?:续\s*)?表\s*[A-Z]?\s*\d+(?:[.-]\d+)?(?:\s|[\u4e00-\u9fff]|$)")
SECTION_START = re.compile(r"^\d+(?:\.\d+)+\s+[\u4e00-\u9fff]")
JOINED_TABLE_VALUE = re.compile(r"(?:[≥≤]|[<>]=)\s*[0-9]+(?:\.[0-9]+)?(?:\.[0-9]+\.[0-9]+|GB\s*[0-9])", re.I)
TABLE_REVIEW = "表格单元格无法可靠分离，需对照原表核对。"
STANDARD_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})\s*(发布|实施)")
COLLECTION_FIELDS = (
    "doc_id", "doc_title", "content", "source_url", "doc_number", "doc_type",
    "subcategory", "section", "published_at", "effective_at", "version", "status",
)
COLLECTION_DETAIL_FIELDS = (
    "position", "scope", "review_reason", "metric", "product_type", "grade",
    "comparator", "limit_value", "unit", "test_method",
)
COLLECTION_STATES = {"现行有效", "即将实施", "已废止/失效", "页面未明示", "参考信息（非规范文件）"}


def standard_key(text):
    return re.sub(r"\s+", "", text.upper()).translate(str.maketrans("—–－", "---"))


def keyword_text(text):
    return " ".join(token.lower() for token in jieba.cut_for_search(text) if token.isalnum())


@lru_cache(maxsize=1)
def model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("BAAI/bge-small-zh-v1.5", device="cpu")


def vectors(texts):
    return model().encode(texts, batch_size=32, normalize_embeddings=True).tolist()


def vector_literal(vector):
    return "[" + ",".join(map(str, vector)) + "]"


def parts(text, position, **fields):
    text = text.strip()
    while text:
        end = len(text)
        if end > 1100:
            end = max(text.rfind("\n", 650, 1100), text.rfind("。", 650, 1100)) + 1 or 1100
        yield {"content": text[:end], "position": position, **fields}
        text = text[end:].lstrip()


def packed_table_record(fields, position, **metadata):
    context, *values = fields
    if len(values) > 1 and all(" / " in cell.partition("：")[0] and
                               NUMBER.fullmatch(cell.partition("：")[2]) for cell in values):
        for value in values:
            yield from parts(f"{context} | {value}", position, **metadata)
        return
    text = context
    for value in values:
        if len(text) + len(value) + 3 > 1100 and text != context:
            yield from parts(text, position, **metadata)
            text = context
        text += " | " + value
    yield from parts(text, position, **metadata)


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
        cover = pdf[0].get_text(sort=True)
    candidates = (STANDARD.fullmatch(line.strip()) for line in cover.splitlines()[:20])
    no = next((match for match in candidates if match), None)
    if no is None or "-" not in standard_key(no.group()):
        return {}
    filename_code = STANDARD.search(filename)
    if filename_code and standard_key(filename_code.group()) != standard_key(no.group()):
        return {}
    dates = {kind: date_or_none(value) for value, kind in STANDARD_DATE.findall(cover)}
    metadata = {"standard_no": no.group(), "category": "国家标准"}
    if dates.get("发布") and dates.get("实施") and dates["发布"] <= dates["实施"]:
        metadata.update(publish_date=dates["发布"], effective_date=dates["实施"])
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
    for index, row in enumerate(rows, 1):
        values = [str(value) if value is not None else "" for value in row]
        if not any(value.strip() for value in values):
            continue
        if headers is None:
            headers = values
        line = " | ".join(
            f"{headers[column] or f'列 {column + 1}'}: {value}" if column < len(headers) else value
            for column, value in enumerate(values) if value.strip()
        )
        yield from parts(line, f"{label} · 第 {index} 行", heading_path=label)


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
        chunks = [{
            "external_entry_id": row["entry_id"], "heading_path": row["section"],
            "content": row["content"], "position": f"条目 {row['entry_id']}", "seq": int(row["seq"]),
        } for row in rows]
        yield document, chunks


def knowledge_filename(collection_name, version_date, revision):
    return f"{collection_name}_{version_date:%Y%m%d}_第{revision:02d}版.csv"


def normalize_collection_snapshot(data):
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
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: row["doc_id"]))
    return stream.getvalue().encode("utf-8-sig")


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
            category = "国家标准"
        metadata = {"title": title, "standard_no": standard_no or None, "source_format": "csv",
                    "category": category, "authority_level": "用户上传"}
        if collection:
            doc_type = (row.get("doc_type") or "").strip()
            status = (row.get("status") or "").strip() or "参考信息（非规范文件）"
            if status not in COLLECTION_STATES:
                raise ValueError(f"CSV 第 {number} 条记录的时效状态无法识别。")
            if doc_type in {"标准", "法律", "行政法规", "规章"}:
                metadata["authority_level"] = doc_type
            else:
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
            metadata["extra"] = {"collection_document_id": document_id}
            for column, key in (("published_at", "publish_date"), ("effective_at", "effective_date")):
                value = (row.get(column) or "").strip()
                if value and (parsed := date_or_none(value)) is None:
                    raise ValueError(f"CSV 第 {number} 条记录的日期应使用 YYYY-MM-DD 格式。")
                metadata[key] = parsed if value else None
        document, chunks = documents.setdefault(document_id, (metadata, []))
        if document != metadata:
            raise ValueError(f"CSV 第 {number} 条记录的文档信息与同一文档的其他记录不一致。")
        position = (row.get("position") or "").strip() or f"CSV 第 {number} 条记录"
        review = (row.get("review_reason") or "").strip() or None
        chunks.extend(parts(content, position, heading_path=row.get("section"), review_reason=review))
    if collection:
        for document, _ in documents.values():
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
        if not index_documents(cursor, source["id"], documents):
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


def index_documents(cursor, source_id, documents):
    indexed = 0
    for document, chunks in documents:
        columns = ", ".join(document)
        placeholders = ", ".join(["%s"] * len(document))
        doc_id = cursor.execute(
            f"INSERT INTO kb_document (source_id, {columns}) VALUES (%s, {placeholders}) RETURNING id",
            (source_id, *document.values()),
        ).fetchone()["id"]
        for batch in batched(enumerate(chunks, 1), 64):
            texts = [
                " ".join(filter(None, [document.get("standard_no"), document["title"],
                                       chunk.get("heading_path"), chunk["content"]]))
                for _, chunk in batch
            ]
            rows = []
            for (index, chunk), text, embedding in zip(batch, texts, vectors(texts), strict=True):
                clause = CLAUSE.search(chunk["content"][:40])
                rows.append((
                    doc_id, chunk.get("external_entry_id"), clause.group() if clause else None,
                    chunk.get("heading_path"), chunk["content"], chunk.get("page_no"),
                    chunk["position"], chunk.get("seq", index), keyword_text(text),
                    vector_literal(embedding), chunk.get("review_reason") or (TABLE_REVIEW if JOINED_TABLE_VALUE.search(chunk["content"]) else None),
                ))
            cursor.executemany(
                """INSERT INTO kb_chunk
                   (document_id, external_entry_id, clause_no, heading_path, content, page_no,
                    position, seq, keywords, embedding, review_reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s::vector,%s)""", rows
            )
            indexed += len(rows)
    return indexed

