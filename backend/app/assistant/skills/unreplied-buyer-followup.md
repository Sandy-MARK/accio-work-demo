---
name: unreplied-buyer-followup
description: 筛选未回复 / 已读未回的买家，分析原因并生成英文跟进话术，发送前必须确认。
  何时使用：卖家要跟进没回复、已读不回的买家。
  何时不用：只想看询盘列表（用 inquiry_list）；激活 30 天以上无互动的老买家（用 lost-buyer-reactivation）。
---

## trigger
- 意图：C07 未回复 / 已读未回买家跟进；前置条件：子账号有询盘查看权限

## inputs
- days（选填）：近几天，默认 7
- value_level（选填）：买家价值评级

## steps
1. 调用 inquiry_list 筛选状态为「已读未回」或「未回复」的买家，按价值评级排序，最多取 3 位。
2. 读取每位买家的最后一条消息（buyer_get_profile）。
3. 检索接待话术库中「已读未回跟进」「报价」「买家嫌贵」等场景的策略。
4. 为每位买家判断未回复的可能原因，生成 1 版英文跟进话术（提供新信息，不只问 Any update）。
5. 卖家选择「发送」后，展示确认卡；确认后调用 message_send，并回查。

## confirm_points
- 第 5 步：发送前必须确认

## output_template
- 每位买家：国家、询盘商品、价值评级、最后一条消息、可能原因、跟进话术

## constraints
- 不自动发送
- 不展示买家完整邮箱与电话
- 价格、认证等信息只能使用商品资料中已有的内容
- 不在话术里承诺具体成交价、折扣、交期或起订量（需要业务员确认）；要报价时写「[报价由业务员填写]」占位
- 不写「已附上 / attached」等附件说法（附件需业务员在 TradeManager 中上传），改为「can share upon request」
