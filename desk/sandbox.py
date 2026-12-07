"""Short-lived container for code the model just wrote.

The isolation boundary is `docker run --rm --network none`. The process is
not a sleeping VM. `--stub` uses the same script and a read-only archive
through `stub_execute`, so the story runs without a daemon. That stand-in
is not the boundary.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

IMAGE = "python:3.12-alpine"
SECRET_ENV = ("DESK_OUTBOUND_TOKEN", "OPENAI_API_KEY")
INSPECT_TIMEOUT = 15
PULL_TIMEOUT = 180
RUN_TIMEOUT = 60
REMOVE_TIMEOUT = 15


def docker_argv(work: Path, *, image: str = IMAGE) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--pids-limit",
        "64",
        "--memory",
        "128m",
        "--tmpfs",
        "/tmp",
        "-e",
        "LANG=C.UTF-8",
        "-e",
        "PATH=/usr/local/bin:/usr/bin:/bin",
        "-v",
        f"{work.resolve()}:/work:ro",
        "-w",
        "/work",
        image,
        "python",
        "-I",
        "-B",
        "/work/analyze.py",
    ]


def docker_daemon() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def image_present(image: str = IMAGE) -> bool:
    if not docker_daemon():
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def run_untrusted(source: str, archive_text: str, *, execute=None) -> dict:
    runner = execute or docker_execute
    payload = runner(source, archive_text)
    if not isinstance(payload, dict):
        raise RuntimeError("沙箱没有交回 JSON 对象")
    if payload.get("error"):
        return {"error": str(payload["error"]), "runner": str(payload.get("runner") or "docker")}
    return _public(payload, runner=str(payload.get("runner") or "docker"))


def docker_execute(source: str, archive_text: str) -> dict:
    name = f"desk-sbx-{os.getpid()}"
    problem = _prepare_image()
    if problem:
        return _failure(problem)
    with tempfile.TemporaryDirectory(prefix="desk-sandbox-") as tmp:
        work = Path(tmp)
        _write_workspace(work, source, archive_text)
        argv = docker_argv(work)
        argv[2:2] = ["--name", name]
        timed_out = False
        missing = False
        proc = None
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=RUN_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            timed_out = True
        except OSError:
            missing = True
        finally:
            _remove_container(name)
    if timed_out:
        return _failure(
            f"临时容器超过 {RUN_TIMEOUT} 秒还没算完，已经停掉。"
            "请确认 Docker 已经启动。若本机还没有镜像，先执行："
            "docker pull python:3.12-alpine"
        )
    if missing or proc is None:
        return _failure("没有跑起临时容器。请确认本机已安装并启动 Docker。")
    return _from_process(proc, runner="docker")


def stub_execute(source: str, archive_text: str) -> dict:
    """Run the model script without Docker. Same files, same stripped env."""
    with tempfile.TemporaryDirectory(prefix="desk-sandbox-") as tmp:
        work = Path(tmp)
        _write_workspace(work, source, archive_text)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(work / "analyze.py")],
            cwd=work,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    return _from_process(proc, runner="stub")


def _prepare_image(image: str = IMAGE) -> str | None:
    """None when the image is ready to run. Otherwise a sentence for the user."""
    try:
        inspect = subprocess.run(
            ["docker", "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=INSPECT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            "检查本机有没有 python:3.12-alpine 时超时了。"
            "请先确认 Docker 已经启动，再执行：docker pull python:3.12-alpine"
        )
    except OSError:
        return "这台机器上没有 docker 命令。装好并启动 Docker 之后执行：docker pull python:3.12-alpine"
    if inspect.returncode == 0:
        return None
    detail = inspect.stderr or ""
    if _daemon_unavailable(detail):
        return "Docker 没有连上。请先启动 Docker，再执行：docker pull python:3.12-alpine"
    try:
        pull = subprocess.run(
            ["docker", "pull", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=PULL_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "拉取 python:3.12-alpine 超时了。请在本机执行：docker pull python:3.12-alpine，完成后再试。"
    except OSError:
        return "这台机器上没有 docker 命令。装好并启动 Docker 之后执行：docker pull python:3.12-alpine"
    if pull.returncode != 0:
        if _daemon_unavailable(pull.stderr or ""):
            return "Docker 没有连上。请先启动 Docker，再执行：docker pull python:3.12-alpine"
        return "本机没有 python:3.12-alpine，自动拉取也没成功。请执行：docker pull python:3.12-alpine"
    return None


def _daemon_unavailable(text: str) -> bool:
    lowered = text.lower()
    return "cannot connect" in lowered or "docker.sock" in lowered or "daemon" in lowered


def _remove_container(name: str) -> None:
    try:
        subprocess.run(
            ["docker", "rm", "-f", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=REMOVE_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return


def _failure(message: str) -> dict:
    print(f"临时容器：{message}", file=sys.stderr)
    return {"error": message, "runner": "docker"}


def _write_workspace(work: Path, source: str, archive_text: str) -> None:
    script = work / "analyze.py"
    archive = work / "weather.jsonl"
    script.write_text(source, encoding="utf-8")
    archive.write_text(archive_text, encoding="utf-8")
    archive.chmod(0o444)
    script.chmod(0o555)


def _from_process(proc: subprocess.CompletedProcess, *, runner: str) -> dict:
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"沙箱脚本失败：{detail}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("沙箱没有交回 JSON") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("沙箱没有交回 JSON 对象")
    payload["runner"] = runner
    return _public(payload, runner=runner)


def _public(payload: dict, *, runner: str) -> dict:
    keys = [str(key) for key in (payload.get("env_keys") or [])]
    return {
        "runner": runner,
        "intended": "docker",
        "network": "none",
        "read_only": True,
        "script_from": "model",
        "env_keys": keys,
        "credentials_present": any(name in keys for name in SECRET_ENV),
        "days": payload.get("days"),
        "rainy_days": payload.get("rainy_days"),
        "rain_mm": payload.get("rain_mm"),
        "frost_days": payload.get("frost_days"),
    }
