"""Shared HTTP access for public sources."""

import csv
import json
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests


AGENT = "SeasoningResearchCollector/0.1"
BEIJING = timezone(timedelta(hours=8))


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


def write_records(output, fields, rows):
    temporary = output / "records.tmp"
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(output / "records.csv")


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
