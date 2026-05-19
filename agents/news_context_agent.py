"""
Local News & Events Agent

Fetches regional headlines (Google News RSS) for the station's city/state and
correlates them with CHX trends. Surfaces weather, grid, construction, and
other local events that may explain performance changes.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from html import unescape
from urllib.parse import quote_plus

import pandas as pd
import requests

from agents.base import (
    AgentResult,
    BaseAgent,
    Finding,
    InvestigationContext,
    call_llm,
    news_location_ready,
    query_daily_chx_trend,
    query_weekly_chx_trend,
)

NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
USER_AGENT = "EVStationDiagnostics/1.0"


def _strip_html(text: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def fetch_local_headlines(
    city: str,
    state: str,
    start_date: str,
    end_date: str,
    *,
    street: str | None = None,
    max_per_query: int = 8,
) -> list[dict[str, str]]:
    """Pull recent headlines from Google News RSS for several local queries."""
    location = f"{city} {state}".strip()
    extra = ""
    if street:
        # Highway / corridor often appears in local outage stories
        token = street.split()[0] if street else ""
        if len(token) > 4:
            extra = f" {token}"

    queries = [
        f"{location} power outage electricity",
        f"{location} cold weather freeze",
        f"{location} EV charging electric vehicle",
        f"{location}{extra} road construction traffic",
        f"{location} utility rate electric",
    ]

    seen: set[str] = set()
    headlines: list[dict[str, str]] = []

    for q in queries:
        url = NEWS_RSS.format(query=quote_plus(q))
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception:
            continue

        for item in root.findall(".//item")[:max_per_query]:
            title_el = item.find("title")
            link_el = item.find("link")
            pub_el = item.find("pubDate")
            if title_el is None or not title_el.text:
                continue
            title = _strip_html(title_el.text)
            if title in seen:
                continue
            seen.add(title)
            pub = pub_el.text if pub_el is not None else ""
            # Best-effort date filter when pubDate is parseable
            try:
                pub_dt = datetime.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S")
                if pub_dt.date() < datetime.strptime(start_date, "%Y-%m-%d").date():
                    continue
                if pub_dt.date() > datetime.strptime(end_date, "%Y-%m-%d").date():
                    continue
            except Exception:
                pass
            headlines.append({
                "title": title,
                "published": pub,
                "query": q,
                "link": link_el.text if link_el is not None else "",
            })
        if len(headlines) >= 20:
            break

    return headlines[:20]


class NewsContextAgent(BaseAgent):
    """Correlate local news headlines with station CHX trends."""

    @property
    def name(self) -> str:
        return "Local News & Events Agent"

    @property
    def system_prompt(self) -> str:
        return ""

    @property
    def interpret_prompt_template(self) -> str:
        return ""

    def _run_investigation(self, ctx: InvestigationContext) -> AgentResult:
        meta = ctx.effective_metadata
        ready, skip_reason = news_location_ready(meta)
        city = meta.get("city")
        state = meta.get("state")

        if not ready:
            return AgentResult(
                agent_name=self.name,
                findings=[Finding(
                    factor="No location for news search",
                    severity="low",
                    evidence=skip_reason or f"Station '{ctx.station}' has no city/state in metadata.",
                    detail=(
                        "Local news uses metadata.city and metadata.state for the station. "
                        "Provide those on metadata rows, or enter city/state in the diagnosis form."
                    ),
                    component="external",
                )],
                summary="News scan skipped: no city/state on station metadata.",
            )

        address = ", ".join(
            p for p in [
                meta.get("street"),
                meta.get("city"),
                meta.get("state"),
                meta.get("zip"),
            ] if p
        )

        headlines = fetch_local_headlines(
            str(city), str(state), ctx.start_date, ctx.end_date,
            street=str(meta.get("street") or ""),
        )

        weekly = query_weekly_chx_trend(ctx.station, ctx.start_date, ctx.end_date)
        daily = query_daily_chx_trend(ctx.station, ctx.start_date, ctx.end_date)

        weekly_text = (
            weekly.to_string(index=False, max_colwidth=40)
            if weekly is not None and not weekly.empty
            else "No weekly CHX (check metadata join for this station)."
        )
        daily_text = (
            daily.to_string(index=False, max_colwidth=30)
            if daily is not None and not daily.empty
            else "No daily CHX."
        )
        news_text = (
            "\n".join(f"- {h['title']} ({h['published']})" for h in headlines)
            if headlines
            else "No headlines returned from news search."
        )

        interpretation = call_llm([
            {"role": "system", "content": (
                "You connect local news to EV charging reliability for site managers. "
                "Write clearly; avoid jargon."
            )},
            {"role": "user", "content": f"""\
Station: {ctx.station}
Site address: {address or f"{city}, {state}"}
Analysis period: {ctx.start_date} to {ctx.end_date}

WEEKLY CHX (from operational data):
{weekly_text}

DAILY CHX (subset):
{daily_text}

LOCAL HEADLINES (Google News RSS near this site):
{news_text}

TASK:
1. Identify headlines that plausibly affected charging (weather, grid/outages, road work, utility rates, disasters).
2. Align them with CHX dips by date/week when possible.
3. Say when news is unrelated noise.
4. Use plain English a regional manager would forward to leadership.

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label",
      "severity": "critical|high|medium|low|normal",
      "evidence": "headline + dates + matching CHX values",
      "detail": "2 sentences: what happened locally and how it could affect this station",
      "component": "external"
    }}
  ],
  "summary": "3-4 sentence plain-English story of local events vs reliability"
}}
"""},
        ])

        findings = [
            Finding(
                factor=f.get("factor", "Unknown"),
                severity=f.get("severity", "low"),
                evidence=f.get("evidence", ""),
                detail=f.get("detail", ""),
                component="external",
            )
            for f in interpretation.get("findings", [])
        ]

        return AgentResult(
            agent_name=self.name,
            findings=findings,
            summary=interpretation.get("summary", "No news correlation reached."),
            raw_data={
                "headlines": pd.DataFrame(headlines) if headlines else pd.DataFrame(),
                "weekly_chx": weekly if weekly is not None else pd.DataFrame(),
            },
        )
