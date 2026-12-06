"""User-visible messages and approval requests.

Silence is the absence of a row. The idempotency key is what makes a
retried run deliver once.
"""

from __future__ import annotations

import sqlite3

from desk.store import new_id

MESSAGE = "message"
APPROVAL = "approval"


def put(
    conn: sqlite3.Connection,
    *,
    kind: str,
    body: str,
    idempotency_key: str,
    run_id: str,
    now: str,
) -> tuple[str, bool]:
    found = conn.execute(
        "SELECT id FROM outbox WHERE idempotency_key = ?",
        (idempotency_key,),
    ).fetchone()
    if found:
        return found["id"], False
    out_id = new_id("out")
    conn.execute(
        """
        INSERT INTO outbox (id, run_id, kind, body, idempotency_key, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (out_id, run_id, kind, body, idempotency_key, now),
    )
    return out_id, True


def by_kind(conn: sqlite3.Connection, kind: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM outbox WHERE kind = ? ORDER BY rowid",
            (kind,),
        )
    )
