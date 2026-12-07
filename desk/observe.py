"""A teaching trace next to the control-plane files.

Each wake and each timer tick appends one line under data/. The dashboard
reads that line plus the tables the demo already writes. Tokens are not copied.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from desk import world
from desk.store import utc_now

TRACE = "observe.jsonl"

SCENES = (
    ("burst", "A", "三句话一次回复"),
    ("quiet", "B", "清晨没有新风险"),
    ("notify", "C", "降温只说一次"),
    ("defer", "D", "方案挂起，浇水先答"),
    ("crash", "E", "提醒不能送两次"),
    ("timer", "F", "安全间隔"),
    ("nomodel", "G", "再响一次也不推理"),
    ("sandbox", "H", "模型写脚本，容器里算雨"),
)
SCENE_ORDER = {name: index for index, (name, _letter, _title) in enumerate(SCENES)}
SCENE_META = {name: (letter, title) for name, letter, title in SCENES}

SECRET_ENV = ("DESK_OUTBOUND_TOKEN", "OPENAI_API_KEY")


def note_wake(data_dir: Path, result: dict, *, now: str) -> None:
    calls = int(result.get("model_calls") or 0)
    record = {
        "kind": "wake",
        "at": now,
        "shape": result.get("shape"),
        "outcome": result.get("outcome"),
        "reason": result.get("reason") or "",
        "detail": result.get("detail") or "",
        "model_calls": calls,
        "model_called": calls > 0,
        "session_id": result.get("session_id"),
        "approval_id": result.get("approval_id"),
        "stored_outcome": result.get("stored_outcome"),
        "event_ids": list(result.get("event_ids") or []),
        "host_tools": [
            view
            for item in (result.get("host_tools") or [])
            if (view := _host_tool_view(item))
        ],
        "sandbox": _sandbox_view(result.get("sandbox")),
        "delivered_count": len(world.delivered(data_dir)),
    }
    _append(data_dir, record)


def note_archive(data_dir: Path, *, now: str, date: str, appended: bool) -> None:
    _append(
        data_dir,
        {
            "kind": "archive",
            "at": now,
            "date": date,
            "appended": appended,
            "where": "host",
        },
    )


def note_tick(conn: sqlite3.Connection, *, now: str, before: list, fired: list[dict]) -> None:
    data_dir = data_dir_of(conn)
    if data_dir is None:
        return
    fired_by_id = {item["timer_id"]: item for item in fired}
    checked = []
    for timer in before:
        status = timer["status"]
        due = status == "armed" and timer["due_at"] <= now
        info = fired_by_id.get(timer["id"]) or {}
        checked.append(
            {
                "id": timer["id"],
                "kind": timer["kind"],
                "note": timer["note"],
                "due_at": timer["due_at"],
                "status": status,
                "due": due,
                "fired": timer["id"] in fired_by_id,
                "archived": bool(info.get("archived")),
                "enqueued": bool(info.get("created")),
            }
        )
    _append(
        data_dir,
        {"kind": "tick", "at": now, "fired": len(fired_by_id), "checked": checked},
    )


def data_dir_of(conn: sqlite3.Connection) -> Path | None:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return None
    return Path(row[2]).resolve().parent


def read_board(root: Path) -> dict:
    scenes = [_scene(path) for path in discover(root)]
    return {"root": str(root), "scenes": scenes}


def discover(root: Path) -> list[Path]:
    data = root / "data"
    if not data.is_dir():
        return []
    found = []
    if _is_scene(data):
        found.append(data)
    children = [
        child
        for child in data.iterdir()
        if child.is_dir() and child.name != "panel" and _is_scene(child)
    ]
    children.sort(key=lambda path: (SCENE_ORDER.get(path.name, 100), path.name))
    return found + children


def _is_scene(path: Path) -> bool:
    return (
        (path / "desk.sqlite").exists()
        or (path / TRACE).exists()
        or (path / "world" / "plot.json").exists()
    )


def _scene(path: Path) -> dict:
    name = path.name
    letter, title = SCENE_META.get(name, ("·", "当前数据目录" if name == "data" else name))
    now = utc_now()
    trace = _read_trace(path)
    snapshot = {
        "name": name,
        "letter": letter,
        "title": title,
        "path": str(path),
        "world": _read_json(path / "world" / "plot.json"),
        "delivered": world.delivered(path),
        "progress": _read_json(path / "memory" / "progress.json"),
        "told": _told(path),
        "inbox": [],
        "outbox": [],
        "timers": [],
        "sessions": [],
        "archive": _read_jsonl(path / "world" / "weather.jsonl"),
        "trace": trace,
        "error": None,
    }
    db = path / "desk.sqlite"
    if not db.exists():
        return snapshot
    try:
        conn = _connect_ro(db)
    except sqlite3.Error as exc:
        snapshot["error"] = str(exc)
        return snapshot
    try:
        snapshot["inbox"] = [_public_row(row, ("id", "kind", "body", "status", "created_at")) for row in conn.execute("SELECT id, kind, body, status, created_at FROM inbox ORDER BY created_at, rowid")]
        snapshot["outbox"] = [_public_row(row, ("id", "kind", "body", "created_at")) for row in conn.execute("SELECT id, kind, body, created_at FROM outbox ORDER BY created_at, rowid")]
        snapshot["timers"] = [_timer_row(row, now) for row in conn.execute("SELECT id, kind, due_at, note, status FROM timers ORDER BY due_at, id")]
        snapshot["sessions"] = [_session_row(row) for row in conn.execute("SELECT id, status, pending_tool FROM sessions ORDER BY id")]
    except sqlite3.Error as exc:
        snapshot["error"] = str(exc)
    finally:
        conn.close()
    return snapshot


def _timer_row(row: sqlite3.Row, now: str) -> dict:
    status = row["status"]
    if status == "done":
        phase = "done"
    elif row["due_at"] <= now:
        phase = "due"
    else:
        phase = "not_due"
    return {
        "id": row["id"],
        "kind": row["kind"],
        "due_at": row["due_at"],
        "note": row["note"],
        "status": status,
        "phase": phase,
    }


def _session_row(row: sqlite3.Row) -> dict:
    pending = None
    if row["pending_tool"]:
        try:
            raw = json.loads(row["pending_tool"])
        except json.JSONDecodeError:
            raw = None
        if isinstance(raw, dict):
            pending = {
                "approval_id": raw.get("approval_id"),
                "summary": raw.get("summary") or "",
            }
    return {"id": row["id"], "status": row["status"], "pending": pending}


def _public_row(row: sqlite3.Row, fields: tuple[str, ...]) -> dict:
    return {field: row[field] for field in fields}


def _told(path: Path) -> list[str]:
    file = path / "memory" / "told.jsonl"
    if not file.exists():
        return []
    found = []
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        pointer = item.get("pointer")
        if pointer:
            found.append(pointer)
    return found


def _read_trace(path: Path) -> list[dict]:
    file = path / TRACE
    if not file.exists():
        return []
    rows = []
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _read_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    conn.row_factory = sqlite3.Row
    return conn


def _host_tool_view(raw: object) -> dict | None:
    if not isinstance(raw, dict) or not raw.get("name"):
        return None
    return {
        "name": raw.get("name"),
        "where": "host",
        "area_mu": raw.get("area_mu"),
        "dilution": raw.get("dilution"),
        "product_ml": raw.get("product_ml"),
        "water_l": raw.get("water_l"),
    }


def _sandbox_view(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    keys = [str(key) for key in (raw.get("env_keys") or [])]
    return {
        "runner": raw.get("runner"),
        "intended": raw.get("intended") or "docker",
        "network": raw.get("network") or "none",
        "read_only": bool(raw.get("read_only", True)),
        "script_from": raw.get("script_from") or "model",
        "env_keys": keys,
        "credentials_present": any(name in keys for name in SECRET_ENV) or bool(raw.get("credentials_present")),
        "days": raw.get("days"),
        "rainy_days": raw.get("rainy_days"),
        "rain_mm": raw.get("rain_mm"),
        "frost_days": raw.get("frost_days"),
    }


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(
                {
                    "date": item.get("date"),
                    "low_c": item.get("low_c"),
                    "rain_mm": item.get("rain_mm"),
                    "frost": item.get("frost"),
                }
            )
    return rows


def _append(data_dir: Path, record: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    with (data_dir / TRACE).open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
