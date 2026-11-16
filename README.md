# Accio Work · 国际站生意助手演示

阿里巴巴国际站生意助手 **5 个业务 Agent**（市场洞察、店铺分析、商品发品、客户接待、营销投放）的可运行原型，对应 PRD《阿里巴巴国际站生意助手 Agent 矩阵》。

在 Accio Work 工作台里选择「国际站生意助手」，可以直接用自然语言提问：系统先做风控和改写，再识别意图、分派到对应 Agent，按 RAG / Tool Use / Skill / ReAct 四种方式承接。每条回答都可以展开「查看链路」，逐步看到每个节点的输入、输出、耗时与所用模型。

> 店铺、询盘、推广与市场数据全部为虚构的演示数据（演示店铺：明川户外照明）；知识库文档为演示整理，不代表国际站正式规则。

## 在线链路

```
风控 → Query 改写 → 意图识别（L1 向量分类 → L2 大模型 → 澄清）→ 路由 → 槽位提取 → 权限校验 → 执行 → 后处理
                                                                              ├─ RAG：FAQ → 元数据过滤 → 向量 + 关键词召回 → RRF → 重排 → 父块回填 → 逐句溯源
                                                                              ├─ Tool Use：读操作直接执行；写操作先出确认卡，确认后执行并回查
                                                                              ├─ Skill：渐进式加载 SKILL.md，按步骤调用工具，按模板输出
                                                                              └─ ReAct：Planner → Executor → Reflector → Reporter
```

| 节点 | 演示实现 | PRD 章节 |
|-|-|-|
| 前置风控 | 提示词注入、越权查询、违禁品、规避规则、批量导出买家隐私 5 类规则 | 五（三）0 |
| Query 改写 | 指代消解、上下文继承、多诉求拆分、相对时间标准化（`qwen3.8-flash`） | 五（三）1 |
| 意图识别 | 42 个二级意图。L1 用 `text-embedding-v4` 与意图示例的相似度代替 BERT；未达标交给 L2 大模型（阈值 0.85、差值 0.05）；仍不确定时给澄清选项 | 五（三）2 |
| Agent 分派 | 未选 Agent 时自动分派；已选 Agent 但问题属于其他 Agent 时提示切换；同事负责的 4 个 Agent 只提示分派 | 三（三）3 |
| 槽位与记忆 | 必填缺失时追问；「预算最高的那个」先查询再确定；短期记忆保存对话、槽位与提到过的买家和计划 | 五（三）5 |
| 权限 | 主账号可用全部能力；子账号无直通车管理与消息发送权限 | 三（一）2 |
| RAG | 6 份知识文档 + 标准 QA；FAQ ≥0.85 直答；重排 ≥0.7 才进入生成；无依据时不凭常识作答 | 五（三）6、7 |
| Tool Use | 16 个演示 MCP 工具（能力注册表含描述、读写类型、所需权限、适用 Agent） | 五（三）4 |
| 写操作 | 暂停 / 启用计划、调整日预算、发送买家消息、创建定时任务，均需确认卡 | 五（三）4.3 |
| Skill | 5 个 SKILL.md：热销爆品洞察、经营周报、英文标题生成、已读未回跟进、投放周报 | 五（四） |
| ReAct | 投放诊断优化（A07）、店铺与行业标杆差距分析（S08）；最多 10 步、2 轮反思（`qwen3.8-max`） | 五（五） |
| 后处理 | 数字一致性校验、买家联系方式脱敏、内部工具名替换、效果承诺与「未确认称已执行」检查 | 五（三）8 |

42 个二级意图中，演示版接入了 21 个，其余意图能识别与路由，并说明正式版的承接方式。

## 运行

需要 Python 3.10+ 和一个[阿里云百炼](https://bailian.console.aliyun.com) API Key。不填 Key 时进入模拟模式（向量与重排用本地近似，大模型节点走规则兜底），可以离线体验链路。

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # 填入 DASHSCOPE_API_KEY
uvicorn app.main:app --port 8000
```

打开 `http://localhost:8000` 是工作台，`http://localhost:8000/admin/` 是知识库后台。首次启动会自动导入 `samples/` 中的演示知识库。

部署到云服务器见 [deploy/部署指南.md](deploy/部署指南.md)。

## 目录

```
backend/app/
  assistant/
    pipeline.py     在线链路编排
    guard.py        前置风控与后处理
    understand.py   改写、意图识别、槽位提取
    taxonomy.py     5 个 Agent、42 个二级意图
    execute.py      RAG、Tool Use、写操作确认、Skill
    react.py        Planner → Executor → Reflector → Reporter
    tools.py        MCP 工具能力注册表（演示版）
    demo_data.py    演示店铺数据
    memory.py       短期记忆与店铺档案
    llm.py          按节点选模型与降级
    skills/*.md     SKILL.md
  search.py         混合检索（知识库链路）
  ingest.py …       入库：解析、分块、向量化
  seed.py           启动时预置演示知识库
backend/scripts/record_replays.py   录制示例对话
web/dist/live.js    工作台接入国际站生意助手
web/dist/replays.html  示例对话（服务不可用时查看）
frontend/           知识库后台（React，构建产物在 frontend/dist）
samples/            演示知识库
```
