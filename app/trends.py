from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

import httpx

# Separate audience pools: Arabic-speaking markets versus global English markets.
ARABIC_FEEDS = {
    "DZ": "https://trends.google.com/trending/rss?geo=DZ",
    "SA": "https://trends.google.com/trending/rss?geo=SA",
    "EG": "https://trends.google.com/trending/rss?geo=EG",
    "MA": "https://trends.google.com/trending/rss?geo=MA",
    "AE": "https://trends.google.com/trending/rss?geo=AE",
}
ENGLISH_FEEDS = {
    "US": "https://trends.google.com/trending/rss?geo=US",
    "GB": "https://trends.google.com/trending/rss?geo=GB",
    "CA": "https://trends.google.com/trending/rss?geo=CA",
    "AU": "https://trends.google.com/trending/rss?geo=AU",
    "IN": "https://trends.google.com/trending/rss?geo=IN",
}


def _collect(feeds: dict[str, str], audience: str) -> dict[str, Any]:
    items: list[dict[str, str]] = []
    errors: list[str] = []
    for region, url in feeds.items():
        try:
            response = httpx.get(url, timeout=8.0, headers={"User-Agent": "StoryPulseAIStudio/1.0"})
            response.raise_for_status()
            root = ET.fromstring(response.text)
            for node in root.findall(".//item"):
                title = node.findtext("title")
                link = node.findtext("link") or ""
                if title and title.strip():
                    items.append({"region": region, "audience": audience, "title": title.strip(), "url": link.strip()})
        except Exception as exc:
            errors.append(f"{region}: {type(exc).__name__}")

    unique: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        key = item["title"].casefold()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return {"items": unique[:60], "regions": list(feeds), "source": "Google Trends RSS",
            "partial": bool(errors), "errors": errors}


def get_trends() -> dict[str, Any]:
    """Return independent Arabic-market and global-English trend collections."""
    arabic = _collect(ARABIC_FEEDS, "Arabic")
    english = _collect(ENGLISH_FEEDS, "English / global")
    return {
        "arabic": arabic,
        "english": english,
        # Compatibility field for older clients. Language-aware code should use
        # the two separate collections above, not this combined field.
        "items": arabic["items"] + english["items"],
        "regions": {"arabic": arabic["regions"], "english": english["regions"]},
        "source": "Google Trends RSS",
        "partial": arabic["partial"] or english["partial"],
        "errors": {"arabic": arabic["errors"], "english": english["errors"]},
    }
