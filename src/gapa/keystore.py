"""Store and read the Anthropic API key from the macOS Keychain."""

import keyring

SERVICE = "gapa"
ACCOUNT = "anthropic_api_key"


def set_api_key(key: str) -> None:
    """
    Save the API key in the macOS Keychain.

    :param key: The Anthropic API key
    :return: None
    """
    keyring.set_password(SERVICE, ACCOUNT, key)


def get_api_key() -> str | None:
    """
    Read the API key from the macOS Keychain.

    :return: The API key, or None if it has not been set
    """
    return keyring.get_password(SERVICE, ACCOUNT)
