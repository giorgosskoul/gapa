"""Weekly AI news digest: free RSS headlines -> Haiku -> beginner-friendly summary + glossary."""

import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import defusedxml.ElementTree as ET  # safe against malicious XML from the web

from gapa import clock, db, llm, settings

ATOM = "{http://www.w3.org/2005/Atom}"
FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "The Verge": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "Ars Technica": "https://arstechnica.com/ai/feed/",
    "MIT Technology Review": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "Hacker News": "https://hnrss.org/newest?q=AI+OR+LLM+OR+Anthropic+OR+OpenAI&points=150",
}
GOOGLE_NEWS_QUERIES = ["Anthropic Claude", "OpenAI ChatGPT", "artificial intelligence", "Google Gemini AI"]
PER_SOURCE = 12
DAYS = 7

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "week_in_one_sentence": {"type": "string"},
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short plain-English headline"},
                    "what_happened": {"type": "string", "description": "2-3 simple sentences"},
                    "why_it_matters": {"type": "string", "description": "1-2 simple sentences"},
                    "sources": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Numbers of the headlines this story is based on",
                    },
                },
                "required": ["title", "what_happened", "why_it_matters", "sources"],
                "additionalProperties": False,
            },
        },
        "glossary": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "term": {"type": "string"},
                    "kind": {"type": "string", "enum": ["concept", "company", "product", "person", "other"]},
                    "explanation": {"type": "string", "description": "1-2 sentences, no jargon"},
                },
                "required": ["term", "kind", "explanation"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["week_in_one_sentence", "stories", "glossary"],
    "additionalProperties": False,
}

SYSTEM = """You write a weekly AI news digest for Giorgos, a curious beginner who wants to keep up with AI \
without jargon. You get numbered headlines (with short descriptions) from the last 7 days.
- Pick the 5-7 most important stories of the week: big model/product launches, major company moves, research \
breakthroughs, regulation, things that affect everyday users. Merge headlines about the same story. Skip minor \
tutorials, sponsored posts and repeats.
- Write in very simple English, short sentences, friendly tone. Explain as if to a smart 15-year-old. \
Never use a technical term without explaining it, either inline or in the glossary.
- Glossary: every technical concept, company, product or person mentioned in your stories that a beginner might \
not know. Skip terms listed under "already explained" unless their meaning changed. 1-2 sentences each.
- Only state facts supported by the headlines. If a story needs context the headlines don't give, you may use \
web search (at most twice); otherwise don't search.
- "sources" = the headline numbers each story is based on."""


def _clean(text: str, limit: int) -> str:
    """
    Strip HTML tags/entities and shorten text.

    :param text: Raw text or HTML
    :param limit: Maximum characters
    :return: Clean text
    """
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _parse_feed(source: str, data: bytes, since: datetime) -> list[dict]:
    """
    Parse an RSS or Atom feed into items newer than `since`.

    :param source: Source name shown to the user
    :param data: Raw feed bytes
    :param since: Oldest publication time to keep
    :return: List of {source, title, desc, url, ts}
    """
    root = ET.fromstring(data)
    out = []
    for it in list(root.iter("item")) + list(root.iter(f"{ATOM}entry")):
        title = it.findtext("title") or it.findtext(f"{ATOM}title") or ""
        link = it.findtext("link") or ""
        if not link:
            el = it.find(f"{ATOM}link")
            link = el.get("href", "") if el is not None else ""
        raw_date = it.findtext("pubDate") or it.findtext(f"{ATOM}published") or it.findtext(f"{ATOM}updated")
        try:
            ts = parsedate_to_datetime(raw_date) if raw_date and "," in raw_date else datetime.fromisoformat(raw_date)
            ts = ts.astimezone(clock.TZ)
        except Exception:
            continue
        if ts < since:
            continue
        desc = it.findtext("description") or it.findtext(f"{ATOM}summary") or ""
        if source == "Google News":
            desc = ""  # Google News descriptions only repeat the headline
        src = source
        if source == "Google News" and " - " in title:  # "Headline - Publisher"
            title, src = title.rsplit(" - ", 1)
        out.append({"source": src, "title": _clean(title, 200), "desc": _clean(desc, 220), "url": link, "ts": ts})
    out.sort(key=lambda x: x["ts"], reverse=True)
    return out[:PER_SOURCE]


def fetch_news() -> list[dict]:
    """
    Collect the last week's AI headlines from free RSS feeds and Google News.

    :return: De-duplicated list of items, newest first
    """
    since = clock.now() - timedelta(days=DAYS)
    urls = dict(FEEDS)
    for q in GOOGLE_NEWS_QUERIES:
        urls[f"Google News:{q}"] = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": f"{q} when:7d", "hl": "en-US", "gl": "US", "ceid": "US:en"}
        )
    items, seen = [], set()
    for name, url in urls.items():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                parsed = _parse_feed(name.split(":")[0], r.read(), since)
        except Exception:
            continue
        for it in parsed:
            key = re.sub(r"\W+", "", it["title"].lower())[:60]
            if key and key not in seen:
                seen.add(key)
                items.append(it)
    items.sort(key=lambda x: x["ts"], reverse=True)
    return items


def known_terms() -> list[str]:
    """
    Glossary terms explained in earlier digests.

    :return: List of terms
    """
    terms = []
    with db.connect() as conn:
        for r in conn.execute("SELECT markdown FROM digests ORDER BY week_id"):
            terms += [g["term"] for g in json.loads(r["markdown"]).get("glossary", [])]
    return sorted(set(terms), key=str.lower)


def generate(week_id: str | None = None) -> tuple[dict, llm.CallUsage]:
    """
    Build and store the digest for a week.

    :param week_id: Week id, defaults to the current week
    :return: (digest dictionary, usage of the API call)
    """
    week_id = week_id or clock.week_id()
    news = fetch_news()
    if not news:
        raise RuntimeError("No news could be fetched (offline?)")
    listing = "\n".join(
        f"{i}. [{n['source']}, {n['ts']:%a %d %b}] {n['title']}" + (f" — {n['desc']}" if n["desc"] else "")
        for i, n in enumerate(news, 1)
    )
    already = ", ".join(known_terms()) or "(none yet)"
    model = settings.load().get("digest_model", llm.HAIKU)
    resp, usage = llm.ask(
        "ai_news",
        model=model,
        system=SYSTEM,
        max_tokens=8000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": DIGEST_SCHEMA}},
        tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 2}],
        messages=[
            {
                "role": "user",
                "content": f"Today: {clock.today():%A %d %B %Y}.\n\nAlready explained in "
                f"earlier weeks: {already}\n\nHeadlines from the last 7 days:\n{listing}",
            }
        ],
    )
    data = json.loads([b.text for b in resp.content if b.type == "text"][-1])
    for story in data["stories"]:
        story["links"] = [
            {"source": news[i - 1]["source"], "url": news[i - 1]["url"]} for i in story.pop("sources") if 0 < i <= len(news)
        ]
    data.update(
        week_id=week_id,
        created_at=clock.now().isoformat(timespec="seconds"),
        headlines_read=len(news),
        usage=usage.line(),
        model=usage.model,
    )
    with db.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO digests (week_id, markdown, created_at) VALUES (?, ?, ?)",
            (week_id, json.dumps(data, ensure_ascii=False), data["created_at"]),
        )
    return data, usage


def get(week_id: str) -> dict | None:
    """
    Load a stored digest.

    :param week_id: Week id
    :return: Digest dictionary or None
    """
    with db.connect() as conn:
        r = conn.execute("SELECT markdown FROM digests WHERE week_id = ?", (week_id,)).fetchone()
    return json.loads(r["markdown"]) if r else None


def weeks() -> list[str]:
    """
    Weeks that have a digest, newest first.

    :return: List of week ids
    """
    with db.connect() as conn:
        return [r["week_id"] for r in conn.execute("SELECT week_id FROM digests ORDER BY week_id DESC")]


def full_glossary() -> list[dict]:
    """
    Every glossary entry from all digests (latest explanation wins), alphabetical.

    :return: List of {term, kind, explanation, week_id}
    """
    terms = {}
    with db.connect() as conn:
        for r in conn.execute("SELECT week_id, markdown FROM digests ORDER BY week_id"):
            for g in json.loads(r["markdown"]).get("glossary", []):
                terms[g["term"].lower()] = {**g, "week_id": r["week_id"]}
    return sorted(terms.values(), key=lambda g: g["term"].lower())
