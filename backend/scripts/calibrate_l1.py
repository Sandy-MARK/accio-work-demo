"""校准意图识别 L1 阈值：用「换说法」的问题看向量相似度的分数分布（交接文档第 6 节第 2 项）。

每个已接入意图写 3 句和 taxonomy 示例不重复的问法，另有一组「不该被 L1 直接采用」的问题
（未接入意图、同事负责的 Agent、闲聊、超范围），看不同阈值下 L1 的准确率和误采率。

用法（backend 目录下）：PYTHONPATH=. python3 -m scripts.calibrate_l1
只调用向量接口（text-embedding-v4），不调用大模型，费用可忽略。
"""
import json
import sys

from app import config
from app.assistant import understand
from app.assistant.taxonomy import INTENTS

# 意图 → 换说法的问题（不和 taxonomy 示例重复）
PARAPHRASES = {
    "M01": ["户外灯具进口到英国需要做什么检测", "出口澳洲的灯要符合哪些标准", "卖去欧洲的太阳能灯需要 CE 吗"],
    "M02": ["有没有海外买家在求购路灯", "RFQ 市场上最近有什么新需求", "帮我看看有没有人发布采购庭院灯的需求"],
    "M04": ["照明这个类目现在什么产品最火", "国际站上户外灯具卖得最好的是哪几款", "太阳能灯最近买家都在搜什么词"],
    "M05": ["我想上新，户外灯具做什么款比较有机会", "对比亚马逊和国际站，找几个值得开发的灯具", "帮我挑几个太阳能灯的潜力爆款"],
    "S01": ["点击率的计算口径是什么", "数据参谋里的商机数怎么统计的", "曝光和访客分别是什么意思"],
    "S02": ["这两周店铺的数据怎么样", "上个礼拜来了多少询盘", "看一下最近三周的曝光和访客"],
    "S03": ["哪几个产品带来的询盘最多", "点击量排前五的商品是哪些", "我店里表现最好的商品有哪些"],
    "S04": ["给我做个上周的店铺经营报告", "每天早上 9 点推一份经营日报给我", "这个月的店铺数据汇总成月报"],
    "S08": ["我的店和行业优秀商家差在哪些环节", "为什么我的询盘量比行业平均低", "对比一下行业头部，我该补什么"],
    "P01": ["商品标题能写多长", "发布商品有哪些违禁词", "详情页图片有什么规范"],
    "P02": ["太阳能壁灯该发到哪个类目下", "发布串灯需要填写哪些必填项", "露营灯类目的属性要填什么"],
    "P03": ["帮我想几个太阳能路灯的英文标题", "SL-1002 的标题写得不好，帮我改一下", "给庭院灯起个英文名，带上关键词"],
    "C01": ["买家砍价怎么应对", "买家要样品应该怎么回复", "回复询盘有什么技巧"],
    "C02": ["这周有哪些询盘还没回", "列一下德国买家的询盘", "价值高的买家有哪些"],
    "C04": ["帮我给 Michael 回一句我们明天发报价", "把这段话发给 Anna", "替我给那个美国买家发条消息"],
    "C07": ["已读了但没回我的买家怎么办", "有哪些买家需要跟进，帮我写跟进消息", "帮我把一直没回复的询盘跟进一下"],
    "A01": ["直通车是按点击收费的吗", "全站推的出价是系统自动的吗", "推广计划学习期内能改预算吗"],
    "A02": ["各个推广计划这两周花了多少钱", "直通车计划的点击和花费给我看看", "我现在有几个推广计划，数据怎么样"],
    "A03": ["把 Solar Light-US 计划停掉", "露营灯的计划预算调到 300", "重新开启那个暂停的计划"],
    "A04": ["给我一份上周的推广周报", "每周一把推广数据汇总发给我", "上周广告投放的情况做个报告"],
    "A07": ["广告钱花了但没询盘，帮我查查原因", "推广效果不好，帮我诊断一下", "为什么点击很多但是商机很少"],
}

# 未接入的意图也会被识别（然后说明正式版由谁承接），L1 判对即可
UNIMPL = {
    "M03": ["每天把最新的 RFQ 推送给我"],
    "C05": ["这个买家是什么来头，帮我查查"],
    "P06": ["1688 上的商品能一键搬到国际站吗"],
    "S07": ["我家店铺的星级是多少"],
}

# 不该被 L1 直接采用的问题：意图体系里没有对应的二级意图，期望 L1 不达标、交给 L2 判成分派 / 闲聊 / 超范围
NEGATIVES = [
    "帮我做一张白底主图",                # 视觉素材（同事）
    "发到美国的海运费多少",              # 物流履约（同事）
    "我被扣分了怎么申诉",                # 风险合规（同事）
    "店铺首页怎么装修",                  # 店铺装修（同事）
    "你好",                              # 闲聊
    "今天杭州天气怎么样",                # 超范围
    "帮我写一首诗",                      # 超范围
    "推荐一部电影",                      # 超范围
]


def main():
    impl = {c for c, it in INTENTS.items() if it["impl"]}
    assert set(PARAPHRASES) == impl, f"已接入意图不一致：{set(PARAPHRASES) ^ impl}"
    rows = []
    for code, qs in list(PARAPHRASES.items()) + list(UNIMPL.items()):
        for q in qs:
            r = understand.l1(q, None)
            t = r["top3"]
            rows.append({"q": q, "expect": code, "top1": t[0]["code"], "s1": t[0]["score"], "s2": t[1]["score"]})
    neg = []
    for q in NEGATIVES:
        r = understand.l1(q, None)
        t = r["top3"]
        neg.append({"q": q, "top1": t[0]["code"], "s1": t[0]["score"], "s2": t[1]["score"]})

    print(f"模式：{'模拟' if config.MOCK else '真实向量 ' + config.EMBED_MODEL}")
    print("\n== 正例（换说法）==")
    for r in rows:
        ok = "✓" if r["top1"] == r["expect"] else "✗"
        print(f"{ok} {r['expect']}→{r['top1']}  top1={r['s1']:.3f} gap={r['s1'] - r['s2']:.3f}  {r['q']}")
    print("\n== 反例（应交给 L2）==")
    for r in neg:
        print(f"  →{r['top1']}  top1={r['s1']:.3f} gap={r['s1'] - r['s2']:.3f}  {r['q']}")

    print("\n== 阈值扫描 ==  采用率=正例被 L1 直接采用的比例；采用准确率=被采用的正例里意图正确的比例；反例误采=反例被 L1 直接采用的数量")
    print("score  gap   采用率  采用准确率  采用但判错  反例误采")
    grid = []
    for sc in [0.60, 0.65, 0.70, 0.72, 0.75, 0.78, 0.80, 0.85]:
        for gap in [0.02, 0.04, 0.06]:
            acc = [r for r in rows if r["s1"] >= sc and r["s1"] - r["s2"] >= gap]
            right = [r for r in acc if r["top1"] == r["expect"]]
            fa = [r for r in neg if r["s1"] >= sc and r["s1"] - r["s2"] >= gap]
            line = {"score": sc, "gap": gap, "accept": len(acc) / len(rows), "precision": len(right) / len(acc) if acc else 1,
                    "wrong": len(acc) - len(right), "neg_accept": len(fa)}
            grid.append(line)
            print(f"{sc:.2f}  {gap:.2f}  {line['accept']:6.0%}  {line['precision']:9.0%}  {line['wrong']:9d}  {line['neg_accept']:6d}")
    if "--json" in sys.argv:
        print(json.dumps({"rows": rows, "neg": neg, "grid": grid}, ensure_ascii=False))


if __name__ == "__main__":
    main()
