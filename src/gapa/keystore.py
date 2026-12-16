"""
Secrets (the Anthropic API key, the usage push token, ...).

Each secret is looked up in this order:
1. an environment variable, e.g. GAPA_ANTHROPIC_API_KEY;
2. a file in the secrets folder (/etc/gapa on the server, readable only by root and the gapa user);
3. the macOS Keychain (on the Mac).
"""

import os
from pathlib import Path

from gapa.runtime import ON_MAC

SERVICE = "gapa"
API_KEY = "anthropic_api_key"
PUSH_TOKEN = "usage_push_token"  # noqa: S105 (a secret's name, not a secret); shared by the Mac (sender) and the server (receiver) of Claude Code usage


def secrets_dir() -> Path | None:
    """
    Folder holding one file per secret, or None on the Mac unless GAPA_SECRETS_DIR is set.

    :return: Folder path or None
    """
    folder = os.environ.get("GAPA_SECRETS_DIR")
    if folder:
        return Path(folder)
    return None if ON_MAC else Path("/etc/gapa")


def get_secret(name: str) -> str | None:
    """
    Read a secret from the environment, the secrets folder, or the macOS Keychain.

    :param name: Secret name, e.g. 'anthropic_api_key'
    :return: The secret, or None if it is not set anywhere
    """
    value = os.environ.get(f"GAPA_{name.upper()}", "").strip()
    if value:
        return value
    folder = secrets_dir()
    if folder:
        try:
            value = (folder / name).read_text().strip()
        except OSError:  # missing file or no permission
            value = ""
        if value:
            return value
    if ON_MAC:
        import keyring

        return keyring.get_password(SERVICE, name)
    return None


def set_secret(name: str, value: str) -> None:
    """
    Save a secret in the macOS Keychain (on the server, secrets are files that root writes; see deploy/DEPLOY.md).

    :param name: Secret name
    :param value: Secret value
    :return: None
    """
    if not ON_MAC:
        raise RuntimeError(f"On the server, put the secret in {secrets_dir()}/{name} instead (see deploy/DEPLOY.md).")
    import keyring

    keyring.set_password(SERVICE, name, value)


def set_api_key(key: str) -> None:
    """
    Save the API key in the macOS Keychain.

    :param key: The Anthropic API key
    :return: None
    """
    set_secret(API_KEY, key)


def get_api_key() -> str | None:
    """
    Read the API key (environment, secrets folder, or macOS Keychain).

    :return: The API key, or None if it has not been set
    """
    return get_secret(API_KEY)
