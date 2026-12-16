"""Filesystem locations used by GAPA."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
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
