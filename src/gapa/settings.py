"""Small JSON settings store (non-secret values only)."""

import json
from typing import Any

from gapa.paths import SETTINGS_FILE, ensure_dirs

DEFAULTS: dict[str, Any] = {
    "api_key_expires": None,  # ISO date, e.g. "2027-02-28"
    "credit_loaded_eur": 5.0,  # total credit ever loaded on the API account
    "low_credit_warn_eur": 1.0,  # warn when estimated remaining credit drops below this
    "timezone": "Europe/Athens",
    "usage_push_url": None,  # Mac only: GAPA server that receives Claude Code usage, e.g. "http://gapa:8765"
}


def load() -> dict[str, Any]:
    """
    Load settings from disk, filling in defaults for missing keys.

    :return: Settings dictionary
    """
    data = {}
    if SETTINGS_FILE.exists():
        data = json.loads(SETTINGS_FILE.read_text())
    return {**DEFAULTS, **data}


def save(settings: dict[str, Any]) -> None:
    """
    Write settings to disk.

    :param settings: Full settings dictionary to persist
    :return: None
    """
    ensure_dirs()
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2, sort_keys=True))


def update(**changes: Any) -> dict[str, Any]:
    """
    Update some settings and persist them.

    :param changes: Settings keys and their new values
    :return: The updated settings dictionary
    """
    settings = load()
    settings.update(changes)
    save(settings)
    return settings
