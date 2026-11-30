import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

API_KEY = os.getenv("DASHSCOPE_API_KEY", "")
BASE_URL = os.getenv("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com").rstrip("/")

EMBED_MODEL = "text-embedding-v4"
EMBED_DIM = 1024
EMBED_BATCH = 10

RERANK_MODEL = "qwen3-rerank"
RERANK_TIMEOUT = float(os.getenv("RERANK_TIMEOUT", "2"))
# 没有 API Key 或显式设置 MOCK=1 时进入模拟模式：向量与重排用本地字符统计近似，大模型节点走规则兜底
MOCK = os.getenv("MOCK", "") == "1" or not API_KEY

# PRD 五（三）6：重排得分 ≥0.7 才保留；模拟模式的打分尺度不同，阈值单独设
RERANK_THRESHOLD = float(os.getenv("RERANK_THRESHOLD", "0.3" if MOCK else "0.7"))

RECALL_K = 30          # RRF 融合后保留条数
CHANNEL_K = 20         # 向量、关键词各召回 20 条（PRD 五（三）6）
TOP_K = 5
RRF_K = 60

# 标准问答库：单条 ≥0.85 直答；多条 ≥0.85 且第一、二名差 ≥0.03 取第一；差 <0.03 由用户选；0.70–0.85 给候选并走 RAG
QA_DIRECT = 0.85
QA_GAP = 0.03
QA_SUGGEST = 0.70
QA_TOP_K = 3

CHAT_MODEL = os.getenv("CHAT_MODEL", "qwen-plus")          # 回复生成
FAST_MODEL = os.getenv("FAST_MODEL", "qwen3.8-flash")      # 改写、意图兜底、槽位
REASON_MODEL = os.getenv("REASON_MODEL", "qwen3.8-max")    # ReAct 规划、反思与报告
CHAT_TIMEOUT = float(os.getenv("CHAT_TIMEOUT", "60"))
CHAT_HISTORY = 4

CRAWL_MAX_PAGES = 30

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "kb.sqlite3"

# 意图识别 L1（演示版用向量相似度代替 BERT）：最高分与第一、二名差值同时达标才直接采用。
# 2026-11-30 用 67 句换说法的问题校准（scripts/calibrate_l1.py）：0.78 / 0.04 时 L1 直接采用 46%、采用的全部正确，
# 闲聊与超范围问题无误采；降到 0.75 起开始出现误判，且误判会进入 ReAct 诊断。其余交给 L2 大模型。
INTENT_L1_SCORE = float(os.getenv("INTENT_L1_SCORE", "0.78"))
INTENT_L1_GAP = float(os.getenv("INTENT_L1_GAP", "0.04"))
# 意图识别 L2（大模型）：先过阈值 0.85，再比第一、二名差值 0.05（PRD 五（三）2.3）
INTENT_L2_SCORE = 0.85
INTENT_L2_GAP = 0.05

# 公开部署：访问码、限流、每日调用上限；PUBLIC_MODE=1 时知识库写接口需要管理口令
ACCESS_CODE = os.getenv("ACCESS_CODE", "")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
PUBLIC_MODE = os.getenv("PUBLIC_MODE", "") == "1"
RATE_PER_IP = int(os.getenv("RATE_PER_IP", "30"))          # 每个 IP 每 10 分钟
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "400"))         # 全站每天的提问上限
