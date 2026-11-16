"""演示店铺数据（全部虚构）。日期相对今天生成，任何一天打开「上周」「近 14 天」都有数据。

正式版这些数据来自数据参谋、商品中心、询盘、直通车等 MCP 工具；演示版用固定随机种子生成，
同一天内结果稳定，页面上明确标注「演示数据」。
"""
import random
from datetime import date, timedelta

STORE = {
    "name": "明川户外照明（演示店铺）",
    "seller_type": "工厂型供应商",
    "membership": "金品诚企",
    "main_category": "户外照明 > 太阳能灯",
    "target_markets": ["美国", "德国", "澳大利亚"],
    "years": 6,
}

PRODUCTS = [
    # sku, 中文名, 英文名, 类目, FOB 价格带(USD), 认证, 权重
    ("SL-1001", "太阳能庭院草坪灯", "Solar Garden Pathway Light", "户外照明 > 太阳能灯 > 太阳能庭院灯", "2.8–4.5", "CE, RoHS", 1.6),
    ("SL-1002", "太阳能感应壁灯", "Solar Motion Sensor Wall Light", "户外照明 > 太阳能灯 > 太阳能壁灯", "4.2–6.9", "CE, RoHS, IP65", 1.3),
    ("SL-1003", "太阳能串灯 10 米", "Solar String Lights 10m", "户外照明 > 太阳能灯 > 太阳能串灯", "3.5–5.2", "CE", 0.6),
    ("SL-2001", "太阳能路灯 100W", "Solar Street Light 100W", "户外照明 > 太阳能灯 > 太阳能路灯", "38–56", "CE, IP66", 1.0),
    ("FL-3001", "LED 投光灯 50W", "LED Flood Light 50W", "户外照明 > LED 投光灯", "6.5–9.8", "CE, RoHS, ETL", 1.1),
    ("CL-4001", "充电露营灯", "Rechargeable Camping Lantern", "户外照明 > 露营灯", "5.6–8.4", "CE, FCC", 0.9),
]

COUNTRIES = ["美国", "德国", "澳大利亚", "英国", "加拿大", "印度", "巴基斯坦", "巴西"]


def _rng(salt: str) -> random.Random:
    return random.Random(f"{date.today().isoformat()}-{salt}")


def week_range(offset: int) -> tuple[date, date]:
    """offset=-1 表示上一个自然周（周一至周日）。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    return monday, monday + timedelta(days=6)


def fmt(d: date) -> str:
    return d.strftime("%Y.%m.%d")


def weekly_metrics(offset: int) -> dict:
    r = random.Random(f"week-{week_range(offset)[0].isoformat()}")
    trend = 1 + 0.03 * (offset + 8)  # 越近越高一点
    expo = int(r.randint(42000, 52000) * trend)
    ctr = r.uniform(0.021, 0.027)
    clicks = int(expo * ctr)
    visitors = int(clicks * r.uniform(0.62, 0.70))
    inquiries = int(visitors * r.uniform(0.042, 0.055))
    tm = int(inquiries * r.uniform(0.6, 0.8))
    orders = max(1, int(inquiries * r.uniform(0.06, 0.1)))
    if offset == -1:  # 上周询盘明显下滑，给复盘和诊断留下问题
        inquiries = int(inquiries * 0.82)
    start, end = week_range(offset)
    return {"time_range": f"{fmt(start)}–{fmt(end)}", "曝光": expo, "点击": clicks, "访客": visitors,
            "询盘": inquiries, "TM 咨询": tm, "订单": orders}


def store_metrics(weeks: int = 2) -> list[dict]:
    return [weekly_metrics(-i) for i in range(weeks, 0, -1)]


def country_breakdown() -> list[dict]:
    r = _rng("country")
    shares = [0.31, 0.16, 0.11, 0.09, 0.07, 0.12, 0.08, 0.06]
    total = weekly_metrics(-1)["询盘"]
    return [{"国家": c, "询盘": max(1, int(total * s * r.uniform(0.9, 1.1)))} for c, s in zip(COUNTRIES, shares)]


def product_ranking(sort_by: str = "询盘", top_n: int = 6) -> list[dict]:
    m = weekly_metrics(-1)
    total_w = sum(p[6] for p in PRODUCTS)
    rows = []
    for sku, cn, en, cat, price, cert, w in PRODUCTS:
        r = random.Random(f"{sku}-{week_range(-1)[0]}")
        share = w / total_w
        expo = int(m["曝光"] * share * r.uniform(0.85, 1.15))
        clicks = int(expo * r.uniform(0.018, 0.03))
        inq = max(0, int(m["询盘"] * share * r.uniform(0.7, 1.3)))
        if sku == "SL-1003":  # 串灯：曝光少，标题和属性不完整
            expo, clicks, inq = int(expo * 0.4), int(clicks * 0.35), max(1, inq // 3)
        rows.append({"SKU": sku, "商品": cn, "英文名": en, "曝光": expo, "点击": clicks, "询盘": inq})
    key = sort_by if sort_by in ("曝光", "点击", "询盘") else "询盘"
    return sorted(rows, key=lambda x: -x[key])[:top_n]


def industry_benchmark() -> dict:
    mine = weekly_metrics(-1)
    return {
        "类目": STORE["main_category"],
        "统计周期": mine["time_range"],
        "口径": "同类目、同会员等级商家的周均值；Top10 为询盘数前 10 名商家的均值（平台聚合数据，不含具体商家）",
        "漏斗": [
            {"指标": "曝光", "本店": mine["曝光"], "行业均值": 38500, "行业 Top10": 126000},
            {"指标": "点击率", "本店": f"{mine['点击'] / mine['曝光']:.2%}", "行业均值": "2.30%", "行业 Top10": "3.10%"},
            {"指标": "访客→询盘转化率", "本店": f"{mine['询盘'] / mine['访客']:.2%}", "行业均值": "4.60%", "行业 Top10": "6.80%"},
            {"指标": "询盘", "本店": mine["询盘"], "行业均值": 31, "行业 Top10": 142},
        ],
        "商品结构": [
            {"项目": "在售商品数", "本店": 86, "行业 Top10": 420},
            {"项目": "近 30 天新发商品", "本店": 3, "行业 Top10": 38},
            {"项目": "带视频的商品占比", "本店": "12%", "行业 Top10": "64%"},
            {"项目": "主力价格带（太阳能庭院灯，USD）", "本店": "2.8–4.5", "行业 Top10": "1.9–3.6"},
        ],
        "运营动作": [
            {"项目": "1 小时内回复率", "本店": "58%", "行业 Top10": "93%"},
            {"项目": "直通车日均花费（元）", "本店": 610, "行业 Top10": 1450},
        ],
    }


# ---------------- 询盘与买家 ----------------
BUYERS = [
    # id, 名字, 公司, 国家, 询盘商品, 价值, 状态, 距今小时, 买家最后一句, 邮箱
    ("B-8821", "Michael Brown", "Brightway Garden Supply", "美国", "SL-1001", "高", "已读未回", 52,
     "Can you do USD 2.5 for 5,000 pcs? We need delivery before March.", "michael.brown@brightway-garden.example"),
    ("B-8830", "Anna Schmidt", "Lichtwerk Handels GmbH", "德国", "SL-1002", "高", "已读未回", 75,
     "Please send the CE certificate and test report first.", "a.schmidt@lichtwerk.example"),
    ("B-8836", "James Wilson", "Outback Living Pty Ltd", "澳大利亚", "SL-2001", "高", "未回复", 9,
     "We have a council tender for 300 solar street lights. What is your best price?", "james@outbackliving.example"),
    ("B-8840", "Sofia Rossi", "Casa Luce SRL", "意大利", "SL-1003", "中", "已读未回", 30,
     "Is the color of the string lights customizable?", "sofia@casaluce.example"),
    ("B-8842", "David Lee", "Northpeak Outdoors", "加拿大", "CL-4001", "中", "未回复", 5,
     "What's the MOQ for custom logo?", "dlee@northpeak.example"),
    ("B-8847", "Raj Patel", "Patel Traders", "印度", "SL-1001", "低", "已回复", 20,
     "Ok, send me price list.", "raj.patel@pateltraders.example"),
    ("B-8851", "Emma Johnson", "Greenfield Hardware", "英国", "FL-3001", "高", "已回复", 14,
     "Thanks, we will check the sample and come back.", "emma@greenfield-hw.example"),
    ("B-8855", "Lucas Martin", "Jardin Plus", "法国", "SL-1002", "中", "已读未回", 100,
     "Do you have UKCA as well? We also sell in the UK.", "lucas@jardinplus.example"),
    ("B-8860", "Ahmed Khan", "Khan Electric", "巴基斯坦", "SL-2001", "低", "未回复", 40,
     "price?", "ahmed@khanelectric.example"),
    ("B-8863", "Olivia Taylor", "Taylor Home Goods", "美国", "CL-4001", "中", "已回复", 60,
     "Can you send a sample to California?", "olivia@taylorhome.example"),
]


def inquiries(days: int = 7, reply_status: str | None = None, value_level: str | None = None, country: str | None = None) -> list[dict]:
    rows = []
    for bid, name, company, ctry, sku, value, status, hours, last, email in BUYERS:
        if hours > days * 24:
            continue
        if reply_status and reply_status not in status and not (reply_status == "未回复" and status == "已读未回"):
            continue
        if value_level and value != value_level:
            continue
        if country and country != ctry:
            continue
        product = next(p for p in PRODUCTS if p[0] == sku)
        rows.append({"买家 ID": bid, "买家": name, "公司": company, "国家": ctry, "询盘商品": f"{sku} {product[1]}",
                     "价值评级": value, "状态": status, "最近互动": f"{hours} 小时前", "买家最后一条": last})
    return rows


def buyer_profile(buyer: str) -> dict | None:
    for bid, name, company, ctry, sku, value, status, hours, last, email in BUYERS:
        if buyer in (bid, name) or buyer.lower() in name.lower():
            return {"买家 ID": bid, "买家": name, "公司": company, "国家": ctry, "邮箱": email, "价值评级": value,
                    "状态": status, "询盘商品": sku, "买家最后一条": last}
    return None


# ---------------- 直通车与全站推 ----------------
CAMPAIGNS = [
    # id, 名称, 类型, 状态, 日预算, 创建距今天数, 推广商品
    ("30021876", "Solar Light-US", "直通车", "在投", 300, 45, ["SL-1001", "SL-1002"]),
    ("30021902", "Street Light-Global", "直通车", "在投", 200, 60, ["SL-2001"]),
    ("30022015", "Flood Light-EU", "全站推", "在投", 150, 30, ["FL-3001"]),
    ("30022140", "Camping Lantern-全站推", "全站推", "在投", 120, 3, ["CL-4001"]),
    ("30021755", "String Lights-AU", "直通车", "暂停", 80, 90, ["SL-1003"]),
]

# 近 14 天：花费(元)、曝光、点击、商机
_CAMPAIGN_14D = {
    "30021876": (3980, 61200, 2140, 9),
    "30021902": (2510, 22800, 610, 14),
    "30022015": (1960, 30500, 820, 12),
    "30022140": (340, 5100, 140, 1),
    "30021755": (0, 0, 0, 0),
}

_KEYWORDS = {
    "30021876": [("solar light", 1460, 2, 2.05), ("solar garden light", 380, 4, 1.80), ("outdoor solar pathway light", 190, 3, 1.35), ("free solar light sample", 110, 0, 1.10)],
    "30021902": [("solar street light", 420, 10, 3.10), ("solar street lamp 100w", 190, 4, 2.40)],
    "30022015": [("led flood light", 560, 8, 1.70), ("flood light 50w", 260, 4, 1.40)],
}

_REGIONS = {
    "30021876": [("美国", 610, 6), ("印度", 520, 0), ("巴基斯坦", 380, 0), ("孟加拉国", 290, 0), ("德国", 170, 2), ("其他", 170, 1)],
    "30021902": [("澳大利亚", 160, 5), ("尼日利亚", 120, 3), ("菲律宾", 110, 3), ("美国", 90, 2), ("其他", 130, 1)],
    "30022015": [("德国", 300, 6), ("英国", 210, 3), ("法国", 160, 2), ("其他", 150, 1)],
}


def campaign_state() -> dict:
    """计划的当前状态（写操作会改它），按会话隔离由调用方处理。"""
    return {c[0]: {"状态": c[3], "日预算": c[4]} for c in CAMPAIGNS}


def campaigns(state: dict | None = None) -> list[dict]:
    state = state or campaign_state()
    today = date.today()
    rows = []
    for cid, name, kind, _, _, age, skus in CAMPAIGNS:
        spend, expo, clicks, opps = _CAMPAIGN_14D[cid]
        s = state[cid]
        rows.append({
            "计划 ID": cid, "计划": name, "类型": kind, "状态": s["状态"], "日预算(元)": s["日预算"],
            "创建日期": fmt(today - timedelta(days=age)), "学习期": "学习期内" if age < 7 else "已结束",
            "推广商品": "、".join(skus), "近14天花费(元)": spend, "曝光": expo, "点击": clicks,
            "点击率": f"{clicks / expo:.2%}" if expo else "—", "商机": opps,
            "商机成本(元)": round(spend / opps) if opps else "—",
        })
    return rows


def keyword_report(cid: str) -> list[dict]:
    return [{"关键词": k, "点击": c, "商机": o, "平均出价(元)": b} for k, c, o, b in _KEYWORDS.get(cid, [])]


def region_report(cid: str) -> list[dict]:
    return [{"地域": r, "点击": c, "商机": o} for r, c, o in _REGIONS.get(cid, [])]


# ---------------- 市场数据 ----------------
HOT_PRODUCTS = [
    # 商品, 国际站搜索热度指数, 近 30 天增速, 供需指数(需求/供给), Amazon 月销量(第三方), Amazon 均价(USD)
    ("太阳能庭院草坪灯", 92, "+18%", 1.4, 182000, 21.9),
    ("太阳能感应壁灯", 88, "+26%", 1.9, 236000, 24.5),
    ("太阳能串灯", 74, "+9%", 0.8, 145000, 18.2),
    ("太阳能路灯（工程）", 69, "+12%", 1.6, 9800, 89.0),
    ("太阳能围栏灯", 61, "+41%", 2.6, 64000, 27.3),
    ("太阳能地插灯（玻璃材质）", 47, "+33%", 2.2, 38000, 32.6),
]


def hot_products() -> list[dict]:
    return [{"商品": n, "国际站热度": h, "近30天增速": g, "供需指数": s} for n, h, g, s, _, _ in HOT_PRODUCTS]


def amazon_intel() -> list[dict]:
    return [{"商品": n, "Amazon 月销量(第三方估算)": v, "Amazon 均价(USD)": p} for n, _, _, _, v, p in HOT_PRODUCTS]


RFQS = [
    ("RFQ-552107", "Solar garden lights, warm white, 4-pack", "美国", "8,000 sets", 6),
    ("RFQ-552133", "Solar street light 60W–100W for municipal project", "肯尼亚", "450 pcs", 10),
    ("RFQ-552158", "Solar fence lights with motion sensor", "澳大利亚", "3,000 pcs", 15),
    ("RFQ-552170", "LED flood light 100W, IP66, ETL listed", "加拿大", "1,200 pcs", 20),
    ("RFQ-552196", "Solar string lights, customizable color box", "德国", "5,000 sets", 26),
    ("RFQ-552214", "Camping lantern rechargeable with power bank", "英国", "2,000 pcs", 31),
]


def rfqs(keyword: str = "") -> list[dict]:
    kw = keyword.lower()
    rows = [{"RFQ 编号": i, "需求": d, "买家国家": c, "数量": q, "发布": f"{h} 小时前"} for i, d, c, q, h in RFQS]
    if kw:
        hit = [r for r in rows if any(w in r["需求"].lower() for w in kw.split())]
        return hit or rows
    return rows


# ---------------- 类目属性 ----------------
CATEGORY_ATTRS = {
    "太阳能庭院灯": ("户外照明 > 太阳能灯 > 太阳能庭院灯", ["品牌", "型号", "光源类型", "功率(W)", "电池类型与容量", "防护等级(IP)", "照明时长(h)", "色温(K)", "认证", "原产地"]),
    "太阳能壁灯": ("户外照明 > 太阳能灯 > 太阳能壁灯", ["品牌", "型号", "光源类型", "功率(W)", "感应方式", "电池类型与容量", "防护等级(IP)", "认证", "原产地"]),
    "太阳能路灯": ("户外照明 > 太阳能灯 > 太阳能路灯", ["品牌", "型号", "功率(W)", "光通量(lm)", "电池类型与容量", "太阳能板功率(W)", "灯杆高度适配(m)", "防护等级(IP)", "工作时长(h)", "认证", "质保期"]),
    "太阳能串灯": ("户外照明 > 太阳能灯 > 太阳能串灯", ["品牌", "型号", "灯珠数量", "长度(m)", "光色", "防护等级(IP)", "认证", "原产地"]),
    "露营灯": ("户外照明 > 露营灯", ["品牌", "型号", "电池容量(mAh)", "充电方式", "亮度档位", "防护等级(IP)", "认证", "原产地"]),
    "投光灯": ("户外照明 > LED 投光灯", ["品牌", "型号", "功率(W)", "光通量(lm)", "输入电压(V)", "防护等级(IP)", "色温(K)", "认证", "质保期"]),
}
