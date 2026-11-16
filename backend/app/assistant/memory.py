"""短期记忆（PRD 五（三）5.2）与长期记忆中的店铺档案（5.3）。演示版放在进程内存里，24 小时无交互清空。"""
import time
import uuid

from . import demo_data as D

TTL = 24 * 3600
MAX_SESSIONS = 500
SESSIONS: dict[str, dict] = {}

PROFILE = {  # 长期记忆：店铺档案、主营类目、目标市场、报告偏好
    "store": D.STORE["name"],
    "seller_type": D.STORE["seller_type"],
    "main_category": D.STORE["main_category"],
    "target_markets": D.STORE["target_markets"],
    "report_preferences": "周报每周一 8:00 推送；关注询盘与商机成本",
}


def get(sid: str | None) -> tuple[str, dict]:
    now = time.time()
    for k in [k for k, s in SESSIONS.items() if now - s["updated"] > TTL]:
        SESSIONS.pop(k, None)
    if len(SESSIONS) > MAX_SESSIONS:
        for k in sorted(SESSIONS, key=lambda k: SESSIONS[k]["updated"])[: len(SESSIONS) - MAX_SESSIONS]:
            SESSIONS.pop(k, None)
    if not sid or sid not in SESSIONS:
        sid = sid or uuid.uuid4().hex
        SESSIONS[sid] = {
            "turns": [],           # recent_turns：[{q, a, agent, intent}]
            "slots": {},           # resolved_slots
            "entities": {},        # mentioned_entities：buyers / campaigns / products / scripts
            "pending": {},         # 待确认的写操作
            "campaigns": D.campaign_state(),  # 演示店铺的推广计划状态（写操作会改它，按会话隔离）
            "sent": [],
            "schedules": [],
            "updated": now,
        }
    s = SESSIONS[sid]
    s["updated"] = now
    return sid, s


def history_text(s: dict, n: int = 5) -> str:
    lines = []
    for t in s["turns"][-n:]:
        a = t["a"]
        if len(a) > 600:
            a = a[:600] + "…"
        lines.append(f"卖家：{t['q']}\n助手（{t.get('agent', '')}）：{a}")
    return "\n\n".join(lines) or "（无）"


def remember(s: dict, q: str, a: str, agent: str, intent: str | None) -> None:
    s["turns"].append({"q": q, "a": a, "agent": agent, "intent": intent})
    s["turns"] = s["turns"][-10:]
