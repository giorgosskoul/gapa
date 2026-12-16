"""Install/uninstall the launchd agents that keep GAPA running."""

import plistlib
import subprocess
from pathlib import Path

from gapa.paths import DATA_DIR, PROJECT_ROOT

LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
GAPA_BIN = PROJECT_ROOT / ".venv" / "bin" / "gapa"
LOG_DIR = DATA_DIR / "logs"


def _agent(label: str, args: list[str], **extra) -> dict:
    """
    Build a launchd plist dictionary.

    :param label: Agent label, e.g. 'com.gapa.tick'
    :param args: Arguments passed to the gapa binary
    :param extra: Extra plist keys (RunAtLoad, StartInterval, ...)
    :return: Plist dictionary
    """
    name = label.split(".")[-1]
    return {
        "Label": label,
        "ProgramArguments": [str(GAPA_BIN), *args],
        "WorkingDirectory": str(PROJECT_ROOT),
        "StandardOutPath": str(LOG_DIR / f"{name}.log"),
        "StandardErrorPath": str(LOG_DIR / f"{name}.log"),
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin"},
        **extra,
    }


AGENTS = {
    # Web app, started at login and restarted if it crashes
    "com.gapa.server": _agent("com.gapa.server", ["serve"], RunAtLoad=True, KeepAlive=True),
    # Every minute while awake: reminders, daily/weekly checks (also fires right after wake)
    "com.gapa.tick": _agent("com.gapa.tick", ["tick"], RunAtLoad=True, StartInterval=60),
}


def install() -> None:
    """
    Write the plists to ~/Library/LaunchAgents and (re)load them.

    :return: None
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    for label, spec in AGENTS.items():
        path = LAUNCH_AGENTS / f"{label}.plist"
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
        path.write_bytes(plistlib.dumps(spec))
        subprocess.run(["launchctl", "load", "-w", str(path)], check=True)
        print(f"loaded {label}")


def uninstall() -> None:
    """
    Unload and remove the GAPA launchd agents.

    :return: None
    """
    for label in AGENTS:
        path = LAUNCH_AGENTS / f"{label}.plist"
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
        path.unlink(missing_ok=True)
        print(f"removed {label}")
