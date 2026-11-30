"""执行层：RAG、Tool Use（含写操作确认卡）、Skill。ReAct 见 react.py。

每个执行函数返回 {mode, answer, blocks, sources, options}，并把关键步骤写进 trace。
"""
import json
import re
import time
import uuid
from datetime import date
from pathlib import Path

from .. import config, search
from . import demo_data as D
from . import llm, tools
from .guard import number_check
from .memory import PROFILE
from .taxonomy import INTENTS, SUGGESTED

SKILL_DIR = Path(__file__).parent / "skills"


def table(title: str, rows: list[dict], note: str = "") -> dict:
    rows = rows or []
    cols = list(rows[0].keys()) if rows else []
    return {"type": "table", "title": title, "columns": cols, "rows": [[r.get(c, "") for c in cols] for r in rows], "note": note}


def step(trace: list, node: str, title: str, detail: str = "", t0: float | None = None, **extra) -> None:
    item = {"node": node, "title": title, "detail": detail}
    if t0 is not None:
        item["ms"] = round((time.perf_counter() - t0) * 1000)
    item.update({k: v for k, v in extra.items() if v})
    trace.append(item)


def run_tool(name: str, args: dict, s: dict, role: str, trace: list) -> dict:
    need = tools.check_permission(name, role)
    if need:
        raise PermissionError(need)
    t = time.perf_counter()
    try:
        data = tools.call(name, args, s)
    except tools.ToolError as e:
        step(trace, "tool", f"调用工具 {tools.BIZ_NAME[name]}", f"失败：{e}", t, status="error", tool=name)
        raise
    step(trace, "tool", f"调用工具 {tools.BIZ_NAME[name]}", f"参数 {json.dumps(args, ensure_ascii=False)}", t, tool=name,
         rw=tools.REGISTRY[name][2])
    return data


def generate(system: str, user: str, trace: list, *, node: str = "chat", title: str = "回复生成", max_tokens: int = 1200) -> str | None:
    t = time.perf_counter()
    try:
        text, info = llm.chat(node, [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=max_tokens)
    except llm.LLMError as e:
        step(trace, "generate", title, f"降级：{e}", t, status="degraded")
        return None
    step(trace, "generate", title, f"{info['model']} · {info['tokens']} tokens", t, model=info["model"])
    return text


# =================================================================== RAG

RAG_SYSTEM = """# Role
你是国际站生意助手的回复生成模块，依据检索证据回答卖家问题。

# Core Rules（严格执行）
1. 只依据 evidences 作答；证据没有覆盖的部分明确说「目前的规则资料中没有说明」，不补充推测。
2. 每个事实句末尾标注来源编号 [1][2]，编号对应 evidences 前的序号；只标实际用到的。
3. 证据冲突时采信权威等级高的；同等级采信生效时间新的，并说明「规则已于 xx 更新」。
4. 规则中的数字、期限、条件照原文给出，不改写、不取整，不做计算。
5. 先给结论（1–2 句），再给依据要点（列表），最后给操作建议（可选）。涉及处罚或资质的问题提示以平台最新规则为准。
6. 不要输出来源列表（系统会单独展示），使用 Markdown，与卖家使用同一种语言。"""

NO_EVIDENCE = ("知识库中未找到相关规则，我就不凭常识作答了，以免给出过时或错误的规则。\n\n"
               "- 可以换个说法，或补充商品类目、目标市场后再问一次；\n"
               "- 平台规则以国际站「规则中心」为准；\n- 需要人工协助时，可以联系国际站人工客服。")


def rag(q: str, agent: str, role: str, trace: list) -> dict:
    t = time.perf_counter()
    r = search.search(q, role, agent=agent)
    qa = r.get("qa") or {}
    filtered = len(r["filter"]["filtered_out"])
    step(trace, "rag", "元数据前置过滤", f"按适用 Agent、权限与生效时间过滤掉 {filtered} 份文档，剩余 {r['candidates']} 个块参与检索")
    if qa:
        top = "；".join(f"{c['standard_question']} {c['score']}" for c in qa.get("candidates", [])[:3])
        step(trace, "rag", "FAQ 匹配", f"{qa.get('message', '')}。相似度前 3：{top}")
    if qa.get("decision") == "direct":
        hit = qa["hit"]
        return {"mode": "qa", "answer": hit["answer"],
                "sources": [{"n": 1, "doc_name": hit["doc_name"], "version": hit["version"], "locator": hit["locator"],
                             "kind": "标准问答（已审核）", "score": hit["score"]}]}
    if qa.get("decision") == "choose":
        return {"mode": "choose", "answer": "有几条标准问题都和你的问题很接近，你想问的是哪一个？",
                "options": [{"label": o["standard_question"], "query": o["standard_question"]} for o in qa["options"]]}
    if r.get("rerank_status"):
        step(trace, "rag", "混合召回 → RRF 融合 → 重排",
             f"向量 {config.CHANNEL_K} + 关键词 {config.CHANNEL_K} → 融合 {len(r.get('fused', []))} 条 → 重排"
             f"{'（超时，按融合分排序）' if r['rerank_status'] == 'failed' else ''} → 得分 ≥{config.RERANK_THRESHOLD} 的 {len(r.get('final', []))} 条",
             t)
    suggestions = [{"label": o["standard_question"], "query": o["standard_question"]} for o in qa.get("options", [])] \
        if qa.get("decision") == "suggest" else []
    final = r.get("final", [])
    if not final:
        return {"mode": "empty", "answer": NO_EVIDENCE, "options": suggestions}
    evidence, sources = [], []
    seen_parent = set()
    for ch in final:
        parent = (ch.get("parent") or {}).get("text")
        key = parent or ch["chunk_id"]
        if key in seen_parent:  # 同一父块下的多个子块合并为一条证据
            continue
        seen_parent.add(key)
        n = len(sources) + 1
        evidence.append(f"[{n}] 《{ch['doc_name']}》v{ch['version']}（{ch['locator']}）\n{parent or ch['text']}")
        sources.append({"n": n, "doc_name": ch["doc_name"], "version": ch["version"], "locator": ch["locator"],
                        "kind": "规则条款（已回填父块）" if parent else "文档片段", "score": ch.get("score")})
    text = generate(RAG_SYSTEM, f"今天是 {date.today().isoformat()}。\n\nevidences：\n\n" + "\n\n".join(evidence) + f"\n\n问题：{q}", trace)
    if text is None:  # 降级：返回检索到的原文片段（PRD 三（四）模型选型 · 失败降级）
        text = "回复生成暂时不可用，以下是检索到的原文片段，供你直接参考：\n\n" + "\n\n".join(
            f"> {e.splitlines()[0]}\n> {' '.join(e.splitlines()[1:])[:220]}…" for e in evidence[:3])
    return {"mode": "rag", "answer": text, "sources": sources, "options": suggestions,
            "unreranked": r.get("rerank_status") == "failed"}


# =================================================================== Tool Use

SUMMARY_SYSTEM = """# Role
你是国际站生意助手的回复生成模块，根据本轮工具返回的数据给卖家结论。

# Core Rules（严格执行）
1. 回答中的每个数字必须来自工具返回，原样引用；不要自己计算新的数字（不求和、不求平均、不算占比；环比、商机成本等已在数据中给出）。
2. 工具返回为空时说明「该时间段暂无数据」，不把缺失当作 0。
3. 2–4 句话：先给结论，再给 1–2 个值得注意的点。不要重复列出完整表格，表格会单独展示。
4. 最后一句给出下一步建议；当前 Agent 自己能做的直接说可以怎么做，不要说「交给当前 Agent」；需要其他 Agent 处理时写明 Agent 名称，只能从这些里选：市场洞察、店铺分析、商品发品、客户接待、营销投放（以及同事负责的视觉素材、店铺装修、物流履约、风险合规），不要自创 Agent。
5. 不要提及工具名、接口名。使用 Markdown。
6. 不要承诺系统没有提供的能力（如「我可以立即为您执行调优」「配置自动回复」）；需要执行操作时，告诉卖家可以直接说出指令，例如「暂停 Solar Light-US 计划」。"""


def summarize(q: str, data: dict, trace: list, fallback: str, agent: str = "") -> str:
    raw = json.dumps(data, ensure_ascii=False)
    who = f"当前 Agent：{agent}\n" if agent else ""
    text = generate(SUMMARY_SYSTEM, f"{who}卖家问题：{q}\n\n工具返回：\n{raw[:6000]}", trace, title="工具结果总结")
    if text is None:
        return fallback
    checked, removed = number_check(text, raw)
    step(trace, "post", "数字一致性校验", "通过" if not removed else f"删除 {removed} 句数字与工具返回不一致的内容",
         status="ok" if not removed else "fixed")
    return checked or fallback


def _agent(code: str) -> str:
    from .taxonomy import AGENTS
    return AGENTS[INTENTS[code]["agent"]]["name"]


def _pct(a, b):
    return f"{(a - b) / b:+.1%}" if b else "—"


def tool_intent(code: str, q: str, slots: dict, s: dict, role: str, trace: list) -> dict:
    if code == "S02":
        d = run_tool("advisor_get_store_metrics", {"weeks": slots.get("weeks", 2), "by_country": slots.get("by_country")}, s, role, trace)
        rows = d["数据"]
        last = rows[-1]
        fb = f"{last['time_range']} 店铺询盘 {last['询盘']} 条" + (f"，环比 {d['环比']['询盘']}。" if d.get("环比") else "。")
        blocks = [table("店铺核心指标（按自然周）", rows, d["口径"])]
        if d.get("环比"):
            blocks.append(table("最近一周环比", [d["环比"]]))
        if d.get("上周询盘国家分布"):
            blocks.append(table("上周询盘国家分布", d["上周询盘国家分布"]))
        return {"mode": "tool", "answer": summarize(q, d, trace, fb, _agent(code)), "blocks": blocks, "data": d}
    if code == "S03":
        d = run_tool("advisor_get_product_ranking", {"sort_by": slots.get("sort_by", "询盘"), "top_n": slots.get("top_n", 3)}, s, role, trace)
        s["entities"]["products"] = [r["SKU"] for r in d["排行"]]
        fb = f"{d['统计周期']} 按{slots.get('sort_by', '询盘')}排第一的是 {d['排行'][0]['商品']}。"
        return {"mode": "tool", "answer": summarize(q, d, trace, fb, _agent(code)), "blocks": [table(f"商品排行（{d['统计周期']}）", d["排行"])], "data": d}
    if code == "M02":
        d = run_tool("rfq_search", {"keyword": slots.get("keyword", "")}, s, role, trace)
        return {"mode": "tool", "answer": summarize(q, d, trace, f"找到 {len(d['RFQ'])} 条相关 RFQ。", _agent(code)),
                "blocks": [table("RFQ 商机", d["RFQ"], d["说明"])], "data": d}
    if code == "M04":
        d = run_tool("market_get_hot_products", {"category": slots.get("category")}, s, role, trace)
        return {"mode": "tool", "answer": summarize(q, d, trace, "以下是类目热卖商品。", _agent(code)),
                "blocks": [table(f"{d['类目']}热卖商品（{d['统计周期']}）", d["热卖商品"], d["说明"])], "data": d}
    if code == "P02":
        d = run_tool("product_get_category_attributes", {"product": slots["product"]}, s, role, trace)
        fb = f"建议发布在「{d['推荐类目']}」，必填属性共 {len(d['必填属性'])} 项。"
        rows = [{"序号": i + 1, "必填属性": a} for i, a in enumerate(d["必填属性"])]
        return {"mode": "tool", "answer": summarize(q, d, trace, fb, _agent(code)), "blocks": [table(f"必填属性：{d['推荐类目']}", rows, d["说明"])], "data": d}
    if code == "C02":
        args = {k: slots.get(k) for k in ("days", "reply_status", "value_level", "country") if slots.get(k)}
        d = run_tool("inquiry_list", args, s, role, trace)
        s["entities"]["buyers"] = [r["买家"] for r in d["买家"]]
        rows = [{k: v for k, v in r.items() if k != "买家最后一条"} for r in d["买家"]]
        return {"mode": "tool", "answer": summarize(q, d, trace, f"符合条件的买家共 {d['数量']} 位。", _agent(code)),
                "blocks": [table("询盘买家", rows)], "data": d,
                "options": [{"label": "给已读未回的买家生成跟进话术", "query": "找出过去 7 天已读未回的买家，给我跟进话术"}] if d["数量"] else []}
    if code == "A02":
        args = {"campaign_ids": [slots["campaign"]]} if slots.get("campaign") else {}
        d = run_tool("ads_get_campaign_report", args, s, role, trace)
        s["entities"]["campaigns"] = [r["计划"] for r in d["计划"]]
        return {"mode": "tool", "answer": summarize(q, d, trace, "以下是推广计划近 14 天的数据。", _agent(code)),
                "blocks": [table(f"推广计划（{d['统计周期']}）", d["计划"], d["口径"])], "data": d,
                "options": [{"label": "诊断哪些计划花钱多不出商机", "query": "最近两周哪些计划点击高但商机少，帮我诊断一下"}]}
    raise ValueError(code)


# ------------------------------------------------------------------- 写操作：确认卡

def _lookup_campaign(desc: str, s: dict, role: str, trace: list) -> dict:
    d = run_tool("ads_get_campaign_report", {}, s, role, trace)
    live = [r for r in d["计划"] if r["状态"] == "在投"] or d["计划"]
    if "预算" in desc:
        pick = max(live, key=lambda r: r["日预算(元)"])
    elif "商机最少" in desc:
        pick = min(live, key=lambda r: r["商机"])
    elif "点击" in desc:
        pick = max(live, key=lambda r: r["点击"])
    else:
        pick = max(live, key=lambda r: r["近14天花费(元)"])
    step(trace, "slots", "描述性对象查询", f"「{desc}」→ {pick['计划']}（ID {pick['计划 ID']}）")
    return pick


def write_intent(code: str, q: str, slots: dict, s: dict, role: str, trace: list) -> dict:
    if code == "A03":
        name = "ads_update_budget" if str(slots.get("action")).startswith("调") else "ads_update_campaign_status"
        need = tools.check_permission(name, role)
        if need:
            raise PermissionError(need)
        camp = slots["campaign"]
        if str(camp).startswith("need_lookup"):
            c = _lookup_campaign(camp.split(":", 1)[-1], s, role, trace)
        else:
            c = tools._find_campaign(camp, s)
        tip = "该计划仍在 7 天学习期内，调整会使算法重新学习。" if c["学习期"] == "学习期内" else ""
        default_tip = {"ads_update_budget": "调整后按新的日预算投放，已产生的花费不受影响。",
                       "ads_update_campaign_status": "暂停后该计划立即停止展示，已产生的数据保留。"}[name]
        if name == "ads_update_budget":
            args = {"campaign_id": c["计划 ID"], "daily_budget": slots["daily_budget"]}
            change = f"日预算 ¥{c['日预算(元)']} → ¥{slots['daily_budget']}"
            op = "调整推广计划日预算"
        else:
            status = "暂停" if slots.get("action") == "暂停" else "在投"
            if c["状态"] == status:
                return {"mode": "tool", "answer": f"计划「{c['计划']}」当前已经是「{status}」状态，无需操作。"}
            args = {"campaign_id": c["计划 ID"], "status": status}
            change = f"状态 {c['状态']} → {status}"
            op = "暂停推广计划" if status == "暂停" else "启用推广计划"
        card = _card(s, name, args, op, f"计划「{c['计划']}」（ID {c['计划 ID']}，日预算 ¥{c['日预算(元)']}，近 14 天花费 ¥{c['近14天花费(元)']}）",
                     change, tip or default_tip)
        return {"mode": "confirm", "answer": f"我找到了要操作的计划，请确认：", "blocks": [card]}
    if code == "C04":
        need = tools.check_permission("message_send", role)
        if need:
            raise PermissionError(need)
        p = tools.call("buyer_get_profile", {"buyer": slots["buyer"]}, s)
        card = _card(s, "message_send", {"buyer": p["买家"], "content": slots["content"]}, "向买家发送消息",
                     f"{p['买家']}（{p['公司']}，{p['国家']}）", slots["content"], "发送后无法撤回。")
        return {"mode": "confirm", "answer": "消息已准备好，请确认后发送：", "blocks": [card]}
    raise ValueError(code)


def _card(s: dict, tool: str, args: dict, op: str, obj: str, change: str, tip: str) -> dict:
    cid = uuid.uuid4().hex[:8]
    s["pending"][cid] = {"tool": tool, "args": args, "op": op, "obj": obj}
    return {"type": "confirm", "id": cid, "fields": [["操作", op], ["对象", obj], ["变更", change], ["提示", tip]],
            "status": "pending"}


def confirm(cid: str, accept: bool, s: dict, role: str, trace: list) -> dict:
    p = s["pending"].pop(cid, None)
    if not p:
        return {"mode": "done", "answer": "这个操作已处理过或已过期。"}
    if not accept:
        step(trace, "confirm", "确认卡", "卖家取消，未执行")
        return {"mode": "done", "answer": f"已取消「{p['op']}」，没有做任何修改。", "confirm_result": "cancelled"}
    if p["tool"] == "schedule":
        s["schedules"].append(p["args"])
        step(trace, "confirm", "确认卡", "卖家确认，创建定时任务")
        return {"mode": "done", "answer": f"定时任务已创建：{p['args']['frequency']}推送{p['args']['report']}，渠道为 Accio Work 消息中心（演示版不会真实推送）。",
                "confirm_result": "done"}
    step(trace, "confirm", "确认卡", "卖家确认，执行写操作")
    try:
        r = run_tool(p["tool"], p["args"], s, role, trace)
    except (tools.ToolError, PermissionError) as e:
        return {"mode": "done", "answer": f"执行失败：{e}。写操作不会自动重试，你可以稍后再试。", "confirm_result": "failed"}
    step(trace, "tool", "执行后回查", json.dumps(r, ensure_ascii=False))
    lines = "\n".join(f"- {k}：{v}" for k, v in r.items())
    return {"mode": "done", "answer": f"已完成「{p['op']}」（演示店铺数据）。回查结果：\n\n{lines}", "confirm_result": "done", "executed": True}


# =================================================================== Skill

def skill_index() -> dict:
    """渐进式加载第一层：只读每个 SKILL.md 的 name 与 description。"""
    out = {}
    for f in SKILL_DIR.glob("*.md"):
        head = f.read_text(encoding="utf-8").split("---")[1]
        desc = re.search(r"description:\s*(.+?)(?:\n\S|\Z)", head, re.S)
        out[f.stem] = desc.group(1).split("\n")[0].strip() if desc else ""
    return out


def load_skill(name: str, trace: list) -> str:
    text = (SKILL_DIR / f"{name}.md").read_text(encoding="utf-8")
    step(trace, "skill", f"加载 SKILL.md：{name}", f"Agent 启动时只装载 description；命中后加载完整 SKILL.md（{len(text)} 字）")
    return text


SKILL_SYSTEM = """你是国际站生意助手的 Skill 执行模块。严格按下面的 SKILL.md 执行：steps 中的工具已由系统调用完毕，结果在「工具结果」里；你负责按 output_template 生成内容，并遵守 constraints。
数字只用工具结果里的原值，不自行计算（不求和、不算占比）。不要提及工具名。使用 Markdown；表格会由系统单独展示，正文不要重复完整数据表。
提到对应 Agent 时只能用：市场洞察、店铺分析、商品发品、客户接待、营销投放。

{skill}"""


def skill_intent(code: str, q: str, slots: dict, s: dict, role: str, trace: list) -> dict:
    name = INTENTS[code]["target"]
    md = load_skill(name, trace)
    sys = SKILL_SYSTEM.format(skill=md)

    if code == "M05":
        hot = run_tool("market_get_hot_products", {"category": slots.get("category")}, s, role, trace)
        amz = run_tool("market_intel_amazon", {"keyword": "solar light"}, s, role, trace)
        merged = [h | a for h, a in zip(hot["热卖商品"], amz["数据"])]
        step(trace, "skill", "步骤 3：合并两份数据", f"按商品合并 {len(merged)} 行（程序完成）")
        data = {"合并数据": merged, "国际站统计周期": hot["统计周期"], "说明": [hot["说明"], amz["来源"]]}
        text = generate(sys, f"卖家需求：{q}\n\n工具结果：{json.dumps(data, ensure_ascii=False)}", trace, title="按模板生成选品洞察")
        text = _checked(text, data, trace)
        top = sorted(merged, key=lambda r: -r["供需指数"])[:2]
        fb = "供需指数最高的方向是 " + "、".join(r["商品"] for r in top) + "（规则生成，未经大模型分析）。"
        return {"mode": "skill", "answer": text or fb, "blocks": [table("国际站 × Amazon 合并数据", merged, "；".join(data["说明"]))],
                "options": [{"label": f"为{top[0]['商品']}写英文标题", "query": f"帮我写一个{top[0]['商品']}的英文标题"}]}

    if code == "S04":
        rt = slots.get("report_type", "周报")
        d = run_tool("advisor_get_store_metrics", {"weeks": 2, "by_country": True}, s, role, trace)
        rk = run_tool("advisor_get_product_ranking", {"sort_by": "询盘", "top_n": 5}, s, role, trace)
        cur, prev = d["数据"][-1], d["数据"][-2]
        rows = [{"指标": k, "本期": cur[k], "上期": prev[k], "环比": _pct(cur[k], prev[k])} for k in ("曝光", "点击", "访客", "询盘", "TM 咨询", "订单")]
        abnormal = [r["指标"] for r in rows if r["环比"] != "—" and abs(float(r["环比"].rstrip("%"))) >= 10]
        step(trace, "skill", "步骤 3–4：环比计算与异常识别", f"异常指标（|环比| ≥10%）：{'、'.join(abnormal) or '无'}（程序完成）")
        data = {"报告类型": rt, "本期": cur["time_range"], "上期": prev["time_range"], "核心指标": rows, "异常指标": abnormal,
                "询盘国家分布": d["上周询盘国家分布"], "商品排行": rk["排行"]}
        note = "" if rt == "周报" else f"（演示版按周报口径生成{rt}预览）"
        text = generate(sys, f"卖家需求：{q}{note}\n\n工具结果：{json.dumps(data, ensure_ascii=False)}", trace, title=f"按模板生成经营{rt}")
        text = _checked(text, data, trace)
        fb = f"{cur['time_range']} 询盘 {cur['询盘']} 条，环比 {_pct(cur['询盘'], prev['询盘'])}；异常指标：{'、'.join(abnormal) or '无'}。"
        blocks = [table(f"核心指标（本期 {cur['time_range']}）", rows, d["口径"]), table("商品询盘排行", rk["排行"]),
                  table("询盘国家分布", d["上周询盘国家分布"])]
        if slots.get("schedule"):
            cid = uuid.uuid4().hex[:8]
            args = {"report": f"经营{rt}", "frequency": slots["schedule"]}
            s["pending"][cid] = {"tool": "schedule", "args": args, "op": "创建定时任务", "obj": f"经营{rt}"}
            blocks.insert(0, {"type": "confirm", "id": cid, "status": "pending", "title": "定时任务设置",
                              "fields": [["任务", f"经营{rt}"], ["频率与时间", slots["schedule"]], ["关注指标", "询盘、商机成本（来自长期记忆中的报告偏好）"],
                                         ["推送渠道", "Accio Work 消息中心"], ["预估单次消耗", "约 3–5 积分（演示估算）"]]})
        return {"mode": "skill", "answer": (text or fb) + ("\n\n下面是本期报告预览；确认后按设置时间定时推送。" if slots.get("schedule") else ""),
                "blocks": blocks, "options": [{"label": "和行业 Top 商家对比，看差在哪", "query": "帮我和行业 Top 商家对比，看差在哪"}]}

    if code == "P03":
        sku = slots["product"]
        plist = run_tool("product_list", {"sku": sku if re.match(r"^[A-Z]{2}-\d{4}$", str(sku).upper()) else ""}, s, role, trace)
        prods = plist["商品"]
        if len(prods) > 1:
            prods = [p for p in prods if any(w in p["商品"] for w in re.findall(r"[一-鿿]{2}", str(sku)))] or prods[:1]
        prod = prods[0]
        hot = run_tool("market_get_hot_products", {"category": prod["类目"]}, s, role, trace)
        rule = search.search("商品标题字符上限 关键词堆砌 品牌词 绝对化用语", role, agent="listing")
        rules = "\n".join(c["text"] for c in rule.get("final", [])[:3]) or "标题不超过 128 个字符；不得堆砌关键词；不得使用无关品牌词与绝对化用语。"
        step(trace, "skill", "步骤 3：检索标题规则", f"从发品规范库取 {len(rule.get('final', []))} 条条款")
        user = (f"卖家需求：{q}\n\n商品资料：{json.dumps(prod, ensure_ascii=False)}\n热搜趋势：{json.dumps(hot['热卖商品'][:4], ensure_ascii=False)}\n"
                f"标题规则：\n{rules}\n\n请只输出 JSON：{{\"titles\": [{{\"style\": \"侧重卖点\", \"title\": \"\", \"why\": \"一句话说明思路，不写字符数（程序会统计）\"}}], \"keywords\": [\"\", \"\", \"\"]}}")
        t = time.perf_counter()
        try:
            out, info = llm.chat_json("chat", sys, user, max_tokens=800)
            step(trace, "generate", "生成 3 版标题与关键词", f"{info['model']} · {info['tokens']} tokens", t, model=info["model"])
        except llm.LLMError as e:
            step(trace, "generate", "生成 3 版标题与关键词", f"降级：{e}", t, status="degraded")
            base = prod["英文名"]
            out = {"titles": [{"style": "侧重卖点", "title": f"IP65 Waterproof {base} Warm White Outdoor", "why": "规则模板生成"},
                              {"style": "侧重规格", "title": f"{base} with LiFePO4 Battery 8-10H Runtime", "why": "规则模板生成"},
                              {"style": "侧重场景", "title": f"{base} for Garden Yard Patio Lawn Decor", "why": "规则模板生成"}],
                   "keywords": [base.lower(), "solar outdoor light", "garden decor light"]}
        rows = []
        for i, tt in enumerate(out.get("titles", [])[:3]):
            title = tt.get("title", "")
            words = re.findall(r"[a-z]+", title.lower())
            problems = []
            if len(title) > 128:
                problems.append("超过 128 字符")
            if any(words.count(w) > 2 for w in set(words) if len(w) > 2):
                problems.append("关键词重复")
            if re.search(r"\b(best|no\.?1|cheapest|top quality)\b", title, re.I):
                problems.append("绝对化用语")
            rows.append({"版本": f"{i + 1}（{tt.get('style', '')}）", "英文标题": title, "字符数": len(title),
                         "校验": "通过" if not problems else "不通过：" + "、".join(problems), "说明": tt.get("why", "")})
        step(trace, "skill", "步骤 5：程序校验", "；".join(f"版本{i + 1} {r['校验']}" for i, r in enumerate(rows)))
        kw = "、".join(out.get("keywords", [])[:3])
        return {"mode": "skill", "answer": f"已按发品规范为 **{prod['SKU']} {prod['商品']}** 生成 3 版英文标题，程序已逐条校验字符数与禁用写法。\n\n**关键词**：{kw}",
                "blocks": [table("英文标题", rows, "保存草稿是写操作，正式版会展示确认卡（演示版未接入草稿保存）")]}

    if code == "C07":
        args = {"days": slots.get("days", 7)}
        if slots.get("value_level"):
            args["value_level"] = slots["value_level"]
        d = run_tool("inquiry_list", args | {"reply_status": "未回复"}, s, role, trace)
        order = {"高": 0, "中": 1, "低": 2}
        buyers = sorted([b for b in d["买家"] if b["状态"] in ("已读未回", "未回复")], key=lambda b: (order[b["价值评级"]], b["状态"] != "已读未回"))[:3]
        step(trace, "skill", "步骤 1：筛选与排序", f"未回复 / 已读未回 {len(d['买家'])} 位，按价值评级取前 {len(buyers)} 位")
        if not buyers:
            return {"mode": "skill", "answer": f"近 {args['days']} 天没有未回复或已读未回的买家，接待很及时。"}
        sop = search.search("已读未回 跟进 话术 报价 嫌贵", role, agent="reception")
        sop_text = "\n".join(c["text"] for c in sop.get("final", [])[:3])
        step(trace, "skill", "步骤 3：检索接待话术库", f"取 {len(sop.get('final', []))} 条策略")
        catalog = {p[0]: {"英文名": p[2], "价格带": p[4], "认证": p[5]} for p in D.PRODUCTS}
        user = (f"卖家需求：{q}\n\n买家：{json.dumps(buyers, ensure_ascii=False)}\n商品资料：{json.dumps(catalog, ensure_ascii=False)}\n"
                f"接待策略：\n{sop_text}\n\n请只输出 JSON：{{\"items\": [{{\"buyer\": \"买家名字\", \"reason\": \"可能原因（中文一句）\", \"script\": \"英文跟进话术\"}}], \"summary\": \"一句话结论\"}}")
        t = time.perf_counter()
        try:
            out, info = llm.chat_json("chat", sys, user, max_tokens=1200)
            step(trace, "generate", "生成跟进话术", f"{info['model']} · {info['tokens']} tokens", t, model=info["model"])
        except llm.LLMError as e:
            step(trace, "generate", "生成跟进话术", f"降级：{e}", t, status="degraded")
            out = {"summary": "以下话术由模板生成。", "items": [
                {"buyer": b["买家"], "reason": "报价后未回复，可能在比价", "script": f"Hi {b['买家'].split()[0]}, just following up on your inquiry about {b['询盘商品'].split()[0]}. "
                 "We've just updated the test report and can send a sample in 3 days — would that help?"} for b in buyers]}
        scripts = {}
        cards = []
        for it in out.get("items", []):
            b = next((x for x in buyers if x["买家"] == it.get("buyer")), None)
            if not b:
                continue
            scripts[b["买家"]] = it.get("script", "")
            cards.append({"买家": f"{b['买家']}（{b['国家']}，价值{b['价值评级']}）", "询盘商品": b["询盘商品"], "状态": f"{b['状态']} · {b['最近互动']}",
                          "买家最后一条": b["买家最后一条"], "可能原因": it.get("reason", ""), "跟进话术": it.get("script", "")})
        s["entities"]["buyers"] = list(scripts)
        s["entities"]["scripts"] = scripts
        return {"mode": "skill", "answer": out.get("summary", "") + "\n\n话术不会自动发送。点击下方按钮会先展示确认卡。",
                "blocks": [{"type": "cards", "title": "待跟进买家", "items": cards}],
                "options": [{"label": f"把话术发给 {n}", "query": f"把刚才的话术发给 {n}"} for n in scripts]}

    if code == "A04":
        d = run_tool("ads_get_campaign_report", {}, s, role, trace)
        rows = sorted(d["计划"], key=lambda r: (r["商机成本(元)"] == "—", r["商机成本(元)"] if r["商机成本(元)"] != "—" else 0))
        learning = [r["计划"] for r in rows if r["学习期"] == "学习期内"]
        step(trace, "skill", "步骤 2：排序与学习期标注", f"学习期内：{'、'.join(learning) or '无'}（程序完成）")
        text = generate(sys, f"卖家需求：{q}\n\n工具结果：{json.dumps(d, ensure_ascii=False)}", trace, title="按模板生成投放周报")
        text = _checked(text, d, trace)
        return {"mode": "skill", "answer": text or "以下是投放周报数据（模板生成）。", "blocks": [table(f"推广计划（{d['统计周期']}）", rows, d["口径"])],
                "options": [{"label": "诊断哪些计划花钱多不出商机", "query": "最近两周哪些计划点击高但商机少，帮我诊断一下"}]}
    raise ValueError(code)


def _checked(text: str | None, data: dict, trace: list) -> str | None:
    """Skill 生成的正文也做数字一致性校验（PRD 五（三）8.1）。"""
    if not text:
        return text
    new, removed = number_check(text, json.dumps(data, ensure_ascii=False))
    step(trace, "post", "数字一致性校验", "通过" if not removed else f"删除 {removed} 处数字与工具返回不一致的内容",
         status="ok" if not removed else "fixed")
    return new or None


def capabilities() -> str:
    lines = ["我是**国际站生意助手**，由 5 个业务 Agent 组成。你可以直接提问，我会分派给对应的 Agent：\n"]
    names = {"market": "市场洞察", "store": "店铺分析", "listing": "商品发品", "reception": "客户接待", "ads": "营销投放"}
    for k, n in names.items():
        lines.append(f"- **{n}**：例如「{SUGGESTED[k][0]}」「{SUGGESTED[k][-1]}」")
    lines.append(f"\n当前连接的是{PROFILE['store']}，店铺、询盘与推广数据均为虚构的演示数据。")
    return "\n".join(lines)
