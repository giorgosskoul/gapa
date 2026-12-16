"""
Install/uninstall the launchd agents on the Mac.

Two setups:
- local (`gapa install`): the Mac runs the web app and the every-minute tick;
- server (`gapa install-push`): the server runs GAPA, and the Mac only sends Claude Code usage to it every 5 minutes.
"""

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
PUSH_AGENTS = {
    # Every 5 minutes while awake: send new Claude Code usage to the GAPA server
    "com.gapa.push": _agent("com.gapa.push", ["push-usage"], RunAtLoad=True, StartInterval=300),
}


def _load(agents: dict) -> None:
    """
    Write plists to ~/Library/LaunchAgents and (re)load them.

    :param agents: {label: plist dictionary}
    :return: None
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    for label, spec in agents.items():
        path = LAUNCH_AGENTS / f"{label}.plist"
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
        path.write_bytes(plistlib.dumps(spec))
        subprocess.run(["launchctl", "load", "-w", str(path)], check=True)
        print(f"loaded {label}")


def _remove(agents: dict) -> None:
    """
    Unload and delete plists (missing ones are skipped).

    :param agents: {label: plist dictionary}
    :return: None
    """
    for label in agents:
        path = LAUNCH_AGENTS / f"{label}.plist"
        if path.exists():
            subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
            path.unlink()
            print(f"removed {label}")


def install() -> None:
    """
    Local setup: run the web app and the tick on this Mac (removes the push agent).

    :return: None
    """
    _remove(PUSH_AGENTS)
    _load(AGENTS)


def install_push() -> None:
    """
    Server setup: stop the local web app and tick, and only push Claude Code usage to the server.

    :return: None
    """
    _remove(AGENTS)
    _load(PUSH_AGENTS)


def uninstall() -> None:
    """
    Unload and remove every GAPA launchd agent.

    :return: None
    """
    _remove({**AGENTS, **PUSH_AGENTS})
