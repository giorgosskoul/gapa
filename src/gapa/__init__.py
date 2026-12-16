"""GAPA - Giorgos Agentic Personal Assistant."""


def main() -> None:
    """
    Entry point for the `gapa` command.

    :return: None
    """
    from gapa.cli import main as cli_main

    cli_main()
