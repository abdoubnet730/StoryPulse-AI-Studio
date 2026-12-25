from __future__ import annotations
import xml.etree.ElementTree as ET
from typing import Any
import httpx

FEEDS = {"DZ":"https://trends.google.com/trending/rss?geo=DZ", "US":"https://trends.google.com/trending/rss?geo=US"}

def get_trends() -> dict[str, Any]:
    items=[]; errors=[]
    for region,url in FEEDS.items():
        try:
            response=httpx.get(url,timeout=8.0,headers={"User-Agent":"StoryPulseAIStudio/1.0"})
            response.raise_for_status(); root=ET.fromstring(response.text)
            for node in root.findall(".//item"):
                title=node.findtext("title")
                if title and title.strip(): items.append({"region":region,"title":title.strip()})
        except Exception as exc: errors.append(f"{region}: {type(exc).__name__}")
    unique=[]; seen=set()
    for item in items:
        key=item["title"].casefold()
        if key not in seen: seen.add(key); unique.append(item)
    return {"items":unique[:40],"regions":["DZ","US"],"source":"Google Trends RSS","partial":bool(errors),"errors":errors}
