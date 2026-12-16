"""Command-line interface: `gapa <command>`."""

import argparse
import getpass
import json
from datetime import date

from gapa import keystore, runtime, settings


def cmd_set_key(_: argparse.Namespace) -> None:
    """
    Ask for the API key (hidden input) and its expiry date, then store them.
    On the server the key is a file that root writes (deploy/DEPLOY.md), so only the expiry date is asked.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    if not runtime.ON_MAC:
        key = keystore.get_api_key()
        print(f"API key: {'found (…' + key[-4:] + ')' if key else 'NOT found'} in {keystore.secrets_dir()}/{keystore.API_KEY}")
        expiry = input("Expiry date (YYYY-MM-DD), empty if none: ").strip() or None
        if expiry:
            date.fromisoformat(expiry)
        settings.update(api_key_expires=expiry)
        print(f"Expiry saved: {expiry or 'never'}.")
        return
    key = getpass.getpass("Paste your Anthropic API key (input hidden): ").strip()
    if not key.startswith("sk-ant-"):
        raise SystemExit("That doesn't look like an Anthropic API key (should start with 'sk-ant-').")
    expiry = input("Expiry date (YYYY-MM-DD), empty if none: ").strip() or None
    if expiry:
        date.fromisoformat(expiry)  # validates the format
    keystore.set_api_key(key)
    settings.update(api_key_expires=expiry)
    print(f"Saved key to macOS Keychain (ends …{key[-4:]}), expires: {expiry or 'never'}.")


def cmd_key_status(_: argparse.Namespace) -> None:
    """
    Show whether a key is stored and how many days until it expires.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    key = keystore.get_api_key()
    expiry = settings.load()["api_key_expires"]
    print(f"Key stored: {'yes (…' + key[-4:] + ')' if key else 'no'}")
    if expiry:
        days = (date.fromisoformat(expiry) - date.today()).days
        print(f"Expires: {expiry} ({days} days left)")


def cmd_test_api(_: argparse.Namespace) -> None:
    """
    Make one tiny Haiku call to confirm the key works, and print its usage and cost.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa import llm

    resp, usage = llm.ask(
        "test",
        max_tokens=1024,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": "Say hi to Giorgos in Greek, in 5 words max."}],
    )
    text = next((b.text for b in resp.content if b.type == "text"), "")
    print(f"Reply: {text}")
    print(f"Model: {usage.model} | {usage.line()} (${usage.cost_usd:.6f})")


def cmd_topup(args: argparse.Namespace) -> None:
    """
    Record that you added credit to the API account.

    :param args: Parsed CLI arguments with `euros`
    :return: None
    """
    from gapa import llm

    s = settings.update(credit_loaded_eur=settings.load()["credit_loaded_eur"] + args.euros)
    c = llm.credit_status()
    print(f"Total credit loaded: €{s['credit_loaded_eur']:.2f} · estimated remaining: €{c['remaining_eur']:.2f}")


def cmd_credit(_: argparse.Namespace) -> None:
    """
    Show estimated API credit.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa import llm

    c = llm.credit_status()
    print(f"Loaded €{c['loaded_eur']:.2f} · spent by GAPA €{c['spent_eur']:.4f} · remaining ≈ €{c['remaining_eur']:.2f}")


def cmd_tick(_: argparse.Namespace) -> None:
    """
    Run all periodic checks once (called every minute by launchd or the systemd timer).

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa.tasks import tick

    tick()


def cmd_serve(args: argparse.Namespace) -> None:
    """
    Start the web app (default http://127.0.0.1:8765; the server sets GAPA_HOST to its Tailscale IP).

    :param args: Parsed CLI arguments with `host` and `port`
    :return: None
    """
    import uvicorn

    uvicorn.run("gapa.app:app", host=args.host, port=args.port, log_level="warning")


def cmd_install(_: argparse.Namespace) -> None:
    """
    Install the launchd agents (server + every-minute tick).

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa import agents

    if not runtime.ON_MAC:
        raise SystemExit("On the server GAPA runs under systemd: see deploy/DEPLOY.md.")

    agents.install()


def cmd_install_push(_: argparse.Namespace) -> None:
    """
    Mac only: stop the local web app and tick, and push Claude Code usage to the server every 5 minutes.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa import agents

    s = settings.load()
    if not (s["usage_push_url"] and keystore.get_secret(keystore.PUSH_TOKEN)):
        raise SystemExit("Run `gapa set-push-token` first.")
    agents.install_push()


def cmd_set_push_token(_: argparse.Namespace) -> None:
    """
    Mac only: store the server address and the push token (made on the server, see deploy/DEPLOY.md).

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    if not runtime.ON_MAC:
        raise SystemExit(
            f"On the server the token is the file {keystore.secrets_dir()}/{keystore.PUSH_TOKEN} (see deploy/DEPLOY.md)."
        )
    url = input("Server address [http://gapa:8765]: ").strip() or "http://gapa:8765"
    token = getpass.getpass("Paste the push token from the server (input hidden): ").strip()
    if len(token) < 32:
        raise SystemExit("That token is too short; make it with `openssl rand -hex 32` on the server.")
    keystore.set_secret(keystore.PUSH_TOKEN, token)
    settings.update(usage_push_url=url)
    print(f"Saved. Usage will be sent to {url}. Try it now with: uv run gapa push-usage")


def cmd_push_usage(args: argparse.Namespace) -> None:
    """
    Mac only: send new Claude Code usage to the GAPA server (run every 5 minutes by launchd).

    :param args: Parsed CLI arguments with `force`
    :return: None
    """
    from gapa import ccusage

    url, token = settings.load()["usage_push_url"], keystore.get_secret(keystore.PUSH_TOKEN)
    if not (url and token):
        raise SystemExit("Run `gapa set-push-token` first.")
    try:
        sent = ccusage.push_logs(url, token, force=args.force)
    except OSError as exc:  # off Tailscale or server down: the next run sends it
        raise SystemExit(f"Could not reach {url}: {exc}") from exc
    if sent:
        print(f"Sent {sent} messages to {url}")


def cmd_uninstall(_: argparse.Namespace) -> None:
    """
    Remove the launchd agents.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa import agents

    agents.uninstall()


def cmd_db_check(_: argparse.Namespace) -> None:
    """
    Upgrade the database if needed, then check its structure matches what the code expects.

    :param _: Parsed CLI arguments (unused)
    :return: None (exits with status 1 if the structure differs)
    """
    from gapa import db

    problems = db.check()
    if problems:
        print("Database structure does NOT match the code:")
        for p in problems:
            print(f"  - {p}")
        raise SystemExit(1)
    print(f"Database structure OK (version {db.SCHEMA_VERSION}): {db.DB_FILE}")


def cmd_notify_test(_: argparse.Namespace) -> None:
    """
    Send a test notification that opens GAPA when clicked.

    :param _: Parsed CLI arguments (unused)
    :return: None
    """
    from gapa.notify import notify
    from gapa.tasks import APP_URL

    notify("GAPA", "Notifications work 🎉 Click to open GAPA.", url=APP_URL)


def cmd_bus(args: argparse.Namespace) -> None:
    """
    Run the OASA bus strike check now (for tomorrow, or a given date).

    :param args: Parsed CLI arguments with optional `date` and `quiet`
    :return: None
    """
    from datetime import timedelta

    from gapa import bus, clock

    target = date.fromisoformat(args.date) if args.date else clock.today() + timedelta(days=1)
    result = bus.run(target, notify_user=not args.quiet)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_digest(args: argparse.Namespace) -> None:
    """
    Generate this week's AI digest now (overwrites an existing one for the week).

    :param args: Parsed CLI arguments with `quiet`
    :return: None
    """
    from gapa import digest
    from gapa.notify import notify
    from gapa.tasks import APP_URL

    data, usage = digest.generate()
    print(
        f"{len(data['stories'])} stories, {len(data['glossary'])} glossary terms, "
        f"{data['headlines_read']} headlines read · {usage.line()}"
    )
    if not args.quiet:
        notify(
            "🧠 GAPA: your weekly AI digest",
            f"{len(data['stories'])} stories · {len(data['glossary'])} new terms\n{usage.line()}",
            url=f"{APP_URL}/digest",
        )


def cmd_papers(args: argparse.Namespace) -> None:
    """
    Pick this week's AI papers and send the summary batch; with --wait, wait for the summaries.

    :param args: Parsed CLI arguments with `wait`
    :return: None
    """
    import time

    from gapa import db, papers

    if not db.kv_get("papers_batch"):
        started = papers.start_weekly()
        print(f"Batch {started['batch_id']} sent for {len(started['papers'])} papers:")
        for t in started["papers"]:
            print(f"  · {t}")
    else:
        print("A batch is already running.")
    if not args.wait:
        print("Summaries usually arrive within an hour; GAPA collects them automatically.")
        return
    while (done := papers.poll_batch()) is None:
        time.sleep(30)
    print(f"{done['done']} papers summarized · €{done['usage_eur']:.4f}")


def main() -> None:
    """
    Parse arguments and dispatch to the chosen command.

    :return: None
    """
    parser = argparse.ArgumentParser(prog="gapa", description="Giorgos Agentic Personal Assistant")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("set-key", help="Store the Anthropic API key + expiry date").set_defaults(func=cmd_set_key)
    sub.add_parser("key-status", help="Show stored key and days until expiry").set_defaults(func=cmd_key_status)
    sub.add_parser("test-api", help="Make one tiny API call and show its cost").set_defaults(func=cmd_test_api)
    sub.add_parser("tick", help="Run periodic checks once").set_defaults(func=cmd_tick)
    sv = sub.add_parser("serve", help="Run the web app")
    sv.add_argument("--host", default=runtime.HOST, help="Address to listen on (env GAPA_HOST, default 127.0.0.1)")
    sv.add_argument("--port", type=int, default=runtime.PORT, help="Port (env GAPA_PORT, default 8765)")
    sv.set_defaults(func=cmd_serve)
    sub.add_parser("install", help="Mac: run GAPA here (launchd agents)").set_defaults(func=cmd_install)
    sub.add_parser("install-push", help="Mac: only send Claude Code usage to the server").set_defaults(func=cmd_install_push)
    sub.add_parser("set-push-token", help="Mac: store the server address and push token").set_defaults(func=cmd_set_push_token)
    pu = sub.add_parser("push-usage", help="Mac: send new Claude Code usage to the server now")
    pu.add_argument("--force", action="store_true", help="Send every log again")
    pu.set_defaults(func=cmd_push_usage)
    sub.add_parser("uninstall", help="Remove launchd agents").set_defaults(func=cmd_uninstall)
    sub.add_parser("db-check", help="Upgrade the database if needed and check its structure").set_defaults(func=cmd_db_check)
    sub.add_parser("notify-test", help="Send a test notification").set_defaults(func=cmd_notify_test)
    top = sub.add_parser("topup", help="Record added API credit (in euros)")
    top.add_argument("euros", type=float)
    top.set_defaults(func=cmd_topup)
    sub.add_parser("credit", help="Show estimated API credit").set_defaults(func=cmd_credit)
    b = sub.add_parser("bus", help="Check OASA bus strikes now (default: tomorrow)")
    b.add_argument("--date", help="Date to check, YYYY-MM-DD")
    b.add_argument("--quiet", action="store_true", help="Do not send a notification")
    b.set_defaults(func=cmd_bus)
    dg = sub.add_parser("digest", help="Generate this week's AI digest now")
    dg.add_argument("--quiet", action="store_true", help="Do not send a notification")
    dg.set_defaults(func=cmd_digest)
    pp = sub.add_parser("papers", help="Pick this week's AI papers and summarize them (batch)")
    pp.add_argument("--wait", action="store_true", help="Wait until the summaries are ready")
    pp.set_defaults(func=cmd_papers)
    args = parser.parse_args()
    args.func(args)
