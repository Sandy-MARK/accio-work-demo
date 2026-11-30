---
name: product-title-generation
description: 按发品规范为商品生成 3 版英文标题与 3 个关键词。
  何时使用：卖家要写标题、优化标题、生成关键词。
  何时不用：要完整发布商品（用 material-publish 或 product-link-migration）。
---

## trigger
- 意图：P03 标题与关键词生成

## inputs
- product（必填）：商品名称或 SKU

## steps
1. 调用 product_list 读取商品的英文名、类目、认证与卖点。
2. 调用 market_get_hot_products 获取类目热搜趋势，作为关键词参考。
3. 检索发品规范库中的标题规则（字符上限、禁止堆砌、禁止无关品牌词与绝对化用语）。
4. 生成 3 版英文标题（风格分别侧重卖点、规格、场景）与 3 个关键词。
5. 程序校验：字符数 ≤128、同一词重复不超过 2 次、不含绝对化用语；不通过的标题标红。

## output_template
| 版本 | 英文标题 | 字符数 | 校验 |
- 关键词 3 个
- 每版标题的取舍说明一句话

## constraints
- 不得编造商品没有的认证、材质或参数
- 不写入任何品牌词
