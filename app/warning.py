import hashlib
import hmac
import logging
import os
import re
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from .qa_scope import case_matches

log = logging.getLogger(__name__)
router = APIRouter()
SECRET = Path(os.getenv("WARNING_SECRET_FILE", "/run/secrets/warning_integration"))
WARNING_URL = os.getenv("WARNING_URL", "http://warning:3000")
PUBLIC_API = {
    "GET": re.compile(r"me|alerts(?:/[0-9]+)?"),
    "POST": re.compile(r"alerts/[0-9]+/read|notifications/claim"),
}
ADMIN_API = re.compile(r"admin/(?:overview|initialize|jobs(?:/[0-9]+)?|news(?:/[0-9]+/retry)?|no-warnings|failures(?:/[0-9]+/retry)?|collect|alerts(?:/[0-9]+/withdraw)?|config|model/test)")
ADMIN_VIEWS = {"overview", "news", "alerts", "settings"}


def read_warning_secret() -> bytes:
    inline = os.getenv("WARNING_INTEGRATION_SECRET", "").strip()
    if len(inline) >= 32:
        return inline.encode()
    try:
        secret = SECRET.read_bytes().strip()
    except OSError:
        raise HTTPException(503, "预警服务尚未配置。") from None
    if len(secret) < 32:
        raise HTTPException(503, "预警服务尚未配置。")
    return secret


def verify_internal_warning_signature(timestamp: str, raw_body: bytes, signature: str) -> None:
    secret = read_warning_secret()
    if not timestamp or not re.fullmatch(r"\d{9,12}", timestamp.strip()):
        raise HTTPException(401, "内部请求时间戳无效。")
    ts = int(timestamp.strip())
    if abs(time.time() - ts) > 60:
        raise HTTPException(401, "内部请求签名已过期。")
    sig = (signature or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sig):
        raise HTTPException(401, "内部请求签名格式无效。")
    expected = hmac.new(secret, f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(401, "内部请求签名校验失败。")


async def forward(request: Request, path: str):
    secret = read_warning_secret()
    user = request.state.user
    warning_role = "admin" if user["role"] == "admin" else "user"
    identity = f"{user['id']}:{warning_role}:{int(time.time())}"
    signature = hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()
    headers = {"X-Warning-Identity": identity, "X-Warning-Signature": signature}
    if "content-type" in request.headers:
        headers["Content-Type"] = request.headers["content-type"]
    try:
        async with httpx.AsyncClient(timeout=105, trust_env=False) as client:
            upstream = await client.request(
                request.method, WARNING_URL + path, headers=headers,
                params=request.query_params.multi_items(), content=await request.body(),
            )
    except httpx.RequestError:
        raise HTTPException(502, "预警服务暂时不可用。") from None
    response_headers = {
        key: value for key, value in upstream.headers.items()
        if key in {"content-type", "content-security-policy", "x-frame-options", "x-content-type-options"}
    }
    response_headers["cache-control"] = "no-store"
    return Response(upstream.content, status_code=upstream.status_code, headers=response_headers)


@router.api_route("/api/warning/{path:path}", methods=["GET", "POST", "PUT"])
async def warning_api(path: str, request: Request):
    public = PUBLIC_API.get(request.method)
    if ADMIN_API.fullmatch(path):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "需要管理员权限。")
    elif not public or not public.fullmatch(path):
        raise HTTPException(404, "预警接口不存在。")
    return await forward(request, "/api/" + path)


@router.get("/api/warning-ui/{asset:path}")
async def warning_ui(asset: str, request: Request):
    if not asset:
        view = request.query_params.get("view", "dashboard")
        if view in ADMIN_VIEWS and request.state.user["role"] != "admin":
            raise HTTPException(403, "需要管理员权限。")
        if view != "dashboard" and view not in ADMIN_VIEWS:
            raise HTTPException(404, "预警页面不存在。")
    elif not re.fullmatch(r"assets/[a-zA-Z0-9_.-]+", asset):
        raise HTTPException(404, "预警资源不存在。")
    return await forward(request, "/" + asset)


_CASE_SIGNAL_RE = re.compile(r"处罚|罚款|没收|销毁|停用|查处|典型案例|案例|抽检|不合格|通报|通告|退运|召回|曝光|违规|违法")
_SEASONING_HINT_RE = re.compile(
    r"调味|酱油|生抽|老抽|食醋|陈醋|香醋|米醋|白醋|熏醋|甜醋|食盐|食用盐|低钠盐|加碘盐|"
    r"酱|辣|耗油|蚝油|料酒|味精|鸡精|鸡粉|花椒|八角|香辛料|胡椒|豆瓣|汤底|腐乳|火锅底料"
)
_ALERT_SUBJECT_ALIASES: dict[str, tuple[str, ...]] = {
    "酱油": ("酱油", "生抽", "老抽"),
    "食醋": ("食醋", "陈醋", "香醋", "米醋", "白醋", "熏醋", "甜醋"),
    "食盐": ("食盐", "食用盐", "低钠盐", "加碘盐"),
    "食用盐": ("食用盐", "食盐", "低钠盐", "加碘盐"),
}


def _summarize_alert_for_qa(item: dict, match_level: str) -> dict:
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    return {
        "id": item.get("id"),
        "title": (item.get("title") or "").strip()[:160],
        "published_at": item.get("published_at"),
        "alert_tier": item.get("alert_tier") or payload.get("alertTier") or "formal",
        "food": (payload.get("food") or "").strip()[:120],
        "region": (payload.get("region") or "").strip()[:100],
        "company": (payload.get("company") or "").strip()[:160],
        "factor": (payload.get("factor") or "").strip()[:260],
        "impact": (payload.get("impact") or "").strip()[:300],
        "evidence": (payload.get("evidence") or "").strip()[:320],
        "seasoning": bool(payload.get("seasoning")),
        "match_level": match_level,
    }


def _alert_matches_subjects(item_text: str, subjects: list[str]) -> bool:
    for subj in subjects:
        aliases = _ALERT_SUBJECT_ALIASES.get(subj, (subj,))
        if any(term and term in item_text for term in aliases):
            return True
    return False


def fetch_recent_warning_alerts(
    user_id: str,
    role: str,
    subjects: list[str] | None = None,
    *,
    question: str = "",
    limit: int = 5,
) -> dict:
    """Reverse-query local warning-system alerts so QA can surface in-system official bulletins/cases first."""
    try:
        secret = read_warning_secret()
    except HTTPException:
        return {"available": False, "exact_matches": [], "related_matches": [], "total_alerts": 0}

    warning_role = "admin" if role == "admin" else "user"
    identity = f"{user_id}:{warning_role}:{int(time.time())}"
    signature = hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()
    headers = {"X-Warning-Identity": identity, "X-Warning-Signature": signature}

    try:
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            resp = client.get(f"{WARNING_URL.rstrip('/')}/api/alerts", headers=headers)
            if resp.status_code != 200:
                return {"available": False, "exact_matches": [], "related_matches": [], "total_alerts": 0}
            data = resp.json()
    except Exception:
        log.warning("Failed to reverse-query warning alerts for QA", exc_info=True)
        return {"available": False, "exact_matches": [], "related_matches": [], "total_alerts": 0}

    raw_items = data.get("items") if isinstance(data, dict) else []
    if not isinstance(raw_items, list):
        raw_items = []

    clean_subjects = [s.strip() for s in (subjects or []) if isinstance(s, str) and s.strip()]
    specific_subjects = [s for s in clean_subjects if s not in {"调味品", "调味料", "复合调味料"}]

    exact_scored: list[tuple[int, dict]] = []
    related_scored: list[tuple[int, dict]] = []

    for item in raw_items:
        if not isinstance(item, dict) or item.get("withdrawn"):
            continue
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        food_text = (payload.get("food") or "").strip()
        # Use object-specific fields for subject/seasoning matching so sibling alerts from one roundup never cross-contaminate
        item_parts = [food_text, payload.get("factor"), payload.get("impact"), payload.get("evidence")]
        if not food_text:
            item_parts.append(item.get("title"))
        item_text = " ".join(str(part or "") for part in item_parts).strip()
        context_text = f"{item.get('title') or ''} {item_text}".strip()

        if not case_matches(question or "", f"{payload.get('region') or ''} {context_text}"):
            continue
        has_case_signal = bool(_CASE_SIGNAL_RE.search(context_text))
        raw_seasoning_flag = payload.get("seasoning")
        if isinstance(raw_seasoning_flag, bool):
            is_seasoning = raw_seasoning_flag
        else:
            is_seasoning = bool(_SEASONING_HINT_RE.search(food_text or item_text))
        is_formal = (item.get("alert_tier") or payload.get("alertTier") or "formal") == "formal"
        is_domestic_enforcement = bool(re.search(r"市场监管|典型案例|处罚|没收|抽检不合格|专项整治", context_text))

        base_score = (20 if is_formal else 5) + (15 if is_domestic_enforcement else 0) + (8 if has_case_signal else 0) + (6 if is_seasoning else 0)

        if specific_subjects:
            if _alert_matches_subjects(item_text, specific_subjects):
                exact_scored.append((base_score + 50, _summarize_alert_for_qa(item, "exact")))
            elif is_seasoning:
                # Only surface other seasoning alerts as brief secondary reference; never mix in non-seasoning foods (e.g. 煎炸用油)
                related_scored.append((base_score, _summarize_alert_for_qa(item, "related_seasoning")))
        elif clean_subjects:
            # Generic 调味品/调味料 subject
            if is_seasoning:
                exact_scored.append((base_score + 30, _summarize_alert_for_qa(item, "exact")))
        else:
            # General question with no specific food subject: prioritize domestic enforcement/penalty & seasoning cases
            if is_domestic_enforcement or (has_case_signal and is_seasoning):
                exact_scored.append((base_score + 20, _summarize_alert_for_qa(item, "exact")))
            elif has_case_signal:
                related_scored.append((base_score, _summarize_alert_for_qa(item, "general")))

    exact_scored.sort(key=lambda pair: (-pair[0], -(pair[1].get("id") or 0)))
    related_scored.sort(key=lambda pair: (-pair[0], -(pair[1].get("id") or 0)))
    related_cap = min(limit, 2) if specific_subjects else min(limit, 3)

    return {
        "available": True,
        "queried_subjects": clean_subjects,
        "exact_matches": [item for _, item in exact_scored[:limit]],
        "related_matches": [item for _, item in related_scored[:related_cap]],
        "total_alerts": len(raw_items),
    }
