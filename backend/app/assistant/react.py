"""ReAct 复杂任务：Planner → Executor → Reflector → Reporter（PRD 五（五））。

演示版接入 A07 投放诊断优化、S08 店铺与行业标杆差距分析。运行约束：最多 10 步、最多 2 轮反思，
同一工具相同参数不重复调用；超限时基于已获数据出报告并标注缺口。
"""
import json
import re
import time

from .. import search
from . import llm, tools
from .execute import run_tool, step, table
from .guard import number_check
from .memory import PROFILE

MAX_STEPS = 10
MAX_REFLECT = 2

TASKS = {
    "A07": {
        "name": "投放诊断优化",
        "tools": ["ads_get_campaign_report", "ads_get_keyword_report", "ads_get_region_report", "advisor_get_product_ranking", "kb_search"],
        "framework": "数据拉取 → 漏斗定位（哪些计划点击高、商机少）→ 维度下钻（关键词、地域、商品）→ 学习期判断 → 生成建议",
        "acceptance": "每个问题计划都定位到关键词、地域或商品中的具体原因；学习期内的计划不建议大幅调整，并引用学习期规则",
        "output": "结论摘要（≤3 条）；问题计划与原因；调整建议（每条附预期影响，涉及调预算或暂停的给出可执行的指令）；数据来源与口径",
    },
    "S08": {
        "name": "店铺与行业标杆差距分析",
        "tools": ["advisor_get_store_metrics", "advisor_get_industry_benchmark", "advisor_get_product_ranking", "ads_get_campaign_report", "kb_search"],
        "framework": "流量 → 转化 → 商品 → 定价 → 运营动作",
        "acceptance": "差距结论每条都有数据支撑；只用平台聚合的行业数据，不点名具体商家",
        "output": "结论摘要（≤3 条，每条对应一个差距环节）；漏斗对比；商品结构与价格带对比；行动建议（按优先级，附对应 Agent）；数据来源与口径",
    },
}

PLANNER = """# Role
你是国际站生意助手的 Planner，把任务拆解为带依赖关系的子任务链。

# Input Context
- 任务：{task}；分析框架：{framework}
- 验收标准：{acceptance}
- 店铺档案：{profile}
- 可用工具：
{tools}
- kb_search：检索知识库中的规则与方法，参数 {{"query": "检索问题"}}

# Core Rules（规划原则）
1. 只使用可用工具，参数必须符合工具说明；需要上一步结果才能确定参数的子任务（如按具体计划 ID 下钻）不要放进 plan，也不要写占位符，留给反思阶段用真实值补充。
2. 子任务 3–5 个，按依赖顺序排列，每个子任务一次工具调用。
3. 不安排任何写操作。

# Output Format（只输出 JSON）
{{"plan": [{{"id": "T1", "goal": "", "tool": "", "args": {{}}, "depends": []}}]}}"""

REFLECTOR = """# Role
你是国际站生意助手的 Reflector。对照验收标准检查证据是否充分，决定下一步。

# Input Context
- 任务：{task}；验收标准：{acceptance}
- 可用工具：
{tools}
- kb_search：检索知识库，参数 {{"query": ""}}
- 已执行步骤与观察摘要：
{evidence}
- 剩余可用步数：{left}

# Core Rules（严格执行）
1. 证据已能支撑验收标准时 decision 为 finish。
2. 缺数据时 decision 为 continue，并在 add_steps 中补充最多 4 个工具调用；参数必须用观察中已出现的真实值（如计划 ID）。
3. 不重复调用相同工具与相同参数；不安排写操作。

# Output Format（只输出 JSON）
{{"decision": "finish|continue", "reason": "", "add_steps": [{{"id": "", "goal": "", "tool": "", "args": {{}}}}]}}"""

REPORTER = """# Role
你是国际站生意助手的 Reporter，根据证据包生成结构化报告。

# Core Rules（严格执行）
1. 每个数字都必须来自证据包原值，不要自行计算新数字（不求和、不估算可节省的金额或点击）；预期影响用定性描述。
2. 数据不足以支撑的结论标注「数据不足」，不推测。
3. 只使用本店数据和平台聚合的行业数据，不点名其他商家。
4. 不写成已执行：所有调整都是建议。query 字段只能是这三种句式之一，且一个 query 只写一个操作：「把 <计划名> 的日预算改成 <数字>」「暂停 <计划名> 计划」「启用 <计划名> 计划」；关键词、地域、出价、商品等其他调整 query 留空。
5. 学习期内的计划不建议大幅调整。
6. 调预算、启停类建议必须和证据一致：商机成本明显高于其他计划的，不建议加预算；暂停中的计划，只有证据显示有需求时才建议启用。
7. actions 的 agent 只能填：市场洞察、店铺分析、商品发品、客户接待、营销投放。

# 输出结构
{output}

# Output Format（只输出 JSON）
{{"summary": ["结论 1", "结论 2"], "findings": [{{"title": "", "detail": ""}}], "actions": [{{"action": "", "impact": "", "agent": "", "query": ""}}], "data_notes": ""}}"""


def _kb(args: dict, role: str) -> dict:
    r = search.search(args.get("query", ""), role)
    return {"query": args.get("query"), "片段": [{"文档": c["doc_name"], "位置": c["locator"], "内容": c["text"][:400]} for c in r.get("final", [])[:3]]}


# 报告里的「一键执行」按钮只放演示版能承接的写操作，避免「暂停关键词」被当成「暂停整个计划」
_QUERY_OK = re.compile(r"^(把\s*\S.{0,40}?的日预算改成\s*\d+|(暂停|启用)\s*\S.{0,40}?计划)\s*$")
_PLACEHOLDER = re.compile(r"[<＜]|由\s*T\d|待定|上一步|TBD", re.I)


def _clean(p: dict) -> dict:
    """去掉空参数（如 campaign_ids: ""），保留有值的参数。"""
    p["args"] = {k: v for k, v in (p.get("args") or {}).items() if v not in ("", None, [], {})}
    return p


def _placeholder(p: dict) -> bool:
    """参数里写了占位符（如「<由 T1 结果确定的计划 ID>」）：不能执行，留给反思阶段用真实值补充。"""
    return bool(_PLACEHOLDER.search(json.dumps(p.get("args") or {}, ensure_ascii=False)))


def _brief(obs: dict) -> str:
    s = json.dumps(obs, ensure_ascii=False)
    return s if len(s) < 1800 else s[:1800] + "…"


def _mock_plan(code: str) -> list[dict]:
    if code == "A07":
        return [{"id": "T1", "goal": "拉取全部计划近 14 天报表", "tool": "ads_get_campaign_report", "args": {}},
                {"id": "T2", "goal": "检索学习期与出价规则", "tool": "kb_search", "args": {"query": "全站推学习期 调整预算 点击多商机少 排查"}}]
    return [{"id": "T1", "goal": "获取本店核心指标", "tool": "advisor_get_store_metrics", "args": {"weeks": 2}},
            {"id": "T2", "goal": "获取行业均值与 Top10", "tool": "advisor_get_industry_benchmark", "args": {}},
            {"id": "T3", "goal": "商品表现排行", "tool": "advisor_get_product_ranking", "args": {"sort_by": "询盘", "top_n": 6}},
            {"id": "T4", "goal": "检索询盘下降排查方法", "tool": "kb_search", "args": {"query": "询盘下降排查 访客询盘转化率"}}]


def _mock_reflect(code: str, evidence: list[dict], done: set) -> dict:
    if code != "A07":
        return {"decision": "finish", "reason": "规则兜底：差距分析所需数据已齐"}
    camp = next((e["obs"] for e in evidence if e["tool"] == "ads_get_campaign_report"), None)
    add = []
    if camp:
        for c in camp["计划"]:
            if c["点击"] >= 500 and c["商机"] / c["点击"] < 0.01:
                for t in ("ads_get_keyword_report", "ads_get_region_report"):
                    key = (t, json.dumps({"campaign_id": c["计划 ID"]}))
                    if key not in done:
                        add.append({"id": f"R{len(add) + 1}", "goal": f"下钻「{c['计划']}」的{'关键词' if 'keyword' in t else '地域'}", "tool": t,
                                    "args": {"campaign_id": c["计划 ID"]}})
    return {"decision": "continue" if add else "finish", "reason": "规则兜底：点击 ≥500 且商机率 <1% 的计划需要下钻", "add_steps": add}


def run(code: str, q: str, slots: dict, s: dict, role: str, trace: list) -> dict:
    task = TASKS[code]
    tool_desc = tools.describe([t for t in task["tools"] if t != "kb_search"])
    ctx = {"task": f"{task['name']}：{q}", "framework": task["framework"], "acceptance": task["acceptance"],
           "profile": json.dumps(PROFILE, ensure_ascii=False), "tools": tool_desc}

    # Planner
    t = time.perf_counter()
    try:
        out, info = llm.chat_json("reason", PLANNER.format(**ctx), f"任务参数：{json.dumps(slots, ensure_ascii=False)}", max_tokens=900)
        plan = [_clean(p) for p in out.get("plan", []) if p.get("tool") in task["tools"]]
        dropped = [p for p in plan if _placeholder(p)]
        plan = [p for p in plan if not _placeholder(p)][:5]
        step(trace, "react", "Planner：拆解子任务链", " → ".join(f"{p['id']} {p.get('goal', '')}" for p in plan)
             + (f"（{len(dropped)} 个依赖上一步结果的子任务留给反思阶段）" if dropped else ""), t, model=info["model"])
    except llm.LLMError as e:
        plan = _mock_plan(code)
        step(trace, "react", "Planner：拆解子任务链（规则兜底）", " → ".join(f"{p['id']} {p['goal']}" for p in plan) + f"；{e}", t, status="degraded")
    if not plan:
        plan = _mock_plan(code)

    evidence: list[dict] = []
    done: set = set()
    steps_used = 0
    progress = []

    def execute(items):
        nonlocal steps_used
        for p in items:
            if steps_used >= MAX_STEPS:
                return False
            key = (p["tool"], json.dumps(p.get("args") or {}, sort_keys=True, ensure_ascii=False))
            if key in done:
                continue
            done.add(key)
            steps_used += 1
            t0 = time.perf_counter()
            try:
                obs = _kb(p.get("args") or {}, role) if p["tool"] == "kb_search" else run_tool(p["tool"], p.get("args") or {}, s, role, [])
                status = "ok"
            except (tools.ToolError, PermissionError) as e:
                obs, status = {"error": str(e)}, "error"
            evidence.append({"id": p["id"], "goal": p.get("goal", ""), "tool": p["tool"], "args": p.get("args"), "obs": obs})
            progress.append({"name": f"{p['id']} {p.get('goal', '')}", "status": status})
            step(trace, "react", f"Executor：{p['id']} {p.get('goal', '')}",
                 f"{'知识库检索' if p['tool'] == 'kb_search' else tools.BIZ_NAME.get(p['tool'], p['tool'])} {json.dumps(p.get('args') or {}, ensure_ascii=False)}",
                 t0, status=status)
        return True

    execute(plan)

    # Reflector
    for rnd in range(MAX_REFLECT):
        left = MAX_STEPS - steps_used
        if left <= 0:
            break
        ev = "\n".join(f"- {e['id']} {e['goal']}（{e['tool']} {json.dumps(e['args'], ensure_ascii=False)}）：{_brief(e['obs'])}" for e in evidence)
        t = time.perf_counter()
        try:
            r, info = llm.chat_json("reason", REFLECTOR.format(**ctx, evidence=ev, left=left), "请判断下一步。", max_tokens=700)
            model = info["model"]
        except llm.LLMError:
            r, model = _mock_reflect(code, evidence, done), None
        adds = [_clean(a) for a in (r.get("add_steps") or []) if a.get("tool") in task["tools"]]
        adds = [a for a in adds if not _placeholder(a)][:4]
        step(trace, "react", f"Reflector 第 {rnd + 1} 轮：{'继续补充数据' if r.get('decision') == 'continue' and adds else '证据充分，结束执行'}",
             r.get("reason", ""), t, model=model)
        if r.get("decision") != "continue" or not adds:
            break
        for i, a in enumerate(adds):
            a.setdefault("id", f"R{rnd + 1}.{i + 1}")
        execute(adds)

    gaps = steps_used >= MAX_STEPS
    # Reporter
    ev_json = json.dumps([{k: e[k] for k in ("id", "goal", "obs")} for e in evidence], ensure_ascii=False)
    t = time.perf_counter()
    try:
        rep, info = llm.chat_json("reason", REPORTER.format(output=task["output"]),
                                  f"任务：{q}\n{'（已达最大步数，未完成部分请标注数据缺口）' if gaps else ''}\n证据包：{ev_json[:12000]}", max_tokens=1800)
        step(trace, "react", "Reporter：生成结构化报告", f"{info['model']} · {info['tokens']} tokens", t, model=info["model"])
    except llm.LLMError as e:
        rep = _mock_report(code, evidence)
        step(trace, "react", "Reporter：生成结构化报告（规则兜底）", str(e), t, status="degraded")

    # 数字一致性：报告中的数字必须来自证据包
    removed = 0
    for sec in ("summary",):
        fixed = []
        for line in rep.get(sec, []):
            new, n = number_check(line, ev_json)
            removed += n
            if new:
                fixed.append(new)
        rep[sec] = fixed
    for f in rep.get("findings", []):
        f["detail"], n = number_check(f.get("detail", ""), ev_json)
        removed += n
    for a in rep.get("actions", []):  # 建议的「预期影响」也不许出现自己算的数字（建议本身可以写新预算，如「改成 150」）
        a["impact"], n = number_check(a.get("impact", ""), ev_json)
        removed += n
    step(trace, "post", "数字一致性校验", "通过" if not removed else f"删除 {removed} 句与证据不一致的内容", status="ok" if not removed else "fixed")

    blocks = [{"type": "progress", "title": f"{task['name']} · 执行步骤（{steps_used} 步）", "steps": progress}]
    blocks.append({"type": "report", "title": f"{task['name']}报告", "summary": rep.get("summary", []), "findings": rep.get("findings", []),
                   "actions": rep.get("actions", []), "notes": rep.get("data_notes", "")})
    blocks += _data_tables(code, evidence)
    options = [{"label": a["query"][:30], "query": a["query"]} for a in rep.get("actions", []) if _QUERY_OK.match(a.get("query") or "")][:3]
    return {"mode": "react", "answer": "", "blocks": blocks, "options": options}


def _data_tables(code: str, evidence: list[dict]) -> list[dict]:
    out = []
    for e in evidence:
        o = e["obs"]
        if e["tool"] == "ads_get_campaign_report" and "计划" in o:
            cols = ["计划", "状态", "学习期", "近14天花费(元)", "点击", "商机", "商机成本(元)"]
            out.append(table("推广计划（近 14 天）", [{c: r[c] for c in cols} for r in o["计划"]], o.get("口径", "")))
        elif e["tool"] in ("ads_get_keyword_report", "ads_get_region_report") and ("关键词" in o or "地域" in o):
            key = "关键词" if "关键词" in o else "地域"
            out.append(table(f"「{o['计划']}」{key}报表", o[key]))
        elif e["tool"] == "advisor_get_industry_benchmark" and "漏斗" in o:
            out.append(table("漏斗对比：本店 vs 行业", o["漏斗"], o.get("口径", "")))
            out.append(table("商品结构与价格带", o["商品结构"]))
            out.append(table("运营动作", o["运营动作"]))
    return out


def _mock_report(code: str, evidence: list[dict]) -> dict:
    if code == "A07":
        camp = next((e["obs"] for e in evidence if e["tool"] == "ads_get_campaign_report"), {"计划": []})
        bad = [c for c in camp["计划"] if c["点击"] >= 500 and c["商机"] / max(c["点击"], 1) < 0.01]
        learning = [c for c in camp["计划"] if c["学习期"] == "学习期内"]
        return {"summary": [f"「{c['计划']}」点击 {c['点击']}、商机 {c['商机']}，是主要问题计划" for c in bad][:2]
                + [f"「{c['计划']}」仍在学习期，暂不建议调整" for c in learning][:1],
                "findings": [{"title": c["计划"], "detail": "宽泛词与低转化地域的点击占比较高（详见下方关键词与地域报表）"} for c in bad],
                "actions": [{"action": f"降低「{c['计划']}」宽泛词出价并排除无商机地域", "impact": "减少无效点击", "agent": "营销投放", "query": ""} for c in bad],
                "data_notes": "规则兜底生成，未经推理模型分析"}
    return {"summary": ["本店曝光、点击率与询盘转化率均低于行业 Top10（规则兜底生成）"], "findings": [],
            "actions": [{"action": "增加新品发布与视频覆盖", "impact": "提升曝光", "agent": "商品发品", "query": ""}], "data_notes": "规则兜底生成"}
