"""Follow-ups and schedules live here, not in the inbox.

A tick writes a due timer into the inbox. It does not call the model.
"""

from __future__ import annotations

import json
import sqlite3

from desk.archive import append_actual
from desk.inbox import FOLLOWUP_DUE, SCHEDULE_DUE, enqueue
from desk.observe import data_dir_of, note_tick
from desk.store import new_id, plus

FOLLOWUP = "followup"
SCHEDULE = "schedule"
ARMED = "armed"
DONE = "done"


def arm_followup(
    conn: sqlite3.Connection,
    *,
    note: str,
    due_at: str,
    check: str = "",
    actual: dict | None = None,
) -> str:
    timer_id = new_id("tmr")
    conn.execute(
        """
        INSERT INTO timers (id, kind, due_at, every_seconds, note, status, payload)
        VALUES (?, ?, ?, NULL, ?, ?, ?)
        """,
        (timer_id, FOLLOWUP, due_at, note, ARMED, _timer_payload(check=check, actual=actual)),
    )
    conn.commit()
    return timer_id


def arm_schedule(
    conn: sqlite3.Connection,
    *,
    note: str,
    due_at: str,
    every_seconds: int,
    check: str = "",
) -> str:
    if every_seconds < 1:
        raise ValueError("every_seconds must be >= 1")
    timer_id = new_id("tmr")
    conn.execute(
        """
        INSERT INTO timers (id, kind, due_at, every_seconds, note, status, payload)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (timer_id, SCHEDULE, due_at, every_seconds, note, ARMED, _payload(check)),
    )
    conn.commit()
    return timer_id


def _payload(check: str) -> str:
    return _timer_payload(check=check)


def _archive_actual(conn: sqlite3.Connection, extra: dict, now: str) -> bool:
    actual = extra.get("actual")
    data_dir = data_dir_of(conn)
    if data_dir is None or not isinstance(actual, dict):
        return False
    return append_actual(data_dir, actual, now=now)


def _timer_payload(*, check: str = "", actual: dict | None = None) -> str:
    payload: dict = {}
    if check:
        payload["check"] = check
    if actual is not None:
        payload["record"] = "weather"
        payload["actual"] = {
            "date": str(actual.get("date")),
            "low_c": actual.get("low_c"),
            "rain_mm": actual.get("rain_mm", 0),
            "frost": bool(actual.get("frost")),
        }
    return json.dumps(payload, ensure_ascii=False)


def tick(conn: sqlite3.Connection, *, now: str) -> list[dict]:
    before = [
        dict(row)
        for row in conn.execute("SELECT id, kind, due_at, note, status FROM timers")
    ]
    due = conn.execute(
        """
        SELECT * FROM timers
        WHERE status = ? AND due_at <= ?
        ORDER BY due_at, id
        """,
        (ARMED, now),
    ).fetchall()
    fired = []
    for timer in due:
        extra = json.loads(timer["payload"] or "{}")
        if extra.get("record") == "weather":
            archived = _archive_actual(conn, extra, now)
            if timer["kind"] == FOLLOWUP:
                conn.execute(
                    "UPDATE timers SET status = ? WHERE id = ?",
                    (DONE, timer["id"]),
                )
                next_due = None
            else:
                next_due = plus(timer["due_at"], int(timer["every_seconds"]))
                while next_due <= now:
                    next_due = plus(next_due, int(timer["every_seconds"]))
                conn.execute(
                    "UPDATE timers SET due_at = ? WHERE id = ?",
                    (next_due, timer["id"]),
                )
            conn.commit()
            fired.append(
                {
                    "timer_id": timer["id"],
                    "kind": timer["kind"],
                    "event_id": None,
                    "created": False,
                    "archived": archived,
                    "next_due": next_due,
                }
            )
            continue
        kind = FOLLOWUP_DUE if timer["kind"] == FOLLOWUP else SCHEDULE_DUE
        dedup = f"timer:{timer['id']}:{timer['due_at']}"
        event_id, created = enqueue(
            conn,
            kind=kind,
            body=timer["note"],
            payload={
                "timer_id": timer["id"],
                "timer_kind": timer["kind"],
                **extra,
            },
            dedup_key=dedup,
            now=now,
        )
        if timer["kind"] == FOLLOWUP:
            conn.execute(
                "UPDATE timers SET status = ? WHERE id = ?",
                (DONE, timer["id"]),
            )
            next_due = None
        else:
            next_due = plus(timer["due_at"], int(timer["every_seconds"]))
            while next_due <= now:
                next_due = plus(next_due, int(timer["every_seconds"]))
            conn.execute(
                "UPDATE timers SET due_at = ? WHERE id = ?",
                (next_due, timer["id"]),
            )
        conn.commit()
        fired.append(
            {
                "timer_id": timer["id"],
                "kind": timer["kind"],
                "event_id": event_id,
                "created": created,
                "next_due": next_due,
            }
        )
    note_tick(conn, now=now, before=before, fired=fired)
    return fired


def list_timers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM timers ORDER BY due_at, id"))
