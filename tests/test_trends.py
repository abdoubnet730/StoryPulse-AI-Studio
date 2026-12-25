from __future__ import annotations

from app import trends


class FakeResponse:
    def __init__(self, region: str):
        self.text = (
            "<rss><channel><item><title>"
            + region
            + " sample trend</title><link>https://example.test/"
            + region.lower()
            + "</link></item></channel></rss>"
        )

    def raise_for_status(self):
        return None


def test_arabic_and_english_trend_pools_are_separate(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        region = url.rsplit("=", 1)[-1]
        calls.append(region)
        return FakeResponse(region)

    monkeypatch.setattr(trends.httpx, "get", fake_get)
    result = trends.get_trends()

    assert set(result["arabic"]["regions"]) == {"DZ", "SA", "EG", "MA", "AE"}
    assert set(result["english"]["regions"]) == {"US", "GB", "CA", "AU", "IN"}
    assert all(item["audience"] == "Arabic" for item in result["arabic"]["items"])
    assert all(item["audience"] == "English / global" for item in result["english"]["items"])
    assert not ({x["title"] for x in result["arabic"]["items"]} &
                {x["title"] for x in result["english"]["items"]})
    assert len(calls) == 10


def test_trend_feed_failures_are_reported_per_audience(monkeypatch):
    def fake_get(url, **kwargs):
        if "geo=SA" in url:
            raise TimeoutError("offline")
        return FakeResponse(url.rsplit("=", 1)[-1])

    monkeypatch.setattr(trends.httpx, "get", fake_get)
    result = trends.get_trends()

    assert result["arabic"]["partial"] is True
    assert result["english"]["partial"] is False
    assert result["partial"] is True
    assert any(error.startswith("SA:") for error in result["arabic"]["errors"])
