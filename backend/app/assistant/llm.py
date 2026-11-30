"""模型调用：按节点选模型（PRD 三（四）），失败时降级；没有 API Key 时进入模拟模式。"""
import json
import re
import time

import httpx

from .. import bailian, config

# 节点 → 模型；可用环境变量覆盖。模型不可用时依次尝试后面的备选。
MODELS = {
    "fast": [config.FAST_MODEL, "qwen-flash", "qwen-turbo"],      # 改写、意图兜底、槽位
    "chat": [config.CHAT_MODEL, "qwen-plus"],                      # 回复生成
    "reason": [config.REASON_MODEL, "qwen-max", "qwen-plus"],      # ReAct 规划、反思与报告
}

USAGE = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
_dead: set[str] = set()


class LLMError(RuntimeError):
    pass


def mock() -> bool:
    return config.MOCK


def chat(node: str, messages: list[dict], *, json_mode: bool = False, temperature: float = 0.2, max_tokens: int = 1500) -> tuple[str, dict]:
    """返回 (文本, 调用信息)。调用信息写入链路面板：模型、耗时、token。"""
    if mock():
        raise LLMError("模拟模式")
    last = None
    for model in MODELS[node]:
        if not model or model in _dead:
            continue
        body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        # 显式关闭深度思考：新一代 Qwen 部分模型默认开启思考，思考模式不支持 JSON 输出，而且非流式调用会很慢
        body["enable_thinking"] = False
        t = time.perf_counter()
        try:
            r = bailian.http.post(f"{config.BASE_URL}/compatible-mode/v1/chat/completions",
                           headers={"Authorization": f"Bearer {config.API_KEY}"}, json=body, timeout=config.CHAT_TIMEOUT)
        except httpx.HTTPError as e:
            last = f"{model} 网络错误：{e}"
            continue
        if r.status_code != 200:
            last = f"{model} HTTP {r.status_code} {r.text[:200]}"
            # 只有「模型不存在 / 无权限使用」才把模型拉黑；参数错误等 400 不拉黑，避免误伤可用模型
            if r.status_code == 404 or re.search(r"model_not_found|model.{0,40}(not exist|does not exist|not found|not supported)"
                                                 r"|Model\.AccessDenied", r.text, re.I):
                _dead.add(model)
                continue
            if r.status_code in (401, 403) or "Arrearage" in r.text or "quota" in r.text.lower():
                raise LLMError(f"百炼账号不可用（可能是额度用完或 Key 失效）：{r.text[:200]}")
            continue
        data = r.json()
        u = data.get("usage") or {}
        USAGE["calls"] += 1
        USAGE["input_tokens"] += u.get("prompt_tokens", 0)
        USAGE["output_tokens"] += u.get("completion_tokens", 0)
        text = (data["choices"][0]["message"].get("content") or "").strip()
        if not text:
            last = f"{model} 返回空内容"
            continue
        return text, {"model": model, "ms": round((time.perf_counter() - t) * 1000),
                      "tokens": u.get("total_tokens", 0)}
    raise LLMError(last or "没有可用模型")


def chat_json(node: str, system: str, user: str, **kw) -> tuple[dict, dict]:
    text, info = chat(node, [{"role": "system", "content": system}, {"role": "user", "content": user}], json_mode=True, **kw)
    return parse_json(text), info


def parse_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError(f"模型没有返回 JSON：{text[:120]}")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise LLMError(f"JSON 解析失败：{e}") from e
