"""Tests for local news RSS parsing (no network)."""

import xml.etree.ElementTree as ET

from agents.news_context_agent import _strip_html, fetch_local_headlines


SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>Florida cold snap hits central region</title>
      <link>https://example.com/1</link>
      <pubDate>Mon, 03 Feb 2026 08:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


def test_strip_html():
    assert _strip_html("<b>Hello</b> &amp; world") == "Hello & world"


def test_fetch_local_headlines_parses_rss(monkeypatch):
    class FakeResp:
        content = SAMPLE_RSS.encode()
        def raise_for_status(self):
            return None

    monkeypatch.setattr(
        "agents.news_context_agent.requests.get",
        lambda *a, **k: FakeResp(),
    )
    items = fetch_local_headlines("Kissimmee", "FL", "2026-02-01", "2026-02-15")
    assert any("cold snap" in i["title"].lower() for i in items)
