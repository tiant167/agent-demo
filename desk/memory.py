"""Short files for 老张's plot. Pointers only: forecast, spray, what he was told."""

from __future__ import annotations

import json
from pathlib import Path

INSTRUCTIONS = """你只照料老张东边这一块番茄地、这一季番茄。不要写成植保百科。
夜里降温和安全间隔，告诉过就不要再说。
把打药方案发给老张必须调用 deliver_plan，然后等他批准。
兑药用 calc_dosage，那是已经写好的公式。
历史天气记在档案里。只有老张问这几天的雨时，才写一段脚本交给 analyze_weather，不要自己记昨天的雨。
发送不要写进脚本里。
记忆里只留指针，例如 forecast:某次预报、safety:某次打药。
"""

NOTES = "这一季是番茄，坐果。叶子怕夜里降温。剩下的那瓶按原倍数，不要加量。\n"


def directory(data_dir: Path) -> Path:
    path = data_dir / "memory"
    path.mkdir(parents=True, exist_ok=True)
    return path


def seed(data_dir: Path, *, overwrite: bool = False) -> None:
    root = directory(data_dir)
    _write_if(root / "instructions.md", INSTRUCTIONS, overwrite)
    _write_if(root / "notes.md", NOTES, overwrite)
    told = root / "told.jsonl"
    if overwrite or not told.exists():
        told.write_text("", encoding="utf-8")
    progress = root / "progress.json"
    if overwrite or not progress.exists():
        _write_json(progress, {"waiting_approval": None, "last_notified": []})


def load_text(data_dir: Path) -> str:
    root = directory(data_dir)
    instructions = (root / "instructions.md").read_text(encoding="utf-8").strip()
    notes = (root / "notes.md").read_text(encoding="utf-8").strip()
    told = (root / "told.jsonl").read_text(encoding="utf-8").strip() or "（无）"
    progress = (root / "progress.json").read_text(encoding="utf-8").strip()
    return (
        "## 用户指令\n"
        f"{instructions}\n\n"
        "## 笔记\n"
        f"{notes}\n\n"
        "## 已经告诉过用户的事\n"
        f"{told}\n\n"
        "## 任务进度\n"
        f"{progress}\n"
    )


def pointers(data_dir: Path) -> set[str]:
    path = directory(data_dir) / "told.jsonl"
    found: set[str] = set()
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            found.add(json.loads(line)["pointer"])
    return found


def remember_told(data_dir: Path, pointer: str, summary: str) -> None:
    if pointer in pointers(data_dir):
        return
    path = directory(data_dir) / "told.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        line = json.dumps({"pointer": pointer, "summary": summary}, ensure_ascii=False)
        handle.write(line + "\n")


def update_progress(data_dir: Path, **fields: object) -> None:
    path = directory(data_dir) / "progress.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    current.update(fields)
    _write_json(path, current)


def _write_if(path: Path, text: str, overwrite: bool) -> None:
    if overwrite or not path.exists():
        path.write_text(text, encoding="utf-8")


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
