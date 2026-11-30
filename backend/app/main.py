import time
from collections import defaultdict, deque
from datetime import date

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import bailian, config, crawl, ingest, meta, search, seed, store, tables
from .assistant import demo_data, pipeline, taxonomy, tools
from .assistant.llm import USAGE
from .chunk import STRATEGIES

app = FastAPI(title="Accio Work · 国际站生意助手演示")
SEED_LOG = seed.ensure()

# ------------------------------------------------------------------ 访问控制与限流（公开部署用）
_hits: dict[str, deque] = defaultdict(deque)
_daily = {"date": "", "count": 0}
LIMITED = {("POST", "/api/assistant"), ("POST", "/api/search")}
ADMIN_WRITE = ("/api/docs", "/api/crawl")


def _ip(req: Request) -> str:
    return (req.headers.get("x-real-ip") or req.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (req.client.host if req.client else "?"))


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    code = request.query_params.get("code")
    if config.ACCESS_CODE and code == config.ACCESS_CODE and request.method == "GET" and not path.startswith("/api/"):
        resp = RedirectResponse(path)
        resp.set_cookie("ac", code, max_age=30 * 24 * 3600, httponly=True, samesite="lax")
        return resp
    if config.ACCESS_CODE and path.startswith("/api/") and path != "/api/health":
        if request.cookies.get("ac") != config.ACCESS_CODE and request.headers.get("x-access-code") != config.ACCESS_CODE:
            return JSONResponse({"detail": "需要访问码：请使用分享给你的完整链接打开"}, status_code=401)
    if config.PUBLIC_MODE and request.method in ("POST", "DELETE") and path.startswith(ADMIN_WRITE):
        if not config.ADMIN_TOKEN or request.headers.get("x-admin-token") != config.ADMIN_TOKEN:
            return JSONResponse({"detail": "公开演示环境下知识库为只读，上传、删除与抓取已关闭"}, status_code=403)
    if (request.method, path) in LIMITED:
        now = time.time()
        q = _hits[_ip(request)]
        while q and now - q[0] > 600:
            q.popleft()
        if len(q) >= config.RATE_PER_IP:
            return JSONResponse({"detail": "提问太频繁了，请 10 分钟后再试"}, status_code=429)
        today = date.today().isoformat()
        if _daily["date"] != today:
            _daily.update(date=today, count=0)
        if _daily["count"] >= config.DAILY_LIMIT:
            return JSONResponse({"detail": "今天的演示调用额度已用完，可以先看示例对话"}, status_code=429)
        q.append(now)
        _daily["count"] += 1
    return await call_next(request)


@app.get("/api/health")
def health():
    return {"ok": True, "mock": config.MOCK, "seed": SEED_LOG, "usage": USAGE, "today": _daily}

MAX_SIZE = 20 * 1024 * 1024


@app.get("/api/meta")
def get_meta():
    return {
        "options": meta.OPTIONS,
        "spaces": meta.SPACES,
        "strategies": STRATEGIES,
        "roles": {k: v["label"] for k, v in meta.ROLES.items()},
        "table_fields": {k: [[key, label] for key, label, _ in v] for k, v in tables.FIELDS.items()},
        "crawl_modes": crawl.MODES,
        "models": {"embedding": config.EMBED_MODEL, "dimensions": config.EMBED_DIM, "rerank": config.RERANK_MODEL},
        "retrieval": {
            "recall_k": config.RECALL_K,
            "top_k": config.TOP_K,
            "threshold": config.RERANK_THRESHOLD,
            "rerank_timeout_s": config.RERANK_TIMEOUT,
            "qa_direct": config.QA_DIRECT,
            "qa_gap": config.QA_GAP,
            "qa_suggest": config.QA_SUGGEST,
        },
        "api_key_configured": bool(config.API_KEY),
    }


@app.get("/api/docs")
def list_docs():
    with store.conn() as c:
        rows = c.execute("SELECT * FROM docs ORDER BY created_at DESC").fetchall()
        counts = {}
        for sql in (
            "SELECT doc_version_id, COUNT(*) FROM chunks WHERE kind != 'parent' GROUP BY doc_version_id",
            "SELECT doc_version_id, COUNT(*) FROM table_rows GROUP BY doc_version_id",
            "SELECT doc_version_id, COUNT(*) FROM qa_units GROUP BY doc_version_id",
        ):
            counts[sql.split("FROM ")[1].split()[0]] = dict(c.execute(sql).fetchall())
    out = []
    for r in rows:
        d = ingest.summary(store.row(r))
        vid = d["doc_version_id"]
        d["chunk_count"] = counts["chunks"].get(vid, 0)
        d["row_count"] = counts["table_rows"].get(vid, 0)
        d["qa_count"] = counts["qa_units"].get(vid, 0)
        out.append(d)
    return out


@app.get("/api/docs/{version_id}")
def get_doc(version_id: str):
    with store.conn() as c:
        d = store.row(c.execute("SELECT * FROM docs WHERE doc_version_id = ?", (version_id,)).fetchone())
        if not d:
            raise HTTPException(404, "文档不存在")
        chunks = [
            {k: v for k, v in store.row(r).items() if k != "embedding"} | {"embedded": r["embedding"] is not None}
            for r in c.execute("SELECT * FROM chunks WHERE doc_version_id = ? ORDER BY seq", (version_id,))
        ]
        rows = [store.row(r) for r in c.execute(
            "SELECT sheet, row_no, data FROM table_rows WHERE doc_version_id = ? ORDER BY sheet, row_no LIMIT 500",
            (version_id,),
        )]
        units = [
            {k: v for k, v in store.row(r).items() if k != "embeddings"} | {"embedded": r["embeddings"] is not None}
            for r in c.execute("SELECT * FROM qa_units WHERE doc_version_id = ? ORDER BY qa_id", (version_id,))
        ]
    if d["table_kind"]:
        for r in rows:
            r["row_status"] = tables.row_status(d["table_kind"], r["data"]["fields"]) \
                if d["table_kind"] in ("price", "freight") else "active"
    return ingest.summary(d) | {"parsed_md": d["parsed_md"], "chunks": chunks, "table_rows": rows, "qa_units": units}


def _run(fn, *args):
    try:
        return fn(*args)
    except bailian.BailianError as e:
        raise HTTPException(502, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/docs/{version_id}")
def delete_doc(version_id: str):
    _run(ingest.delete, version_id)
    return {"ok": True}


@app.post("/api/docs")
async def upload(
    file: UploadFile = File(...),
    knowledge_space_id: str = Form(...),
    knowledge_type: str = Form(...),
    table_kind: str = Form(""),
    source_type: str = Form("user_upload"),
    platform: str = Form("general"),
    market: str = Form("unknown"),
    language: str = Form("zh"),
    business_domain: str = Form(...),
    access_level: str = Form(""),
    dept_ids: str = Form(""),
    quality_grade: str = Form("candidate"),
    risk_level: str = Form("normal"),
    effective_from: str = Form(""),
    expires_at: str = Form(""),
):
    data = await file.read()
    if len(data) > MAX_SIZE:
        raise HTTPException(400, "单个文件不能超过 20 MB")
    m = {k: v for k, v in locals().items() if k in ingest.FIELDS}
    return _run(ingest.ingest, file.filename or "未命名", data, m)


@app.post("/api/docs/{version_id}/reindex")
def reindex(version_id: str):
    _run(ingest.reembed, version_id)
    return {"ok": True}


class ReviewReq(BaseModel):
    action: str


@app.post("/api/docs/{version_id}/review")
def review(version_id: str, req: ReviewReq):
    if req.action not in ("approve", "reject"):
        raise HTTPException(400, "action 只能是 approve 或 reject")
    return _run(ingest.review, version_id, req.action)


class CrawlReq(BaseModel):
    url: str
    mode: str = "page"
    meta: dict


@app.get("/api/crawl")
def list_crawl():
    return crawl.list_sources()


@app.post("/api/crawl")
def create_crawl(req: CrawlReq):
    return _run(crawl.create, req.url.strip(), req.mode, req.meta)


@app.post("/api/crawl/{source_id}/run")
def run_crawl(source_id: str):
    return _run(crawl.run, source_id)


class SearchReq(BaseModel):
    query: str
    role: str = "owner"
    platform: str | None = None
    market: str | None = None
    agent: str | None = None


@app.post("/api/search")
def do_search(req: SearchReq):
    if not req.query.strip():
        raise HTTPException(400, "请输入问题")
    if req.role not in meta.ROLES:
        raise HTTPException(400, "未知身份")
    return _run(search.search, req.query.strip(), req.role, req.platform or None, req.market or None, req.agent or None)


class AssistantReq(BaseModel):
    query: str = ""
    session_id: str | None = None
    agent: str = "auto"
    role: str = "owner"
    intent: str | None = None
    confirm: dict | None = None


@app.get("/api/assistant/meta")
def assistant_meta():
    return {
        "agents": taxonomy.AGENTS,
        "suggested": taxonomy.SUGGESTED,
        "roles": {k: v["label"] for k, v in tools.ROLES.items()},
        "store": demo_data.STORE,
        "intents": {k: {"name": v["name"], "agent": v["agent"], "route": v["route"], "impl": v["impl"]} for k, v in taxonomy.INTENTS.items()},
        "mock": config.MOCK,
    }


@app.post("/api/assistant")
def assistant(req: AssistantReq):
    q = req.query.strip()
    if not q and not req.confirm:
        raise HTTPException(400, "请输入问题")
    if len(q) > 4000:
        raise HTTPException(400, "单次最多 4,000 字")
    return _run(pipeline.handle, req.model_dump())


# ------------------------------------------------------------------ 静态页面：前台工作台与知识库后台
_WEB = config.ROOT.parent / "web" / "dist"
_ADMIN = config.ROOT.parent / "frontend" / "dist"
if _ADMIN.exists():
    app.mount("/admin", StaticFiles(directory=_ADMIN, html=True), name="admin")
if _WEB.exists():
    app.mount("/", StaticFiles(directory=_WEB, html=True), name="web")
