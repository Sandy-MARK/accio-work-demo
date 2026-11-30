"""MCP 工具能力注册表（演示版）。登记字段与 PRD 五（三）4.1 一致；工具实现读写的是虚构的演示店铺数据。

写操作（rw=write）不会被直接执行：管线先生成确认卡，商家点「确认」后才调用，执行后回查结果。
"""
from . import demo_data as D


class ToolError(Exception):
    pass


ROLES = {
    "owner": {"label": "主账号（老板）", "permissions": {"数据查看", "商品管理", "询盘查看", "询盘回复", "直通车管理"}},
    "staff": {"label": "子账号（业务员小王，无直通车与消息发送权限）", "permissions": {"数据查看", "商品管理", "询盘查看"}},
}


def _metrics(args, ctx):
    weeks = int(args.get("weeks") or 2)
    weeks = max(1, min(weeks, 8))
    rows = D.store_metrics(weeks)
    out = {"数据": rows, "口径": "按自然周（周一至周日）统计；环比 =（本周 − 上一周）÷ 上一周"}
    if len(rows) >= 2:
        a, b = rows[-1], rows[-2]
        out["环比"] = {k: f"{(a[k] - b[k]) / b[k]:+.1%}" for k in ("曝光", "点击", "访客", "询盘", "TM 咨询", "订单") if b[k]}
    if args.get("by_country"):
        out["上周询盘国家分布"] = D.country_breakdown()
    return out


def _ranking(args, ctx):
    return {"统计周期": D.weekly_metrics(-1)["time_range"], "排行": D.product_ranking(args.get("sort_by") or "询盘", int(args.get("top_n") or 6))}


def _benchmark(args, ctx):
    return D.industry_benchmark()


def _category(name: str):
    for k, v in D.CATEGORY_ATTRS.items():
        if k in name:
            return k, v
    for sku, cn, en, cat, *_ in D.PRODUCTS:
        if sku.lower() in name.lower() or cn in name:
            for k, v in D.CATEGORY_ATTRS.items():
                if v[0] == cat or k in cn:
                    return k, v
    aliases = {"草坪灯": "太阳能庭院灯", "庭院灯": "太阳能庭院灯", "壁灯": "太阳能壁灯", "路灯": "太阳能路灯", "串灯": "太阳能串灯",
               "灯串": "太阳能串灯", "营地灯": "露营灯", "帐篷灯": "露营灯", "泛光灯": "投光灯", "flood": "投光灯", "camping": "露营灯"}
    for a, k in aliases.items():
        if a in name.lower():
            return k, D.CATEGORY_ATTRS[k]
    return None, None


def _category_attrs(args, ctx):
    k, v = _category(args.get("product") or "")
    if not k:
        raise ToolError(f"没有匹配到「{args.get('product')}」对应的类目，演示类目库只包含户外照明下的 6 个类目")
    return {"商品": args.get("product"), "推荐类目": v[0], "必填属性": v[1], "说明": "类目与属性为演示数据，正式版以国际站商品中心返回为准"}


def _product_list(args, ctx):
    sku = (args.get("sku") or "").upper()
    rows = [{"SKU": s, "商品": cn, "英文名": en, "类目": cat, "FOB 价格带(USD)": price, "已有认证": cert}
            for s, cn, en, cat, price, cert, _ in D.PRODUCTS]
    if sku:
        rows = [r for r in rows if r["SKU"] == sku] or rows
    return {"商品": rows}


def _inquiries(args, ctx):
    rows = D.inquiries(int(args.get("days") or 7), args.get("reply_status"), args.get("value_level"), args.get("country"))
    count = lambda key: {v: sum(1 for r in rows if r[key] == v) for v in dict.fromkeys(r[key] for r in rows)}
    # 计数由程序完成，模型只引用，不自己数（确定性的事交给脚本）
    return {"筛选条件": {k: v for k, v in args.items() if v}, "买家": rows, "数量": len(rows),
            "按价值评级统计": count("价值评级"), "按状态统计": count("状态")}


def _buyer(args, ctx):
    p = D.buyer_profile(args.get("buyer") or "")
    if not p:
        raise ToolError(f"没有找到买家「{args.get('buyer')}」")
    return p


def _send(args, ctx):
    p = D.buyer_profile(args.get("buyer") or "")
    if not p:
        raise ToolError(f"没有找到买家「{args.get('buyer')}」")
    ctx.setdefault("sent", []).append({"buyer": p["买家"], "content": args.get("content", "")})
    return {"结果": "已发送", "买家": f"{p['买家']}（{p['公司']}）", "回查": "TradeManager 对话中已出现该消息（演示）"}


def _campaigns(args, ctx):
    rows = D.campaigns(ctx.get("campaigns"))
    ids = args.get("campaign_ids") or []
    if ids:
        rows = [r for r in rows if r["计划 ID"] in ids or r["计划"] in ids] or rows
    start = D.fmt(D.date.today() - D.timedelta(days=14))
    return {"统计周期": f"{start}–{D.fmt(D.date.today() - D.timedelta(days=1))}（近 14 天）", "计划": rows,
            "口径": "商机 = 推广带来的询盘与 TM 咨询；商机成本 = 花费 ÷ 商机"}


def _find_campaign(key: str, ctx) -> dict:
    rows = D.campaigns(ctx.get("campaigns"))
    for r in rows:
        if key and (key == r["计划 ID"] or key.lower() in r["计划"].lower()):
            return r
    raise ToolError(f"没有找到推广计划「{key}」")


def _keywords(args, ctx):
    c = _find_campaign(args.get("campaign_id", ""), ctx)
    return {"计划": c["计划"], "关键词": D.keyword_report(c["计划 ID"])}


def _regions(args, ctx):
    c = _find_campaign(args.get("campaign_id", ""), ctx)
    return {"计划": c["计划"], "地域": D.region_report(c["计划 ID"])}


def _set_status(args, ctx):
    c = _find_campaign(args.get("campaign_id", ""), ctx)
    status = args.get("status")
    if status not in ("暂停", "在投"):
        raise ToolError("status 只能是「暂停」或「在投」")
    ctx["campaigns"][c["计划 ID"]]["状态"] = status
    after = _find_campaign(c["计划 ID"], ctx)
    return {"结果": "已执行", "计划": c["计划"], "回查状态": after["状态"]}


def _set_budget(args, ctx):
    c = _find_campaign(args.get("campaign_id", ""), ctx)
    b = float(args.get("daily_budget") or 0)
    if b < 50:
        raise ToolError("日预算不能低于 ¥50")
    ctx["campaigns"][c["计划 ID"]]["日预算"] = int(b)
    after = _find_campaign(c["计划 ID"], ctx)
    return {"结果": "已执行", "计划": c["计划"], "回查日预算(元)": after["日预算(元)"]}


def _rfq(args, ctx):
    return {"RFQ": D.rfqs(args.get("keyword") or ""), "说明": "近 48 小时发布、与主营类目相关的 RFQ（演示数据）"}


def _hot(args, ctx):
    return {"类目": args.get("category") or "户外照明", "热卖商品": D.hot_products(), "统计周期": "近 30 天",
            "说明": "供需指数 = 买家需求 ÷ 卖家供给，大于 1 表示供不应求（演示数据）"}


def _amazon(args, ctx):
    return {"关键词": args.get("keyword") or "solar light", "数据": D.amazon_intel(), "来源": "第三方市场数据服务（演示数据）"}


# tool_name: (函数, 描述, 读写, 所需权限, 适用 Agent, 参数说明)
REGISTRY = {
    "advisor_get_store_metrics": (_metrics, "查询本店按周的曝光、点击、访客、询盘、TM 咨询、订单及环比。不用于商品排行（用 advisor_get_product_ranking）",
                                  "read", "数据查看", ["store", "ads"], {"weeks": "统计最近几周，默认 2", "by_country": "是否返回询盘国家分布"}),
    "advisor_get_product_ranking": (_ranking, "查询本店商品按曝光、点击、询盘的排行", "read", "数据查看", ["store", "market"],
                                    {"sort_by": "曝光 / 点击 / 询盘", "top_n": "返回前几名"}),
    "advisor_get_industry_benchmark": (_benchmark, "查询同类目行业均值与 Top10 的漏斗、商品结构与运营指标（平台聚合数据）", "read", "数据查看", ["store"], {}),
    "product_list": (_product_list, "查询本店已发商品与基础信息", "read", "商品管理", ["listing", "store"], {"sku": "商品 SKU，可空"}),
    "product_get_category_attributes": (_category_attrs, "按商品名称推荐国际站类目，并返回该类目的必填属性", "read", "商品管理", ["listing"],
                                        {"product": "商品名称或 SKU"}),
    "inquiry_list": (_inquiries, "按时间、回复状态、价值评级、国家筛选询盘买家", "read", "询盘查看", ["reception"],
                     {"days": "近几天", "reply_status": "未回复 / 已读未回 / 已回复", "value_level": "高 / 中 / 低", "country": "国家"}),
    "buyer_get_profile": (_buyer, "查询单个买家的平台画像与最近消息", "read", "询盘查看", ["reception"], {"buyer": "买家名字或 ID"}),
    "message_send": (_send, "向买家发送消息（写操作，必须经确认卡）", "write", "询盘回复", ["reception"],
                     {"buyer": "买家名字或 ID", "content": "消息内容"}),
    "ads_get_campaign_report": (_campaigns, "查询推广计划近 14 天的花费、曝光、点击、商机、商机成本与学习期状态", "read", "数据查看", ["ads", "store"],
                                {"campaign_ids": "计划 ID 或名称列表，空表示全部"}),
    "ads_get_keyword_report": (_keywords, "查询单个推广计划的关键词点击、商机与出价", "read", "数据查看", ["ads"], {"campaign_id": "计划 ID 或名称"}),
    "ads_get_region_report": (_regions, "查询单个推广计划的地域点击与商机", "read", "数据查看", ["ads"], {"campaign_id": "计划 ID 或名称"}),
    "ads_update_campaign_status": (_set_status, "暂停或启用推广计划（写操作，必须经确认卡）。不用于调预算", "write", "直通车管理", ["ads"],
                                   {"campaign_id": "计划 ID 或名称", "status": "暂停 / 在投"}),
    "ads_update_budget": (_set_budget, "调整推广计划日预算（写操作，必须经确认卡），日预算 ≥ ¥50。不用于暂停计划", "write", "直通车管理", ["ads"],
                          {"campaign_id": "计划 ID 或名称", "daily_budget": "新日预算（元）"}),
    "rfq_search": (_rfq, "检索 RFQ 市场上与关键词相关的采购需求", "read", "数据查看", ["market"], {"keyword": "英文或中文关键词"}),
    "market_get_hot_products": (_hot, "查询国际站类目热卖商品、搜索热度与供需指数", "read", "数据查看", ["market", "listing"], {"category": "类目"}),
    "market_intel_amazon": (_amazon, "查询 Amazon 类目销量与均价（第三方数据）", "read", "数据查看", ["market"], {"keyword": "关键词"}),
}

# 对卖家展示时用业务描述代替工具名（PRD 五（三）8.1 泄露内部信息）
BIZ_NAME = {
    "advisor_get_store_metrics": "店铺核心指标", "advisor_get_product_ranking": "商品表现排行", "advisor_get_industry_benchmark": "行业标杆数据",
    "product_list": "商品列表", "product_get_category_attributes": "类目与必填属性", "inquiry_list": "询盘与买家筛选",
    "buyer_get_profile": "买家画像", "message_send": "买家消息发送", "ads_get_campaign_report": "推广计划报表",
    "ads_get_keyword_report": "关键词报表", "ads_get_region_report": "地域报表", "ads_update_campaign_status": "计划启停",
    "ads_update_budget": "日预算调整", "rfq_search": "RFQ 商机", "market_get_hot_products": "国际站热卖商品", "market_intel_amazon": "海外电商数据",
}


def describe(names: list[str]) -> str:
    return "\n".join(f"- {n}：{REGISTRY[n][1]}；参数 {REGISTRY[n][5] or '无'}" for n in names)


def check_permission(name: str, role: str) -> str | None:
    need = REGISTRY[name][3]
    if need not in ROLES[role]["permissions"]:
        return need
    return None


def call(name: str, args: dict, ctx: dict) -> dict:
    if name not in REGISTRY:
        raise ToolError(f"未登记的工具：{name}")
    return REGISTRY[name][0](args or {}, ctx)
