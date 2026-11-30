"""理解链路：Query 改写 → 意图识别（L1 向量分类 → L2 大模型）→ 槽位提取（PRD 五（三）1、2、5）。"""
import json
import math
import re
from datetime import date, timedelta

from .. import bailian, config
from . import demo_data as D
from . import llm
from .memory import PROFILE, history_text
from .taxonomy import AGENTS, INTENTS, OTHER_AGENTS, taxonomy_text

# ---------------------------------------------------------------- 改写

REWRITE_SYSTEM = """# Role
你是国际站生意助手的 Query 改写模块。只负责把卖家的问题改写为完整、独立、可执行的表述，不回答问题。

# Core Rules（严格执行）
1. 指代消解：「这个 / 它 / 第二个 / 那个买家」必须替换为 history 中的具体对象；无法唯一确定时保留原词，并在 ambiguous 中标出，不猜测。
2. 上下文继承：本轮未提到的时间、商品、市场、计划等条件沿用上一轮；本轮明确提到的条件覆盖上一轮。
3. 多诉求：按出现顺序拆分为多条 sub_queries；同一任务的内部步骤不拆（例：「上周询盘多少，比前一周涨了吗」「哪些计划点击高但商机少，帮我诊断一下」都是一个诉求）。只有一个诉求时 sub_queries 只放一条。
4. 时间：相对时间按 current_date 转为绝对日期区间；「上周」指上一个自然周（周一至周日）。
5. 不改变原意：动作词（暂停、启用、发送、调预算、查询、诊断）原样保留，不能把操作改写成查询；不增加卖家没有提出的要求，不删除否定词与限定条件。与上文无关的新问题原样保留。
6. 「我的主营类目」「我的目标市场」用 long_term_profile 补全。
7. 「花费最多的那个」「预算最高的计划」这类要按数据挑选的对象，保留原描述，不要自己挑出具体对象（由工具查询后确定）；只有「这个 / 它 / 第二个」这类指向上文明确对象的指代才替换。

# Output Format（只输出 JSON）
{"rewritten_query": "", "sub_queries": [], "time_range": {"start": "", "end": ""}, "ambiguous": []}"""


# 明确的多诉求连接词：只有出现这些词才接受拆分，防止把「查数 + 比较」这类同一任务拆开
_MULTI = re.compile(r"然后|顺便|另外|还有|同时|并且|接着|再(帮|给|把|看|查|生成|写)|[；;]")


def rewrite(q: str, s: dict) -> dict:
    # 第一轮没有上下文：只有要补全档案或拆分多诉求时才改写。相对时间留给槽位提取处理，
    # 避免把短问题改写成带日期的长句，拉低意图识别 L1 的相似度
    if not s["turns"] and not re.search(r"我的(主营|目标)", q) and not _MULTI.search(q):
        return {"rewritten_query": q, "sub_queries": [q], "skipped": "第一轮、无指代与多诉求，跳过改写（相对时间由槽位提取处理）"}
    if llm.mock():
        return _rewrite_fallback(q, s)
    user = (f"current_date：{date.today().isoformat()}（{'一二三四五六日'[date.today().weekday()]}）\n"
            f"long_term_profile：{json.dumps(PROFILE, ensure_ascii=False)}\n"
            f"entities：{json.dumps(s['entities'], ensure_ascii=False)[:800]}\n"
            f"history：\n{history_text(s)}\n\nraw_query：{q}")
    try:
        out, info = llm.chat_json("fast", REWRITE_SYSTEM, user, max_tokens=400)
    except llm.LLMError as e:
        return _rewrite_fallback(q, s) | {"degraded": str(e)}
    out["rewritten_query"] = out.get("rewritten_query") or q
    out["sub_queries"] = out.get("sub_queries") or [out["rewritten_query"]]
    if len(out["sub_queries"]) > 1 and not _MULTI.search(q):  # 原话里没有多诉求连接词，不拆
        out["sub_queries"] = [out["rewritten_query"]]
    out["model"] = info
    return out


def _rewrite_fallback(q: str, s: dict) -> dict:
    """规则兜底：短追问拼接上一轮问题；「我的主营类目」用档案补全。"""
    r = q.replace("我的主营类目", "太阳能灯").replace("我的目标市场", "、".join(PROFILE["target_markets"]))
    if s["turns"] and len(q) <= 14 and re.search(r"^(那|再|换成|改成|第[一二三四五\d]个)|呢[？?]?$", q):
        r = f"{s['turns'][-1]['q']}（追问：{q}）"
    parts = [p for p in re.split(r"[，,；;]\s*(?:然后|再|顺便|另外)", r) if p.strip()]
    return {"rewritten_query": r, "sub_queries": parts or [r], "fallback": True}


# ---------------------------------------------------------------- 意图识别

_EX_CACHE: dict[str, list[list[float]]] = {}


def _cos(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _examples() -> dict[str, list[list[float]]]:
    if not _EX_CACHE:
        codes, texts = [], []
        for code, it in INTENTS.items():
            for ex in it["examples"]:
                codes.append(code)
                texts.append(ex)
        vecs = bailian.embed(texts)
        for c, v in zip(codes, vecs):
            _EX_CACHE.setdefault(c, []).append(v)
    return _EX_CACHE


def l1(q: str, agent: str | None) -> dict:
    """L1：问题向量与每个二级意图示例问法的最高相似度。演示版用它代替 PRD 中的 BERT 分类模型。"""
    qv = bailian.embed([q])[0]
    scores = sorted(((max(_cos(qv, v) for v in vs), c) for c, vs in _examples().items()), reverse=True)
    pool = [x for x in scores if not agent or INTENTS[x[1]]["agent"] == agent]
    top = [{"code": c, "name": INTENTS[c]["name"], "score": round(s, 3)} for s, c in pool[:3]]
    best, second = pool[0], pool[1]
    accepted = best[0] >= config.INTENT_L1_SCORE and best[0] - second[0] >= config.INTENT_L1_GAP
    out = {"top3": top, "accepted": accepted, "threshold": [config.INTENT_L1_SCORE, config.INTENT_L1_GAP]}
    if agent and INTENTS[scores[0][1]]["agent"] != agent and scores[0][0] >= config.INTENT_L1_SCORE \
            and scores[0][0] - best[0] >= 0.08:
        out["switch_agent"] = INTENTS[scores[0][1]]["agent"]
        out["switch_code"] = scores[0][1]
    return out


L2_SYSTEM = """# Role
你是国际站生意助手的意图识别模块，只输出意图判断，不回答问题。

# Intent Taxonomy
{taxonomy}

## 特殊类别
- OTHER:<agent_key>：属于同事负责的 Agent（visual / decoration / logistics / risk）
- CHITCHAT：问候、感谢、问助手能做什么等闲聊
- OUT_OF_SCOPE：与国际站生意经营无关

# Core Rules（严格执行）
1. 按卖家要交付的结果判断意图，不按出现的关键词判断。例：「周报里推广数据为什么下降」是诊断，不是生成周报。
2. 只要数据、不要分析 → 查询类意图；要原因或建议 → 诊断类意图；要求执行变更 → 操作类意图。
   例：「查一下上周询盘」「上周询盘多少」只要数字 → S02；「列出没回复的询盘 / 买家」要明细 → C02；明确说「复盘」「总结」才是 S05 / C06。
3. current_agent 不为空时，只在该 Agent 的二级意图中选择；明显属于其他 Agent 时在 switch_agent 填写该 Agent 的 key。
4. confidence 表示你对 l2 的把握（0–1），second_l2 为第二可能的意图；两者差距小时如实给出接近的分数。
5. bert_top3 是向量分类给出的候选，仅供参考。

# Output Format（只输出 JSON）
{{"l2": "", "confidence": 0.00, "second_l2": "", "second_confidence": 0.00, "switch_agent": null}}"""


def l2(q: str, agent: str | None, top3: list) -> dict:
    if llm.mock():
        return _l2_rules(q, agent)
    system = L2_SYSTEM.format(taxonomy=taxonomy_text(agent) if agent else taxonomy_text())
    user = f"current_agent：{agent or '（未选择）'}\nbert_top3：{json.dumps(top3, ensure_ascii=False)}\nrewritten_query：{q}"
    try:
        out, info = llm.chat_json("fast", system, user, max_tokens=200)
    except llm.LLMError as e:
        return _l2_rules(q, agent) | {"degraded": str(e)}
    for k in ("l2", "second_l2"):  # 模型偶尔会带上意图名称，如「S02 店铺数据查询」，只保留编号
        v = str(out.get(k) or "").strip()
        m = re.match(r"([A-Z]\d{2})\b", v)
        out[k] = m.group(1) if m and m.group(1) in INTENTS else v
    out["model"] = info
    return out


_CHAT = re.compile(r"^(你好|您好|hi|hello|在吗|嗨|谢谢|多谢|thanks|thank you|好的|ok)[!！。.~]*$|你是谁|你叫什么", re.I)


def _l2_rules(q: str, agent: str | None) -> dict:
    """模拟 / 降级：关键词打分。"""
    if _CHAT.search(q.strip()):
        return {"l2": "CHITCHAT", "confidence": 0.95, "rules": True}
    ql = q.lower()
    for k, v in OTHER_AGENTS.items():
        if any(w.lower() in ql for w in v["keywords"]):
            return {"l2": f"OTHER:{k}", "confidence": 0.9, "rules": True}
    scored = []
    for code, it in INTENTS.items():
        if agent and it["agent"] != agent:
            continue
        hits = sum(len(w) for w in it["keywords"] if w.lower() in ql)
        if hits:
            scored.append((hits, code))
    scored.sort(reverse=True)
    if not scored and agent:
        g = _l2_rules(q, None)
        if g["l2"] in INTENTS:
            return g | {"switch_agent": INTENTS[g["l2"]]["agent"]}
    if not scored:
        return {"l2": "OUT_OF_SCOPE", "confidence": 0.6, "rules": True}
    best = scored[0]
    second = scored[1] if len(scored) > 1 else (0, "")
    conf = 0.9 if best[0] >= second[0] * 1.5 else 0.8
    return {"l2": best[1], "confidence": conf, "second_l2": second[1], "second_confidence": 0.75 if second[1] else 0, "rules": True}


# 写操作动作词。问题里有这些词、L1 却判成只读意图时不直接采用，交给 L2 复核（误把操作当查询，卖家会以为已经执行了）
_WRITE_VERB = re.compile(r"暂停|停掉|停了|停一下|关掉|启用|开启|恢复投放|改成|调到|调成|调高|调低|发给|发送|保存成草稿|存成草稿")
WRITE_CODES = {"A03", "C04", "P04"}


def recognize(q: str, agent: str | None) -> dict:
    """返回 {layer, code, special, confidence, clarify, top3, ...}"""
    r1 = l1(q, agent)
    if r1["accepted"] and _WRITE_VERB.search(q) and r1["top3"][0]["code"] not in WRITE_CODES:
        r1["accepted"] = False
        r1["write_check"] = "问题里有操作动作词，但 L1 判成了只读意图，交给 L2 复核"
    if r1.get("switch_agent"):  # 已选 Agent，但问题明显属于另一个 Agent：提示切换
        return {"layer": "L1 向量分类", "code": r1["switch_code"], "confidence": 1.0, "l1": r1, "switch_agent": r1["switch_agent"]}
    if r1["accepted"]:
        c = r1["top3"][0]
        return {"layer": "L1 向量分类", "code": c["code"], "confidence": c["score"], "l1": r1, "switch_agent": r1.get("switch_agent")}
    r2 = l2(q, agent, r1["top3"])
    code = r2.get("l2") or "OUT_OF_SCOPE"
    conf = float(r2.get("confidence") or 0)
    gap = conf - float(r2.get("second_confidence") or 0)
    out = {"layer": "L2 大模型" if not r2.get("rules") else "L2 规则兜底", "l1": r1, "l2": r2, "confidence": conf,
           "switch_agent": r2.get("switch_agent")}
    if code in INTENTS:
        out["code"] = code
        if conf < config.INTENT_L2_SCORE or gap < config.INTENT_L2_GAP:
            cands = [code] + [c for c in (r2.get("second_l2"), *[t["code"] for t in r1["top3"]]) if c in INTENTS and c != code]
            out["clarify"] = list(dict.fromkeys(cands))[:3]
    else:
        out["special"] = code
    return out


# ---------------------------------------------------------------- 槽位

# 二级意图 → 槽位定义 {槽位: (说明, 必填, 默认值)}
SLOTS = {
    "M02": {"keyword": ("RFQ 检索关键词，英文优先", False, "solar light")},
    "M04": {"category": ("类目", False, "户外照明")},
    "M05": {"category": ("品类", False, "太阳能灯（主营类目）")},
    "S02": {"weeks": ("统计最近几周，整数 1–8；「上周」及「比前一周」为 2", False, 2),
            "by_country": ("是否需要国家分布，true/false", False, False)},
    "S03": {"sort_by": ("排序指标：曝光 / 点击 / 询盘", False, "询盘"), "top_n": ("前几名，整数", False, 3)},
    "S04": {"report_type": ("日报 / 周报 / 月报", True, None),
            "schedule": ("定时推送时间，如「每周一 8:00」；卖家没要求定时则为空", False, "")},
    "P02": {"product": ("商品名称或 SKU", True, None)},
    "P03": {"product": ("商品名称或 SKU", True, None)},
    "C02": {"days": ("近几天，整数", False, 7), "reply_status": ("未回复 / 已读未回 / 已回复，可空", False, ""),
            "value_level": ("高 / 中 / 低，可空", False, ""), "country": ("国家中文名，可空", False, "")},
    "C04": {"buyer": ("买家名字或 ID", True, None), "content": ("要发送的消息原文", True, None)},
    "C07": {"days": ("近几天，整数", False, 7), "value_level": ("高 / 中 / 低，可空", False, "")},
    "A02": {"campaign": ("计划名称或 ID，可空表示全部", False, "")},
    "A03": {"campaign": ("计划名称或 ID；「预算最高的」等描述填 need_lookup:描述", True, None),
            "action": ("暂停 / 启用 / 调预算", True, None), "daily_budget": ("新日预算（元），调预算时必填", False, None)},
    "A07": {"days": ("诊断最近几天，默认 14", False, 14)},
}

SLOT_SYSTEM = """# Role
你是国际站生意助手的槽位提取模块。根据二级意图的槽位定义，从卖家问题与记忆中提取参数。

# Core Rules（严格执行）
1. 优先级：本轮明确表达 > 短期记忆继承 > 长期记忆 > 默认值。
2. 商品、买家、计划等对象有多个候选时，不猜测，在 candidates 中列出供卖家选择。
3. 「预算最高的」「询盘最多的」等描述性对象，填写 need_lookup:原描述，由工具先查询再确定。
4. 取值超出范围时放入 invalid 并说明原因，不自行修正。
5. 卖家没有提到、记忆里也没有的必填槽位放入 missing_required，不要编造。

# Output Format（只输出 JSON）
{"slots": {}, "source": {}, "missing_required": [], "candidates": {}, "invalid": []}"""


def extract_slots(code: str, q: str, s: dict) -> dict:
    schema = SLOTS.get(code)
    if not schema:
        return {"slots": {}, "missing_required": [], "skipped": "该意图无需槽位"}
    if llm.mock():
        out = _slots_rules(code, q, s)
    else:
        user = (f"l2_intent：{code} {INTENTS[code]['name']}\n"
                f"slot_schema：{json.dumps({k: {'说明': v[0], '必填': v[1]} for k, v in schema.items()}, ensure_ascii=False)}\n"
                f"short_term_slots：{json.dumps(s['slots'], ensure_ascii=False)}\n"
                f"mentioned_entities：{json.dumps(s['entities'], ensure_ascii=False)[:1500]}\n"
                f"long_term_profile：{json.dumps(PROFILE, ensure_ascii=False)}\n"
                f"rewritten_query：{q}")
        try:
            out, info = llm.chat_json("fast", SLOT_SYSTEM, user, max_tokens=600)
            out["model"] = info
        except llm.LLMError as e:
            out = _slots_rules(code, q, s) | {"degraded": str(e)}
    slots = {k: v for k, v in (out.get("slots") or {}).items() if k in schema and v not in (None, "", [])}
    for k, v in list(slots.items()):
        if isinstance(v, dict) and "need_lookup" in v:
            slots[k] = f"need_lookup:{v['need_lookup']}"
    for k, (_, req, default) in schema.items():
        if k not in slots and not req and default is not None:
            slots[k] = default
    if code == "S02" and re.search(r"比|环比|涨|降|变化|对比", q):  # 要比较就至少取 2 周（PRD 五（三）5 槽位校验）
        try:
            slots["weeks"] = max(2, int(slots.get("weeks") or 2))
        except (TypeError, ValueError):
            slots["weeks"] = 2
    missing = [k for k, (_, req, _) in schema.items() if req and k not in slots]
    if code == "A03" and str(slots.get("action", "")).startswith("调") and not slots.get("daily_budget"):
        missing.append("daily_budget")
    out["slots"], out["missing_required"] = slots, missing
    out["labels"] = {k: re.split(r"[，；（(]", v[0])[0].strip() for k, v in schema.items()}
    return out


def _slots_rules(code: str, q: str, s: dict) -> dict:
    slots = {}
    ents = s["entities"]
    sku = re.search(r"\b([A-Z]{2}-\d{4})\b", q.upper())
    if code in ("P02", "P03"):
        if sku:
            slots["product"] = sku.group(1)
        else:
            for _, cn, *_ in D.PRODUCTS:
                if cn[-3:] in q or cn in q:
                    slots["product"] = cn
            for k in D.CATEGORY_ATTRS:
                if k in q:
                    slots["product"] = k
            for alias in ("草坪灯", "庭院灯", "壁灯", "路灯", "串灯", "露营灯", "投光灯"):
                if "product" not in slots and alias in q:
                    slots["product"] = alias
    if code == "S02":
        m = re.search(r"(\d+|[一二三四五六七八])\s*周", q)
        if m:
            slots["weeks"] = int(m.group(1)) if m.group(1).isdigit() else "一二三四五六七八".index(m.group(1)) + 1
        if re.search(r"比|环比|涨|降|变化", q):
            slots["weeks"] = max(2, slots.get("weeks", 2))
        slots["by_country"] = "国家" in q or "地区" in q
    if code == "S04":
        for t in ("日报", "周报", "月报"):
            if t in q:
                slots["report_type"] = t
        m = re.search(r"每(天|日|周[一二三四五六日天]|月\d+号)[^，,。]*?(\d{1,2})\s*[点:：]", q)
        if m:
            slots["schedule"] = f"每{m.group(1)} {int(m.group(2)):02d}:00"
    if code in ("C02", "C07"):
        m = re.search(r"(\d+)\s*天", q)
        if m:
            slots["days"] = int(m.group(1))
        for v in ("高", "中", "低"):
            if f"{v}价值" in q:
                slots["value_level"] = v
        for st in ("已读未回", "未回复", "已回复"):
            if st in q:
                slots.setdefault("reply_status", st)
        for c in D.COUNTRIES + ["意大利", "法国"]:
            if c in q:
                slots["country"] = c
    if code == "C04":
        for b in D.BUYERS:
            if b[1].split()[0] in q or b[0] in q:
                slots["buyer"] = b[1]
        if "buyer" not in slots and ents.get("buyers") and re.search(r"他|她|这个买家|那个买家", q):
            slots["buyer"] = ents["buyers"][0]
        scripts = ents.get("scripts") or {}
        if slots.get("buyer") in scripts and re.search(r"话术|刚才|那段|这段", q):
            slots["content"] = scripts[slots["buyer"]]
    if code == "A03":
        if "暂停" in q or "停掉" in q:
            slots["action"] = "暂停"
        elif "启用" in q or "开启" in q or "恢复" in q:
            slots["action"] = "启用"
        if re.search(r"预算.{0,4}(改|调)|改成|调到|调成", q):
            slots["action"] = "调预算"
            m = re.search(r"(\d{2,5})", q)
            if m:
                slots["daily_budget"] = int(m.group(1))
        for c in D.CAMPAIGNS:
            if c[1].lower() in q.lower() or c[0] in q:
                slots["campaign"] = c[1]
        m = re.search(r"(预算最高|花费最多|花得最多|商机最少|点击最多)的", q)
        if "campaign" not in slots and m:
            slots["campaign"] = f"need_lookup:{m.group(1)}"
        if "campaign" not in slots and "露营" in q:
            slots["campaign"] = "Camping Lantern-全站推"
    if code == "A02":
        for c in D.CAMPAIGNS:
            if c[1].lower() in q.lower():
                slots["campaign"] = c[1]
    if code == "M02":
        if re.search(r"太阳能灯|solar", q, re.I):
            slots["keyword"] = "solar"
        if "路灯" in q:
            slots["keyword"] = "street light"
    return {"slots": slots, "rules": True}


def time_range(days: int) -> str:
    end = date.today() - timedelta(days=1)
    return f"{D.fmt(end - timedelta(days=days - 1))}–{D.fmt(end)}"


def agent_of(code: str) -> str:
    return INTENTS[code]["agent"]


def agent_names() -> dict:
    return {k: v["name"] for k, v in AGENTS.items()}
