#!/usr/bin/env python3
"""Knowledge base health audit and grading CLI (A / B / C tiers)."""

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.kb_audit import audit_knowledge_base, render_health_markdown  # noqa: E402


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="对知识库文档按 A/B/C 三级执行健康体检并输出 JSON / Markdown 报告。")
    parser.add_argument("--as-of", type=date.fromisoformat, default=None, help="体检基准日期（YYYY-MM-DD），默认北京时间当天。")
    parser.add_argument("--publication", choices=("all", "published", "draft", "disabled"), default="all", help="按发布状态筛选。")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown", help="标准输出格式。")
    parser.add_argument("--include-documents", action="store_true", help="在 JSON 输出中包含全量文档明细。")
    parser.add_argument("--check-links", action="store_true", help="对库内所有外部来源网页链接（file_uri）执行低并发可达性巡检。")
    parser.add_argument("--link-timeout", type=float, default=6.0, help="单条外链探测超时时间（秒），默认 6.0。")
    parser.add_argument("--link-workers", type=int, default=4, help="外链巡检并发数（1～8），默认 4。")
    parser.add_argument("--json-out", type=Path, default=None, help="将 JSON 体检结果写入指定路径。")
    parser.add_argument("--md-out", type=Path, default=None, help="将 Markdown 体检报告写入指定路径。")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise SystemExit("缺少环境变量 DATABASE_URL。")

    import psycopg
    from psycopg.rows import dict_row

    as_of = args.as_of or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        report = audit_knowledge_base(
            conn,
            as_of,
            publication=args.publication,
            include_documents=args.include_documents,
            check_links=args.check_links,
            link_timeout=args.link_timeout,
            link_workers=args.link_workers,
        )

    markdown = render_health_markdown(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json_text, encoding="utf-8")
    if args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(markdown, encoding="utf-8")

    try:
        sys.stdout.write(json_text if args.format == "json" else markdown)
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
