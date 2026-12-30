"""Scope a linked alert to one sample, including prompts saved by older clients."""
import re


def alert_fields(question):
    fields = {}
    for match in re.finditer(
        r"(?:^|[\n；;])[ \t>*•-]*(涉事食品|涉及原料/品类|风险因素|风险线索|涉及地区(?:/产区)?)"
        r"[ \t]*[：:][ \t]*([^\r\n；;]*)", re.sub(
            r"[ \t-]*(?=(?:事件摘要|原文证据摘录|风险因素|风险线索|涉及地区)[：:])", "\n", question),
    ):
        key, value = match.groups()
        fields.setdefault(key, value.strip())
    food = fields.get("涉事食品") or fields.get("涉及原料/品类")
    if not food:
        return None
    return (food.removesuffix("（调味品相关）"), fields.get("风险因素") or fields.get("风险线索", ""),
            fields.get("涉及地区") or fields.get("涉及地区/产区", ""))


def chat_title(question):
    fields = alert_fields(question)
    if not fields:
        return question[:24]
    food, _, region = fields
    return "【预警】" + "·".join(filter(None, (region[:20], food[:32])))


def public_answer(text, count):
    text = re.sub(r"""(?:本轮\s*)?[`'"‘“]*\bevidence\b[`'"’”]*\s*(?:列表)?\s*(?:为?空|缺失|不足|为\s*\[\])""",
                  "本地知识库暂未匹配到相关标准原文", text, flags=re.I | re.ASCII)
    text = re.sub("evidence", "可引用资料", text, flags=re.I)
    def citation(match):
        return "".join(f"[{n}]" for n in re.findall(r"\d+", match[1]) if 1 <= int(n) <= count)
    return re.sub(r"[\[［【]\s*(\d{1,3}(?:\s*[,，、]\s*\d{1,3})*)\s*[\]］】](?!\()", citation, text).strip()


def case_matches(question, text):
    if "国内" in question or "境内" in question:
        if re.search(r"韩国|日本|美国|英国|俄罗斯|欧盟|加拿大|澳大利亚|境外|国外|国际预警|进口|出口|海外|台湾|香港|澳门", text):
            return False
        if not re.search(r"国内|我国|全国|中国|市场监管|市场监督|[省市县区].{0,12}抽检|国家食品安全", text):
            return False
    if "不合格" in question and not re.search(r"不合格|不符合|超标|超限量|超范围", text):
        return False
    return "抽检" not in question or bool(re.search(r"抽检|抽样|监督检验", text))
