"""OpenAI-compatible chat completions, plus a deterministic stub."""

from __future__ import annotations

import copy
import json
import os
import urllib.error
import urllib.request
import uuid


ANALYSIS_SOURCE = """import json, os
rows = []
with open("weather.jsonl", encoding="utf-8") as handle:
    for line in handle:
        line = line.strip()
        if line:
            rows.append(json.loads(line))
rain_mm = round(sum(float(row.get("rain_mm") or 0) for row in rows), 1)
print(json.dumps({
    "days": len(rows),
    "rainy_days": sum(1 for row in rows if float(row.get("rain_mm") or 0) > 0),
    "rain_mm": rain_mm,
    "frost_days": sum(1 for row in rows if row.get("frost")),
    "env_keys": sorted(os.environ),
}, ensure_ascii=False))
"""


def complete(messages: list[dict], tools: list[dict], *, mode: str) -> dict:
    if mode == "stub":
        return stub_complete(messages)
    if mode == "live":
        return live_complete(messages, tools)
    raise ValueError(f"unknown mode {mode}")


def stub_complete(messages: list[dict]) -> dict:
    last_user = ""
    called: list[str] = []
    tool_payloads: list[str] = []
    for message in messages:
        if message["role"] == "user":
            last_user = message["content"]
        if message["role"] == "tool":
            tool_payloads.append(message["content"])
        for call in message.get("tool_calls") or []:
            called.append(call["function"]["name"])

    if "老张点头，可以发送" in last_user:
        return _tool("reply_to_user", {"text": "方案已经发给你了。"}, len(called))
    if "老张拒绝，不要发送" in last_user:
        return _tool("reply_to_user", {"text": "方案没有发出去。"}, len(called))
    if "提醒我一声" in last_user:
        return _tool("reply_to_user", {"text": "老张，今夜这块番茄地会降温，已经打上的药别再叠一遍。"}, len(called))
    if "这句送到就行" in last_user:
        return _tool("reply_to_user", {"text": "老张，明天先别打第二遍。"}, len(called))
    if "明天早上" in last_user and "进地" in last_user:
        return _tool(
            "reply_to_user",
            {"text": "老张，明天早上先别进地打药。安全间隔还没过，叶子发黄也不要再加药。"},
            len(called),
        )

    if "这几天的雨" in last_user:
        if "analyze_weather" not in called:
            return _tool("analyze_weather", {"source": ANALYSIS_SOURCE}, len(called))
        numbers = _analysis(tool_payloads)
        return _tool(
            "reply_to_user",
            {
                "text": (
                    f"老张，档案里 {numbers['days']} 天，下雨 {numbers['rainy_days']} 天，"
                    f"累计 {numbers['rain_mm']} 毫米。今天也有雨，先别进地。"
                )
            },
            len(called),
        )

    if "怎么兑" in last_user or "打药方案" in last_user:
        if "calc_dosage" not in called:
            return _tool("calc_dosage", {}, len(called))
        numbers = _calc(tool_payloads)
        text = (
            f"老张，这块 {numbers['area_mu']} 亩番茄地，"
            f"剩下的那瓶按 {numbers['dilution']} 倍兑："
            f"用药 {numbers['product_ml']} 毫升，兑水 {numbers['water_l']} 升。"
            "先别打，等你点头我再把方案送出。"
        )
        return _tool("deliver_plan", {"text": text}, len(called))

    if "今天下午" in last_user and "浇水" in last_user:
        return _tool("reply_to_user", {"text": "今天下午先别浇。土还偏湿，药的安全间隔也没过。"}, len(called))

    if "check=forecast" in last_user:
        if "look_plot" not in called:
            return _tool("look_plot", {}, len(called))
        if _forecast_is_new(tool_payloads):
            if _rain_without_frost(tool_payloads):
                return _tool(
                    "reply_to_user",
                    {"text": "老张，这块地在下雨。先别进地打药，等雨停了再看。"},
                    len(called),
                )
            return _tool(
                "reply_to_user",
                {"text": "老张，今夜这块番茄地会降到 8°C。已经打上的药别再叠一遍，明天先别进地打第二遍。"},
                len(called),
            )
        return _tool("stay_quiet", {"reason": "没有新的降温或雨水"}, len(called))

    if "发黄" in last_user or "那瓶" in last_user:
        if "look_plot" not in called:
            return _tool("look_plot", {}, len(called))
        return _tool(
            "reply_to_user",
            {"text": "老张，就这块番茄地：叶子发黄先别加药，也先别用剩下的那瓶。土不干就先不浇，等安全间隔过了再看。"},
            len(called),
        )

    return _tool("reply_to_user", {"text": "老张，我只看这块番茄地。你这几句我合成一次回你。"}, len(called))


def live_complete(messages: list[dict], tools: list[dict]) -> dict:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY 为空")
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0,
    }
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"模型接口返回 {exc.code}: {detail}") from exc
    message = data["choices"][0]["message"]
    return normalize_message(message)


def normalize_message(message: dict) -> dict:
    calls = [_normalize_tool_call(call) for call in message.get("tool_calls") or []]
    content = _content_text(message.get("content"))
    normalized = {"role": "assistant", "content": content or None, "tool_calls": calls}
    # Some compatible endpoints attach a signature to the whole message.
    # Keep it only when the provider actually sent one.
    extra = message.get("extra_content")
    if isinstance(extra, dict) and extra:
        normalized["extra_content"] = copy.deepcopy(extra)
    return normalized


def _normalize_tool_call(call: dict) -> dict:
    function = call.get("function") or {}
    kept_function = {
        "name": function.get("name"),
        "arguments": function.get("arguments") or "{}",
    }
    if function.get("thought_signature"):
        kept_function["thought_signature"] = function["thought_signature"]
    kept = {
        "id": call.get("id") or f"call-{uuid.uuid4().hex[:8]}",
        "type": "function",
        "function": kept_function,
    }
    # Gemini's OpenAI-compatible chat API puts this next to the function call
    # and rejects the following turn with 400 if it is dropped.
    extra = call.get("extra_content")
    if isinstance(extra, dict) and extra:
        kept["extra_content"] = copy.deepcopy(extra)
    if call.get("thought_signature"):
        kept["thought_signature"] = call["thought_signature"]
    return kept


def _content_text(content: object) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text", "")))
        return "".join(parts)
    return str(content)


def _tool(name: str, arguments: dict, n: int) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call-{n + 1}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments, ensure_ascii=False),
                },
            }
        ],
    }


def _rain_without_frost(payloads: list[str]) -> bool:
    for raw in payloads:
        data = json.loads(raw)
        weather = data.get("weather") or {}
        if weather.get("rain") and not weather.get("frost_risk"):
            return True
    return False


def _forecast_is_new(payloads: list[str]) -> bool:
    for raw in payloads:
        data = json.loads(raw)
        weather = data.get("weather") or {}
        if not (weather.get("frost_risk") or weather.get("rain")):
            continue
        pointer = f"forecast:{weather.get('forecast_id')}"
        if pointer not in data.get("told", []):
            return True
    return False


def _analysis(payloads: list[str]) -> dict:
    for raw in payloads:
        data = json.loads(raw)
        if "rainy_days" in data:
            return data
    return {"days": "?", "rainy_days": "?", "rain_mm": "?"}


def _calc(payloads: list[str]) -> dict:
    for raw in payloads:
        data = json.loads(raw)
        if "product_ml" in data:
            return data
    return {"area_mu": "?", "dilution": "?", "product_ml": "?", "water_l": "?"}
