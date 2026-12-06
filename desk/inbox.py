"""Durable inbox. Sources only insert a row. The worker claims rows later."""

from __future__ import annotations

import json
import sqlite3

from desk.store import new_id, plus

PENDING = "pending"
LEASED = "leased"
DONE = "done"

USER_MESSAGE = "user_message"
SCHEDULE_DUE = "schedule_due"
FOLLOWUP_DUE = "followup_due"
APPROVAL_RESULT = "approval_result"

# Burst messages at the head of the queue share one run. Cap keeps a run short.
MAX_BATCH = 8


def enqueue(
    conn: sqlite3.Connection,
    *,
    kind: str,
    body: str,
    payload: dict | None = None,
    dedup_key: str | None = None,
    now: str,
) -> tuple[str, bool]:
    """Insert one event and return. This is the fast ack. It does not start a run."""
    if dedup_key:
        found = conn.execute(
            "SELECT id FROM inbox WHERE dedup_key = ?",
            (dedup_key,),
        ).fetchone()
        if found:
            return found["id"], False
    event_id = new_id("evt")
    conn.execute(
        """
        INSERT INTO inbox (id, kind, body, payload, status, dedup_key, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            kind,
            body,
            json.dumps(payload or {}, ensure_ascii=False),
            PENDING,
            dedup_key,
            now,
        ),
    )
    conn.commit()
    return event_id, True


def claim_batch(
    conn: sqlite3.Connection, *, now: str, lease_seconds: int
) -> list[sqlite3.Row]:
    """Claim the head of the queue.

    Consecutive user messages at the head become one batch.
    Anything else is claimed alone.
    A row inserted after this returns stays pending until the next claim.
    """
    conn.execute(
        """
        UPDATE inbox
        SET status = ?, lease_until = NULL, batch_id = NULL
        WHERE status = ? AND lease_until <= ?
        """,
        (PENDING, LEASED, now),
    )
    rows = conn.execute(
        "SELECT * FROM inbox WHERE status = ? ORDER BY created_at, rowid",
        (PENDING,),
    ).fetchall()
    if not rows:
        conn.commit()
        return []

    if rows[0]["kind"] == USER_MESSAGE:
        chosen = []
        for row in rows:
            if row["kind"] != USER_MESSAGE or len(chosen) >= MAX_BATCH:
                break
            chosen.append(row)
    else:
        chosen = [rows[0]]

    batch_id = new_id("bat")
    until = plus(now, lease_seconds)
    for row in chosen:
        conn.execute(
            """
            UPDATE inbox
            SET status = ?, batch_id = ?, lease_until = ?
            WHERE id = ?
            """,
            (LEASED, batch_id, until, row["id"]),
        )
    conn.commit()
    ids = [row["id"] for row in chosen]
    placeholders = ",".join("?" for _ in ids)
    return list(
        conn.execute(
            f"SELECT * FROM inbox WHERE id IN ({placeholders}) ORDER BY created_at, rowid",
            ids,
        )
    )


def ack(conn: sqlite3.Connection, event_ids: list[str]) -> None:
    for event_id in event_ids:
        conn.execute(
            "UPDATE inbox SET status = ?, lease_until = NULL WHERE id = ?",
            (DONE, event_id),
        )
    conn.commit()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    found = {PENDING: 0, LEASED: 0, DONE: 0}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM inbox GROUP BY status"):
        found[row["status"]] = row["n"]
    return found


def get_event(conn: sqlite3.Connection, event_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM inbox WHERE id = ?", (event_id,)).fetchone()


def event_key(events: list[sqlite3.Row]) -> str:
    return ",".join(event["id"] for event in events)
