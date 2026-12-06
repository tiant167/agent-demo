"""老张的一块番茄地。控制面在宿主上读它，不把它搬进沙箱。"""

from __future__ import annotations

import json
from pathlib import Path

from desk.store import plus, utc_now


def ensure(data_dir: Path) -> None:
    path = _file(data_dir)
    if not path.exists():
        write(data_dir, default_plot())


def default_plot() -> dict:
    return {
        "farmer": "老张",
        "plot": "东边一块番茄地",
        "crop": "番茄",
        "area_mu": 2.0,
        "stage": "坐果",
        "soil": "偏湿",
        "weather": {
            "forecast_id": "calm-morning",
            "low_c": 16,
            "frost_risk": False,
            "rain": False,
        },
        "spray": {
            "id": "spray-1",
            "product": "剩下的那瓶",
            "dilution": 1500,
            "water_l_per_mu": 30,
            "applied": True,
            "safe_after": plus(utc_now(), 48 * 3600),
        },
    }


def write(data_dir: Path, plot: dict) -> None:
    _file(data_dir).write_text(
        json.dumps(plot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load(data_dir: Path) -> dict:
    return json.loads(_file(data_dir).read_text(encoding="utf-8"))


def snapshot(data_dir: Path, told: set[str]) -> dict:
    plot = load(data_dir)
    return {
        "farmer": plot["farmer"],
        "plot": plot["plot"],
        "crop": plot["crop"],
        "area_mu": plot["area_mu"],
        "stage": plot["stage"],
        "soil": plot["soil"],
        "weather": plot["weather"],
        "spray": {
            "id": plot["spray"]["id"],
            "product": plot["spray"]["product"],
            "applied": plot["spray"]["applied"],
            "safe_after": plot["spray"]["safe_after"],
            "dilution": plot["spray"]["dilution"],
        },
        "told": sorted(told),
    }


def deliver(data_dir: Path, text: str) -> dict:
    path = data_dir / "world" / "delivered.json"
    items = []
    if path.exists():
        items = json.loads(path.read_text(encoding="utf-8"))
    for item in items:
        if item["text"] == text:
            return {"ok": True, "duplicate": True}
    items.append({"text": text})
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "duplicate": False}


def delivered(data_dir: Path) -> list[dict]:
    path = data_dir / "world" / "delivered.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _file(data_dir: Path) -> Path:
    path = data_dir / "world"
    path.mkdir(parents=True, exist_ok=True)
    return path / "plot.json"
