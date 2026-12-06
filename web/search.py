"""
web/search.py

Cross-platform web search URL builder + DuckDuckGo Instant Answer fetcher.
"""

from __future__ import annotations

from urllib.parse import quote_plus

import requests

SEARCH_URL_TEMPLATES = {
    "google": "https://www.google.com/search?q={query}",
    "youtube": "https://www.youtube.com/results?search_query={query}",
    "bing": "https://www.bing.com/search?q={query}",
    "duckduckgo": "https://duckduckgo.com/?q={query}",
}

DEFAULT_ENGINE = "google"


def build_search_url(query: str, engine: str = DEFAULT_ENGINE) -> str:
    template = SEARCH_URL_TEMPLATES.get(engine.lower(), SEARCH_URL_TEMPLATES[DEFAULT_ENGINE])
    return template.format(query=quote_plus(query))


def fetch_search_results(
    query: str, engine: str = DEFAULT_ENGINE, limit: int = 4
) -> list[dict]:
    cards: list[dict] = []
    search_url = build_search_url(query, engine)

    if engine.lower() != "youtube":
        try:
            resp = requests.get(
                "https://api.duckduckgo.com/",
                params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
                timeout=5,
                headers={"User-Agent": "AJ_AI/1.0"},
            )
            resp.raise_for_status()
            data = resp.json()
            abstract = (data.get("AbstractText") or "").strip()
            abstract_url = (data.get("AbstractURL") or "").strip()
            heading = (data.get("Heading") or query).strip()
            if abstract and abstract_url:
                cards.append(
                    {
                        "title": heading,
                        "subtitle": abstract[:180] + ("…" if len(abstract) > 180 else ""),
                        "url": abstract_url,
                    }
                )
            for topic in data.get("RelatedTopics") or []:
                if len(cards) >= limit:
                    break
                if isinstance(topic, dict) and topic.get("Text") and topic.get("FirstURL"):
                    text = topic["Text"].strip()
                    cards.append(
                        {
                            "title": text[:85] + ("…" if len(text) > 85 else ""),
                            "subtitle": "Web result",
                            "url": topic["FirstURL"],
                        }
                    )
        except Exception:
            pass

    cards.append(
        {
            "title": f"View all results for “{query}”",
            "subtitle": f"Open on {engine.title()}",
            "url": search_url,
        }
    )
    return cards[:limit]
