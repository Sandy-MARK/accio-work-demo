---
name: store-report-scheduler
description: 生成本店经营日报 / 周报 / 月报，可设置为定时推送。
  何时使用：卖家要经营报告，或要求定时发送经营报告。
  何时不用：只问某个指标（用 advisor_get_store_metrics）；要找差距原因（S08 ReAct）。
---

## trigger
- 意图：S04 经营日报 / 周报 / 月报推送；前置条件：店铺已授权

## inputs
- report_type（必填）：日报 / 周报 / 月报
- schedule（选填）：定时推送时间，缺省读取长期记忆中的报告偏好

## steps
1. 调用 advisor_get_store_metrics 获取最近 2 个周期的核心指标与询盘国家分布。
2. 调用 advisor_get_product_ranking 获取商品询盘排行。
3. period-compare：按统一口径计算环比（由程序完成）。
4. 异常识别：环比绝对值 ≥10% 的指标标记为异常（由程序完成）。
5. 按 output_template 生成报告。
6. 卖家要求定时推送时，展示定时任务设置卡，确认后创建。

## confirm_points
- 第 6 步：创建定时任务前必须确认，展示频率、时间、推送渠道与预估单次积分

## output_template
- 一句话结论
- 核心指标表（本期、上期、环比）
- 异常与可能原因（只基于数据，原因写成「可能」）
- 商品与国家表现
- 下周建议（2–3 条，附对应 Agent）

## constraints
- 数字必须来自工具返回，不估算
- 不自动执行任何写操作
