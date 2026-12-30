"""Controlled, sanitized, whitelist-only web fallback for missing local KB standards."""

from datetime import datetime
from html import unescape
import ipaddress
import logging
import os
import re
from urllib.parse import quote, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx

from .ingest import STANDARD, standard_key
from .qa_scope import alert_fields, case_matches, public_answer
from .search import (COLLOQUIAL_SYNONYMS, METRIC_TOPIC, PRODUCT_TOPIC,
                     expand_colloquial_terms, is_case_lookup_question)

log = logging.getLogger(__name__)

DEFAULT_WEB_FALLBACK_DOMAINS = (
    "samr.gov.cn",
    "nhc.gov.cn",
    "sppt.cfsa.net.cn",
    "foodmate.net",
    "cfsn.cn",
    "gb688.cn",
    "sac.gov.cn",
)
WEB_FALLBACK_DISCLAIMER = "外部公开网页参考 · 未经内部审核 · 不作为法定强制性限量或行政处罚依据"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_CAPTCHA_OR_BLOCK_RE = re.compile(
    r"captcha|recaptcha|hcaptcha|turnstile|验证码|人机验证|安全验证|滑动验证|点击验证|"
    r"请先登录|用户登录|访问受限|拒绝访问|forbidden|access\s+denied|cloudflare|waf|challenge",
    re.I,
)

# Sensitive-data scrubbing patterns (hard security redline)
_COMPANY_RE = re.compile(
    r"(?:标称|委托方|受托方|生产商|生产企业|制造商|被抽样单位|销售商|由)?[：:\s]*"
    r"(?:[A-Za-z]{1,6}|[\u4e00-\u9fffA-Za-z0-9·]{1,24})"
    r"(?:食品|调味品|调味料|酿造|生物科技|农业|贸易|商贸|实业|餐饮|科技)?"
    r"(?:有限责任公司|股份有限公司|有限公司|集团公司|集团|食品厂|酿造厂|加工厂|总厂|分厂|工厂|公司|厂商|企业|旗舰店|专营店)"
    r"(?:生产的|制造的|委托生产的|出品的|销售的|经销的)?",
    re.I,
)
_BRAND_RE = re.compile(r"(?:[A-Za-z]{1,6}|[\u4e00-\u9fffA-Za-z0-9]{1,8})牌")
_PLACEHOLDER_ORG_RE = re.compile(r"(?:某某|某+|X{2,}|x{2,})(?:企业|公司|厂|品牌|产品)?")
_BATCH_RE = re.compile(
    r"(?:批号|生产批次|批次号?|批[：:]|货号|单号|抽样单号|报告编号|检验报告号|样品编号|许可证号)"
    r"[：:\s为是]*[A-Za-z0-9\-_/\.]{2,36}",
    re.I,
)
_LICENSE_RE = re.compile(r"\bSC\d{10,18}\b", re.I)
_SPEC_RE = re.compile(
    r"(?:规格|净含量|包装规格)[：:\s为是]*\d+(?:\.\d+)?\s*"
    r"(?:mL|ml|L|g|kg|克|千克|毫升|升)(?:\s*/\s*[瓶袋桶盒罐箱包支])?"
    r"|\d+(?:\.\d+)?\s*(?:mL|ml|L|g|kg|克|千克|毫升|升)\s*/\s*[瓶袋桶盒罐箱包支]",
    re.I,
)
_MEASUREMENT_VAL_RE = re.compile(
    r"(?:实测值?|检测结果|检出值?|测定值?|测出|测得|抽检结果|实测)[：:\s为是约达]*"
    r"\d+(?:\.\d+)?\s*(?:g/100\s*mL|g/100\s*g|mg/kg|μg/kg|ug/kg|g/kg|CFU/mL|CFU/g|%|克/100毫升|克/100克|毫克/千克|微克/千克)?"
    r"|(?<![A-Za-z0-9/-])\d+(?:\.\d+)?\s*(?:g/100\s*mL|g/100\s*g|mg/kg|μg/kg|ug/kg|g/kg|CFU/mL|CFU/g|克/100毫升|克/100克|毫克/千克|微克/千克)",
    re.I,
)
_GOODS_VALUE_RE = re.compile(
    r"(?:货值金额|货值|涉案金额|案值|销售额|违法所得|罚款金额?)[：:\s为是约达]*"
    r"\d+(?:\.\d+)?\s*(?:万?元|块|人民币)?",
    re.I,
)
_DATE_RE = re.compile(r"(?:19|20)\d{2}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?")
_LONG_DIGITS_RE = re.compile(r"(?<![A-Za-z0-9/-])\d{6,}(?![A-Za-z0-9/-])")

_GENERIC_INTENT_KEYWORDS = (
    "食品安全国家标准",
    "食品添加剂",
    "最大使用量",
    "最大残留限量",
    "残留限量",
    "理化指标",
    "微生物限量",
    "污染物限量",
    "真菌毒素限量",
    "致病菌限量",
    "质量通则",
    "卫生规范",
    "标签通则",
    "营养标签",
    "使用标准",
    "国家标准",
    "行业标准",
    "地方标准",
    "检验方法",
    "实施日期",
    "现行有效",
    "欧盟",
    "美国",
    "日本",
    "出口",
    "进口",
    "限量",
    "标签",
    "召回",
    "处罚",
    "案例",
    "抽检",
    "不合格",
    "通报",
    "规定",
)


def allow_web_fallback() -> bool:
    return os.getenv("ALLOW_WEB_FALLBACK", "true").strip().lower() not in {"0", "false", "no", "off"}


def auto_web_fallback() -> bool:
    if not allow_web_fallback():
        return False
    return os.getenv("AUTO_WEB_FALLBACK", "false").strip().lower() in {"1", "true", "yes", "on"}


def web_fallback_domains() -> list[str]:
    raw = os.getenv("WEB_FALLBACK_DOMAINS", "").strip()
    if not raw:
        return list(DEFAULT_WEB_FALLBACK_DOMAINS)
    domains = []
    for part in re.split(r"[,;\s]+", raw):
        cleaned = part.strip().lower().lstrip(".")
        if cleaned and "." in cleaned and cleaned not in domains:
            domains.append(cleaned)
    return domains or list(DEFAULT_WEB_FALLBACK_DOMAINS)


def is_allowed_web_domain(url: str, allowed_domains: list[str] | None = None) -> bool:
    """Strictly verify URL scheme and host against the configured authoritative whitelist."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "app", "postgres"}:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    domains = [d.strip().lower().lstrip(".") for d in (allowed_domains or web_fallback_domains()) if d and d.strip()]
    if not domains:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _format_standard_display(raw_std: str) -> str:
    key = standard_key(raw_std)
    if not key:
        return ""
    # Restore a clean single space after standard prefix (e.g. GB2760-2024 -> GB 2760-2024)
    m = re.match(r"^(GB/T|GB|SB/T|SB|QB/T|QB|NY/T|NY|SC/T|GH/T|LS/T|SN/T|DBS\d+/|DB\d+/T|DB\d+|Q/[A-Z0-9]+)(.+)$", key)
    if not m:
        return key
    prefix, body = m.groups()
    if prefix.endswith("/"):
        return f"{prefix}{body}"
    return f"{prefix} {body}"


def sanitize_web_query(question: str, context_state: dict | None = None, *, expand_terms: bool = True) -> dict:
    """Strip all company/brand/batch/spec/measurement/goods-value details and emit safe generic terms only."""
    raw = (question or "").strip()
    alert = alert_fields(raw)
    if alert:
        raw = " ".join(alert[:2])
        context_state = None
        expand_terms = False
    stripped_categories: list[str] = []

    # 1) Protect valid standard numbers before scrubbing numbers/names
    standards_raw = []
    for match in STANDARD.finditer(raw):
        disp = _format_standard_display(match.group())
        if disp and disp not in standards_raw:
            standards_raw.append(disp)

    scrubbed = raw
    for label, pattern in (
        ("企业/厂商名称", _COMPANY_RE),
        ("品牌名称", _BRAND_RE),
        ("企业/对象脱敏代称", _PLACEHOLDER_ORG_RE),
        ("批号/单号信息", _BATCH_RE),
        ("生产许可证号", _LICENSE_RE),
        ("产品规格/包装量", _SPEC_RE),
        ("实测检验数值", _MEASUREMENT_VAL_RE),
        ("货值/涉案金额", _GOODS_VALUE_RE),
        ("具体生产/抽检日期", _DATE_RE),
    ):
        if pattern.search(scrubbed):
            if label not in stripped_categories:
                stripped_categories.append(label)
            scrubbed = pattern.sub(" ", scrubbed)

    # Also remove long digit sequences that are not part of standards
    temp_no_std = STANDARD.sub(" ", scrubbed)
    if _LONG_DIGITS_RE.search(temp_no_std):
        if "长数字编号" not in stripped_categories:
            stripped_categories.append("长数字编号")
        scrubbed = _LONG_DIGITS_RE.sub(" ", scrubbed)

    scrubbed = re.sub(r"[（(]\s*[)）]", " ", scrubbed)
    scrubbed = re.sub(r"\s+", " ", scrubbed).strip()

    # 2) Positive allow-list reconstruction: standards + foods + metrics/colloquial + generic compliance terms
    foods = list(dict.fromkeys(PRODUCT_TOPIC.findall(scrubbed)))
    if not foods and isinstance(context_state, dict):
        ctx_foods = context_state.get("food")
        if isinstance(ctx_foods, list):
            foods = [str(item).strip() for item in ctx_foods if str(item).strip()][:2]
        elif isinstance(ctx_foods, str) and ctx_foods.strip():
            foods = [ctx_foods.strip()]

    metrics = list(dict.fromkeys(m.strip() for m in METRIC_TOPIC.findall(scrubbed) if m.strip()))
    colloquial_exp, colloquial_matches = expand_colloquial_terms(scrubbed) if expand_terms else ([], {})
    for term in colloquial_matches:
        if term not in metrics and len(metrics) < 4:
            metrics.append(term)
    if not metrics and colloquial_exp:
        metrics.extend(colloquial_exp[:2])

    intent_terms = []
    for kw in _GENERIC_INTENT_KEYWORDS:
        if kw in scrubbed and kw not in intent_terms:
            # Avoid redundant sub-keyword if a longer phrase already covers it
            if any(kw in existing for existing in intent_terms):
                continue
            intent_terms.append(kw)
            if len(intent_terms) >= 3:
                break

    parts = [word for word in ("国内", "境内", "抽检", "不合格") if word in scrubbed]
    if alert:
        foods = list(dict.fromkeys(PRODUCT_TOPIC.findall(alert[0])))
        intent_terms = ["食品安全国家标准", "限量"]
    for item in standards_raw[:2] + foods[:2] + metrics[:3] + intent_terms[:2]:
        cleaned_item = item.strip()
        if cleaned_item and cleaned_item not in parts:
            parts.append(cleaned_item)

    if parts:
        sanitized_query = " ".join(parts)
    else:
        # Safe fallback: only keep generic CJK/standard phrases after removing all sensitive entities & numbers
        generic_only = re.sub(r"[0-9]+(?:\.[0-9]+)?", " ", scrubbed)
        generic_only = re.sub(r"[，。！？、；：“”‘’\"'()（）\[\]【】?!/\\|·—–－-]+", " ", generic_only)
        generic_only = re.sub(r"\s+", " ", generic_only).strip()
        sanitized_query = generic_only[:60] or "食品安全国家标准"

    return {
        "sanitized_query": sanitized_query[:120],
        "stripped_categories": stripped_categories,
        "standards": standards_raw[:3],
        "foods": foods[:3],
        "metrics": metrics[:4],
    }


def _strip_html(html_text: str) -> str:
    text = re.sub(r"<!--.*?-->", " ", html_text, flags=re.S)
    text = re.sub(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _visible_html_sample(body: str, limit: int = 4000) -> str:
    """Extract visible title + body text after removing script/style/comments for block detection."""
    if not body:
        return ""
    title_m = re.search(r"<title\b[^>]*>(.*?)</title>", body[:16000], flags=re.I | re.S)
    title_text = _strip_html(title_m.group(1)) if title_m else ""
    visible = _strip_html(body[:40000])
    if title_text and not visible.startswith(title_text):
        combined = f"{title_text} {visible}".strip()
    else:
        combined = visible or title_text
    return combined[:limit]


def _detect_block_reason(status_code: int, body: str) -> str | None:
    if status_code in {401, 403}:
        return f"HTTP {status_code} 访问受限"
    if status_code == 412:
        return "HTTP 412 站点启用了前置校验"
    if status_code == 429:
        return "HTTP 429 请求频率受限"
    if status_code >= 500:
        return f"HTTP {status_code} 远端服务暂不可用"
    sample = _visible_html_sample(body, limit=4000)
    if _CAPTCHA_OR_BLOCK_RE.search(sample):
        return "目标页面触发验证码或登录/反爬校验（系统遵循零绕过原则已跳过）"
    return None


def _safe_get(client: httpx.Client, url: str, allowed_domains: list[str], *, max_redirects: int = 2):
    """Fetch a URL strictly within allowed_domains without following off-whitelist redirects."""
    current = url
    for _ in range(max_redirects + 1):
        if not is_allowed_web_domain(current, allowed_domains):
            return None, "目标域名不在权威白名单内"
        resp = client.get(current, follow_redirects=False)
        if resp.status_code in {301, 302, 303, 307, 308}:
            loc = resp.headers.get("location")
            if not loc:
                return resp, None
            next_url = urljoin(current, loc)
            if not is_allowed_web_domain(next_url, allowed_domains):
                return None, "重定向目标超出权威白名单域名"
            current = next_url
            continue
        return resp, None
    return None, "重定向次数过多"


def _fetch_foodmate_detail_snippet(client: httpx.Client, url: str, allowed_domains: list[str]) -> str:
    try:
        resp, err = _safe_get(client, url, allowed_domains)
        if err or resp is None or resp.status_code != 200:
            return ""
        html = resp.content.decode("gb18030", errors="replace")
        if _detect_block_reason(resp.status_code, html):
            return ""
        bits = []
        # Extract structured standard status / dates if present
        for label in ("标准状态", "发布日期", "实施日期", "废止日期", "颁发部门"):
            m = re.search(rf"{label}[^<\n]{{0,10}}(?:<[^>]+>\s*){{1,4}}([^<]{{1,80}})", html, re.S)
            if m:
                val = _strip_html(m.group(1))
                if val and val not in {"暂无", "--", "-"}:
                    bits.append(f"{label}：{val}")
        desc = re.search(
            r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
            html,
            re.I,
        )
        if desc:
            cleaned_desc = _strip_html(desc.group(1))
            # Strip trailing boilerplate about mini-programs / ads if present
            cleaned_desc = re.split(r"数据库PC查询版|在线查询小程序|下载中心", cleaned_desc)[0].strip()
            if cleaned_desc:
                bits.append(cleaned_desc[:220])
        return "；".join(bits)[:360]
    except Exception:
        return ""


def _search_foodmate(client: httpx.Client, terms: list[str], allowed_domains: list[str]) -> tuple[list[dict], list[str]]:
    if not is_allowed_web_domain("https://down.foodmate.net/", allowed_domains):
        return [], []
    results = []
    seen_urls = set()
    blocked_reasons = []
    for term in terms[:2]:
        kw = quote(term.encode("gb18030", errors="ignore"))
        if not kw:
            continue
        url = f"https://down.foodmate.net/standard/search.php?corpstandard=2&fields=0&kw={kw}"
        try:
            resp, err = _safe_get(client, url, allowed_domains)
            if err:
                blocked_reasons.append(f"foodmate.net：{err}")
                continue
            if resp is None:
                continue
            html = resp.content.decode("gb18030", errors="replace")
            block_reason = _detect_block_reason(resp.status_code, html)
            if block_reason:
                blocked_reasons.append(f"foodmate.net：{block_reason}")
                break
            if resp.status_code != 200:
                blocked_reasons.append(f"foodmate.net：HTTP {resp.status_code}")
                continue
            matches = re.findall(
                r'<a[^>]+href=["\']([^"\']*standard/sort/\d+/\d+\.html)["\'][^>]*>(.*?)</a>',
                html,
                re.I | re.S,
            )
            for href, raw_title in matches:
                abs_url = urljoin("https://down.foodmate.net/", href)
                if not is_allowed_web_domain(abs_url, allowed_domains) or abs_url in seen_urls:
                    continue
                title = _strip_html(raw_title)
                if not title or len(title) < 4:
                    continue
                seen_urls.add(abs_url)
                snippet = _fetch_foodmate_detail_snippet(client, abs_url, allowed_domains) if len(results) < 3 else ""
                results.append({
                    "title": title[:160],
                    "url": abs_url,
                    "domain": (urlsplit(abs_url).hostname or "down.foodmate.net").lower(),
                    "snippet": snippet or f"食品伙伴网公开标准目录收录：{title[:120]}",
                })
                if len(results) >= 4:
                    break
        except httpx.TimeoutException:
            blocked_reasons.append("foodmate.net：请求超时")
        except httpx.RequestError:
            blocked_reasons.append("foodmate.net：网络连接受限")
        if len(results) >= 4:
            break
    return results, blocked_reasons


def _search_openstd_samr(client: httpx.Client, terms: list[str], allowed_domains: list[str]) -> tuple[list[dict], list[str]]:
    if not is_allowed_web_domain("https://openstd.samr.gov.cn/", allowed_domains):
        return [], []
    results = []
    seen_urls = set()
    blocked_reasons = []
    for term in terms[:1]:
        url = (
            "https://openstd.samr.gov.cn/bzgk/std/std_list"
            f"?p.p1=0&p.p90=circulation_date&p.p91=desc&p.p2={quote(term)}"
        )
        try:
            resp, err = _safe_get(client, url, allowed_domains)
            if err:
                blocked_reasons.append(f"samr.gov.cn：{err}")
                continue
            if resp is None:
                continue
            html = resp.text
            block_reason = _detect_block_reason(resp.status_code, html)
            if block_reason:
                blocked_reasons.append(f"samr.gov.cn：{block_reason}")
                break
            if resp.status_code != 200:
                blocked_reasons.append(f"samr.gov.cn：HTTP {resp.status_code}")
                continue
            for row in re.findall(r"<tr[^>]*>.*?</tr>", html, re.I | re.S):
                hcno_m = re.search(r"showInfo\(['\"]([A-F0-9]{16,64})['\"]\)", row)
                if not hcno_m:
                    continue
                detail_url = f"https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno={hcno_m.group(1)}"
                if not is_allowed_web_domain(detail_url, allowed_domains) or detail_url in seen_urls:
                    continue
                row_text = _strip_html(row)
                if not row_text or len(row_text) < 6:
                    continue
                seen_urls.add(detail_url)
                results.append({
                    "title": row_text[:120],
                    "url": detail_url,
                    "domain": "openstd.samr.gov.cn",
                    "snippet": f"全国标准信息公共服务平台公开条目：{row_text[:200]}",
                })
                if len(results) >= 3:
                    break
        except httpx.TimeoutException:
            blocked_reasons.append("samr.gov.cn：请求超时")
        except httpx.RequestError:
            blocked_reasons.append("samr.gov.cn：网络连接受限")
    return results, blocked_reasons


_CASE_HEADLINE_RE = re.compile(
    r"处罚|罚款|没收|查处|典型案例|案例|曝光|抽检|不合格|通报|通告|召回|退运|违法|违规|整治|幽灵外卖|行政处罚"
)
_GENERIC_SEASONING_SUBJECTS = frozenset({"调味品", "调味料", "复合调味料"})
_SEASONING_CASE_RE = re.compile(
    r"调味|酱油|生抽|老抽|食醋|陈醋|香醋|米醋|白醋|熏醋|甜醋|食盐|食用盐|低钠盐|加碘盐|"
    r"蚝油|料酒|味精|鸡精|鸡粉|豆瓣酱|辣椒酱|甜面酱|黄豆酱|芝麻酱|花生酱|番茄酱|"
    r"腐乳|鱼露|虾油|花椒|八角|胡椒|香辛料|火锅底料|汤底|糍粑辣|芥末酱"
)
_CASE_FOOD_ALIASES: dict[str, tuple[str, ...]] = {
    "酱油": ("酱油", "生抽", "老抽"),
    "食醋": ("食醋", "陈醋", "香醋", "米醋", "白醋", "熏醋", "甜醋", "酿造醋"),
    "陈醋": ("陈醋", "食醋"),
    "香醋": ("香醋", "食醋"),
    "米醋": ("米醋", "食醋"),
    "白醋": ("白醋", "食醋"),
    "熏醋": ("熏醋", "食醋"),
    "甜醋": ("甜醋", "食醋"),
    "食盐": ("食盐", "食用盐", "低钠盐", "加碘盐", "盐及代盐制品"),
    "食用盐": ("食用盐", "食盐", "低钠盐", "加碘盐", "盐及代盐制品"),
}


def _specific_case_foods(foods: list[str] | None) -> list[str]:
    out: list[str] = []
    for item in foods or []:
        cleaned = str(item or "").strip()
        if cleaned and cleaned not in _GENERIC_SEASONING_SUBJECTS and cleaned not in out:
            out.append(cleaned)
    return out


def _case_subject_match_score(text: str, foods: list[str] | None) -> tuple[bool, int]:
    """Enforce strict food-subject relevance in case mode so unrelated articles never pad results."""
    hay = (text or "").strip()
    if not hay:
        return False, 0
    clean_foods = [str(item or "").strip() for item in (foods or []) if str(item or "").strip()]
    specific = _specific_case_foods(clean_foods)
    if specific:
        exact_hits = sum(1 for food in specific if food in hay)
        alias_terms = list(
            dict.fromkeys(
                alias
                for food in specific
                for alias in _CASE_FOOD_ALIASES.get(food, (food,))
                if alias not in specific
            )
        )
        alias_hits = sum(1 for alias in alias_terms if alias in hay)
        if exact_hits == 0 and alias_hits == 0:
            return False, 0
        return True, (exact_hits * 50) if exact_hits else (alias_hits * 35)
    if clean_foods:
        if not _SEASONING_CASE_RE.search(hay):
            return False, 0
        return True, 30
    return True, 10


def _extract_tr_cells(tr_html: str) -> list[str]:
    """Split HTML table row cells resiliently even when upstream leaves <td> unclosed."""
    parts = re.split(r"<td\b[^>]*>", tr_html, flags=re.I)
    if len(parts) <= 1:
        return []
    return [_strip_html(part) for part in parts[1:]]


def _fetch_foodmate_choujian_detail(client: httpx.Client, url: str, allowed_domains: list[str]) -> dict:
    try:
        resp, err = _safe_get(client, url, allowed_domains)
        if err or resp is None or resp.status_code != 200:
            return {}
        html = _decode_html_bytes(resp)
        if _detect_block_reason(resp.status_code, html):
            return {}
        fields: dict[str, list[str]] = {}
        for tr in re.findall(r"<tr\b[^>]*>.*?</tr>", html, flags=re.I | re.S):
            cells = _extract_tr_cells(tr)
            if len(cells) < 2:
                continue
            label = cells[0].strip().rstrip("：:")
            vals = [v.strip() for v in cells[1:] if v.strip() and v.strip() not in {"/", "--", "-"}]
            if label and vals:
                fields[label] = vals
        return fields
    except Exception:
        return {}


_FOODMATE_CHOUJIAN_CATIDS: dict[str, str] = {
    "酱油": "1805",
    "食醋": "1806",
    "陈醋": "1806",
    "香醋": "1806",
    "米醋": "1806",
    "白醋": "1806",
    "熏醋": "1806",
    "甜醋": "1806",
    "味精": "1807",
    "鸡精": "1808",
    "鸡粉": "1808",
    "鸡汁": "1808",
    "食盐": "1809",
    "食用盐": "1809",
    "低钠盐": "1809",
    "加碘盐": "1809",
    "茶卡盐": "1809",
    "豆瓣酱": "1810",
    "辣椒酱": "1810",
    "甜面酱": "1810",
    "黄豆酱": "1810",
    "芝麻酱": "1810",
    "花生酱": "1810",
    "番茄酱": "1810",
    "腐乳": "1810",
    "调味酱": "1810",
    "复合调味酱": "1810",
    "蚝油": "1811",
    "火锅底料": "1811",
    "调味粉": "1811",
    "香辛料": "1812",
    "花椒": "1812",
    "八角": "1812",
    "胡椒": "1812",
    "孜然": "1812",
    "桂皮": "1812",
    "料酒": "14143",
}


def _search_foodmate_choujian(
    client: httpx.Client,
    sanitized_info: dict,
    allowed_domains: list[str],
) -> tuple[list[dict], list[str]]:
    """Query Foodmate's open, zero-CAPTCHA domestic food inspection database for specific unqualified products."""
    if not is_allowed_web_domain("https://db.foodmate.net/", allowed_domains):
        return [], []
    specific_foods = _specific_case_foods(sanitized_info.get("foods"))
    if not specific_foods:
        return [], []
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    timebegin_indexed = f"{max(2025, today.year - 1)}-01-01"
    timebegin_narrow = f"{max(2025, today.year - 1)}-07-01"

    results: list[dict] = []
    blocked_reasons: list[str] = []
    seen_urls: set[str] = set()
    seen_groups: set[tuple[str, str, str]] = set()

    for food in specific_foods[:1]:
        catid = _FOODMATE_CHOUJIAN_CATIDS.get(food, "")
        query_kw = "盐" if (catid == "1809" and food in {"食盐", "食用盐"}) else food
        timebegin = timebegin_indexed if catid else timebegin_narrow
        cat_param = f"&catidname={catid}" if catid else ""
        url = (
            "https://db.foodmate.net/choujian/"
            f"?kw={quote(query_kw)}{cat_param}&hege=2&timebegin={timebegin}"
        )
        try:
            resp, err = _safe_get(client, url, allowed_domains)
            if err:
                blocked_reasons.append(f"db.foodmate.net：{err}")
                continue
            if resp is None:
                continue
            html = _decode_html_bytes(resp)
            block_reason = _detect_block_reason(resp.status_code, html)
            if block_reason:
                blocked_reasons.append(f"db.foodmate.net：{block_reason}")
                break
            if resp.status_code != 200:
                blocked_reasons.append(f"db.foodmate.net：HTTP {resp.status_code}")
                continue

            row_candidates: list[tuple[int, str, dict]] = []
            for tr in re.findall(r"<tr\b[^>]*>.*?</tr>", html, flags=re.I | re.S):
                if "gncj_show.php" not in tr or "不合格" not in tr:
                    continue
                link_m = re.search(r'href=["\']([^"\']*gncj_show\.php\?id=\d+)["\']', tr, flags=re.I)
                if not link_m:
                    continue
                detail_url = urljoin("https://db.foodmate.net/choujian/", link_m.group(1))
                if not is_allowed_web_domain(detail_url, allowed_domains) or detail_url in seen_urls:
                    continue
                cells = _extract_tr_cells(tr)
                if len(cells) < 6:
                    continue
                category, product_name, sampled_org, regulator, result_flag, notice_date = cells[:6]
                if "不合格" not in result_flag:
                    continue
                subj_ok, subj_score = _case_subject_match_score(f"{category} {product_name}", [food])
                if not subj_ok:
                    continue
                seasoning_bonus = 25 if "调味品" in category else 0
                row_candidates.append((
                    subj_score + seasoning_bonus,
                    notice_date,
                    {
                        "category": category,
                        "product_name": product_name,
                        "sampled_org": sampled_org,
                        "regulator": regulator,
                        "notice_date": notice_date,
                        "url": detail_url,
                    },
                ))

            # Sort by score desc, then notice_date desc
            row_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

            for _, _, row in row_candidates:
                group_key = (row["regulator"], row["notice_date"], row["product_name"][:4])
                if group_key in seen_groups:
                    continue
                seen_groups.add(group_key)
                seen_urls.add(row["url"])

                detail = _fetch_foodmate_choujian_detail(client, row["url"], allowed_domains)
                notice_no = (detail.get("通报文号") or [""])[0]
                producer = (detail.get("生产企业名称") or [""])[0]
                reasons = detail.get("不合格原因") or []
                measured = detail.get("检测结果") or []
                limits = detail.get("标准/法规限值") or []
                measure_note = (detail.get("措施") or [""])[0]

                defect_parts = []
                for idx, item_name in enumerate(reasons[:3]):
                    val = measured[idx] if idx < len(measured) else ""
                    lim = limits[idx] if idx < len(limits) else ""
                    if val and lim:
                        defect_parts.append(f"{item_name}（检出 {val}，标准 {lim}）")
                    elif val:
                        defect_parts.append(f"{item_name}（检出 {val}）")
                    else:
                        defect_parts.append(item_name)

                title_head = f"{row['regulator']}{' ' + notice_no if notice_no else ''}"
                title = f"{title_head}：{row['product_name']} 抽检不合格（{row['notice_date']}）"
                snippet_bits = [f"通报时间：{row['notice_date']}", f"分类：{row['category']}"]
                if defect_parts:
                    snippet_bits.append("不合格项目：" + "、".join(defect_parts))
                if producer:
                    snippet_bits.append(f"标称生产企业：{producer}")
                if row["sampled_org"] and row["sampled_org"] != producer:
                    snippet_bits.append(f"被抽样单位：{row['sampled_org']}")
                if measure_note:
                    snippet_bits.append("处置进展：市场监管部门已依法启动核查处置")
                results.append({
                    "title": title[:160],
                    "url": row["url"],
                    "domain": "db.foodmate.net",
                    "snippet": "；".join(snippet_bits)[:360],
                })
                if len(results) >= 3:
                    break
        except httpx.TimeoutException:
            blocked_reasons.append("db.foodmate.net：查询超时")
        except httpx.RequestError:
            blocked_reasons.append("db.foodmate.net：网络连接受限")
    return results, blocked_reasons


def _decode_html_bytes(resp: httpx.Response) -> str:
    ct = (resp.headers.get("content-type") or "").lower()
    raw = resp.content
    if "utf-8" in ct or "utf8" in ct:
        return raw.decode("utf-8", errors="replace")
    if "gb" in ct:
        return raw.decode("gb18030", errors="replace")
    head = raw[:1024].decode("ascii", errors="ignore").lower()
    if "gb2312" in head or "gbk" in head or "gb18030" in head:
        return raw.decode("gb18030", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _fetch_article_meta_snippet(client: httpx.Client, url: str, allowed_domains: list[str]) -> str:
    try:
        resp, err = _safe_get(client, url, allowed_domains)
        if err or resp is None or resp.status_code != 200:
            return ""
        html = _decode_html_bytes(resp)
        if _detect_block_reason(resp.status_code, html):
            return ""
        desc = re.search(
            r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
            html,
            re.I,
        )
        if desc:
            cleaned = _strip_html(desc.group(1))
            if len(cleaned) >= 16:
                return cleaned[:260]
        body_m = re.search(r'<div[^>]+id=["\']article["\'][^>]*>(.*?)</div>', html, re.I | re.S)
        if body_m:
            cleaned = _strip_html(body_m.group(1))
            if len(cleaned) >= 16:
                return cleaned[:260]
        return ""
    except Exception:
        return ""


def _search_foodmate_cases(
    client: httpx.Client,
    sanitized_info: dict,
    allowed_domains: list[str],
) -> tuple[list[dict], list[str]]:
    """Query open, zero-CAPTCHA Foodmate regulatory/inspection/seasoning bulletin pages."""
    if not is_allowed_web_domain("https://news.foodmate.net/", allowed_domains):
        return [], []
    foods = list(sanitized_info.get("foods") or [])
    metrics = list(sanitized_info.get("metrics") or [])
    columns = [
        ("https://news.foodmate.net/industry_7.html", "食品伙伴网·调味品行业资讯"),
        ("https://news.foodmate.net/guonei/", "食品伙伴网·国内监管与抽检动态"),
        ("https://news.foodmate.net/yujing/", "食品伙伴网·国际预警与通报"),
    ]
    candidates: list[tuple[int, dict]] = []
    seen_urls: set[str] = set()
    blocked_reasons: list[str] = []

    for col_url, col_label in columns:
        if "国内" in sanitized_info["sanitized_query"] and "/yujing/" in col_url:
            continue
        try:
            resp, err = _safe_get(client, col_url, allowed_domains)
            if err:
                blocked_reasons.append(f"news.foodmate.net：{err}")
                continue
            if resp is None:
                continue
            html = _decode_html_bytes(resp)
            block_reason = _detect_block_reason(resp.status_code, html)
            if block_reason:
                blocked_reasons.append(f"news.foodmate.net：{block_reason}")
                break
            if resp.status_code != 200:
                blocked_reasons.append(f"news.foodmate.net：HTTP {resp.status_code}")
                continue
            matches = re.findall(
                r'<a[^>]+href=["\']([^"\']*/20\d{2}/\d{2}/\d+\.html)["\'][^>]*>(.*?)</a>',
                html,
                re.I | re.S,
            )
            for href, raw_title in matches:
                abs_url = urljoin(col_url, href)
                if not is_allowed_web_domain(abs_url, allowed_domains) or abs_url in seen_urls:
                    continue
                title = _strip_html(raw_title)
                if len(title) < 8:
                    continue
                has_case = bool(_CASE_HEADLINE_RE.search(title))
                subj_ok, subj_score = _case_subject_match_score(title, foods)
                metric_hits = sum(1 for m in metrics if m and m in title)
                if not has_case or not subj_ok:
                    continue
                seen_urls.add(abs_url)
                score = subj_score + metric_hits * 20 + 20 + (8 if "industry_7" in col_url else 4)
                candidates.append((score, {
                    "title": title[:160],
                    "url": abs_url,
                    "domain": (urlsplit(abs_url).hostname or "news.foodmate.net").lower(),
                    "snippet": f"{col_label}公开通报：{title[:140]}",
                    "_col_label": col_label,
                }))
        except httpx.TimeoutException:
            blocked_reasons.append("news.foodmate.net：请求超时")
        except httpx.RequestError:
            blocked_reasons.append("news.foodmate.net：网络连接受限")

    candidates.sort(key=lambda pair: (-pair[0], pair[1]["url"]))
    picked = []
    for _, item in candidates[:3]:
        detail = _fetch_article_meta_snippet(client, item["url"], allowed_domains)
        picked.append({
            "title": item["title"],
            "url": item["url"],
            "domain": item["domain"],
            "snippet": detail or item["snippet"],
        })
    return picked, blocked_reasons


def _split_anchor_title_excerpt(raw_html: str) -> tuple[str, str]:
    """Split an anchor's inner HTML into a clean short title and distinct excerpt."""
    cleaned = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw_html, flags=re.I | re.S)
    # Preserve structural boundaries between heading/paragraph/div blocks before stripping tags.
    marked = re.sub(
        r"</?(?:h[1-6]|p|div|li|br|dt|dd|section|article|header|footer)\b[^>]*>",
        "\n",
        cleaned,
        flags=re.I,
    )
    marked = re.sub(r"<[^>]+>", " ", marked)
    marked = unescape(marked)
    segments: list[str] = []
    for line in marked.splitlines():
        for part in re.split(r"[ \t\u3000]{2,}", line):
            seg = re.sub(r"\s+", " ", part).strip()
            if not seg:
                continue
            # Drop standalone date stamps or "查看详情" chrome inside card anchors.
            if re.fullmatch(r"\d{4}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?", seg) or seg in {"查看详情", "详情", "更多"}:
                continue
            segments.append(seg)
    if not segments:
        return "", ""
    title = segments[0][:120]
    rest = [seg for seg in segments[1:] if seg != title and not title.startswith(seg)]
    excerpt = " ".join(rest).strip()[:220]
    return title, excerpt


def _search_cfsn_cases(
    client: httpx.Client,
    sanitized_info: dict,
    allowed_domains: list[str],
) -> tuple[list[dict], list[str]]:
    """Query open, zero-CAPTCHA China Food Safety News enforcement & case columns."""
    if not is_allowed_web_domain("https://www.cfsn.cn/", allowed_domains):
        return [], []
    foods = list(sanitized_info.get("foods") or [])
    metrics = list(sanitized_info.get("metrics") or [])
    columns = [
        ("https://www.cfsn.cn/news/2430.html", "中国食品安全网·投诉曝光与案例透视"),
        ("https://www.cfsn.cn/news/2037.html", "中国食品安全网·食安特报"),
    ]
    candidates: list[tuple[int, dict]] = []
    seen_urls: set[str] = set()
    blocked_reasons: list[str] = []

    for col_url, col_label in columns:
        try:
            resp, err = _safe_get(client, col_url, allowed_domains)
            if err:
                blocked_reasons.append(f"cfsn.cn：{err}")
                continue
            if resp is None:
                continue
            html = _decode_html_bytes(resp)
            block_reason = _detect_block_reason(resp.status_code, html)
            if block_reason:
                blocked_reasons.append(f"cfsn.cn：{block_reason}")
                break
            if resp.status_code != 200:
                blocked_reasons.append(f"cfsn.cn：HTTP {resp.status_code}")
                continue
            matches = re.findall(
                r'<a[^>]+href=["\']([^"\']*/news/detail/\d+/\d+\.html)["\'][^>]*>(.*?)</a>',
                html,
                re.I | re.S,
            )
            for href, raw_text in matches:
                abs_url = urljoin(col_url, href)
                if not is_allowed_web_domain(abs_url, allowed_domains) or abs_url in seen_urls:
                    continue
                title, excerpt = _split_anchor_title_excerpt(raw_text)
                full_text = f"{title} {excerpt}".strip()
                if len(title) < 8:
                    continue
                has_case = bool(_CASE_HEADLINE_RE.search(full_text))
                subj_ok, subj_score = _case_subject_match_score(full_text, foods)
                metric_hits = sum(1 for m in metrics if m and m in full_text)
                if not has_case or not subj_ok:
                    continue
                seen_urls.add(abs_url)
                score = subj_score + metric_hits * 20 + 22 + (6 if "2430" in col_url else 2)
                candidates.append((score, {
                    "title": title,
                    "url": abs_url,
                    "domain": "www.cfsn.cn",
                    "snippet": excerpt or f"{col_label}公开报道",
                }))
        except httpx.TimeoutException:
            blocked_reasons.append("cfsn.cn：请求超时")
        except httpx.RequestError:
            blocked_reasons.append("cfsn.cn：网络连接受限")

    candidates.sort(key=lambda pair: (-pair[0], pair[1]["url"]))
    return [item for _, item in candidates[:3]], blocked_reasons


def summarize_web_sources_meta(sources: list[dict]) -> dict:
    """Extract factual time span and record type across retrieved external sources."""
    dates: list[str] = []
    choujian_cnt = 0
    enforcement_cnt = 0
    for item in (sources or []):
        title = str(item.get("title") or "")
        snippet = str(item.get("snippet") or "")
        domain = str(item.get("domain") or "").lower()
        combined = f"{title} {snippet}"
        for d in re.findall(r"(20\d{2}-\d{2}-\d{2})", combined):
            if d not in dates:
                dates.append(d)
        if domain == "db.foodmate.net" or ("抽检不合格" in combined and "行政处罚决定书" not in combined):
            choujian_cnt += 1
        else:
            enforcement_cnt += 1

    period_hint = ""
    if dates:
        dates.sort()
        d_min, d_max = dates[0], dates[-1]
        y1, m1 = int(d_min[:4]), int(d_min[5:7])
        y2, m2 = int(d_max[:4]), int(d_max[5:7])
        if (y1, m1) == (y2, m2):
            period_hint = f"{y1}年{m1}月"
        elif y1 == y2:
            period_hint = f"{y1}年{m1}月～{m2}月"
        else:
            period_hint = f"{y1}年{m1}月～{y2}年{m2}月"

    if choujian_cnt and not enforcement_cnt:
        record_kind = "市场监管部门抽检不合格通报"
    elif choujian_cnt and enforcement_cnt:
        record_kind = "公开抽检不合格与监管执法通报"
    else:
        record_kind = "公开监管与执法通报"

    return {
        "count": len(sources or []),
        "period_hint": period_hint,
        "record_kind": record_kind,
        "is_inspection_only": bool(choujian_cnt and not enforcement_cnt),
    }


def _summarize_web_results_with_model(
    sanitized_query: str,
    sources: list[dict],
    model_cfg: tuple,
    *,
    case_mode: bool = False,
) -> str | None:
    key, base_url, model = model_cfg
    if not key or not sources:
        return None
    meta = summarize_web_sources_meta(sources)
    prompt_sources = [
        {
            "index": idx,
            "title": item["title"],
            "domain": item["domain"],
            "url": item["url"],
            "snippet": item["snippet"],
        }
        for idx, item in enumerate(sources, 1)
    ]
    if case_mode:
        system_prompt = (
            "你是食品安全外部公开通报与抽检记录整理助手。请严格遵守以下规则：\n"
            "1. 页面下方来源区仅展示精简标题与外链（不展开长摘录），因此请你把关键干货清晰地整理在正文中：\n"
            "   - 第一句用一句话交代检出条数、时间范围与记录性质（如“检出 3 条 2025 年 8～9 月市场监管部门酱油抽检不合格通报，均已启动核查处置：”）；\n"
            "   - 接着用无序列表，每条占 1 行，写清：地区与日期、涉事产品与标称企业、核心不合格项及实测值/标准限值（直接提取摘录中的准确数值与单位，简洁明了）；\n"
            "   - 末尾用 1 句说明：若均属抽检不合格通报而非最终行政处罚决定书，提示如需核查行政处罚文书可前往国家企业信用信息公示系统或省级市场监管局官网。\n"
            "2. 严禁编造摘录中未出现的企业名、批次、罚款金额、限值或 URL；严禁使用 [1]、[2] 方括号编号；不要重复卡片顶部已有的免责横幅套话。\n"
            "3. 整体紧凑清晰（180～340 字），让读者一眼看清每条案例的核心事实。"
        )
    else:
        system_prompt = (
            "你是食品安全外部公开标准目录整理助手。请严格遵守以下规则：\n"
            "1. 页面下方来源区仅展示精简标题与外链，请在正文中清晰列出已查到的标准编号、版本名称、发布/实施日期与现行状态等关键要点（2～4 条，140～280 字）；若目录页无具体限量数值表，末尾一句提醒核对官方原文即可。\n"
            "2. 严禁编造未出现的限量数值或 URL，严禁使用 [1]、[2] 方括号编号，不要重复卡片顶部已有的免责横幅套话。"
        )
    user_payload = (
        f"脱敏检索词：{sanitized_query}\n"
        f"记录概况：共 {meta['count']} 条，时间范围：{meta['period_hint'] or '见摘录'}，性质：{meta['record_kind']}\n"
        f"白名单公开网页摘录：\n"
        + "\n".join(
            f"- 外部来源{chr(64 + s['index'])}（{s['domain']}）：{s['title']}\n  摘要：{s['snippet']}\n  链接：{s['url']}"
            for s in prompt_sources
        )
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ],
        "max_tokens": 520,
    }
    try:
        host = (urlsplit(base_url).hostname or "").lower()
        if host == "api.deepseek.com":
            payload["thinking"] = {"type": "disabled"}
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
            resp.raise_for_status()
            text = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
            if text:
                # Strip accidental [1]-style bracket citations to guarantee physical separation
                text = re.sub(r"\[([1-9][0-9]{0,2})\]", "", text)
                return text
    except Exception:
        log.warning("Web fallback model summarization failed; using deterministic snippet summary", exc_info=True)
    return None


def _build_deterministic_summary(sanitized_query: str, sources: list[dict], *, case_mode: bool = False) -> str:
    meta = summarize_web_sources_meta(sources)
    if case_mode:
        period = f"{meta['period_hint']}的" if meta["period_hint"] else ""
        lines = [f"检出 {meta['count']} 条{period}{meta['record_kind']}（围绕「{sanitized_query}」）："]
        for idx, item in enumerate(sources[:5], 1):
            tag = chr(64 + idx)
            snippet = (item.get("snippet") or "").strip()
            lines.append(f"- **外部参考{tag}**：{item['title']}" + (f" — {snippet}" if snippet else ""))
        tail = (
            "以上为抽检不合格通报而非最终行政处罚决定书；如需核查行政处罚文书，可前往国家企业信用信息公示系统或对应省级市场监管局官网。"
            if meta["is_inspection_only"]
            else "如需核查具体行政处罚文书，可前往国家企业信用信息公示系统或省级市场监管局官网。"
        )
        lines.append(tail)
        return "\n".join(lines)
    lines = [f"围绕「{sanitized_query}」，从白名单公开目录检出 {meta['count']} 条相关记录："]
    for idx, item in enumerate(sources[:5], 1):
        tag = chr(64 + idx)
        snippet = (item.get("snippet") or "").strip()
        lines.append(f"- **外部参考{tag}**：{item['title']}" + (f" — {snippet}" if snippet else ""))
    lines.append("如需引用正式限量条款，请核对官方标准文本并联系资料维护员补录进本地知识库。")
    return "\n".join(lines)


def run_web_fallback(
    question: str,
    *,
    context_state: dict | None = None,
    allowed_domains: list[str] | None = None,
    model_cfg: tuple | None = None,
    force_case_mode: bool = False,
) -> dict:
    """Execute sanitized, whitelist-only web lookup with graceful degradation and zero CAPTCHA bypass."""
    domains = list(allowed_domains) if allowed_domains is not None else web_fallback_domains()
    sanitized_info = sanitize_web_query(question, context_state=context_state)
    sanitized_query = sanitized_info["sanitized_query"]
    fetched_at = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    alert = alert_fields(question)
    case_mode = not alert and (bool(force_case_mode) or is_case_lookup_question(question)) and not sanitized_info["standards"]

    # Build targeted search terms: prefer exact standard no first, then food topic, then full sanitized query
    search_terms: list[str] = []
    for std in sanitized_info["standards"]:
        if std not in search_terms:
            search_terms.append(std)
    for food in sanitized_info["foods"]:
        if food not in search_terms:
            search_terms.append(food)
    if alert:
        search_terms = [sanitized_query]
    if not search_terms and sanitized_query:
        search_terms.append(sanitized_query)

    sources: list[dict] = []
    blocked_reasons: list[str] = []

    try:
        with httpx.Client(
            timeout=httpx.Timeout(8.0, connect=4.0),
            follow_redirects=False,
            headers={"User-Agent": _BROWSER_UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        ) as client:
            if case_mode:
                fm_cases, fm_case_blocks = _search_foodmate_cases(client, sanitized_info, domains)
                sources.extend(fm_cases)
                blocked_reasons.extend(fm_case_blocks)

                cfsn_cases, cfsn_blocks = _search_cfsn_cases(client, sanitized_info, domains)
                sources.extend(cfsn_cases)
                blocked_reasons.extend(cfsn_blocks)

                cj_cases, cj_blocks = _search_foodmate_choujian(client, sanitized_info, domains)
                sources.extend(cj_cases)
                blocked_reasons.extend(cj_blocks)
            else:
                fm_items, fm_blocks = _search_foodmate(client, search_terms, domains)
                sources.extend(fm_items)
                blocked_reasons.extend(fm_blocks)

                samr_items, samr_blocks = _search_openstd_samr(client, search_terms, domains)
                sources.extend(samr_items)
                blocked_reasons.extend(samr_blocks)
    except Exception:
        log.warning("Controlled web fallback client error", exc_info=True)
        blocked_reasons.append("外部网络请求异常")

    # Enforce strict whitelist filter (and subject relevance in case mode) on every returned source URL
    safe_sources = []
    seen_urls = set()
    for item in sources:
        url = (item.get("url") or "").strip()
        if not is_allowed_web_domain(url, domains) or url in seen_urls:
            continue
        title = (item.get("title") or "").strip()[:180]
        snippet = (item.get("snippet") or "").strip()[:380]
        source_text = f"{title} {snippet}"
        if case_mode and not case_matches(sanitized_query, source_text):
            continue
        if alert and (not any(food in source_text for food in sanitized_info["foods"])
                      or (sanitized_info["metrics"] and not any(
                          metric.split("及其")[0] in source_text for metric in sanitized_info["metrics"]))):
            continue
        if case_mode and not _case_subject_match_score(f"{title} {snippet}", sanitized_info.get("foods"))[0]:
            continue
        seen_urls.add(url)
        safe_sources.append({
            "title": title,
            "url": url,
            "domain": (urlsplit(url).hostname or item.get("domain") or "").lower(),
            "snippet": snippet,
        })
    safe_sources = safe_sources[:5]

    if safe_sources:
        summary = None
        if model_cfg:
            summary = _summarize_web_results_with_model(
                sanitized_query, safe_sources, model_cfg, case_mode=case_mode
            )
        if not summary:
            summary = _build_deterministic_summary(sanitized_query, safe_sources, case_mode=case_mode)
        return {
            "status": "ok",
            "mode": "case" if case_mode else "standard",
            "disclaimer": WEB_FALLBACK_DISCLAIMER,
            "sanitized_query": sanitized_query,
            "stripped_categories": sanitized_info["stripped_categories"],
            "allowed_domains": domains,
            "summary": public_answer(summary, 0),
            "sources": safe_sources,
            "sources_meta": summarize_web_sources_meta(safe_sources),
            "blocked_reasons": list(dict.fromkeys(blocked_reasons)),
            "fetched_at": fetched_at,
        }

    unique_blocks = list(dict.fromkeys(blocked_reasons))
    reason_text = "；".join(unique_blocks) if unique_blocks else "白名单公开栏目暂未检出直接匹配的公开条目"
    if case_mode:
        specific_foods = _specific_case_foods(sanitized_info.get("foods"))
        subject_label = "、".join(specific_foods) if specific_foods else sanitized_query
        if unique_blocks:
            lead = f"白名单公开通报与抽检通道暂未检出与「{subject_label}」直接相关的记录（{reason_text}）。"
        else:
            lead = f"白名单公开通报与抽检通道近期暂未检出与「{subject_label}」直接相关的不合格或处罚案例。"
        degraded_summary = (
            f"{lead}\n"
            "如需按企业、地区或决定书文号精确核查，建议直接前往国家企业信用信息公示系统、"
            "国家市场监管总局「食品安全抽检公布结果查询系统」（spcjsac.gsxt.gov.cn）或各省级市场监管局官网查询；"
            "本需求已同步记入后台「待补书单」。"
        )
    else:
        degraded_summary = (
            f"外部白名单站点暂不可访问或未返回公开可解析结果（{reason_text}）。\n"
            f"本次仅使用了脱敏检索词「{sanitized_query}」，且系统已自动将该知识缺口登记至后台「待补书单」，"
            "建议联系资料维护员核对官方原文后补录进本地知识库。"
        )
    return {
        "status": "degraded",
        "mode": "case" if case_mode else "standard",
        "disclaimer": WEB_FALLBACK_DISCLAIMER,
        "sanitized_query": sanitized_query,
        "stripped_categories": sanitized_info["stripped_categories"],
        "allowed_domains": domains,
        "summary": degraded_summary,
        "sources": [],
        "blocked_reasons": list(dict.fromkeys(blocked_reasons)),
        "fetched_at": fetched_at,
    }
