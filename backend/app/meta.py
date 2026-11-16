"""元数据取值、知识空间与检索身份。取值与 PRD 6.2 元数据字典一致；用列表保证前端下拉顺序。"""
from .chunk import STRATEGIES

OPTIONS = {
    "knowledge_space_id": [
        ("kb_platform_rules", "平台规则库"),
        ("kb_help", "官方说明与标准 QA"),
        ("kb_team_demo", "商家团队库（演示店铺）"),
        ("kb_user_demo", "个人知识库"),
    ],
    "knowledge_type": [(k, v["label"]) for k, v in STRATEGIES.items()],
    "table_kind": [("catalog", "商品目录"), ("price", "价格表"), ("freight", "运价表"), ("cost", "成本表")],
    "source_type": [
        ("official_rule", "平台官方规则"),
        ("help_doc", "官方帮助"),
        ("user_upload", "商家上传"),
        ("qa", "标准问答"),
        ("case", "案例"),
        ("web", "公开网页"),
    ],
    "platform": [
        ("general", "通用"),
        ("1688", "1688"),
        ("alibaba_com", "Alibaba.com"),
        ("amazon", "Amazon"),
        ("shopify", "Shopify"),
        ("tiktok_shop", "TikTok Shop"),
        ("unknown", "未知"),
    ],
    "market": [
        ("unknown", "未知"),
        ("US", "美国"),
        ("CN", "中国"),
        ("CA", "加拿大"),
        ("GB", "英国"),
        ("DE", "德国"),
        ("JP", "日本"),
        ("EU", "欧盟"),
        ("AU", "澳大利亚"),
        ("FR", "法国"),
    ],
    "language": [("zh", "中文"), ("en", "英语"), ("ja", "日语"), ("de", "德语"), ("fr", "法语"), ("es", "西班牙语")],
    # 适用 Agent（PRD 五（二）3.1 applicable_agents）：检索前按当前 Agent 过滤
    "business_domain": [
        ("market", "市场洞察"),
        ("store", "店铺分析"),
        ("listing", "商品发品"),
        ("reception", "客户接待"),
        ("ads", "营销投放"),
        ("common", "全部 Agent"),
    ],
    "access_level": [
        ("public", "公开"),
        ("internal", "平台内部"),
        ("enterprise", "企业全员"),
        ("department", "指定部门"),
        ("private", "仅本人"),
    ],
    "dept_ids": [("sales", "销售部"), ("finance", "财务部"), ("operations", "运营部")],
    "quality_grade": [("gold", "黄金"), ("reviewed", "已审核"), ("candidate", "候选"), ("to_recheck", "待复核")],
    "risk_level": [("normal", "一般"), ("notice", "提示"), ("high", "高风险"), ("prohibited", "禁止")],
    "review_status": [("unreviewed", "待审核"), ("approved", "已审核"), ("rejected", "已驳回")],
    "pii_level": [("none", "无"), ("high", "高")],
}
OPTION_KEYS = {f: {k for k, _ in v} for f, v in OPTIONS.items()}

# 知识层、默认权限、可选权限（只能比默认更严）、是否需审核后才可检索
SPACES = {
    "kb_platform_rules": {"layer": "平台公共知识层", "access": ["public", "internal"], "review": True},
    "kb_help": {"layer": "平台公共知识层", "access": ["public", "internal"], "review": True},
    "kb_team_demo": {"layer": "企业私域知识层", "access": ["enterprise", "department"], "review": False},
    "kb_user_demo": {"layer": "个人知识层", "access": ["private"], "review": False},
}

# 检索身份：主账号与子账号对知识库的可见范围相同，差别在工具权限（见 assistant/tools.py）
ROLES = {
    "owner": {
        "label": "主账号（老板）",
        "access": {"public", "enterprise", "department", "private"},
        "dept": "operations",
        "exclude_pii": False,
    },
    "staff": {
        "label": "子账号（业务员）",
        "access": {"public", "enterprise", "department"},
        "dept": "sales",
        "exclude_pii": False,
    },
}


def label(field: str, value: str) -> str:
    return dict(OPTIONS[field]).get(value, value)
