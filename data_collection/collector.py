"""Shared HTTP access for public sources."""

import csv
import hashlib
import io
import json
import shutil
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests


AGENT = "SeasoningResearchCollector/0.1"
BEIJING = timezone(timedelta(hours=8))
PART_LIMIT = 24 * 1024 * 1024
COLLECTION_KEYS = {
    "foodmate": "foodmate-seasoning",
    "foodmate-product-standards": "foodmate-product-standards",
    "foodmate-laws-seasoning": "foodmate-regulations",
    "foodmate-literature": "foodmate-literature",
}
LIMITS_REVIEW_NOTE = "来自食品伙伴网整理页，待对照标准原文核实适用范围、条款及效力。"
STANDARDS_REVIEW_NOTE = "待审核人员对照正式标准原文和发布公告核实。"
LAWS_REVIEW_NOTE = "待对照官方原文核对调味品适用范围和生效日期"
LITERATURE_REVIEW_NOTE = "来自公开食品科技与行业文献栏目，作为调味品技术参考信息，不作为强制执法依据。"
COLLECTION_REVIEW_NOTES = {
    "foodmate": LIMITS_REVIEW_NOTE,
    "foodmate-product-standards": STANDARDS_REVIEW_NOTE,
    "foodmate-laws-seasoning": LAWS_REVIEW_NOTE,
    "foodmate-literature": LITERATURE_REVIEW_NOTE,
}


def write_report(output, report):
    temporary = output / "run_summary.tmp"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output / "run_summary.json")


def write_markdown_report(output, title, report, summary, columns, rows):
    lines = [f"# {title}", "", f"采集开始于 {report['started_at'].replace('T', ' ')}。"]
    if finished_at := report.get("finished_at"):
        lines.append(f"采集结束于 {finished_at.replace('T', ' ')}。")
    if report["status"] == "failed":
        lines.append("本轮采集有失败项。表内数量为本轮实际获得的结果，详见运行日志。")
    if report["snapshot_updated"]:
        lines.append("本轮结果已写入 CSV。")
    if manifest := report.get("import_manifest"):
        lines.append(f"导入清单位于 `{manifest}`，与清单同目录的分卷可整批上传。")
    lines.extend(["", summary, ""])

    for row in (columns, ("---",) * len(columns), *rows):
        cells = [escape(" ".join(str(value).split()), quote=False).replace("|", r"\|") for value in row]
        lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "[运行明细](run_summary.json)", ""])
    markdown = "\n".join(lines)

    started_at = datetime.fromisoformat(report["started_at"]).astimezone(BEIJING)
    archive_root = output / "reports"
    archive_root.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y-%m-%d_%H%M%S")
    archive = archive_root / timestamp
    sequence = 1
    while True:
        try:
            archive.mkdir()
            break
        except FileExistsError:
            sequence += 1
            archive = archive_root / f"{timestamp}_{sequence}"
    write_report(archive, report)
    dated_report = archive / f"{started_at:%Y-%m-%d}_{title}.md"
    dated_report.write_text(markdown, encoding="utf-8")

    temporary = output / "run_summary.md.tmp"
    temporary.write_text(markdown, encoding="utf-8")
    temporary.replace(output / "run_summary.md")
    return dated_report


def snapshot_parts(output, fields, rows, mode="full", limit=PART_LIMIT, previous_batch=None):
    documents = defaultdict(list)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    header = buffer.getvalue().encode("utf-8-sig")
    for row in rows:
        if not row.get("doc_id"):
            raise ValueError("导入快照缺少 doc_id。")
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(row)
        documents[row["doc_id"]].append(buffer.getvalue().encode("utf-8"))
    parts = []
    part = bytearray(header)
    for document_id, lines in documents.items():
        size = sum(map(len, lines))
        if len(header) + size > limit:
            raise ValueError(f"文档 {document_id} 超过单卷上限，请先核对原文和导出范围。")
        if len(part) + size > limit:
            parts.append(bytes(part))
            part = bytearray(header)
        for line in lines:
            part.extend(line)
    if not documents:
        return None
    parts.append(bytes(part))
    entries = [{"name": f"records-{n:03d}.csv", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
               for n, data in enumerate(parts, 1)]
    batch = hashlib.sha256((mode + (previous_batch or "") + "".join(part["sha256"] for part in entries)).encode()).hexdigest()
    directory = output / "import" / batch[:16]
    directory.mkdir(parents=True, exist_ok=True)
    for entry, data in zip(entries, parts, strict=True):
        part_path = directory / entry["name"]
        temporary = part_path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(part_path)
    manifest = {"version": 1, "mode": mode, "batch_id": batch, "generated_at": datetime.now(BEIJING).isoformat(),
                "previous_batch": previous_batch, "documents": len(documents),
                "rows": sum(map(len, documents.values())), "files": entries}
    if collection_key := COLLECTION_KEYS.get(output.name):
        manifest["collection_key"] = collection_key
    manifest_path = directory / "manifest.json"
    temp_manifest = manifest_path.with_suffix(".tmp")
    temp_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp_manifest.replace(manifest_path)
    return manifest_path.relative_to(output).as_posix()


def normalize_review(row, note, document_note=False):
    if not note:
        return row
    reasons = (row.get("review_reason") or "").split("；")
    if note not in reasons and not document_note:
        return row
    retained = "；".join(reason for reason in reasons if reason and reason != note)
    notes = dict.fromkeys(filter(None, [*(row.get("review_note") or "").split("；"), note]))
    return {**row, "review_reason": retained, "review_note": "；".join(notes)}


def write_records(output, fields, rows, *, incremental=False):
    note = COLLECTION_REVIEW_NOTES.get(output.name)
    rows = list(rows)
    if note and "review_reason" in fields and "review_note" not in fields:
        fields = (*fields, "review_note")
    if note and "review_reason" in fields:
        noted_documents = {
            row["doc_id"] for row in rows
            if note in (row.get("review_reason") or "").split("；") or note in (row.get("review_note") or "").split("；")
        }
        rows = [normalize_review(row, note, document_note=row.get("doc_id") in noted_documents) for row in rows]
    export_rows = rows
    mode = "full"
    prior = output / "records.csv"
    if incremental and prior.is_file():
        def group(records):
            by_doc = defaultdict(list)
            for record in records:
                by_doc[record["doc_id"]].append(tuple(str(record.get(field, "")) if record.get(field) is not None else ""
                                                       for field in fields if field != "collected_at"))
            return by_doc

        with prior.open(encoding="utf-8-sig", newline="") as stream:
            previous = group(csv.DictReader(stream))
        changed = {key for key, value in group(rows).items() if previous.get(key) != value}
        export_rows = [row for row in rows if row["doc_id"] in changed]
        mode = "delta"
        if not export_rows:
            return None
    pointer = output / "import" / "latest.txt"
    previous_batch = None
    if mode == "delta" and pointer.is_file():
        previous_path = output / pointer.read_text(encoding="utf-8").strip()
        previous_batch = json.loads(previous_path.read_text(encoding="utf-8"))["batch_id"]
    manifest = snapshot_parts(output, fields, export_rows, mode, previous_batch=previous_batch)
    temporary = output / "records.tmp"
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(output / "records.csv")
    if manifest:
        remember_manifest(output, manifest)
    return manifest


def remember_manifest(output, manifest):
    path = output / "import" / "latest.txt"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(manifest + "\n", encoding="utf-8")
    temporary.replace(path)


def recent_pages(entry, load_page, known_links, link_field, limit):
    """Read a bounded head window and require two entire pages of overlap before stopping."""
    url = entry
    visited = set()
    overlap = 0
    while url:
        if url in visited or len(visited) == limit:
            raise ValueError(f"未能确认与上一轮列表的重叠范围，停止于 {url}。")
        visited.add(url)
        page = load_page(url, len(visited) == 1)
        links = {record[link_field] for record in page["records"]}
        overlap = overlap + 1 if links and links <= known_links else 0
        yield page
        if overlap == 2:
            return
        url = page["next_url"]


class Collector:
    def __init__(self, output):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = AGENT
        self.robots = {}
        self.last_request = 0

    def request(self, url, headers=None):
        for attempt in range(1, 4):
            try:
                return self.request_once(url, headers) if headers else self.request_once(url)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                    requests.HTTPError) as exc:
                response = getattr(exc, 'response', None)
                status = response.status_code if response is not None else None
                if isinstance(exc, requests.HTTPError) and status not in {429, 500, 502, 503, 504}:
                    raise
                if attempt == 3:
                    raise
                delay = 2 ** attempt
                retry_after = response.headers.get('Retry-After') if response is not None else None
                if retry_after:
                    try:
                        delay = max(delay, float(retry_after))
                    except ValueError:
                        try:
                            delay = max(delay, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                        except (ValueError, TypeError, OverflowError):
                            pass
                if delay > 60:
                    self.log(status='retry_deferred', url=url, wait_seconds=delay,
                             reason='服务器要求等待超过60秒，请稍后重新运行')
                    raise
                self.log(status='request_retry', url=url, attempt=attempt,
                         wait_seconds=delay, error=str(exc), http_status=status)
                time.sleep(delay)

    def request_once(self, url, headers=None):
        if urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError("Only HTTP(S) URLs are supported")
        time.sleep(max(0, 2 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        response = self.session.get(url, timeout=(15, 60), allow_redirects=False,
                                    stream=True, headers=headers)
        try:
            if response.status_code == 304 and headers and (
                "If-None-Match" in headers or "If-Modified-Since" in headers
            ):
                return response, b""
            if 300 <= response.status_code < 400:
                raise ValueError("Redirect requires checking and configuring the final URL")
            response.raise_for_status()
            data = bytearray()
            for block in response.iter_content(65536):
                data.extend(block)
                if len(data) > 25 * 1024 * 1024:
                    raise ValueError("Resource exceeds 25 MB")
            return response, bytes(data)
        finally:
            response.close()

    def allowed(self, url):
        parts = urlsplit(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root not in self.robots:
            parser = RobotFileParser()
            try:
                _, data = self.request(root + "/robots.txt")
                parser.parse(data.decode("utf-8", errors="replace").splitlines())
            except requests.HTTPError as exc:
                if exc.response.status_code == 404:
                    parser.parse([])
                else:
                    raise
            self.robots[root] = parser
        return self.robots[root].can_fetch(AGENT, url)

    def fetch(self, url, headers=None):
        if not self.allowed(url):
            raise ValueError("robots.txt disallows collection")
        return self.request(url, headers) if headers else self.request(url)

    def log(self, **event):
        with (self.output / "runs.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": datetime.now(timezone.utc).isoformat(),
                                     **event}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="将已有 records.csv 打包为可上传的完整快照，无需重新采集。")
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--package", type=Path, help="已有的 records.csv 文件")
    commands.add_argument("--refresh-review", type=Path, help="备份并迁移已有采集 CSV 的通用核对说明，再重新打包")
    args = parser.parse_args()
    if args.refresh_review:
        path = args.refresh_review
        if path.name != "records.csv" or path.parent.name not in COLLECTION_REVIEW_NOTES:
            parser.error("仅支持四个正式采集目录中的 records.csv。")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or ()
            if not {"doc_id", "review_reason"}.issubset(fields):
                parser.error("CSV 缺少 doc_id 或 review_reason。")
            rows = list(reader)
        if not rows or any(None in row or not row.get("doc_id") for row in rows):
            parser.error("CSV 缺少记录、列数不一致或包含空的 doc_id。")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        backup = path.parent / "import" / "backups" / digest[:16] / path.name
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copyfile(path, backup)
        manifest = write_records(path.parent, fields, rows)
        print(f"原始 CSV 备份 {backup}")
        print(path.parent / manifest)
        raise SystemExit(0)
    with args.package.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        manifest = snapshot_parts(args.package.parent, reader.fieldnames or (), reader)
    if not manifest:
        parser.error("CSV 无记录，无法打包。")
    remember_manifest(args.package.parent, manifest)
    print(args.package.parent / manifest)
