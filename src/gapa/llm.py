"""The single entry point for GAPA's own Claude API calls: call, log usage, watch credit."""

import os
from dataclasses import dataclass

import anthropic

from gapa import clock, db, keystore, settings
from gapa.fx import Converter
from gapa.notify import notify
from gapa.pricing import cost_usd

HAIKU = "claude-haiku-5-5"


@dataclass
class CallUsage:
    """Usage and cost of one API call."""

    model: str
    input_tok: int
    output_tok: int
    cache_read_tok: int
    cache_write_tok: int
    web_searches: int
    cost_usd: float
    cost_eur: float

    @property
    def total_tokens(self) -> int:
        """
        All tokens processed in the call.

        :return: Token count
        """
        return self.input_tok + self.output_tok + self.cache_read_tok + self.cache_write_tok

    def line(self) -> str:
        """
        Short usage text for notifications, e.g. '3.2k tokens · 1 search · €0.0031'.

        :return: Usage text
        """
        t = self.total_tokens
        tokens = f"{t / 1000:.1f}k tokens" if t >= 1000 else f"{t} tokens"
        parts = [tokens]
        if self.web_searches:
            parts.append(f"{self.web_searches} search{'es' if self.web_searches > 1 else ''}")
        if self.cost_eur < 0.0001:
            parts.append("<€0.0001")
        else:
            parts.append(f"€{self.cost_eur:.4f}" if self.cost_eur < 0.01 else f"€{self.cost_eur:.3f}")
        return " · ".join(parts)


def client() -> anthropic.Anthropic:
    """
    Anthropic client using the key stored in the macOS Keychain.

    :return: Configured client
    """
    if os.environ.get("GAPA_OFFLINE"):
        raise RuntimeError("GAPA_OFFLINE is set: Claude API calls are disabled (tests / demo)")
    key = keystore.get_api_key()
    if not key:
        raise RuntimeError("No API key stored. Run: uv run gapa set-key")
    return anthropic.Anthropic(api_key=key)


def ask(job: str, *, model: str = HAIKU, **kwargs) -> tuple[anthropic.types.Message, CallUsage]:
    """
    Make one Messages API call, record its usage under `job`, and check remaining credit.

    :param job: Name of the GAPA job, e.g. 'bus', 'ai_news', 'test'
    :param model: Model ID
    :param kwargs: Any other messages.create arguments (messages, system, tools, max_tokens, ...)
    :return: (response, usage)
    """
    kwargs.setdefault("max_tokens", 4096)
    resp = client().messages.create(model=model, **kwargs)
    usage = record(job, resp)
    check_credit()
    return resp, usage


def record(job: str, resp: anthropic.types.Message, price_factor: float = 1.0) -> CallUsage:
    """
    Store the usage of a response in the api_usage table.

    :param job: GAPA job name
    :param resp: API response
    :param price_factor: Multiplier on the list price, e.g. 0.5 for Message Batches results
    :return: Usage of the call
    """
    u = resp.usage
    cc = getattr(u, "cache_creation", None)
    w5 = (getattr(cc, "ephemeral_5m_input_tokens", 0) or 0) if cc else (u.cache_creation_input_tokens or 0)
    w1h = (getattr(cc, "ephemeral_1h_input_tokens", 0) or 0) if cc else 0
    stu = getattr(u, "server_tool_use", None)
    searches = (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    usd = cost_usd(resp.model, u.input_tokens, u.output_tokens, u.cache_read_input_tokens or 0, w5, w1h, searches) * price_factor
    now = clock.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO api_usage (ts, job, model, input_tok, output_tok, cache_read_tok, cache_write_tok,"
            " web_searches, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                now.isoformat(timespec="seconds"),
                job,
                resp.model,
                u.input_tokens,
                u.output_tokens,
                u.cache_read_input_tokens or 0,
                w5 + w1h,
                searches,
                usd,
            ),
        )
    eur = Converter().to_eur(usd, now.date().isoformat())
    return CallUsage(resp.model, u.input_tokens, u.output_tokens, u.cache_read_input_tokens or 0, w5 + w1h, searches, usd, eur)


def credit_status() -> dict:
    """
    Estimated API credit: loaded vs spent by GAPA (in EUR).

    :return: Dictionary with loaded, spent, remaining (EUR) and warn threshold
    """
    s = settings.load()
    conv = Converter()
    with db.connect() as conn:
        rows = conn.execute("SELECT substr(ts, 1, 10) d, SUM(cost_usd) usd FROM api_usage GROUP BY d").fetchall()
    spent = sum(conv.to_eur(r["usd"], r["d"]) for r in rows)
    loaded = float(s["credit_loaded_eur"])
    return {
        "loaded_eur": loaded,
        "spent_eur": spent,
        "remaining_eur": loaded - spent,
        "warn_below_eur": float(s["low_credit_warn_eur"]),
    }


def check_credit() -> None:
    """
    Notify once (per top-up) when the estimated remaining credit drops below the threshold.

    :return: None
    """
    c = credit_status()
    if c["remaining_eur"] >= c["warn_below_eur"]:
        return
    flag = f"credit_warned:{c['loaded_eur']}"
    if db.kv_get(flag):
        return
    db.kv_set(flag, "1")
    notify(
        "💳 GAPA: API credit low",
        f"About €{max(c['remaining_eur'], 0):.2f} left of €{c['loaded_eur']:.2f}. Top up at platform.claude.com, "
        "then run: gapa topup <euros>",
        url="https://platform.claude.com/settings/billing",
    )
