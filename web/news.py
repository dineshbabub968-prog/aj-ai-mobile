"""
web/news.py

Cross-platform Google News RSS fetcher + URL builder.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import requests

NEWS_BASE_URL = "https://news.google.com/search"
NEWS_RSS_BASE_URL = "https://news.google.com/rss/search"
REGION_PARAMS = "hl=en-IN&gl=IN&ceid=IN:en"

CATEGORY_KEYWORDS = {
    "politics", "business", "technology", "tech", "science",
    "education", "sports", "entertainment", "health", "crime",
    "weather", "local",
}
CATEGORY_DISPLAY = {"tech": "technology"}


def build_news_query(
    scope: str | None,
    category: str | None,
    categories: list[str] | None = None,
) -> str:
    parts: list[str] = []
    if scope:
        parts.append(scope.strip())
    if category:
        parts.append(CATEGORY_DISPLAY.get(category, category))
    elif categories:
        names = [CATEGORY_DISPLAY.get(c, c) for c in categories]
        parts.append(names[0] if len(names) == 1 else "(" + " OR ".join(names) + ")")
    if not parts:
        return "top news today"
    parts.append("news")
    return " ".join(parts)


def news_url(
    scope: str | None = None,
    category: str | None = None,
    categories: list[str] | None = None,
) -> str:
    query = build_news_query(scope, category, categories)
    return f"{NEWS_BASE_URL}?q={quote_plus(query)}&{REGION_PARAMS}"


def fetch_news_headlines(
    scope: str | None = None,
    category: str | None = None,
    categories: list[str] | None = None,
    limit: int = 5,
) -> list[dict]:
    query = build_news_query(scope, category, categories)
    rss_url = f"{NEWS_RSS_BASE_URL}?q={quote_plus(query)}&{REGION_PARAMS}"
    try:
        resp = requests.get(rss_url, timeout=6, headers={"User-Agent": "AJ_AI/1.0"})
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
    except Exception:
        return []

    cards: list[dict] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source_name = (
            (source_el.text or "").strip()
            if source_el is not None and source_el.text
            else "Google News"
        )
        if not title or not link:
            continue
        subtitle = f"{source_name} · {pub_date[:16]}" if pub_date else source_name
        cards.append({"title": title, "subtitle": subtitle, "url": link})
        if len(cards) >= limit:
            break
    return cards
