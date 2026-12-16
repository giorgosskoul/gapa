"""macOS notifications."""

import shutil
import subprocess

TERMINAL_NOTIFIER = shutil.which("terminal-notifier") or "/opt/homebrew/bin/terminal-notifier"


def notify(title: str, message: str, url: str | None = None, sound: bool = True) -> None:
    """
    Show a macOS notification; clicking it opens `url` if given.

    :param title: Notification title
    :param message: Notification body
    :param url: Optional URL to open when the notification is clicked
    :param sound: Whether to play the default sound
    :return: None
    """
    try:
        cmd = [TERMINAL_NOTIFIER, "-title", title, "-message", message, "-group", f"gapa-{title}"]
        if url:
            cmd += ["-open", url]
        if sound:
            cmd += ["-sound", "default"]
        subprocess.run(cmd, check=True, capture_output=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        # Fallback: built-in AppleScript notification (not clickable)
        def safe(s: str) -> str:
            return s.replace("\\", "\\\\").replace('"', '\\"')

        script = f'display notification "{safe(message)}" with title "{safe(title)}"'
        subprocess.run(["osascript", "-e", script], check=False)
