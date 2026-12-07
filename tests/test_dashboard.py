"""The local page has to show a no-model route and a sandbox send."""

from __future__ import annotations

import json
import urllib.request

import sqlite3

from desk.dashboard import open_server, render_board, resolve_dashboard_mode
from desk.scenarios import (
    scenario_burst,
    scenario_defer,
    scenario_nomodel,
    scenario_quiet,
    scenario_sandbox,
    scenario_timer,
)

SECRETS = (
    "secret-token-not-for-sandbox",
    "secret-api-key-not-for-sandbox",
    "host-only-send-token",
    "local-sim-token",
)


def test_dashboard_explains_the_late_question_and_the_morning_timer(tmp_path):
    scenario_burst(tmp_path / "data" / "burst", mode="stub")
    scenario_quiet(tmp_path / "data" / "quiet", mode="stub")
    server = open_server(tmp_path)
    try:
        board = json.loads(_get(server, "/api/scenes"))
        html = _get(server, "/scenes")
    finally:
        _stop(server)

    burst = _scene(board, "burst")
    late = next(row for row in burst["inbox"] if "明天早上" in row["body"])
    assert late["created_at"] > min(row["created_at"] for row in burst["inbox"] if row["kind"] == "user_message")
    assert any("别进地" in row["body"] for row in burst["outbox"])
    assert "前一批已经领走之后才到" in html
    assert "这是下一轮" not in html

    quiet = _scene(board, "quiet")
    assert quiet["timers"]
    assert quiet["timers"][0]["kind"] == "schedule"
    assert quiet["timers"][0]["phase"] == "not_due"
    assert any(row["kind"] == "schedule_due" for row in quiet["inbox"])
    assert "周期性检查" in html
    assert "清晨看天气和这块番茄地" in html
    assert "schedule_due" not in html
    assert "宿主" not in html
    assert "worker" not in html
    assert "没有定时器" not in html
    assert "只看已经写下的记录，不替控制面做事，也不叫模型" in html
    assert "没有定时提醒。" in html


def test_dashboard_empty_reminders_use_plain_chinese():
    html = render_board(
        {
            "scenes": [
                {
                    "name": "empty",
                    "letter": "·",
                    "title": "还没有提醒",
                    "world": None,
                    "archive": [],
                    "told": [],
                    "progress": None,
                    "trace": [{"kind": "tick", "checked": []}],
                    "timers": [],
                    "inbox": [],
                    "outbox": [],
                    "sessions": [],
                    "delivered": [],
                    "error": None,
                }
            ]
        }
    )
    assert html.count("没有定时提醒。") == 2
    assert "没有定时器" not in html
    assert "worker" not in html


def test_dashboard_surfaces_routes_that_do_not_call_the_model(tmp_path):
    scenario_nomodel(tmp_path / "data" / "nomodel", mode="stub")
    scenario_timer(tmp_path / "data" / "timer", mode="stub")
    server = open_server(tmp_path)
    try:
        assert server.server_address[0] == "127.0.0.1"
        board = json.loads(_get(server, "/api/scenes"))
        html = _get(server, "/scenes")
    finally:
        _stop(server)

    nomodel = _scene(board, "nomodel")
    skip = _wake(nomodel, shape="skip")
    assert skip["model_calls"] == 0
    assert skip["model_called"] is False
    assert skip["outcome"] == "silent"
    assert any(row["body"] == "再看一眼今夜降温" for row in nomodel["inbox"])
    assert nomodel["world"]["farmer"] == "老张"
    assert nomodel["world"]["plot"] == "东边一块番茄地"
    assert 'data-shape="skip" data-outcome="silent" data-model-calls="0"' in html

    timer = _scene(board, "timer")
    ticks = [event for event in timer["trace"] if event["kind"] == "tick"]
    assert any(
        item["due"] is False and item["fired"] is False and item["status"] == "armed"
        for event in ticks
        for item in event["checked"]
    )
    assert any(
        item["due"] is True and item["fired"] is True
        for event in ticks
        for item in event["checked"]
    )
    remind = _wake(timer, shape="rule_remind")
    assert remind["model_calls"] == 0
    assert remind["model_called"] is False
    assert _wake(timer, shape="skip")["model_calls"] == 0
    assert "还没到点，先不动" in html
    assert 'data-due="true" data-fired="true"' in html
    assert 'data-shape="rule_remind" data-outcome="message" data-model-calls="0"' in html


def test_dashboard_surfaces_host_tool_and_docker_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    scenario_defer(tmp_path / "data" / "defer", mode="stub")
    scenario_sandbox(tmp_path / "data" / "sandbox", mode="stub")
    server = open_server(tmp_path)
    try:
        raw = _get(server, "/api/scenes")
        html = _get(server, "/scenes")
    finally:
        _stop(server)

    board = json.loads(raw)
    defer = _scene(board, "defer")
    dosage = next(
        tool
        for event in defer["trace"]
        if event.get("kind") == "wake"
        for tool in event.get("host_tools") or []
        if tool.get("name") == "calc_dosage"
    )
    assert dosage["where"] == "host"
    assert dosage["product_ml"] == 40.0
    assert dosage["water_l"] == 60.0
    assert any(event.get("shape") == "resume" and event.get("delivered_count") == 1 for event in defer["trace"])
    assert 'data-where="host" data-tool="calc_dosage"' in html

    scene = _scene(board, "sandbox")
    assert any(event.get("kind") == "archive" and event.get("where") == "host" and event.get("appended") for event in scene["trace"])
    assert any(row.get("date") == "2026-12-06" for row in scene["archive"])
    wake = next(event for event in scene["trace"] if event.get("sandbox"))
    sandbox = wake["sandbox"]
    assert wake["delivered_count"] == 0
    assert wake.get("host_tools") == []
    assert sandbox["runner"] == "stub"
    assert sandbox["intended"] == "docker"
    assert sandbox["network"] == "none"
    assert sandbox["script_from"] == "model"
    assert sandbox["env_keys"] == ["LANG", "PATH"]
    assert sandbox["credentials_present"] is False
    assert sandbox["rainy_days"] == 4
    assert sandbox["rain_mm"] == 40.0
    assert any(row.get("kind") == "message" and "下雨 4 天" in row.get("body", "") for row in scene["outbox"])
    assert scene["delivered"] == []
    assert 'data-kind="archive" data-where="host"' in html
    assert 'data-runner="stub"' in html
    assert 'data-network="none"' in html
    assert 'data-env="LANG,PATH"' in html
    blob = raw + html + (tmp_path / "data" / "sandbox" / "observe.jsonl").read_text(encoding="utf-8")
    for secret in SECRETS:
        assert secret not in blob


def test_typed_chat_becomes_a_real_user_message(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "panel-key-should-not-appear")
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "panel-token-should-not-appear")
    server = open_server(tmp_path, mode="stub")
    try:
        page = _get(server, "/")
        sent = _post(server, "/api/chat", {"text": "叶子看着发黄"})
        html = _get(server, "/")
    finally:
        _stop(server)

    assert "本地固定回答" in page
    assert "发给控制面" in page
    assert "今夜会降温" in page
    for forbidden in ("worker", "宿主", "inbox", "outbox", "schedule_due"):
        assert forbidden not in page
        assert forbidden not in html

    assert sent["ok"] is True
    assert any(row["kind"] == "user_message" and row["body"] == "叶子看着发黄" for row in sent["inbox"])
    assert any(row["who"] == "老张" and row["text"] == "叶子看着发黄" for row in sent["chat"])
    assert any(row["who"] == "控制面" and "叶子发黄" in row["text"] for row in sent["chat"])
    assert sent["last_round"]["shape"] == "react"
    assert "叶子看着发黄" in html

    db = sqlite3.connect(tmp_path / "data" / "panel" / "desk.sqlite")
    row = db.execute(
        "SELECT kind, body FROM inbox WHERE kind = 'user_message'"
    ).fetchone()
    db.close()
    assert row == ("user_message", "叶子看着发黄")
    blob = json.dumps(sent, ensure_ascii=False) + html
    assert "panel-key-should-not-appear" not in blob
    assert "panel-token-should-not-appear" not in blob


def test_frost_warning_arms_and_fires_the_control_plane(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "panel-key-should-not-appear")
    server = open_server(tmp_path, mode="stub")
    try:
        body = _post(server, "/api/event", {"name": "frost"})
        idle = _post(server, "/api/event", {"name": "approve"})
    finally:
        _stop(server)

    assert body["ok"] is True
    assert body["frost"] is True
    assert body["forecast"] == "今夜会降温"
    assert any(row["kind"] == "followup_due" and "今夜会降温" in row["body"] for row in body["inbox"])
    assert any(row["kind"] == "followup" and row["phase"] == "done" for row in body["timers"])
    assert any("8°C" in row["body"] for row in body["outbox"])
    assert body["last_round"]["shape"] == "react"
    assert body["last_round"]["shape_label"] == "需要推理"

    db = sqlite3.connect(tmp_path / "data" / "panel" / "desk.sqlite")
    fired = db.execute(
        "SELECT kind, status, note FROM timers WHERE note LIKE '%今夜会降温%'"
    ).fetchone()
    queued = db.execute(
        "SELECT kind FROM inbox WHERE kind = 'followup_due'"
    ).fetchone()
    db.close()
    assert fired[0] == "followup"
    assert fired[1] == "done"
    assert queued[0] == "followup_due"
    assert idle["ok"] is False
    assert "没有等你点头" in idle["error"]


def test_dashboard_uses_live_only_when_a_key_is_configured(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert resolve_dashboard_mode(stub=False) == "stub"
    monkeypatch.setenv("OPENAI_API_KEY", "present")
    assert resolve_dashboard_mode(stub=False) == "live"
    assert resolve_dashboard_mode(stub=True) == "stub"


def _scene(board: dict, name: str) -> dict:
    return next(scene for scene in board["scenes"] if scene["name"] == name)


def _wake(scene: dict, *, shape: str) -> dict:
    return next(event for event in scene["trace"] if event.get("kind") == "wake" and event.get("shape") == shape)


def _get(server, path: str) -> str:
    url = f"http://127.0.0.1:{server.server_address[1]}{path}"
    with urllib.request.urlopen(url, timeout=20) as response:
        return response.read().decode("utf-8")


def _post(server, path: str, payload: dict) -> dict:
    url = f"http://127.0.0.1:{server.server_address[1]}{path}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _stop(server) -> None:
    server.shutdown()
    server.server_close()
    server._desk_thread.join(timeout=3)
