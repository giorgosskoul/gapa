"""Where GAPA runs: the Mac (launchd, Keychain, macOS notifications) or a Linux server (systemd, secret files, ntfy)."""

import os
import subprocess
import sys

ON_MAC = sys.platform == "darwin"

# Address the web app listens on. The server sets GAPA_HOST to its Tailscale IP, so it is never on the public internet.
HOST = os.environ.get("GAPA_HOST", "127.0.0.1")
PORT = int(os.environ.get("GAPA_PORT", "8765"))

# Address used in notification links, e.g. http://gapa:8765 on the server (Tailscale name).
APP_URL = os.environ.get("GAPA_PUBLIC_URL") or f"http://{HOST}:{PORT}"


def open_url(url: str) -> None:
    """
    Open a page in the browser on the Mac; does nothing on a server (there is no screen).

    :param url: Page to open
    :return: None
    """
    if ON_MAC:
        subprocess.run(["open", url], check=False)
