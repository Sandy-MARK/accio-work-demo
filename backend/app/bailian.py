"""阿里云百炼：text-embedding-v4 向量化、qwen3-rerank 重排、通义千问作答。"""
import hashlib
import math
import re

import httpx

from . import config


class BailianError(RuntimeError):
    pass


# 所有百炼调用共用一个连接池：复用已建立的 HTTPS 连接，省掉每次 0.5–2 秒的握手（重排超时只有 2 秒）
http = httpx.Client(timeout=60, limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=60))


def _headers() -> dict:
    if not config.API_KEY:
        raise BailianError("未配置 DASHSCOPE_API_KEY，请在 backend/.env 中填写后重启后端")
    return {"Authorization": f"Bearer {config.API_KEY}", "Content-Type": "application/json"}


def _check(r: httpx.Response, what: str) -> dict:
    if r.status_code != 200:
        raise BailianError(f"{what}失败：HTTP {r.status_code} {r.text[:300]}")
    return r.json()


_GRAM = re.compile(r"[A-Za-z0-9]+|[\u3400-\u9fff]")


def _grams(text: str) -> list[str]:
    toks = [t.lower() for t in _GRAM.findall(text)]
    cjk = [t for t in toks if len(t) == 1 and "\u3400" <= t <= "\u9fff"]
    words = [t for t in toks if not ("\u3400" <= t <= "\u9fff")]
    return words + cjk + [a + b for a, b in zip(cjk, cjk[1:])]


def _mock_embed(text: str) -> list[float]:
    """模拟模式：字词哈希向量，只用于离线演示与测试。"""
    v = [0.0] * config.EMBED_DIM
    for g in _grams(text):
        h = int(hashlib.md5(g.encode()).hexdigest(), 16)
        v[h % config.EMBED_DIM] += 1.0 if len(g) > 1 else 0.5
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _mock_rerank(query: str, documents: list[str]) -> list[tuple[int, float]]:
    q = set(_grams(query))
    out = []
    for i, d in enumerate(documents):
        dg = set(_grams(d))
        out.append((i, round(len(q & dg) / max(len(q), 1), 3)))
    return sorted(out, key=lambda x: -x[1])


def embed(texts: list[str]) -> list[list[float]]:
    if config.MOCK:
        return [_mock_embed(t) for t in texts]
    vectors: list[list[float]] = []
    for i in range(0, len(texts), config.EMBED_BATCH):
        batch = texts[i : i + config.EMBED_BATCH]
        r = http.post(
            f"{config.BASE_URL}/compatible-mode/v1/embeddings",
            headers=_headers(),
            json={
                "model": config.EMBED_MODEL,
                "input": batch,
                "dimensions": config.EMBED_DIM,
                "encoding_format": "float",
            },
            timeout=60,
        )
        data = sorted(_check(r, "向量化")["data"], key=lambda d: d["index"])
        vectors += [d["embedding"] for d in data]
    return vectors


def rerank(query: str, documents: list[str]) -> list[tuple[int, float]]:
    """返回 [(原始下标, relevance_score)]，按分数从高到低。"""
    if config.MOCK:
        return _mock_rerank(query, documents)
    r = http.post(
        f"{config.BASE_URL}/api/v1/services/rerank/text-rerank/text-rerank",
        headers=_headers(),
        json={
            "model": config.RERANK_MODEL,
            "input": {"query": query, "documents": documents},
            "parameters": {"top_n": len(documents)},
        },
        timeout=config.RERANK_TIMEOUT,
    )
    results = _check(r, "重排")["output"]["results"]
    return [(x["index"], x["relevance_score"]) for x in results]


def chat(messages: list[dict]) -> str:
    r = http.post(
        f"{config.BASE_URL}/compatible-mode/v1/chat/completions",
        headers=_headers(),
        json={"model": config.CHAT_MODEL, "messages": messages, "temperature": 0.2},
        timeout=config.CHAT_TIMEOUT,
    )
    return _check(r, "作答")["choices"][0]["message"]["content"].strip()
