"""Persisted face-follow settings (camera orientation etc.).

The camera is physically mounted, so its orientation must survive a reboot.
Settings live in a small JSON file next to the project, e.g.

    /opt/aura_x5/config/face_follow.json  ->  {"rotate": 90}

Override the path with the AURA_FOLLOW_CONFIG environment variable.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

_LOCK = threading.Lock()


def config_path() -> Path:
    override = os.environ.get("AURA_FOLLOW_CONFIG")
    if override:
        return Path(override)
    # .../firmware/face_follow/settings.py -> .../aura_x5/config/face_follow.json
    return Path(__file__).resolve().parents[2] / "config" / "face_follow.json"


def load_settings() -> Dict[str, Any]:
    path = config_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(values: Dict[str, Any]) -> Dict[str, Any]:
    """Merge `values` into the stored settings and write them back."""
    path = config_path()
    with _LOCK:
        data = load_settings()
        data.update(values)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            tmp.replace(path)
        except OSError as exc:
            print(f"[settings] write {path} failed: {exc}", flush=True)
        return data
