"""Route before any model call.

Replay, skip, and rule_remind do not reason.
react and resume are the only shapes that may call the model.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from desk.inbox import APPROVAL_RESULT, event_key
from desk.memory import pointers
from desk.world import load

REPLAY = "replay"
SKIP = "skip"
RULE_REMIND = "rule_remind"
REACT = "react"
RESUME = "resume"


def classify(conn: sqlite3.Connection, data_dir: Path, events: list[sqlite3.Row]) -> dict:
    key = event_key(events)
    prior = conn.execute("SELECT * FROM runs WHERE event_key = ?", (key,)).fetchone()
    if prior:
        return {
            "shape": REPLAY,
            "model": False,
            "reason": "这条事件已经处理过",
            "stored_outcome": prior["outcome"],
            "detail": prior["detail"],
            "session_id": prior["session_id"],
            "run_id": prior["id"],
        }

    kind = events[0]["kind"]
    payload = json.loads(events[0]["payload"] or "{}")
    if kind == APPROVAL_RESULT:
        return {
            "shape": RESUME,
            "model": True,
            "reason": "先执行挂起的发送，再补一句结果",
            "check": None,
        }

    check = payload.get("check")
    plot = load(data_dir)
    told = pointers(data_dir)
    if check == "safety":
        return _safety(plot, told)
    if check == "forecast":
        return _forecast(plot, told)
    return {
        "shape": REACT,
        "model": True,
        "reason": "老张发来消息，合成一次回复",
        "check": None,
    }


def _safety(plot: dict, told: set[str]) -> dict:
    spray = plot["spray"]
    pointer = f"safety:{spray['id']}"
    if not spray["applied"] or pointer in told:
        return {
            "shape": SKIP,
            "model": False,
            "reason": "安全间隔说过了，地里没有新变化",
            "check": "safety",
        }
    return {
        "shape": RULE_REMIND,
        "model": False,
        "reason": "安全间隔到期是规则，不用推理",
        "check": "safety",
        "text": "老张，这块番茄地的安全间隔过了，可以进地。剩下的那瓶仍按原倍数，别加量。",
        "pointer": pointer,
        "summary": "已告诉老张：安全间隔过了",
    }


def _forecast(plot: dict, told: set[str]) -> dict:
    weather = plot["weather"]
    pointer = f"forecast:{weather['forecast_id']}"
    if pointer in told:
        return {
            "shape": SKIP,
            "model": False,
            "reason": "这场降温已经告诉过老张，预报没变",
            "check": "forecast",
        }
    if weather["frost_risk"] or weather["rain"]:
        return {
            "shape": REACT,
            "model": True,
            "reason": "夜里的天气会碰到已经打上的药",
            "check": "forecast",
            "pointer": pointer,
            "summary": f"已告诉老张：预报 {weather['forecast_id']}",
        }
    return {
        "shape": REACT,
        "model": True,
        "reason": "清晨看了一眼，这一轮自己决定发不发",
        "check": "forecast",
    }
