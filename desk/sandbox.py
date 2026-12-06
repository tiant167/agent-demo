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
    return _public(payload, runner=str(payload.get("runner") or "docker"))


def docker_execute(source: str, archive_text: str) -> dict:
    name = f"desk-sbx-{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix="desk-sandbox-") as tmp:
        work = Path(tmp)
        _write_workspace(work, source, archive_text)
        argv = docker_argv(work)
        argv[2:2] = ["--name", name]
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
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
