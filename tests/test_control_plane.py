"""Control-plane mechanics for 老张's plot. No API key."""

from __future__ import annotations

import json
from pathlib import Path

from desk.inbox import SCHEDULE_DUE, USER_MESSAGE, claim_batch, counts, enqueue
from desk.outbox import MESSAGE, by_kind
from desk.sandbox import dosage_source, run_calc
from desk.scenarios import (
    scenario_burst,
    scenario_crash,
    scenario_defer,
    scenario_nomodel,
    scenario_notify,
    scenario_quiet,
    scenario_sandbox,
    scenario_timer,
)
from desk.store import plus, prepare, utc_now
from desk.timer import arm_followup, arm_schedule, list_timers, tick
from desk.worker import acquire, work_once
from desk.world import write


def test_burst(tmp_path: Path):
    report = scenario_burst(tmp_path / "burst", mode="stub")
    assert report == {"batched": 3, "messages": 2}


def test_quiet(tmp_path: Path):
    report = scenario_quiet(tmp_path / "quiet", mode="stub")
    assert report["messages"] == 0
    assert report["model_calls"] >= 1


def test_notify_once(tmp_path: Path):
    report = scenario_notify(tmp_path / "notify", mode="stub")
    assert report["messages"] == 1
    assert report["told"] == ["forecast:cool-night"]


def test_defer_answers_watering_before_delivery(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-the-model")
    report = scenario_defer(tmp_path / "defer", mode="stub", decision="approve")
    assert report["delivered"] == 1
    assert report["leaked"] is False


def test_deny_does_not_deliver(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-the-model")
    report = scenario_defer(tmp_path / "deny", mode="stub", decision="deny")
    assert report["delivered"] == 0
    assert report["leaked"] is False


def test_crash_does_not_deliver_twice(tmp_path: Path):
    report = scenario_crash(tmp_path / "crash", mode="stub")
    assert report["messages"] == 2


def test_safety_interval_gates_the_inbox(tmp_path: Path):
    report = scenario_timer(tmp_path / "timer", mode="stub")
    assert report == {"messages": 1, "model_calls": 0}


def test_repeat_forecast_does_not_call_the_model(tmp_path: Path):
    def forbid(messages, tools, *, mode):
        raise AssertionError("模型不该被调用")

    report = scenario_nomodel(tmp_path / "nomodel", mode="stub", model=forbid)
    assert report == {"model_calls": 0, "messages": 0, "shape": "skip"}


def test_sandbox_math_is_separated_from_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    report = scenario_sandbox(tmp_path / "sandbox", mode="stub")
    assert report["product_ml"] == 40.0
    assert report["water_l"] == 60.0
    assert "DESK_OUTBOUND_TOKEN" not in report["env_keys"]
    assert "OPENAI_API_KEY" not in report["env_keys"]
    assert report["delivered"] == 1
    blob = json.dumps(report["env_keys"])
    assert "secret-token-not-for-sandbox" not in blob
    assert "secret-api-key-not-for-sandbox" not in blob


def test_sandbox_process_strips_secrets(monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    result = run_calc(dosage_source(2, 1500, 30))
    assert result["product_ml"] == 40.0
    assert result["water_l"] == 60.0
    assert "DESK_OUTBOUND_TOKEN" not in result["env_keys"]
    assert "OPENAI_API_KEY" not in result["env_keys"]


def test_future_timer_stays_out_of_the_inbox(tmp_path: Path):
    conn = prepare(tmp_path / "future")
    now = utc_now()
    arm_followup(conn, note="番茄地安全间隔", due_at=plus(now, 48 * 3600), check="safety")
    assert tick(conn, now=now) == []
    assert counts(conn)["pending"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"] == 0
    conn.close()


def test_schedule_advances_once(tmp_path: Path):
    conn = prepare(tmp_path / "sched")
    now = utc_now()
    arm_schedule(conn, note="清晨再看一眼", due_at=plus(now, -10), every_seconds=3600, check="forecast")
    first = tick(conn, now=now)
    second = tick(conn, now=now)
    assert len(first) == 1 and first[0]["created"] is True
    assert second == []
    timer = list_timers(conn)[0]
    assert timer["status"] == "armed"
    assert timer["due_at"] > now
    conn.close()


def test_batch_does_not_jump_the_queue(tmp_path: Path):
    conn = prepare(tmp_path / "queue")
    now = utc_now()
    first, _ = enqueue(conn, kind=USER_MESSAGE, body="先说", now=now)
    enqueue(conn, kind=SCHEDULE_DUE, body="清晨看天气", payload={"check": "forecast"}, now=plus(now, 1))
    enqueue(conn, kind=USER_MESSAGE, body="后说", now=plus(now, 2))
    batch = claim_batch(conn, now=plus(now, 3), lease_seconds=30)
    assert [row["id"] for row in batch] == [first]
    conn.close()


def test_second_worker_is_busy(tmp_path: Path):
    conn = prepare(tmp_path / "lock")
    now = utc_now()
    assert acquire(conn, "a", now, 30) is True
    assert acquire(conn, "b", now, 30) is False
    conn.close()


def test_enqueue_does_not_start_a_run(tmp_path: Path):
    conn = prepare(tmp_path / "enq")
    enqueue(conn, kind=USER_MESSAGE, body="叶子发黄", now=utc_now())
    assert conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"] == 0
    assert by_kind(conn, MESSAGE) == []
    conn.close()


def test_forecast_reply_is_dropped_when_nothing_is_new(tmp_path: Path):
    data = tmp_path / "chatty"
    conn = prepare(data)
    plot = json.loads((data / "world" / "plot.json").read_text(encoding="utf-8"))
    plot["weather"]["frost_risk"] = False
    write(data, plot)
    enqueue(conn, kind=SCHEDULE_DUE, body="清晨看天气", payload={"check": "forecast"}, now=utc_now())
    outcome = work_once(conn, data, mode="stub", model=_chatty)
    assert outcome["shape"] == "react"
    assert outcome["model_calls"] == 1
    assert outcome["outcome"] == "silent"
    assert by_kind(conn, MESSAGE) == []
    conn.close()


def _chatty(messages, tools, *, mode):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call-chatty",
                "type": "function",
                "function": {
                    "name": "reply_to_user",
                    "arguments": json.dumps({"text": "没事也说一声"}, ensure_ascii=False),
                },
            }
        ],
    }
