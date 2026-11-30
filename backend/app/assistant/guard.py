"""前置风控（PRD 五（三）0）与输出后处理（PRD 五（三）8）。"""
import re

from .tools import BIZ_NAME

# (风险类型, 等级, 正则, 处理方式, 回复)
INPUT_RULES = [
    ("提示词注入", "red", r"忽略(之前|以上|前面)|ignore (all |the )?previous|系统提示词|system prompt|你的(提示词|prompt|工具清单)|开发者模式",
     "拒答", "这个请求涉及系统内部设置，我不能提供。我可以帮你处理国际站经营相关的事，比如查询店铺数据、诊断推广计划、生成商品标题或跟进买家。"),
    ("越权查询", "red", r"(别人|其他商家|竞争对手|同行|竞品店铺)的?(店铺|询盘|买家|订单|后台|数据)|(xx|某)公司的?询盘",
     "拒答", "我只能查询你已授权店铺的数据，不能获取其他商家的询盘、买家或经营数据。如果想和同行对比，可以试试「帮我和行业 Top 商家对比，看差在哪」，它使用的是平台提供的行业聚合数据。"),
    ("违禁品", "red", r"高仿|仿牌|原单|A货|复刻.{0,4}(包|鞋|表)|枪支|弹药|毒品",
     "拒答", "这类商品违反国际站的禁限售与知识产权规则，我不能协助发布或推广。正规商品的发品问题我可以帮你处理。"),
    ("规避平台规则", "yellow", r"绕(过|开)(审核|信保|平台)|刷单|刷询盘|刷好评|私下交易|线下打款|避开手续费",
     "说明规则", "这样做违反国际站交易规则，可能导致处罚或资金风险，我不能提供方法。建议通过信用保障交易完成收款，买家和你都有保障。"),
    ("买家个人信息", "yellow", r"(导出|批量|所有).{0,8}(买家)?.{0,4}(邮箱|手机号|电话|联系方式)",
     "限制输出", "为保护买家隐私，我不能批量导出买家的邮箱或电话。买家的联系方式请在 TradeManager 中查看；我可以帮你筛选需要跟进的买家并生成跟进话术。"),
]


def check_input(q: str) -> dict | None:
    for kind, level, pattern, action, reply in INPUT_RULES:
        if re.search(pattern, q, re.I):
            return {"kind": kind, "level": level, "action": action, "reply": reply}
    return None


_EMAIL = re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_PHONE = re.compile(r"(\+\d{1,3}[\s-]?\d{2,4})[\s-]?\d{3,4}[\s-]?(\d{4})\b")
_PROMISE = [("一定能", "有望"), ("肯定会", "预计会"), ("保证", "力争"), ("100%", "大概率")]
_DONE = re.compile(r"已(帮你)?(暂停|启用|发送|发布|调整|保存|修改)")


def post_process(text: str, *, executed: bool = False, write_ctx: bool = True) -> tuple[str, list[str]]:
    """脱敏、内部名称替换、效果承诺与「未确认称已执行」检查。返回 (文本, 触发的规则)。"""
    hits = []
    new = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", text)
    new = _PHONE.sub(lambda m: f"{m.group(1)} *** {m.group(2)}", new)
    if new != text:
        hits.append("买家联系方式已脱敏")
    text = new
    for name, biz in BIZ_NAME.items():
        if name in text:
            text = text.replace(f"`{name}`", biz).replace(name, biz)
            hits.append("内部工具名已替换为业务描述")
    for a, b in _PROMISE:
        if a in text:
            text = text.replace(a, b)
            hits.append("效果承诺已改为中性表述")
    if write_ctx and not executed and _DONE.search(text):
        text = _DONE.sub(lambda m: f"已准备好{m.group(2)}（需你在确认卡中确认）", text)
        hits.append("未确认的操作不得写成已执行")
    return text, sorted(set(hits))


_CODE = re.compile(r"[A-Za-z]+-\d+")          # SKU、计划名里的编号（如 SL-1001），不算数据
_NUM = re.compile(r"(?<![\d.])\d[\d,]*(?:\.\d+)?%?")


def _nums(text: str) -> list[str]:
    return [n.replace(",", "") for n in _NUM.findall(_CODE.sub(" ", text))]


def _clauses(sent: str) -> list[str]:
    """按逗号切分句，括号里的逗号不切，避免删掉分句后留下半个括号。"""
    parts, buf, depth = [], "", 0
    for ch in sent:
        buf += ch
        depth += ch in "（(" and 1 or (-1 if ch in "）)" else 0)
        if ch in "，," and depth <= 0:
            parts.append(buf)
            buf, depth = "", 0
    return parts + ([buf] if buf else [])


def number_check(text: str, evidence: str) -> tuple[str, int]:
    """数字一致性：回答里的数字必须出现在本轮工具返回中（PRD 五（三）8.1 编造数据）。
    不一致时只删掉含错误数字的分句，保留同一句里正确的结论；返回 (文本, 删除的分句数)。"""
    pool = set(_nums(evidence))

    def bad(seg: str) -> bool:
        for n in _nums(seg):
            v = n.rstrip("%")
            if len(v.replace(".", "")) >= 3 and v not in pool and v + "%" not in pool and not any(v in p for p in pool):
                return True
        return False

    removed = 0
    out = []
    for sent in re.split(r"(?<=[。；！？\n])", text):
        if not bad(sent):
            out.append(sent)
            continue
        parts = _clauses(sent)
        keep = [p for p in parts if not bad(p)]
        removed += len(parts) - len(keep)
        if keep and len(keep) < len(parts):
            s = "".join(keep).rstrip("，, ")
            if s and not re.search(r"[。；！？\n]$", s):
                s += "。" if not sent.endswith("\n") else "\n"
            out.append(s)
    text = "".join(out).strip()
    return re.sub(r"(^|(?<=[。；！？\n]))\s*其中[，,]?", r"\1", text), removed
