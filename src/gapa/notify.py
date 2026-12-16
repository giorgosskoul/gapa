"""Notifications: macOS notifications on the Mac, ntfy push notifications to the phone on the server."""

import json
import os
import shutil
import subprocess
import urllib.request
from urllib.parse import urlsplit

from gapa import keystore
from gapa.runtime import ON_MAC

TERMINAL_NOTIFIER = shutil.which("terminal-notifier") or "/opt/homebrew/bin/terminal-notifier"
NTFY_URL = "ntfy_url"  # secret: full topic URL, e.g. https://ntfy.sh/<long random topic>; whoever knows it can read it
NTFY_TOKEN = "ntfy_token"  # noqa: S105 (name only); optional secret: access token, for a server/topic that requires login


def notify(title: str, message: str, url: str | None = None, sound: bool = True) -> None:
    """
    Send a notification; clicking it opens `url` if given.

    :param title: Notification title
    :param message: Notification body
    :param url: Optional URL to open when the notification is clicked
    :param sound: Whether to play a sound (on ntfy: normal instead of low priority)
    :return: None
    """
    if ON_MAC:
        _mac(title, message, url, sound)
    else:
        _ntfy(title, message, url, sound)


def _mac(title: str, message: str, url: str | None, sound: bool) -> None:
    """
    Show a macOS notification with terminal-notifier, or AppleScript if it is missing.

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


def ntfy_request(
    topic_url: str, title: str, message: str, url: str | None, sound: bool, token: str | None
) -> urllib.request.Request:
    """
    Build an ntfy publish request. It is sent as JSON, so emoji in the title are fine (HTTP headers can't carry them).

    :param topic_url: Full topic URL, e.g. https://ntfy.sh/my-topic
    :param title: Notification title
    :param message: Notification body
    :param url: Optional URL to open when the notification is tapped
    :param sound: Normal priority (sound) if True, low priority (silent) if False
    :param token: Optional ntfy access token
    :return: Request ready for urlopen
    """
    parts = urlsplit(topic_url)
    if parts.scheme != "https" or not parts.netloc or not parts.path.strip("/"):
        raise ValueError("ntfy_url must look like https://ntfy.sh/<topic>")
    body = {"topic": parts.path.strip("/"), "title": title, "message": message, "priority": 3 if sound else 2}
    if url:
        body["click"] = url
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(f"https://{parts.netloc}/", data=json.dumps(body).encode(), headers=headers, method="POST")


def _ntfy(title: str, message: str, url: str | None, sound: bool) -> None:
    """
    Push the notification to the phone through ntfy; if ntfy is not set up, only log it.

    :param title: Notification title
    :param message: Notification body
    :param url: Optional URL to open when the notification is tapped
    :param sound: Whether to use normal (True) or low (False) priority
    :return: None
    """
    topic_url = keystore.get_secret(NTFY_URL)
    if os.environ.get("GAPA_OFFLINE") or not topic_url:
        print(f"[gapa notify] {title}: {message}")
        return
    req = ntfy_request(topic_url, title, message, url, sound, keystore.get_secret(NTFY_TOKEN))
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
    except OSError as exc:  # the phone just misses this one; the app still shows everything
        print(f"[gapa notify] ntfy failed ({exc!r}): {title}: {message}")
