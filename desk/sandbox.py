"""A short-lived process for one calculation. Not the agent's home.

The host writes a script. The child gets a stripped environment:
no outbound token, no API key.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def dosage_source(area_mu: float, dilution: float, water_l_per_mu: float) -> str:
    """Ephemeral script. Numbers come from the plot; the sandbox only evaluates them."""
    return (
        "import json, os\n"
        f"area_mu = {area_mu!r}\n"
        f"dilution = {dilution!r}\n"
        f"water_l_per_mu = {water_l_per_mu!r}\n"
        "product_ml = area_mu * water_l_per_mu * 1000.0 / dilution\n"
        "water_l = area_mu * water_l_per_mu\n"
        "print(json.dumps({\n"
        '    "area_mu": area_mu,\n'
        '    "dilution": dilution,\n'
        '    "product_ml": round(product_ml, 2),\n'
        '    "water_l": round(water_l, 2),\n'
        '    "env_keys": sorted(os.environ),\n'
        "}))\n"
    )


def run_calc(source: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="desk-sandbox-") as tmp:
        script = Path(tmp) / "dosage.py"
        script.write_text(source, encoding="utf-8")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
        }
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(script)],
            cwd=tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"沙箱计算失败：{detail}")
    return json.loads(proc.stdout)
