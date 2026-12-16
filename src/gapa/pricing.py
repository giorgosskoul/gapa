"""Model prices (USD per 1M tokens) and the cost formula used everywhere in GAPA."""

# Edit when Anthropic changes prices. Cache writes: 5-minute = 1.25x input, 1-hour = 2x input.
# Cache reads are listed explicitly (they are not always 0.1x input).
PRICES_USD_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-fable-5-2": {"input": 8.00, "output": 40.00, "cache_read": 0.20},
    "claude-fable-5-1": {"input": 10.00, "output": 50.00, "cache_read": 1.00},
    "claude-fable-5": {"input": 10.00, "output": 50.00, "cache_read": 1.00},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50},
    "claude-opus-4-8": {"input": 5.00, "output": 25.00, "cache_read": 0.50},
    "claude-opus-4-7": {"input": 5.00, "output": 25.00, "cache_read": 0.50},
    "claude-opus-4-6": {"input": 5.00, "output": 25.00, "cache_read": 0.50},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10},
    "claude-sonnet-5": {"input": 2.00, "output": 10.00, "cache_read": 0.20},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "cache_read": 0.30},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
    "claude-haiku-4-5": {"input": 1.00, "output": 5.00, "cache_read": 0.10},
}
# Used for unknown versions of a known family (e.g. a future 'claude-sonnet-6')
FAMILY_FALLBACK = {
    "fable": "claude-fable-5-2",
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
}
WEB_SEARCH_USD_PER_SEARCH = 0.01


def prices_for(model: str) -> dict[str, float] | None:
    """
    Price row for a model, falling back to the newest model of the same family.

    :param model: Model ID, e.g. 'claude-opus-5-5'
    :return: Price dictionary, or None if the model is unknown
    """
    if model in PRICES_USD_PER_MTOK:
        return PRICES_USD_PER_MTOK[model]
    for family, fallback in FAMILY_FALLBACK.items():
        if family in model:
            return PRICES_USD_PER_MTOK[fallback]
    return None


def cost_usd(
    model: str,
    input_tok: int,
    output_tok: int,
    cache_read_tok: int = 0,
    cache_write_5m_tok: int = 0,
    cache_write_1h_tok: int = 0,
    web_searches: int = 0,
) -> float:
    """
    Compute the USD cost of one API call (or one Claude Code message).

    :param model: Model ID used
    :param input_tok: Uncached input tokens
    :param output_tok: Output tokens (includes thinking)
    :param cache_read_tok: Input tokens read from cache
    :param cache_write_5m_tok: Input tokens written to the 5-minute cache
    :param cache_write_1h_tok: Input tokens written to the 1-hour cache
    :param web_searches: Number of web searches performed
    :return: Cost in USD (0.0 for unknown models)
    """
    p = prices_for(model)
    if p is None:
        return 0.0
    tokens = (
        input_tok * p["input"]
        + output_tok * p["output"]
        + cache_read_tok * p["cache_read"]
        + cache_write_5m_tok * p["input"] * 1.25
        + cache_write_1h_tok * p["input"] * 2
    )
    return tokens / 1_000_000 + web_searches * WEB_SEARCH_USD_PER_SEARCH


def model_label(model: str) -> str:
    """
    Short display name, e.g. 'claude-opus-5-5' -> 'Opus 5.5'.

    :param model: Model ID
    :return: Display name
    """
    parts = model.removeprefix("claude-").split("-")
    if not parts or not parts[0]:
        return model
    version = ".".join(p for p in parts[1:] if p.isdigit() and len(p) < 3)
    return f"{parts[0].capitalize()} {version}".strip()
