"""Filesystem locations used by GAPA."""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("GAPA_DATA_DIR") or PROJECT_ROOT / "data")  # override for tests / servers
SETTINGS_FILE = DATA_DIR / "settings.json"
DB_FILE = DATA_DIR / "gapa.db"
DIARY_DIR = DATA_DIR / "diary"


def ensure_dirs() -> None:
    """
    Create the data directories if they do not exist yet.

    :return: None
    """
    DATA_DIR.mkdir(exist_ok=True)
    DIARY_DIR.mkdir(exist_ok=True)
