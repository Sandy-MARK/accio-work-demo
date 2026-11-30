"""启动时预置演示知识库：数据库为空、或向量模式（模拟 / 真实）变化时，按清单导入 samples/ 并自动审核通过。

面试官打开链接即可提问，不需要先上传文档。
"""
import shutil

from . import config, ingest, store

SAMPLES = config.ROOT.parent / "samples"
MARK = config.DATA_DIR / "embed_mode.txt"

# 文件名, 知识空间, 知识类型, 适用 Agent, 其他元数据
MANIFEST = [
    ("示例_国际站商品发布规则.md", "kb_platform_rules", "rule", "listing",
     {"source_type": "official_rule", "platform": "alibaba_com", "quality_grade": "reviewed", "effective_from": "2026-07-01"}),
    ("示例_主要市场准入与认证速查.md", "kb_platform_rules", "rule", "market,listing",
     {"source_type": "official_rule", "market": "EU,DE,US,GB,AU", "quality_grade": "reviewed"}),
    ("示例_直通车与全站推产品手册.md", "kb_help", "guide", "ads,store",
     {"source_type": "help_doc", "platform": "alibaba_com", "quality_grade": "reviewed"}),
    ("示例_数据参谋指标口径与运营方法.md", "kb_help", "guide", "store,ads",
     {"source_type": "help_doc", "platform": "alibaba_com", "quality_grade": "reviewed"}),
    ("示例_生意助手标准问答.md", "kb_help", "qa", "common",
     {"source_type": "qa", "platform": "alibaba_com", "quality_grade": "gold"}),
    ("示例_询盘接待策略与话术SOP.md", "kb_team_demo", "guide", "reception",
     {"source_type": "user_upload", "platform": "alibaba_com"}),
    ("示例_店铺商品目录.csv", "kb_team_demo", "data_table", "listing,store",
     {"source_type": "user_upload", "platform": "alibaba_com", "table_kind": "catalog"}),
]


def mode() -> str:
    return "mock" if config.MOCK else f"{config.EMBED_MODEL}-{config.EMBED_DIM}"


def ensure() -> list[str]:
    """返回导入日志。向量模式变化时清空重建，避免模拟向量与真实向量混在一起。"""
    log = []
    if MARK.exists() and MARK.read_text().strip() != mode():
        shutil.rmtree(config.DATA_DIR)
        log.append("向量模式变化，已清空旧知识库")
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    store.init()
    with store.conn() as c:
        n = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    if n:
        return log + [f"知识库已有 {n} 个文档版本，跳过预置"]
    for name, space, kt, agents, extra in MANIFEST:
        path = SAMPLES / name
        m = {"knowledge_space_id": space, "knowledge_type": kt, "business_domain": agents, "language": "zh"} | extra
        try:
            r = ingest.ingest(name, path.read_bytes(), m)
        except Exception as e:  # noqa: BLE001
            log.append(f"{name}：导入失败 {e}")
            continue
        vid = r.get("doc_version_id")
        if r.get("review_status") == "unreviewed" and vid:
            ingest.review(vid, "approve")
        log.append(f"{name}：{r.get('status')}，{r.get('chunk_count')} 块")
    MARK.write_text(mode())
    return log
