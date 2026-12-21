"""Evaluate published knowledge sources and the existing chat API without changing sources."""

import argparse
from datetime import date, datetime
from getpass import getpass
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL, UNKNOWN = "通过", "失败", "未验证"
NA = "不适用"
PAGE = re.compile(r"(?:PDF\s*)?第\s*(\d+)\s*页")
CITATION = re.compile(r"\[([1-9]\d*)\]")


def db_worker(payload):
    import psycopg
    from psycopg.rows import dict_row

    from app.search import implementation_evidence, implementation_standard, retrieve

    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        target_filter = """(
            (s.source_type = 'upload' AND s.content_hash = ANY(%s))
            OR (s.source_type = 'collection' AND EXISTS (
                SELECT 1 FROM unnest(%s::text[], %s::text[]) AS target(collection_key, doc_id)
                WHERE s.collection_key = target.collection_key
                  AND d.extra->>'collection_document_id' = target.doc_id
            ))
            OR (s.source_type = 'foodmate' AND d.external_doc_id = ANY(%s))
        )"""
        target_values = (
            payload["hashes"],
            payload["collection_keys"],
            payload["doc_ids"],
            payload.get("seed_doc_ids", []),
        )
        sources = conn.execute(
            f"""SELECT s.id AS source_id, s.filename, s.source_type, s.content_hash, s.collection_key,
                      s.publication, s.parse_status, s.archived_at,
                      d.extra->>'collection_document_id' AS collection_doc_id,
                      d.external_doc_id,
                      d.id AS document_id, d.standard_no, d.title,
                      d.publish_date, d.effective_date, d.withdrawn_date
               FROM kb_source s LEFT JOIN kb_document d ON d.source_id = s.id
               WHERE {target_filter}
               ORDER BY s.id, d.id""",
            target_values,
        ).fetchall()
        chunks = conn.execute(
            f"""SELECT c.id, d.id AS document_id, d.external_doc_id, d.source_id, d.standard_no,
                      d.title, s.filename, c.content, d.file_uri,
                      c.page_no, c.position, c.heading_path, c.clause_no, c.seq, c.review_reason
               FROM kb_chunk c JOIN kb_document d ON d.id = c.document_id
               JOIN kb_source s ON s.id = d.source_id
               WHERE {target_filter}
               ORDER BY d.source_id, d.id, c.seq""",
            target_values,
        ).fetchall()
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        pipelines = {}
        previous = {}
        for case in payload["cases"]:
            question = case["question"]
            as_of = date.fromisoformat(case["as_of"])
            standard = implementation_standard(question)
            route = "implementation_metadata" if standard else "hybrid_retrieval"
            result = {"route": route}
            pipelines[case["id"]] = result
            conversation = case.get("conversation")
            prior = list(previous.get(conversation, [])) if conversation else []
            if conversation:
                previous.setdefault(conversation, []).append(question)
            if not payload["retrieve"]:
                continue
            try:
                if standard:
                    evidence = implementation_evidence(conn, standard, as_of)
                    result["evidence"] = [evidence] if evidence else []
                else:
                    result["evidence"] = retrieve(conn, question, prior, as_of, as_of < today)
            except Exception as exc:
                result["error"] = f"{type(exc).__name__}: {exc}"
                conn.rollback()
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

    print("KB_EVAL_JSON=" + json.dumps(
        {"sources": sources, "chunks": chunks, "pipelines": pipelines}, ensure_ascii=False, default=str,
    ))


def collect_seed_doc_ids(targets):
    seed_ids = []
    for item in targets:
        if "seed_doc_id" in item:
            seed_ids.append(item["seed_doc_id"])
        if "seed_doc_ids" in item:
            seed_ids.extend(item["seed_doc_ids"])
    return list(dict.fromkeys(seed_ids))


def inspect_db(container, config, retrieval_only, timeout):
    targets = list(config["targets"].values())
    collections = [item for item in targets if "collection_key" in item]
    payload = json.dumps({
        "hashes": [item["sha256"] for item in targets if "sha256" in item],
        "collection_keys": [item["collection_key"] for item in collections],
        "doc_ids": [item["doc_id"] for item in collections],
        "seed_doc_ids": collect_seed_doc_ids(targets),
        "cases": config["cases"], "retrieve": retrieval_only,
    }, ensure_ascii=True)
    bootstrap = (
        "import json,sys; n=int(sys.stdin.buffer.readline()); "
        "code=sys.stdin.buffer.read(n).decode('utf-8'); "
        "payload=json.loads(sys.stdin.buffer.read().decode('utf-8')); "
        "ns={'__name__':'__db_worker__','__file__':'/app/evals/foodmate_pdf_eval.py'}; "
        "exec(compile(code,'foodmate_pdf_eval.py','exec'),ns); "
        "ns['db_worker'](payload)"
    )
    code_bytes = Path(__file__).read_bytes()
    payload_bytes = payload.encode("utf-8")
    stdin_bytes = f"{len(code_bytes)}\n".encode("ascii") + code_bytes + payload_bytes
    command = ["docker", "exec", "-e", "PYTHONIOENCODING=utf-8", "-i", container,
               "python", "-c", bootstrap]
    response = subprocess.run(command, input=stdin_bytes, capture_output=True, timeout=timeout)
    output = response.stdout.decode("utf-8", errors="replace")
    for line in reversed(output.splitlines()):
        if line.startswith("KB_EVAL_JSON=") and response.returncode == 0:
            return json.loads(line.partition("=")[2])
    message = response.stderr.decode("utf-8", errors="replace").strip().splitlines()
    raise RuntimeError(message[-1] if message else "数据库检查未返回评测数据")


class ChatClient:
    def __init__(self, base_url, timeout):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, path, payload):
        req = Request(self.base_url + "/api/" + path, data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
        try:
            return self.opener.open(req, timeout=self.timeout)
        except HTTPError as exc:
            raise RuntimeError(f"问答服务 {path} 返回 HTTP {exc.code}") from exc

    def login(self, username, password):
        with self.request("auth/login", {"username": username, "password": password}):
            pass

    def ask(self, case, session_id=None):
        if session_id is None:
            with self.request("chats", {}) as response:
                session_id = json.load(response)["id"]
        result = {"chat_id": session_id, "answer": "", "citations": None, "done": False}
        with self.request(f"chats/{session_id}/ask",
                          {"question": case["question"], "as_of": case["as_of"]}) as response:
            result.update(read_chat_events(response))
        return result


def read_chat_events(response):
    result = {"answer": "", "citations": None, "done": False}
    fragments = []
    for line in response:
        if not line.strip():
            continue
        event = json.loads(line)
        kind, value = event["type"], event["value"]
        if kind == "text":
            fragments.append(value)
        elif kind == "citations":
            result["citations"] = value
        elif kind == "done":
            result["done"] = value is True
        elif kind == "error":
            result["error"] = value
    result["answer"] = "".join(fragments)
    return result


def normalized(value):
    value = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"[\s*`]", "", value.translate(str.maketrans("—–−⁃～〜", "----~~"))).lower()


def matches(patterns, content):
    return all(re.search(pattern, normalized(content), re.IGNORECASE) for pattern in patterns)


def describe_evidence(items, index, actual_prompt):
    result = []
    for rank, item in enumerate(items, 1):
        row = index.get(item.get("id"), {})
        if not row and item.get("position") == "标准发布日期与实施日期":
            # The endpoint reports structured metadata; the PDF cover page or document metadata is the expected source.
            page_no = None
        else:
            position = PAGE.search(item.get("position") or "")
            page_no = row.get("page_no") or (int(position[1]) if position else None)
        evidence = {
            **item,
            "rank": rank,
            "page_no": page_no,
            "document_id": item.get("document_id") or row.get("document_id"),
            "external_doc_id": item.get("external_doc_id") or row.get("external_doc_id"),
        }
        if actual_prompt:
            evidence["model_content"] = item["content"][:2400]
        result.append(evidence)
    return result


def check(status, reason):
    return {"status": status, "reason": reason}


def is_external_optional_target(target_spec):
    return "seed_doc_id" not in target_spec and "seed_doc_ids" not in target_spec


def matches_target(source, target):
    if "sha256" in target:
        return source.get("content_hash") == target["sha256"]
    if "seed_doc_id" in target:
        return source.get("source_type") == "foodmate" and source.get("external_doc_id") == target["seed_doc_id"]
    if "seed_doc_ids" in target:
        return source.get("source_type") == "foodmate" and source.get("external_doc_id") in set(target["seed_doc_ids"])
    return (source.get("collection_key") == target["collection_key"]
            and source.get("collection_doc_id") == target["doc_id"])


def bound_match(evidence, item, source_ids, doc_ids, index, content_field="content"):
    target = evidence["target"]
    item_doc_id = item.get("document_id") or index.get(item.get("id"), {}).get("document_id")
    if doc_ids.get(target):
        identity_ok = (item_doc_id in doc_ids[target]) if item_doc_id else (item.get("source_id") in source_ids[target])
    else:
        identity_ok = item.get("source_id") in source_ids[target]
    return (identity_ok
            and ("pdf_page" not in evidence or item.get("page_no") == evidence["pdf_page"])
            and ("source_url" not in evidence or item.get("file_uri") == evidence["source_url"])
            and ("position" not in evidence or item.get("position") == evidence["position"])
            and matches(evidence["patterns"], item.get(content_field, "")))


def case_missing_external_sample(case, config, database):
    if database.get("error"):
        return False
    published = [s for s in database.get("sources", []) if s["publication"] == "published"
                 and s["parse_status"] == "ok" and s["archived_at"] is None]
    for probe in case["evidence"]:
        if not probe.get("required", True):
            continue
        spec = config["targets"][probe["target"]]
        present = any(matches_target(s, spec) for s in published)
        if not present and is_external_optional_target(spec):
            return True
    return False


def evaluate_case(case, config, database, run, retrieval_only, strict_targets=False):
    probes = case["evidence"]
    kind = case["kind"]
    published = [s for s in database.get("sources", []) if s["publication"] == "published"
                 and s["parse_status"] == "ok" and s["archived_at"] is None]
    source_ids = {
        key: {s["source_id"] for s in published if matches_target(s, info)}
        for key, info in config["targets"].items()
    }
    doc_ids = {
        key: {s["document_id"] for s in published if s.get("document_id") and matches_target(s, info)}
        for key, info in config["targets"].items()
    }
    chunks = database.get("chunks", [])
    index = {item["id"]: item for item in chunks}
    matches_by_probe = [
        [item for item in chunks if bound_match(probe, item, source_ids, doc_ids, index)] for probe in probes
    ]
    required_probes = [p for p in probes if p.get("required", True)]
    all_targets_present = all(source_ids[p["target"]] for p in required_probes)
    missing_only_external = (
        not all_targets_present
        and all(
            source_ids[p["target"]] or is_external_optional_target(config["targets"][p["target"]])
            for p in required_probes
        )
    )
    result = {
        "case": case,
        "target_source_ids": {k: sorted(v) for k, v in source_ids.items() if k in {p["target"] for p in probes}},
        "index_matches": matches_by_probe,
    }

    if not database.get("error") and missing_only_external and not strict_targets:
        na_reason = "不适用（本地未安装该外部样本）"
        result["index"] = check(NA, na_reason)
        result["retrieval"] = check(NA, na_reason)
        result["citation_support"] = check(NA, na_reason)
        result["answer_quality"] = check(NA, na_reason)
        result["faithfulness"] = check(NA, na_reason)
        result["expected_route"] = None
        result["observed_route"] = None
        result["model_called"] = False
        result["evidence_origin"] = na_reason
        result["evidence"] = []
        result["supporting_evidence_ranks"] = []
        result["answer"] = ""
        result["answer_citations"] = []
        return result

    def supports_route(item):
        if kind == "implementation":
            target = probes[0]["target"]
            spec = config["targets"][target]
            id_ok = (item.get("id") in doc_ids[target]) if doc_ids.get(target) else (item.get("source_id") in source_ids[target])
            return (id_ok
                    and normalized(item.get("standard_no")) == normalized(spec["standard_no"])
                    and str(item.get("effective_date")) == spec["expected_effective_at"]
                    and item.get("position") == "标准发布日期与实施日期")
        return any(bound_match(probe, item, source_ids, doc_ids, index, "model_content" if "model_content" in item else "content")
                   for probe in probes)

    if database.get("error"):
        result["index"] = check(UNKNOWN, database["error"])
    elif not all_targets_present:
        result["index"] = check(FAIL, "找不到指定身份的已发布、已解析资料")
    elif kind == "implementation":
        target = probes[0]["target"]
        expected = config["targets"][target]
        metadata = [s for s in published if matches_target(s, expected)]
        result["implementation_metadata"] = metadata
        metadata_ok = any(
            normalized(s["standard_no"]) == normalized(expected["standard_no"])
            and str(s["publish_date"]) == expected["expected_published_at"]
            and str(s["effective_date"]) == expected["expected_effective_at"]
            and ("expected_withdrawn_at" not in expected or str(s.get("withdrawn_date")) == expected["expected_withdrawn_at"])
            for s in metadata
        )
        result["index"] = check(PASS if metadata_ok else FAIL,
                                "编号及日期元数据与预期一致" if metadata_ok else "日期直查所需的元数据缺失或不符")
    elif any(not found for probe, found in zip(probes, matches_by_probe) if probe.get("required", True)):
        result["index"] = check(FAIL, "目标资料指定位置缺少满足用例的索引片段")
    else:
        result["index"] = check(PASS, "已找到参考片段，反例参考片段只用于解释证据缺口"
                                if kind == "unsupported" else "已找到原文片段")

    pipeline = database.get("pipelines", {}).get(case["id"], {})
    emitted = run.get("citations")
    if retrieval_only:
        observed = pipeline.get("evidence")
        origin = "应用检索函数的独立探测"
    else:
        observed = emitted if run.get("done") else None
        origin = "真实问答接口引用事件"
    metadata_observed = observed and any(item.get("position") == "标准发布日期与实施日期" for item in observed)
    result["expected_route"] = pipeline.get("route")
    result["observed_route"] = (
        "implementation_metadata" if metadata_observed else
        pipeline.get("route") if retrieval_only and observed is not None else
        "hybrid_retrieval" if observed is not None else None
    )
    result["model_called"] = (
        False if metadata_observed or retrieval_only else
        True if result["observed_route"] == "hybrid_retrieval" and observed else None
    )
    result["evidence_origin"] = origin
    evidence = describe_evidence(observed or [], index, not retrieval_only and not metadata_observed)
    result["evidence"] = evidence
    supporting_ranks = {item["rank"] for item in evidence if supports_route(item)}
    result["supporting_evidence_ranks"] = sorted(supporting_ranks)
    if kind == "clarification":
        result["retrieval"] = check(NA, "此题先追问产品和检测信息，无指定必召回条款")
    elif observed is None:
        result["retrieval"] = check(UNKNOWN, run.get("error") or pipeline.get("error") or
                                    "接口没有公开本次证据，不能从答案反推检索结果")
    elif database.get("error"):
        result["retrieval"] = check(UNKNOWN, "证据已记录，文件身份未能核验")
    elif kind == "unsupported":
        covered = all(any(bound_match(probe, item, source_ids, doc_ids, index, "model_content" if "model_content" in item else "content")
                          for item in evidence) for probe in probes if probe.get("required", True))
        result["retrieval"] = check(PASS if covered else FAIL, "所需的证据边界片段已返回"
                                    if covered else "缺少用于说明证据边界的目标片段")
    elif case.get("require_all_probes_in_retrieval"):
        all_covered = all(
            any(bound_match(probe, item, source_ids, doc_ids, index, "model_content" if "model_content" in item else "content")
                for item in evidence)
            for probe in probes if probe.get("required", True)
        )
        result["retrieval"] = check(
            PASS if all_covered else FAIL,
            "全部必需目标片段均已进入检索证据池" if all_covered else "部分必需层级或同表对照片段未进入检索证据池",
        )
    elif supporting_ranks:
        result["retrieval"] = check(PASS, "目标资料的证据进入实际问答" if not retrieval_only else
                                    "目标资料的证据进入独立检索结果")
    else:
        result["retrieval"] = check(FAIL, "没有找到目标资料支持此题的原文或元数据")

    answer = result["answer"] = run.get("answer", "")
    references = result["answer_citations"] = list(dict.fromkeys(int(n) for n in CITATION.findall(answer)))
    date_ranks = set()
    if case.get("allow_effective_date_citation"):
        for item in evidence:
            target = config["targets"][probes[0]["target"]]
            effective = target.get("expected_effective_at")
            if (not effective or str(item.get("effective_date")) != effective
                    or item.get("source_id") not in source_ids[probes[0]["target"]]):
                continue
            mark = f"[{item['rank']}]"
            uses = [sentence for sentence in re.split(r"[。！？\n]", answer) if mark in sentence]
            if uses and all(effective in normalized(sentence) and re.search(r"实施日期|生效日期", sentence)
                            for sentence in uses):
                date_ranks.add(item["rank"])
        result["effective_date_citation_ranks"] = sorted(date_ranks)
    if kind == "unsupported":
        abstained = (matches(case["answer_patterns"], answer) and not any(
            re.search(pattern, normalized(answer), re.IGNORECASE) for pattern in case.get("forbidden_patterns", [])
        ))
        result["abstention"] = (check(PASS if abstained else FAIL, "检查是否明确表示无法确认且未给出限量")
                                if run.get("done") and answer else check(UNKNOWN, "本轮无完整答案"))
    if retrieval_only or not run.get("done") or not answer:
        result["faithfulness"] = check(UNKNOWN, run.get("error") or "本轮未获得完整问答答案")
        result["answer_quality"] = result["faithfulness"]
        result["citation_support"] = check(NA, "追问无需引用条款") if kind == "clarification" else result["faithfulness"]
        return result

    facts = matches(case["answer_patterns"], answer)
    contradiction = any(re.search(pattern, normalized(answer), re.IGNORECASE)
                        for pattern in case.get("forbidden_patterns", []))
    result["answer_quality"] = check(PASS if facts and not contradiction else FAIL,
                                      "检查必要追问或预期事实、单位及时效判断")
    if kind == "clarification":
        citation_support = check(NA, "追问无需引用条款")
    elif kind == "unsupported" and not references and facts and not contradiction:
        citation_support = check(NA, "无直接证据时明确拒答，无需引用无关条款")
    elif observed is None:
        citation_support = check(UNKNOWN, "接口未公开引用，无法验证来源")
    elif any(n > len(evidence) for n in references):
        citation_support = check(FAIL, "答案引用编号无法对应到已返回的证据")
    elif database.get("error") and (references or kind != "unsupported"):
        citation_support = check(UNKNOWN, "无法核验引用是否来自目标资料")
    elif kind == "unsupported" and set(references) <= supporting_ranks | date_ranks:
        citation_support = check(PASS, "引用来自能解释证据边界的片段")
    elif kind != "unsupported" and supporting_ranks.intersection(references):
        citation_support = check(PASS, "实际引用了支持受测结论的目标片段")
    else:
        citation_support = check(FAIL, "引用没有支持答案中的受测结论")
    result["citation_support"] = citation_support
    result["faithfulness"] = result["answer_quality"] if not facts or contradiction else (
        check(PASS, "答复符合预期，无需强制引用") if citation_support["status"] == NA else citation_support
    )
    return result


def markdown(report):
    lines = ["# 知识库问答评测", "", f"运行模式 {report['mode']}，时间 {report['timestamp']}。", "",
             "| 用例 | 入库 | 检索证据 | 引用支持 | 答案或追问 | 综合 |", "| --- | --- | --- | --- | --- | --- |"]
    for result in report["results"]:
        lines.append("| " + " | ".join([result["case"]["id"]] + [
            result[key]["status"] for key in ("index", "retrieval", "citation_support", "answer_quality", "faithfulness")
        ]) + " |")
    if report["comparisons"]:
        lines.extend(["", "## 自然提问与指定标准对照", ""])
        for pair in report["comparisons"]:
            lines.append(f"- `{pair['scenario']}` 对照 `{pair['control']}`。{pair['assessment']}")
    for result in report["results"]:
        case = result["case"]
        lines.extend(["", f"## {case['id']}", "", case["question"], "", f"预期 {case['expected']}", "",
                      *[f"- {result[key]['status']} · {result[key]['reason']}"
                        for key in ("index", "retrieval", "citation_support", "answer_quality")]])
        if case.get("conditions"):
            lines.append(f"- 适用条件 {case['conditions']}")
        if case.get("conversation"):
            lines.append(f"- 同会话组 `{case['conversation']}`，会话 ID `{result['chat_id'] or '未生成'}`")
        if "abstention" in result:
            lines.append(f"- 证据不足时拒答 · {result['abstention']['status']} · {result['abstention']['reason']}")
        for probe in case["evidence"]:
            target = report["targets"][probe["target"]]
            version = target.get("standard_no", target["title"])
            page = f"，PDF 第 {probe['pdf_page']} 页" if "pdf_page" in probe else ""
            lines.append(f"- 原文依据 {version}{page}，{probe['location']}")
        if result["answer"]:
            lines.extend(["", "实际答案", "", result["answer"]])
    lines.extend(["", "完整证据片段、排序、页码、标准号、文件 ID 和对话 ID 见同目录的 `result.json`。", ""])
    return "\n".join(lines)


def compare_cases(results, retrieval_only):
    by_id = {item["case"]["id"]: item for item in results}
    comparisons = []
    for item in results:
        control_id = item["case"].get("control_id")
        if not control_id:
            continue
        control = by_id.get(control_id)
        natural_rank = item["retrieval"]["status"]
        control_rank = control["retrieval"]["status"] if control else UNKNOWN
        if control_rank == PASS and natural_rank == FAIL:
            passed_answer = control["faithfulness"]["status"] == PASS and not retrieval_only
            assessment = "指定标准能答，自然提问未召回适用依据。" if passed_answer else "指定标准能召回，自然提问未召回适用依据。"
        else:
            assessment = f"指定标准召回 {control_rank}，自然提问召回 {natural_rank}。"
        comparisons.append({"scenario": item["case"]["id"], "control": control_id,
                            "scenario_retrieval": natural_rank, "control_retrieval": control_rank,
                            "assessment": assessment})
    return comparisons


def scenario_controls(cases):
    return [{**{key: value for key, value in case.items() if key not in {"conversation", "control_id", "control_question"}},
             "id": case["control_id"], "question": case["control_question"]}
            for case in cases if "control_question" in case]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retrieval-only", action="store_true", help="仅运行只读索引核查和独立检索")
    parser.add_argument("--strict-targets", action="store_true", help="对本地未安装的外部独立测试样本严格判失败")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="应用地址，含部署路径前缀")
    parser.add_argument("--app-container", default="seasoning-qa-system-app-1")
    parser.add_argument("--username", default=os.getenv("KB_EVAL_USERNAME"))
    parser.add_argument("--timeout", type=int, default=120, help="每个 HTTP 请求的超时秒数")
    parser.add_argument("--suite", choices=("control", "scenarios", "closed-loop", "all"), default="control")
    parser.add_argument("--cases", type=Path, help="使用自定义用例文件")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    control_path = Path(__file__).with_name("foodmate_pdf_cases.json")
    closed_loop_path = control_path.with_name("foodmate_seed_closed_loop_cases.json")
    if args.cases:
        config = json.loads(args.cases.read_text(encoding="utf-8-sig"))
    elif args.suite == "closed-loop":
        config = json.loads(closed_loop_path.read_text(encoding="utf-8-sig"))
    else:
        config = json.loads(control_path.read_text(encoding="utf-8-sig"))
        if args.suite in {"scenarios", "all"}:
            scenarios = json.loads(control_path.with_name("foodmate_scenario_cases.json").read_text(encoding="utf-8-sig"))
            config["targets"].update(scenarios["targets"])
            controls = config["cases"] + scenario_controls(scenarios["cases"]) if args.suite == "all" else []
            config["cases"] = controls + scenarios["cases"]
        if args.suite == "all" and closed_loop_path.is_file():
            closed_loop = json.loads(closed_loop_path.read_text(encoding="utf-8-sig"))
            config["targets"].update(closed_loop["targets"])
            config["cases"].extend(closed_loop["cases"])

    strict_targets = args.strict_targets or (args.suite not in {"all"} and not args.cases)
    now = datetime.now().astimezone()
    output = args.output or ROOT / "data_collection" / "output" / "kb-eval" / now.strftime("%Y%m%d-%H%M%S-%f")
    mode = "仅测检索" if args.retrieval_only else "真实问答接口"
    print(f"开始评测（{mode}），正在读取 {args.app_container} 的知识库索引。", flush=True)
    try:
        database = inspect_db(args.app_container, config, args.retrieval_only, max(300, args.timeout))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        database = {"error": str(exc)}
        print(f"索引检查暂不可用：{exc}", file=sys.stderr, flush=True)

    client = None
    auth_error = None
    if not args.retrieval_only:
        try:
            username = args.username or (input("现有知识库账号：").strip() if sys.stdin.isatty() else "")
            password = os.getenv("KB_EVAL_PASSWORD") or (getpass("知识库密码：") if username and sys.stdin.isatty() else "")
            if not username or not password:
                raise RuntimeError("缺少应用登录凭据，未调用问答接口")
            client = ChatClient(args.base_url, args.timeout)
            client.login(username, password)
        except (EOFError, OSError, RuntimeError) as exc:
            client, auth_error = None, str(exc)

    results = []
    sessions = {}
    for case in config["cases"]:
        run = {}
        skip_external = not strict_targets and case_missing_external_sample(case, config, database)
        if auth_error and not skip_external:
            run = {"error": auth_error}
        if client and not skip_external:
            print(f"正在请求问答 · {case['id']}", flush=True)
            conversation = case.get("conversation")
            try:
                if conversation in sessions and not sessions[conversation]:
                    raise RuntimeError("上一轮未完成，本轮未在新会话中替代执行")
                run = client.ask(case, sessions.get(conversation))
            except (OSError, ValueError, RuntimeError) as exc:
                run = {"error": str(exc)}
            if conversation:
                sessions[conversation] = run.get("chat_id") if run.get("done") else None
        result = evaluate_case(case, config, database, run, args.retrieval_only, strict_targets=strict_targets)
        result["chat_id"] = run.get("chat_id")
        result["api_error"] = run.get("error")
        result["api_done"] = run.get("done")
        results.append(result)
        print(case["id"], *(result[k]["status"] for k in ("index", "retrieval", "faithfulness")), flush=True)

    output.mkdir(parents=True, exist_ok=True)
    report = {
        "timestamp": now.isoformat(), "mode": mode,
        "base_url": args.base_url, "targets": config["targets"], "sources": database.get("sources", []),
        "db_error": database.get("error"), "auth_error": auth_error, "results": results,
        "comparisons": compare_cases(results, args.retrieval_only),
    }
    (output / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "result.md").write_text(markdown(report), encoding="utf-8")
    print(output.resolve())
    stages = ("index", "retrieval") if args.retrieval_only else ("index", "retrieval", "faithfulness")
    statuses = {r[k]["status"] for r in results for k in stages}
    has_active_pass = any(r["index"]["status"] == PASS for r in results)
    if FAIL in statuses or not has_active_pass:
        return 1
    return 2 if UNKNOWN in statuses else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--db-worker":
        db_worker(json.loads(sys.argv[2]))
    else:
        raise SystemExit(main())
