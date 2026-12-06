"""The local page has to show a no-model route and a sandbox send."""

from __future__ import annotations

import json
import urllib.request

from desk.dashboard import open_server
from desk.scenarios import scenario_nomodel, scenario_sandbox, scenario_timer

SECRETS = (
    "secret-token-not-for-sandbox",
    "secret-api-key-not-for-sandbox",
    "host-only-send-token",
    "local-sim-token",
)


def test_dashboard_surfaces_routes_that_do_not_call_the_model(tmp_path):
    scenario_nomodel(tmp_path / "data" / "nomodel", mode="stub")
    scenario_timer(tmp_path / "data" / "timer", mode="stub")
    server = open_server(tmp_path)
    try:
        assert server.server_address[0] == "127.0.0.1"
        board = json.loads(_get(server, "/api/state"))
        html = _get(server, "/")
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
    assert "未到期，不写入 inbox" in html
    assert 'data-due="true" data-fired="true"' in html
    assert 'data-shape="rule_remind" data-outcome="message" data-model-calls="0"' in html


def test_dashboard_surfaces_sandbox_approval_and_host_send(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    scenario_sandbox(tmp_path / "data" / "sandbox", mode="stub")
    server = open_server(tmp_path)
    try:
        raw = _get(server, "/api/state")
        html = _get(server, "/")
    finally:
        _stop(server)

    scene = _scene(json.loads(raw), "sandbox")
    wakes = [event for event in scene["trace"] if event["kind"] == "wake"]
    approval = next(event for event in wakes if event["outcome"] == "approval")
    resume = next(event for event in wakes if event["shape"] == "resume")
    sandbox = approval["sandbox"]
    assert approval["shape"] == "react"
    assert approval["model_calls"] >= 1
    assert approval["delivered_count"] == 0
    assert sandbox["product_ml"] == 40.0
    assert sandbox["water_l"] == 60.0
    assert sandbox["env_keys"] == ["LANG", "PATH"]
    assert sandbox["credentials_present"] is False
    assert "DESK_OUTBOUND_TOKEN" not in sandbox["env_keys"]
    assert "OPENAI_API_KEY" not in sandbox["env_keys"]
    assert resume["delivered_count"] == 1
    assert resume["model_calls"] >= 1
    assert len(scene["delivered"]) == 1
    assert any(row["status"] == "awaiting_approval" for row in scene["sessions"]) is False

    marker = (
        f'data-shape="react" data-outcome="approval" data-model-calls="{approval["model_calls"]}" '
        f'data-delivered="0" data-env="LANG,PATH"'
    )
    assert marker in html
    assert 'data-shape="resume"' in html
    assert 'data-delivered="1"' in html
    assert "用药 40.0 毫升" in html
    assert "兑水 60.0 升" in html
    blob = raw + html + (tmp_path / "data" / "sandbox" / "observe.jsonl").read_text(encoding="utf-8")
    for secret in SECRETS:
        assert secret not in blob


def _scene(board: dict, name: str) -> dict:
    return next(scene for scene in board["scenes"] if scene["name"] == name)


def _wake(scene: dict, *, shape: str) -> dict:
    return next(event for event in scene["trace"] if event.get("kind") == "wake" and event.get("shape") == shape)


def _get(server, path: str) -> str:
    url = f"http://127.0.0.1:{server.server_address[1]}{path}"
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.read().decode("utf-8")


def _stop(server) -> None:
    server.shutdown()
    server.server_close()
    server._desk_thread.join(timeout=3)
