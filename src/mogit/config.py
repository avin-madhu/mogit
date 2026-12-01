"""Tiny settings file: the chosen theme and the art tile preferences."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def config_path() -> Path:
    override = os.environ.get("MOGIT_CONFIG_DIR")
    if override:
        return Path(override) / "config.json"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "mogit" / "config.json"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mogit" / "config.json"


def load() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(**changes: object) -> None:
    """Merge ``changes`` into the settings file. Never raises: settings are a nicety."""
    data = load()
    data.update(changes)
    path = config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
