"""Per-plot weather archive. The control plane owns it.

The vendor can answer for today and the next seven days. Yesterday's rain
stays here, appended by a timer beat. A sandbox only receives a copy.
"""

from __future__ import annotations

import json
from pathlib import Path

from desk.observe import note_archive


def path_for(data_dir: Path) -> Path:
    return data_dir / "world" / "weather.jsonl"


def read_rows(data_dir: Path) -> list[dict]:
    file = path_for(data_dir)
    if not file.exists():
        return []
    rows = []
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line))
    return rows


def export_text(data_dir: Path) -> str:
    file = path_for(data_dir)
    if not file.exists():
        return ""
    return file.read_text(encoding="utf-8")


def seed(data_dir: Path, rows: list[dict]) -> None:
    file = path_for(data_dir)
    file.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(_row(row), ensure_ascii=False) + "\n" for row in rows)
    file.write_text(body, encoding="utf-8")


def append_actual(data_dir: Path, reading: dict, *, now: str) -> bool:
    date = str(reading.get("date") or "")
    if not date:
        raise ValueError("weather actual needs a date")
    rows = read_rows(data_dir)
    if any(str(row.get("date")) == date for row in rows):
        note_archive(data_dir, now=now, date=date, appended=False)
        return False
    file = path_for(data_dir)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_row(reading), ensure_ascii=False) + "\n")
    note_archive(data_dir, now=now, date=date, appended=True)
    return True


def _row(reading: dict) -> dict:
    return {
        "date": str(reading.get("date")),
        "low_c": reading.get("low_c"),
        "rain_mm": reading.get("rain_mm", 0),
        "frost": bool(reading.get("frost")),
    }
