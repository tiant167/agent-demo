"""Live controls for 老张's plot. Every action goes through the control plane."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from desk.approval import enqueue_decision
from desk.inbox import USER_MESSAGE, enqueue
from desk.observe import _scene
from desk.store import plus, prepare, utc_now
from desk.timer import arm_followup, arm_schedule, tick
from desk.words import KIND, OUTCOME, PHASE, SHAPE, STATUS, TIMER_KIND, forecast_name, label
from desk.worker import work_until_idle
from desk.world import load, write

DAY = 24 * 3600


class Panel:
    def __init__(self, data_dir: Path, mode: str):
        self.data_dir = data_dir
        self.mode = mode if mode in ("stub", "live") else "stub"
        self._lock = threading.Lock()

    def snapshot(self) -> dict:
        with self._lock:
            self._ready()
            return self._view()

    def say(self, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "请先写一句话。"}
        with self._lock:
            self._ready()
            conn = prepare(self.data_dir)
            try:
                event_id, _created = enqueue(
                    conn, kind=USER_MESSAGE, body=text, now=utc_now()
                )
                self._wake(conn)
            finally:
                conn.close()
            view = self._view()
        view["ok"] = True
        view["event_id"] = event_id
        return view

    def trigger(self, name: str) -> dict:
        with self._lock:
            self._ready()
            conn = prepare(self.data_dir)
            try:
                error = self._trigger(conn, name)
            finally:
                conn.close()
            view = self._view()
        if error:
            view["ok"] = False
            view["error"] = error
        else:
            view["ok"] = True
        return view

    def _trigger(self, conn: sqlite3.Connection, name: str) -> str | None:
        now = utc_now()
        if name == "frost":
            self._weather(frost_risk=True, rain=False, low_c=8, forecast_id="cool-night")
            arm_followup(conn, note="今夜会降温，看已经打上的药", due_at=now, check="forecast")
            tick(conn, now=now)
            self._wake(conn)
            return None
        if name == "rain":
            self._weather(frost_risk=False, rain=True, low_c=14, forecast_id="rain-today")
            arm_followup(conn, note="下雨了，看这块地", due_at=now, check="forecast")
            tick(conn, now=now)
            self._wake(conn)
            return None
        if name == "morning":
            arm_schedule(
                conn,
                note="清晨看天气和这块番茄地",
                due_at=now,
                every_seconds=DAY,
                check="forecast",
            )
            tick(conn, now=now)
            self._wake(conn)
            return None
        if name == "safety":
            plot = load(self.data_dir)
            plot["spray"]["safe_after"] = plus(now, -1)
            write(self.data_dir, plot)
            arm_followup(
                conn,
                note="番茄地安全间隔",
                due_at=plus(now, -1),
                check="safety",
            )
            tick(conn, now=now)
            self._wake(conn)
            return None
        if name in ("approve", "deny"):
            approval_id = self._pending_id(conn)
            if not approval_id:
                return "现在没有等你点头的打药方案。"
            enqueue_decision(
                conn, approval_id=approval_id, decision=name, now=now
            )
            self._wake(conn)
            return None
        return "没有这个开关。"

    def _wake(self, conn: sqlite3.Connection) -> None:
        work_until_idle(conn, self.data_dir, mode=self.mode)

    def _ready(self) -> None:
        conn = prepare(self.data_dir)
        conn.close()

    def _weather(self, **changes: object) -> None:
        plot = load(self.data_dir)
        plot["weather"].update(changes)
        write(self.data_dir, plot)

    def _pending_id(self, conn: sqlite3.Connection) -> str | None:
        rows = conn.execute(
            "SELECT pending_tool FROM sessions WHERE status = 'awaiting_approval'"
        ).fetchall()
        for row in rows:
            pending = json.loads(row["pending_tool"] or "null")
            if isinstance(pending, dict) and pending.get("approval_id"):
                return str(pending["approval_id"])
        return None

    def _view(self) -> dict:
        scene = _scene(self.data_dir)
        weather = (scene.get("world") or {}).get("weather") or {}
        inbox = scene.get("inbox") or []
        outbox = scene.get("outbox") or []
        timers = scene.get("timers") or []
        wakes = [item for item in scene.get("trace") or [] if item.get("kind") == "wake"]
        last = wakes[-1] if wakes else None
        return {
            "ok": True,
            "mode": self.mode,
            "mode_label": "真实接口" if self.mode == "live" else "本地固定回答",
            "farmer": (scene.get("world") or {}).get("farmer") or "老张",
            "plot": (scene.get("world") or {}).get("plot") or "东边一块番茄地",
            "forecast": forecast_name(weather.get("forecast_id")),
            "frost": bool(weather.get("frost_risk")),
            "rain": bool(weather.get("rain")),
            "low_c": weather.get("low_c"),
            "inbox": [
                {
                    "id": row.get("id"),
                    "kind": row.get("kind"),
                    "kind_label": label(KIND, row.get("kind")),
                    "status": row.get("status"),
                    "status_label": label(STATUS, row.get("status")),
                    "body": row.get("body") or "",
                    "created_at": row.get("created_at") or "",
                }
                for row in inbox
            ],
            "timers": [
                {
                    "id": row.get("id"),
                    "kind": row.get("kind"),
                    "kind_label": label(TIMER_KIND, row.get("kind")),
                    "phase": row.get("phase"),
                    "phase_label": label(PHASE, row.get("phase")),
                    "due_at": row.get("due_at") or "",
                    "note": row.get("note") or "",
                }
                for row in timers
            ],
            "outbox": [
                {
                    "kind": row.get("kind"),
                    "body": row.get("body") or "",
                    "created_at": row.get("created_at") or "",
                }
                for row in outbox
            ],
            "chat": _chat(inbox, outbox),
            "pending_approval": self._pending_from_scene(scene),
            "last_round": None
            if last is None
            else {
                "shape": last.get("shape"),
                "shape_label": label(SHAPE, last.get("shape")),
                "model_calls": last.get("model_calls") or 0,
                "reason": last.get("reason") or "",
                "outcome": last.get("outcome"),
                "outcome_label": label(OUTCOME, last.get("outcome")),
            },
        }

    def _pending_from_scene(self, scene: dict) -> str | None:
        for row in scene.get("sessions") or []:
            pending = row.get("pending") or {}
            if row.get("status") == "awaiting_approval" and pending.get("approval_id"):
                return str(pending["approval_id"])
        return None


def _chat(inbox: list[dict], outbox: list[dict]) -> list[dict]:
    lines = []
    for row in inbox:
        if row.get("kind") == "user_message":
            lines.append(
                {
                    "at": row.get("created_at") or "",
                    "who": "老张",
                    "text": row.get("body") or "",
                }
            )
    for row in outbox:
        kind = row.get("kind")
        if kind == "message":
            who = "控制面"
        elif kind == "approval":
            who = "等你点头"
        else:
            continue
        lines.append(
            {"at": row.get("created_at") or "", "who": who, "text": row.get("body") or ""}
        )
    lines.sort(key=lambda item: item["at"])
    return lines
