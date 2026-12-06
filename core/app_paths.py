"""
core/app_paths.py

Resolves writable data/database directories across Windows, macOS, Linux,
Web, Android, and iOS (using FLET_APP_STORAGE_DATA when provided by Flet).
"""

from __future__ import annotations

import os
from pathlib import Path


def get_data_dir() -> Path:
    flet_dir = os.environ.get("FLET_APP_STORAGE_DATA")
    if flet_dir:
        base = Path(flet_dir)
    else:
        base = Path(__file__).resolve().parent.parent / "data"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_db_path() -> Path:
    return get_data_dir() / "aj_ai.db"


def get_settings_path() -> Path:
    return get_data_dir() / "settings.json"


def get_keys_fallback_path() -> Path:
    return get_data_dir() / ".keys.json"
