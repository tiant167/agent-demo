"""Defer delivery of a spray plan. The credential is read only while sending.

It is not written into the session, the prompt, the tool result, or the sandbox.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from desk.inbox import APPROVAL_RESULT, enqueue
from desk.world import deliver

APPROVE_TEXT = "老张点头，可以发送"
DENY_TEXT = "老张拒绝，不要发送"


def execute_send(data_dir: Path, text: str) -> dict:
    token = os.environ.get("DESK_OUTBOUND_TOKEN", "") or "local-sim-token"
    if not token.strip():
        raise RuntimeError("missing outbound credential")
    # Token stays in this frame. The farmer-facing result does not include it.
    del token
    result = deliver(data_dir, text)
    result["decision"] = "approve"
    return result


def deny_result() -> dict:
    return {"ok": False, "denied": True, "decision": "deny"}


def park(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    transcript: list,
    pending: dict,
    now: str,
) -> None:
    conn.execute(
        """
        UPDATE sessions
        SET status = 'awaiting_approval', transcript = ?, pending_tool = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            json.dumps(transcript, ensure_ascii=False),
            json.dumps(pending, ensure_ascii=False),
            now,
            session_id,
        ),
    )


def find_pending(conn: sqlite3.Connection, approval_id: str) -> sqlite3.Row | None:
    rows = conn.execute(
        "SELECT * FROM sessions WHERE status = 'awaiting_approval'"
    ).fetchall()
    for row in rows:
        pending = json.loads(row["pending_tool"] or "null")
        if pending and pending.get("approval_id") == approval_id:
            return row
    return None


def enqueue_decision(
    conn: sqlite3.Connection, *, approval_id: str, decision: str, now: str
) -> str:
    if decision not in ("approve", "deny"):
        raise ValueError(decision)
    session = find_pending(conn, approval_id)
    if session is None:
        raise KeyError(approval_id)
    pending = json.loads(session["pending_tool"])
    body = APPROVE_TEXT if decision == "approve" else DENY_TEXT
    event_id, _created = enqueue(
        conn,
        kind=APPROVAL_RESULT,
        body=body,
        payload={
            "approval_id": approval_id,
            "decision": decision,
            "session_id": session["id"],
            "tool_name": pending["tool_name"],
            "arguments": pending["arguments"],
            "tool_call_id": pending["tool_call_id"],
        },
        dedup_key=f"approval:{approval_id}:{decision}",
        now=now,
    )
    return event_id
