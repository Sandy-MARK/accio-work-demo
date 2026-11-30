"""在线链路编排：风控 → 改写 → 意图识别 → 路由 → 槽位 → 权限 → 执行 → 后处理（PRD 五（一））。"""
import time

from .. import config
from . import execute, memory, react, understand
from .execute import step
from .guard import check_input, post_process
from .llm import USAGE, LLMError
from .taxonomy import AGENTS, INTENTS, OTHER_AGENTS, ROUTES, SUGGESTED, agent_name
from .tools import ROLES

TOOL_INTENTS = {"S02", "S03", "M02", "M04", "P02", "C02", "A02"}
WRITE_INTENTS = {"A03", "C04"}


def handle(req: dict) -> dict:
    t0 = time.perf_counter()
    usage0 = dict(USAGE)
    trace: list = []
    sid, s = memory.get(req.get("session_id"))
    role = req.get("role") if req.get("role") in ROLES else "owner"
    chosen = req.get("agent") if req.get("agent") in AGENTS else None
    q = (req.get("query") or "").strip()

    if req.get("confirm"):
        c = req["confirm"]
        res = execute.confirm(c.get("id", ""), bool(c.get("accept")), s, role, trace)
        return _finish(res, s, sid, q or "（确认卡操作）", chosen or "ads", None, trace, t0, usage0, executed=res.get("executed", False))

    # 0. 前置风控
    hit = check_input(q)
    step(trace, "guard", "前置风控", f"命中「{hit['kind']}」（{'红线' if hit['level'] == 'red' else '黄线'}），{hit['action']}" if hit else "无风险，进入改写")
    if hit:
        return _finish({"mode": "refuse", "answer": hit["reply"]}, s, sid, q, chosen, None, trace, t0, usage0)

    # 1. 改写
    t = time.perf_counter()
    rw = understand.rewrite(q, s)
    rq = rw["rewritten_query"]
    detail = rw.get("skipped") or (f"「{q}」→「{rq}」" if rq != q else "无需改写")
    if rw.get("fallback") or rw.get("degraded"):
        detail += "（规则兜底）"
    step(trace, "rewrite", "Query 改写", detail, t, model=(rw.get("model") or {}).get("model"))
    subs = rw.get("sub_queries") or [rq]
    rq = subs[0] if len(subs) > 1 else rq
    later = [{"label": f"继续：{x[:22]}", "query": x} for x in subs[1:3]]
    if len(subs) > 1:
        step(trace, "rewrite", "多诉求拆分", f"拆成 {len(subs)} 个任务，先处理第一个，完成后询问是否继续")

    # 2. 意图识别（卖家点选澄清选项或上一轮在追问参数时，直接沿用该意图）
    t = time.perf_counter()
    forced = req.get("intent") if req.get("intent") in INTENTS else None
    awaiting = s.pop("awaiting", None)
    if not forced and awaiting and len(q) <= 40:
        forced = awaiting["code"]
        rq = f"{awaiting['q']}；补充：{q}"
    if forced:
        rec = {"layer": "沿用上一轮" if awaiting else "卖家点选", "code": forced, "confidence": 1.0}
    else:
        try:
            rec = understand.recognize(rq, chosen)
        except LLMError as e:  # 向量服务不可用时只走规则
            rec = {"layer": "L2 规则兜底", **understand._l2_rules(rq, chosen), "error": str(e)}
            rec["code"] = rec.get("l2") if rec.get("l2") in INTENTS else None
            if not rec["code"]:
                rec["special"] = rec.get("l2")
    _intent_trace(trace, rec, chosen, t)

    special = rec.get("special")
    sw = rec.get("switch_agent") or (rec.get("l2") or {}).get("switch_agent")
    if chosen and sw in AGENTS and sw != chosen:
        ans = f"这个问题由 **{AGENTS[sw]['name']} Agent** 处理更准确。要切换过去吗？"
        return _finish({"mode": "switch", "answer": ans, "options": [{"label": f"切换到{AGENTS[sw]['name']}并提问", "query": q, "agent": sw}]},
                       s, sid, q, chosen, None, trace, t0, usage0)
    if special == "CHITCHAT":
        return _finish({"mode": "chitchat", "answer": execute.capabilities()}, s, sid, q, chosen, None, trace, t0, usage0)
    if special and special.startswith("OTHER:"):
        k = special.split(":", 1)[1]
        o = OTHER_AGENTS.get(k, {"name": k, "desc": ""})
        ans = (f"这个问题属于 **{o['name']} Agent**（{o['desc']}），由生意助手的另一位产品负责，按分派规则交给它处理。"
               f"\n\n演示版只接入了我负责的 5 个业务 Agent，{o['name']} Agent 暂未接入。")
        return _finish({"mode": "dispatch", "answer": ans}, s, sid, q, chosen, None, trace, t0, usage0, dispatch=k)
    if special:
        ans = ("这个问题和国际站经营关系不大，我主要负责国际站的选品、店铺数据、发品、询盘接待和推广投放。"
               "你可以试试下面这些问题：")
        opts = [{"label": SUGGESTED[a][0], "query": SUGGESTED[a][0]} for a in AGENTS]
        return _finish({"mode": "out_of_scope", "answer": ans, "options": opts}, s, sid, q, chosen, None, trace, t0, usage0)

    code = rec["code"]
    agent = INTENTS[code]["agent"]
    if rec.get("clarify"):
        opts = [{"label": f"{INTENTS[c]['name']}（{AGENTS[INTENTS[c]['agent']]['name']}）", "query": q, "intent": c} for c in rec["clarify"]]
        return _finish({"mode": "clarify", "answer": "我想确认一下，你是想做哪件事？", "options": opts}, s, sid, q, agent, code, trace, t0, usage0)

    it = INTENTS[code]
    step(trace, "route", "路由", f"{it['code']} {it['name']} → {ROUTES[it['route']]}：{it['target']}"
         + ("" if it["impl"] else "（演示版未接入）"))
    if not it["impl"]:
        others = [x for x in SUGGESTED[agent]][:3]
        ans = (f"已识别为 **{AGENTS[agent]['name']} · {it['name']}**（{it['code']}）。正式版由 {ROUTES[it['route']]}"
               f"{'「' + it['target'] + '」' if it['route'] != 'react' else ''} 承接，演示版暂未接入这个能力。\n\n{AGENTS[agent]['name']} Agent 目前可以试试：")
        return _finish({"mode": "unsupported", "answer": ans, "options": [{"label": x, "query": x} for x in others]},
                       s, sid, q, agent, code, trace, t0, usage0)

    # 3. 槽位
    slots = {}
    if it["route"] != "rag":
        t = time.perf_counter()
        sl = understand.extract_slots(code, rq, s)
        slots = sl["slots"]
        shown = "；".join(f"{sl['labels'].get(k, k)}=" + (f"待查询「{v.split(':', 1)[1]}」" if str(v).startswith("need_lookup") else str(v))
                          for k, v in slots.items()) or "无"
        step(trace, "slots", "槽位提取", f"{shown}" + (f"；缺少必填：{'、'.join(sl['missing_required'])}" if sl["missing_required"] else ""),
             t, model=(sl.get("model") or {}).get("model"))
        if sl["missing_required"]:
            s["awaiting"] = {"code": code, "q": rq}
            asks = "、".join(sl["labels"].get(k, k) for k in sl["missing_required"])
            examples = {"product": "例如「SL-1001」或「太阳能路灯」", "report_type": "日报、周报还是月报", "buyer": "例如「Michael」",
                        "content": "可以先让我生成跟进话术", "campaign": "例如「Solar Light-US」", "action": "暂停、启用还是调预算",
                        "daily_budget": "例如「200」"}
            hint = "；".join(examples[k] for k in sl["missing_required"] if k in examples)
            return _finish({"mode": "ask", "answer": f"还需要确认：**{asks}**。{hint}"}, s, sid, q, agent, code, trace, t0, usage0)
        s["slots"].update({k: v for k, v in slots.items() if not str(v).startswith("need_lookup")})

    # 4. 执行
    t = time.perf_counter()
    try:
        if it["route"] == "rag":
            res = execute.rag(rq, agent, role, trace)
        elif code in WRITE_INTENTS:
            res = execute.write_intent(code, rq, slots, s, role, trace)
        elif code in TOOL_INTENTS:
            res = execute.tool_intent(code, rq, slots, s, role, trace)
        elif it["route"] == "skill":
            res = execute.skill_intent(code, rq, slots, s, role, trace)
        else:
            res = react.run(code, rq, slots, s, role, trace)
    except PermissionError as e:
        step(trace, "permission", "权限校验", f"不通过：当前账号缺少「{e}」权限")
        res = {"mode": "denied", "answer": f"当前账号（{ROLES[role]['label']}）没有「{e}」权限，不能执行这个操作。请联系主账号在国际站后台分配权限后再试。"}
    except LLMError as e:
        res = {"mode": "error", "answer": f"模型服务暂时不可用：{e}"}
    res.setdefault("options", [])
    res["options"] += later
    return _finish(res, s, sid, q, agent, code, trace, t0, usage0, dispatched=not chosen)


def _intent_trace(trace, rec, chosen, t):
    l1 = rec.get("l1")
    parts = []
    if l1:
        parts.append("L1 候选：" + "；".join(f"{x['code']} {x['name']} {x['score']}" for x in l1["top3"])
                     + f"（阈值 {l1['threshold'][0]}、差值 {l1['threshold'][1]}，{'采用' if l1['accepted'] else (l1.get('write_check') or '未达标，交给 L2')}）")
    if rec.get("l2"):
        r2 = rec["l2"]
        parts.append(f"L2：{r2.get('l2')} 置信度 {r2.get('confidence')}；第二 {r2.get('second_l2') or '—'} {r2.get('second_confidence') or ''}")
    code = rec.get("code")
    head = f"{'已选 ' + AGENTS[chosen]['name'] + '，只判断二级意图' if chosen else '未选 Agent，判断一级意图并分派'}"
    result = (f"{INTENTS[code]['code']} {INTENTS[code]['name']}（{AGENTS[INTENTS[code]['agent']]['name']}）" if code else rec.get("special", ""))
    if rec.get("clarify"):
        result += " → 置信度不足，进入意图澄清"
    step(trace, "intent", f"意图识别 · {rec.get('layer', '')}", f"{head}。{'；'.join(parts)}。结果：{result}", t,
         model=((rec.get("l2") or {}).get("model") or {}).get("model"))


def _finish(res, s, sid, q, agent, code, trace, t0, usage0, *, executed=False, dispatched=False, dispatch=None):
    write_ctx = res.get("mode") in ("confirm", "done") or code in WRITE_INTENTS  # 只有写操作场景才可能「未确认称已执行」
    text, hits = post_process(res.get("answer", ""), executed=executed, write_ctx=write_ctx)
    for b in res.get("blocks", []):
        if b.get("type") == "cards":
            for item in b["items"]:
                for k, v in item.items():
                    item[k] = post_process(str(v), executed=executed, write_ctx=write_ctx)[0]
    step(trace, "post", "后处理", "、".join(hits) if hits else "输出风控、脱敏检查通过")
    res["answer"] = text
    memory.remember(s, q, text or res.get("mode", ""), agent_name(agent) if agent else "", code)
    it = INTENTS.get(code) if code else None
    used = {k: USAGE[k] - usage0.get(k, 0) for k in USAGE}
    res.update({
        "session_id": sid,
        "agent": agent, "agent_name": agent_name(agent) if agent else None,
        "dispatched": bool(dispatched and agent), "dispatch": dispatch,
        "intent": {"code": it["code"], "name": it["name"], "route": ROUTES[it["route"]], "target": it["target"]} if it else None,
        "trace": {"steps": trace, "ms": round((time.perf_counter() - t0) * 1000), "usage": used, "mock": config.MOCK},
        "demo_data": True,
    })
    res.pop("data", None)
    return res
