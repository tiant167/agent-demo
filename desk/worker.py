"""Single active worker. One lease row, then one claimed batch, then sleep again."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from desk.inbox import ack, claim_batch
from desk.run import run_batch
from desk.store import new_id, plus, utc_now


class WorkerBusy(RuntimeError):
    pass


class SimulatedCrash(RuntimeError):
    pass


def acquire(conn: sqlite3.Connection, owner: str, now: str, lease_seconds: int) -> bool:
    until = plus(now, lease_seconds)
    row = conn.execute("SELECT owner, lease_until FROM worker_lock WHERE id = 1").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO worker_lock (id, owner, lease_until) VALUES (1, ?, ?)",
            (owner, until),
        )
        conn.commit()
        return True
    expired = row["lease_until"] is None or row["lease_until"] <= now
    if expired or row["owner"] == owner:
        conn.execute(
            "UPDATE worker_lock SET owner = ?, lease_until = ? WHERE id = 1",
            (owner, until),
        )
        conn.commit()
        return True
    return False


def release(conn: sqlite3.Connection, now: str) -> None:
    conn.execute(
        "UPDATE worker_lock SET owner = NULL, lease_until = ? WHERE id = 1",
        (now,),
    )
    conn.commit()


def work_once(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    mode: str,
    now: str | None = None,
    lease_seconds: int = 30,
    crash_after: str | None = None,
    owner: str | None = None,
    model=None,
    sandbox_runner=None,
) -> dict | None:
    now = now or utc_now()
    owner = owner or new_id("wrk")
    if not acquire(conn, owner, now, lease_seconds):
        raise WorkerBusy("已经有一轮在处理，这次先不醒")
    try:
        batch = claim_batch(conn, now=now, lease_seconds=lease_seconds)
        if not batch:
            return None
        if crash_after == "after_lease":
            _die("after_lease")
        outcome = run_batch(
            conn,
            data_dir,
            batch,
            mode=mode,
            now=now,
            model=model,
            sandbox_runner=sandbox_runner,
        )
        if crash_after == "after_effect":
            _die("after_effect")
        ack(conn, [row["id"] for row in batch])
        return outcome
    finally:
        release(conn, now)


def work_until_idle(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    mode: str,
    lease_seconds: int = 30,
    model=None,
    sandbox_runner=None,
) -> list[dict]:
    outcomes = []
    for _ in range(10):
        outcome = work_once(
            conn,
            data_dir,
            mode=mode,
            lease_seconds=lease_seconds,
            model=model,
            sandbox_runner=sandbox_runner,
        )
        if outcome is None:
            break
        outcomes.append(outcome)
    return outcomes


def _die(where: str) -> None:
    where_text = {
        "after_lease": "刚领走，还没开始想",
        "after_effect": "话已经写好，还没标记完成",
    }.get(where, where)
    print(f"模拟崩溃：{where_text}。进程退出，这条待办还没标记完成", flush=True)
    if os.environ.get("DESK_HARD_CRASH") == "1":
        os._exit(75)
    raise SimulatedCrash(where)
