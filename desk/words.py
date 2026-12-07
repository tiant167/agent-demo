"""Plain Chinese for anything a person reads. Stored values stay in English."""

from __future__ import annotations

SHAPE = {
    "skip": "不必再处理",
    "rule_remind": "按规则提醒",
    "replay": "按上次结果重做",
    "react": "需要推理",
    "resume": "接着上次挂起的事继续",
}

OUTCOME = {
    "message": "发给老张",
    "silent": "保持沉默",
    "approval": "请求批准",
    "replay": "沿用上次已经写好的那句",
}

KIND = {
    "user_message": "老张说的话",
    "schedule_due": "周期性检查到期",
    "followup_due": "一次性提醒到期",
    "approval_result": "老张点头或拒绝",
}

STATUS = {
    "pending": "待处理",
    "leased": "处理中",
    "done": "已完成",
    "armed": "还在等",
    "awaiting_approval": "等老张点头",
    "idle": "空着",
}

TIMER_KIND = {
    "followup": "一次性提醒",
    "schedule": "周期性检查",
}

PHASE = {
    "not_due": "还没到点",
    "due": "已经到点",
    "done": "这次已经结束",
}

FORECAST = {
    "calm-morning": "清晨，没有霜也没有雨",
    "cool-night": "今夜会降温",
    "rain-today": "今天下雨",
}

POINTER = {
    "forecast:cool-night": "今夜降温已经说过",
    "safety:spray-1": "安全间隔已经说过",
}


def label(table: dict[str, str], key: object) -> str:
    text = "" if key is None else str(key)
    return table.get(text, text)


def forecast_name(forecast_id: object) -> str:
    return label(FORECAST, forecast_id)


def pointer_name(pointer: object) -> str:
    return label(POINTER, pointer)
