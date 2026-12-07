"""Host formula versus model-written code. Docker is optional."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from desk import archive, sandbox
from desk.dosage import calc_dosage
from desk.inbox import USER_MESSAGE, counts, enqueue
from desk.llm import ANALYSIS_SOURCE
from desk.sandbox import (
    PULL_TIMEOUT,
    RUN_TIMEOUT,
    docker_argv,
    docker_daemon,
    docker_execute,
    image_present,
    run_untrusted,
    stub_execute,
)
from desk.store import plus, prepare, utc_now
from desk.timer import arm_followup, tick
from desk.worker import work_once


def test_dosage_formula_stays_on_the_host():
    result = calc_dosage(2, 1500, 30)
    assert result["where"] == "host"
    assert result["product_ml"] == 40.0
    assert result["water_l"] == 60.0
    assert "env_keys" not in result


def test_archive_append_is_idempotent_and_does_not_wake_a_model(tmp_path):
    data = tmp_path / "plot"
    conn = prepare(data)
    archive.seed(data, [{"date": "2026-12-04", "low_c": 11, "rain_mm": 4, "frost": False}])
    now = utc_now()
    arm_followup(
        conn,
        note="记下今天的雨",
        due_at=plus(now, -1),
        actual={"date": "2026-12-06", "low_c": 8, "rain_mm": 12, "frost": False},
    )
    fired = tick(conn, now=now)
    again = tick(conn, now=plus(now, 5))
    rows = archive.read_rows(data)
    assert len(fired) == 1 and fired[0]["archived"] is True and fired[0]["created"] is False
    assert again == []
    assert counts(conn)["pending"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"] == 0
    assert [row["date"] for row in rows] == ["2026-12-04", "2026-12-06"]
    assert archive.append_actual(data, rows[-1], now=now) is False
    assert len(archive.read_rows(data)) == 2
    conn.close()


def test_stub_runner_executes_the_model_script_without_secrets(monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    archive_text = "\n".join(
        json.dumps(row, ensure_ascii=False)
        for row in (
            {"date": "2026-12-02", "low_c": 9, "rain_mm": 6, "frost": False},
            {"date": "2026-12-03", "low_c": 7, "rain_mm": 18, "frost": True},
            {"date": "2026-12-04", "low_c": 11, "rain_mm": 4, "frost": False},
            {"date": "2026-12-01", "low_c": 14, "rain_mm": 0, "frost": False},
            {"date": "2026-12-06", "low_c": 8, "rain_mm": 12, "frost": False},
        )
    ) + "\n"
    result = stub_execute(ANALYSIS_SOURCE, archive_text)
    assert result["runner"] == "stub"
    assert result["intended"] == "docker"
    assert result["network"] == "none"
    assert result["read_only"] is True
    assert result["script_from"] == "model"
    assert result["env_keys"] == ["LANG", "PATH"]
    assert result["credentials_present"] is False
    assert result["days"] == 5
    assert result["rainy_days"] == 4
    assert result["rain_mm"] == 40.0
    blob = json.dumps(result)
    assert "secret-token-not-for-sandbox" not in blob
    assert "secret-api-key-not-for-sandbox" not in blob


def test_host_uses_the_injected_executor(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    data = tmp_path / "plot"
    conn = prepare(data)
    archive.seed(data, [{"date": "2026-12-06", "low_c": 8, "rain_mm": 3, "frost": False}])
    seen = {}

    def fake(source, archive_text):
        seen["source"] = source
        seen["archive"] = archive_text
        return {
            "runner": "fake",
            "days": 5,
            "rainy_days": 9,
            "rain_mm": 1,
            "frost_days": 0,
            "env_keys": ["LANG", "PATH"],
            "credentials_present": False,
        }

    from desk.inbox import USER_MESSAGE, enqueue
    from desk.outbox import MESSAGE, by_kind

    enqueue(conn, kind=USER_MESSAGE, body="看看这几天的雨。", now=utc_now())
    outcome = work_once(conn, data, mode="stub", sandbox_runner=fake)
    assert "weather.jsonl" in seen["source"]
    assert "2026-12-06" in seen["archive"]
    assert outcome["sandbox"]["runner"] == "fake"
    assert outcome["sandbox"]["rainy_days"] == 9
    assert outcome["host_tools"] == []
    assert "下雨 9 天" in by_kind(conn, MESSAGE)[0]["body"]
    assert archive.export_text(data) == seen["archive"]
    conn.close()


def test_docker_argv_is_a_short_lived_closed_container():
    argv = docker_argv(__import__("pathlib").Path("/tmp/desk-work"))
    assert argv[:3] == ["docker", "run", "--rm"]
    assert argv[argv.index("--network") + 1] == "none"
    assert "--read-only" in argv
    assert "--tmpfs" in argv and argv[argv.index("--tmpfs") + 1] == "/tmp"
    assert "LANG=C.UTF-8" in argv
    assert "PATH=/usr/local/bin:/usr/bin:/bin" in argv
    joined = " ".join(argv)
    assert "DESK_OUTBOUND_TOKEN" not in joined
    assert "OPENAI_API_KEY" not in joined
    assert "python:3.12-alpine" in argv
    assert argv[-4:] == ["python", "-I", "-B", "/work/analyze.py"]


def test_docker_timeout_returns_chinese_and_removes_the_container(monkeypatch, capsys):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((list(argv), kwargs.get("timeout")))
        if argv[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "rm"]:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "run"]:
            assert kwargs.get("timeout") == RUN_TIMEOUT
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout") or 0)
        raise AssertionError(argv)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    result = docker_execute("print(1)\n", "{}\n")
    assert result["runner"] == "docker"
    assert "超过" in result["error"]
    assert "docker pull python:3.12-alpine" in result["error"]
    assert RUN_TIMEOUT > 5
    removed = [argv for argv, _timeout in calls if argv[:3] == ["docker", "rm", "-f"]]
    assert removed == [["docker", "rm", "-f", f"desk-sbx-{os.getpid()}"]]
    assert "临时容器" in capsys.readouterr().err


def test_missing_image_is_pulled_before_any_run(monkeypatch, capsys):
    commands = []

    def fake_run(argv, **kwargs):
        commands.append(argv[1])
        if argv[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(argv, 1, "", "Error: No such image: python:3.12-alpine")
        if argv[:2] == ["docker", "pull"]:
            assert kwargs.get("timeout") == PULL_TIMEOUT
            assert PULL_TIMEOUT > RUN_TIMEOUT
            return subprocess.CompletedProcess(argv, 1, "", "pull failed")
        raise AssertionError(argv)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    result = docker_execute("print(1)\n", "{}\n")
    assert commands == ["image", "pull"]
    assert "docker pull python:3.12-alpine" in result["error"]
    assert "自动拉取也没成功" in result["error"]
    assert "临时容器" in capsys.readouterr().err


def test_pull_timeout_names_the_image(monkeypatch):
    def fake_run(argv, **kwargs):
        if argv[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(argv, 1, "", "Error: No such image: python:3.12-alpine")
        if argv[:2] == ["docker", "pull"]:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout") or 0)
        raise AssertionError(argv)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    result = docker_execute("print(1)\n", "{}\n")
    assert "拉取 python:3.12-alpine 超时" in result["error"]
    assert "docker pull python:3.12-alpine" in result["error"]


def test_docker_down_does_not_start_a_pull(monkeypatch):
    commands = []

    def fake_run(argv, **kwargs):
        commands.append(argv[1])
        return subprocess.CompletedProcess(
            argv,
            1,
            "",
            "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?",
        )

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    result = docker_execute("print(1)\n", "{}\n")
    assert commands == ["image"]
    assert "启动 Docker" in result["error"]
    assert "docker pull python:3.12-alpine" in result["error"]


def test_cached_image_runs_and_still_removes_the_container(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if argv[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "rm"]:
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["docker", "run"]:
            stdout = json.dumps(
                {"days": 1, "rainy_days": 1, "rain_mm": 12, "frost_days": 0, "env_keys": ["LANG", "PATH"]}
            )
            return subprocess.CompletedProcess(argv, 0, stdout, "")
        raise AssertionError(argv)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    result = docker_execute("print(1)\n", "{}\n")
    assert result["runner"] == "docker"
    assert result["rain_mm"] == 12.0 or result["rain_mm"] == 12
    assert ["docker", "rm", "-f", f"desk-sbx-{os.getpid()}"] in calls
    assert not any(argv[1] == "pull" for argv in calls)


def test_early_chat_does_not_offer_or_run_the_archive_tool(tmp_path):
    data = tmp_path / "plot"
    conn = prepare(data)
    enqueue(conn, kind=USER_MESSAGE, body="叶子看着发黄", now=utc_now())
    started = []

    def runner(source, archive_text):
        started.append(source)
        return {"error": "不应该启动"}

    def model(messages, tools, *, mode):
        names = [item["function"]["name"] for item in tools]
        assert "analyze_weather" not in names
        assert "analyze_weather" not in messages[0]["content"].split("用工具：")[1].split("叶子、浇水")[0]
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "analyze_weather",
                        "arguments": json.dumps({"source": "print(1)"}),
                    },
                }
            ],
        }

    outcome = work_once(conn, data, mode="stub", model=model, sandbox_runner=runner)
    assert started == []
    assert outcome["sandbox"] is None
    conn.close()


def test_recent_rain_question_offers_the_archive_tool(tmp_path):
    data = tmp_path / "plot"
    conn = prepare(data)
    enqueue(conn, kind=USER_MESSAGE, body="看看这几天的雨，这块地还要不要进。", now=utc_now())
    seen = {}

    def model(messages, tools, *, mode):
        seen["names"] = [item["function"]["name"] for item in tools]
        seen["system"] = messages[0]["content"]
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "reply_to_user",
                        "arguments": json.dumps({"text": "老张，先别进地。"}),
                    },
                }
            ],
        }

    work_once(conn, data, mode="stub", model=model)
    assert "analyze_weather" in seen["names"]
    assert "analyze_weather" in seen["system"]
    conn.close()


@pytest.mark.skipif(not docker_daemon(), reason="需要本机 Docker daemon")
@pytest.mark.skipif(not image_present(), reason="需要本地镜像 python:3.12-alpine，测试不拉取")
def test_docker_execute_strips_secrets_when_daemon_is_up(monkeypatch):
    monkeypatch.setenv("DESK_OUTBOUND_TOKEN", "secret-token-not-for-sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-api-key-not-for-sandbox")
    result = run_untrusted(
        ANALYSIS_SOURCE,
        json.dumps({"date": "2026-12-06", "low_c": 8, "rain_mm": 12, "frost": False}) + "\n",
    )
    assert result["runner"] == "docker"
    assert result["network"] == "none"
    assert result["env_keys"] == ["LANG", "PATH"]
    assert result["credentials_present"] is False
    assert result["rainy_days"] == 1
    assert result["rain_mm"] == 12.0
    blob = json.dumps(result)
    assert "secret-token-not-for-sandbox" not in blob
    assert "secret-api-key-not-for-sandbox" not in blob
