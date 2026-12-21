#!/usr/bin/env python3
"""Idempotent KB V2 chunk narrowing & vector index rebuild script.

Splits oversized unreviewed chunks (length(content) > CHUNK_MAX_CHARS) for
published, non-archived documents into <= CHUNK_MAX_CHARS chunks with
CHUNK_OVERLAP_CHARS overlap, recomputes keywords + embeddings, keeps seq
contiguous, and strictly preserves all manually reviewed chunks
(`reviewed_at IS NOT NULL`) and pending-review chunks (`review_reason IS NOT NULL`).
"""

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ingest import (  # noqa: E402
    CLAUSE,
    chunk_max_chars,
    chunk_overlap_chars,
    embedding_text,
    keyword_text,
    parts,
    vector_literal,
    vectors,
)


def collect_chunk_stats(conn):
    row = conn.execute(
        """SELECT count(DISTINCT d.id) AS published_docs,
                  count(c.id) AS total_chunks,
                  count(*) FILTER (WHERE c.reviewed_at IS NOT NULL) AS reviewed_chunks,
                  count(*) FILTER (WHERE c.review_reason IS NOT NULL) AS pending_review_chunks,
                  count(*) FILTER (WHERE length(c.content) > 420) AS gt_420,
                  count(*) FILTER (WHERE length(c.content) > 450) AS gt_450,
                  count(*) FILTER (WHERE length(c.content) > 550) AS gt_550,
                  count(*) FILTER (WHERE length(c.content) > 1000) AS gt_1000,
                  max(length(c.content)) AS max_len,
                  round(avg(length(c.content))::numeric, 2) AS avg_len,
                  round(percentile_cont(0.95) WITHIN GROUP (ORDER BY length(c.content))::numeric, 2) AS p95_len
           FROM kb_chunk c
           JOIN kb_document d ON d.id=c.document_id
           JOIN kb_source s ON s.id=d.source_id
           WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL"""
    ).fetchone()
    return {k: (float(v) if hasattr(v, "as_tuple") else v) for k, v in row.items()}


def next_unique_entry_id(base_entry_id, part_index, existing_ids):
    if not base_entry_id:
        return None
    candidate = f"{base_entry_id}#p{part_index}"
    suffix = part_index
    while candidate in existing_ids:
        suffix += 1
        candidate = f"{base_entry_id}#p{suffix}"
    existing_ids.add(candidate)
    return candidate


def rebuild_published_chunks(conn, *, max_chars=None, overlap_chars=None, dry_run=False, reembed_all=False):
    limit = max(100, int(max_chars)) if max_chars is not None else chunk_max_chars()
    overlap = (
        max(0, min(int(overlap_chars), limit // 3))
        if overlap_chars is not None
        else chunk_overlap_chars(limit)
    )
    before = collect_chunk_stats(conn)

    if reembed_all:
        target_docs = conn.execute(
            """SELECT d.id, d.title, d.standard_no
               FROM kb_document d
               JOIN kb_source s ON s.id=d.source_id
               WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
               ORDER BY d.id"""
        ).fetchall()
    else:
        target_docs = conn.execute(
            """SELECT DISTINCT d.id, d.title, d.standard_no
               FROM kb_document d
               JOIN kb_source s ON s.id=d.source_id
               JOIN kb_chunk c ON c.document_id=d.id
               WHERE s.parse_status='ok' AND s.publication='published' AND s.archived_at IS NULL
                 AND c.reviewed_at IS NULL
                 AND c.review_reason IS NULL
                 AND length(c.content) > %s
               ORDER BY d.id""",
            (limit,),
        ).fetchall()

    existing_entry_ids = {
        row["external_entry_id"]
        for row in conn.execute("SELECT external_entry_id FROM kb_chunk WHERE external_entry_id IS NOT NULL").fetchall()
    }

    summary = {
        "max_chars": limit,
        "overlap_chars": overlap,
        "dry_run": dry_run,
        "reembed_all": reembed_all,
        "target_documents": len(target_docs),
        "documents_modified": 0,
        "chunks_split": 0,
        "chunks_inserted": 0,
        "chunks_reembedded": 0,
        "reviewed_chunks_preserved": 0,
        "before": before,
    }

    if not target_docs:
        summary["after"] = before
        return summary

    for doc in target_docs:
        with conn.transaction(), conn.cursor() as cursor:
            chunks = cursor.execute(
                """SELECT id, document_id, external_entry_id, clause_no, heading_path,
                          content, page_no, anchor, position, seq, review_reason, reviewed_at, reviewed_by
                   FROM kb_chunk
                   WHERE document_id=%s
                   ORDER BY seq ASC, id ASC
                   FOR UPDATE""",
                (doc["id"],),
            ).fetchall()

            doc_changed = False
            pending_updates = []  # (chunk_id, content, clause_no, seq, emb_input, need_embed)
            pending_inserts = []  # (ext_id, clause_no, heading_path, content, page_no, anchor, position, seq, emb_input)
            seq = 0

            for chunk in chunks:
                is_protected = (chunk["reviewed_at"] is not None) or (chunk["review_reason"] is not None)
                if chunk["reviewed_at"] is not None:
                    summary["reviewed_chunks_preserved"] += 1

                content = chunk["content"]
                if not is_protected and len(content) > limit:
                    pieces = list(
                        parts(
                            content,
                            chunk["position"],
                            max_chars=limit,
                            overlap_chars=overlap,
                            heading_path=chunk["heading_path"],
                        )
                    )
                else:
                    pieces = [{"content": content, "position": chunk["position"], "heading_path": chunk["heading_path"]}]

                if len(pieces) > 1:
                    doc_changed = True
                    summary["chunks_split"] += 1
                    parent_clause = chunk["clause_no"] or (
                        m.group() if (m := CLAUSE.search(content[:40])) else None
                    )
                    for idx, piece in enumerate(pieces, 1):
                        seq += 1
                        piece_text = piece["content"]
                        piece_clause = (m.group() if (m := CLAUSE.search(piece_text[:40])) else None) or parent_clause
                        emb_input = embedding_text(doc, {"heading_path": chunk["heading_path"], "content": piece_text})
                        if idx == 1:
                            pending_updates.append((chunk["id"], piece_text, piece_clause, seq, emb_input, True))
                        else:
                            ext_id = next_unique_entry_id(chunk["external_entry_id"], idx, existing_entry_ids)
                            pending_inserts.append((
                                ext_id,
                                piece_clause,
                                chunk["heading_path"],
                                piece_text,
                                chunk["page_no"],
                                chunk["anchor"],
                                chunk["position"],
                                seq,
                                emb_input,
                            ))
                            summary["chunks_inserted"] += 1
                else:
                    seq += 1
                    if reembed_all:
                        doc_changed = True
                        emb_input = embedding_text(doc, {"heading_path": chunk["heading_path"], "content": content})
                        pending_updates.append((chunk["id"], None, None, seq, emb_input, True))
                    elif chunk["seq"] != seq:
                        doc_changed = True
                        pending_updates.append((chunk["id"], None, None, seq, None, False))

            if not doc_changed:
                continue

            summary["documents_modified"] += 1
            if dry_run:
                summary["chunks_reembedded"] += sum(1 for item in pending_updates if item[5]) + len(pending_inserts)
                continue

            texts_to_embed = [item[4] for item in pending_updates if item[5]] + [item[8] for item in pending_inserts]
            embedded_map = {}
            unique_texts = list(dict.fromkeys(texts_to_embed))
            if unique_texts:
                encoded = vectors(unique_texts)
                embedded_map = {text: vector_literal(vec) for text, vec in zip(unique_texts, encoded, strict=True)}
                summary["chunks_reembedded"] += len(texts_to_embed)

            for chunk_id, new_content, new_clause, new_seq, emb_input, need_embed in pending_updates:
                if new_content is not None:
                    cursor.execute(
                        """UPDATE kb_chunk
                           SET content=%s, clause_no=%s, seq=%s,
                               keywords=to_tsvector('simple', %s),
                               embedding=%s::vector
                           WHERE id=%s""",
                        (new_content, new_clause, new_seq, keyword_text(emb_input), embedded_map[emb_input], chunk_id),
                    )
                elif need_embed:
                    cursor.execute(
                        """UPDATE kb_chunk
                           SET seq=%s,
                               keywords=to_tsvector('simple', %s),
                               embedding=%s::vector
                           WHERE id=%s""",
                        (new_seq, keyword_text(emb_input), embedded_map[emb_input], chunk_id),
                    )
                else:
                    cursor.execute("UPDATE kb_chunk SET seq=%s WHERE id=%s", (new_seq, chunk_id))

            if pending_inserts:
                insert_rows = [
                    (
                        doc["id"],
                        ext_id,
                        clause_no,
                        heading_path,
                        piece_text,
                        page_no,
                        anchor,
                        position,
                        new_seq,
                        keyword_text(emb_input),
                        embedded_map[emb_input],
                    )
                    for (ext_id, clause_no, heading_path, piece_text, page_no, anchor, position, new_seq, emb_input)
                    in pending_inserts
                ]
                cursor.executemany(
                    """INSERT INTO kb_chunk
                       (document_id, external_entry_id, clause_no, heading_path, content, page_no,
                        anchor, position, seq, keywords, embedding, review_reason)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s::vector,NULL)""",
                    insert_rows,
                )

    summary["after"] = before if dry_run else collect_chunk_stats(conn)
    return summary


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="幂等收窄超长未人工审核切片并重算向量索引（KB V2）。")
    parser.add_argument("--max-chars", type=int, default=None, help="单段最大字符数（默认读取 CHUNK_MAX_CHARS=420）。")
    parser.add_argument("--overlap-chars", type=int, default=None, help="相邻分片重叠字符数（默认读取 CHUNK_OVERLAP_CHARS=50）。")
    parser.add_argument("--dry-run", action="store_true", help="仅统计受影响文档与切片数，不写入数据库。")
    parser.add_argument("--reembed-all", action="store_true", help="全量重算所有已发布切片向量（切换向量模型后使用）。")
    parser.add_argument("--json-out", type=Path, default=None, help="将重建结果统计保存为 JSON 文件。")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise SystemExit("缺少环境变量 DATABASE_URL。")

    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row, autocommit=True) as conn:
        result = rebuild_published_chunks(
            conn,
            max_chars=args.max_chars,
            overlap_chars=args.overlap_chars,
            dry_run=args.dry_run,
            reembed_all=args.reembed_all,
        )

    output_text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(output_text, encoding="utf-8")
    sys.stdout.write(output_text)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
