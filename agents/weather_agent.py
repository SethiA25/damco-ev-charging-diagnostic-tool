"""
Weather Correlation Agent

External data integration agent. Fetches historical weather from Open-Meteo
(free, no API key) and correlates environmental conditions with CHX dips.

Weather affects CHX through multiple pathways:
- Extreme cold → connector failures → higher failed sessions → lower success component
- Heavy rain/snow → water ingress → detected downtime increases
- Storms → power outages → higher inferred downtime
- Extreme heat → thermal throttling → longer charge times, session failures

Architectural note: This agent does NOT use the standard BaseAgent two-phase
pattern because it combines external API data with internal DB data.
It implements investigate() directly with custom logic.
"""

from __future__ import annotations

import requests
import pandas as pd

from agents.base import (
    AgentResult, Finding, InvestigationContext,
    execute_sql, call_llm, BaseAgent, resolve_station_location,
)

OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"


class WeatherAgent(BaseAgent):
    """
    Hybrid agent: fetches external weather data + internal CHX data,
    then uses LLM to correlate them.

    Overrides the standard _run_investigation because the data source
    is external (HTTP API), not SQL-generated.
    """

    @property
    def name(self) -> str:
        return "Weather Correlation Agent"

    @property
    def system_prompt(self) -> str:
        return ""  # Not used — this agent has custom investigation logic

    @property
    def interpret_prompt_template(self) -> str:
        return ""  # Not used — custom prompt below

    def _run_investigation(self, ctx: InvestigationContext) -> AgentResult:
        """Custom investigation: fetch weather + CHX, then correlate."""
        location, skip_reason = resolve_station_location(ctx.effective_metadata)
        if not location:
            return AgentResult(
                agent_name=self.name,
                findings=[Finding(
                    factor="No Location Data",
                    severity="low",
                    evidence=skip_reason or f"Station '{ctx.station}' has no lat/lon or city/state.",
                    detail=(
                        "Weather uses metadata.lat/lon or geocodes metadata.city + metadata.state. "
                        "Provide those fields on the station's metadata rows, or enter site "
                        "location in the diagnosis form."
                    ),
                    component="external",
                )],
                summary="Weather analysis skipped: no coordinates or geocodable address in metadata.",
            )

        weather_df = self._fetch_weather(
            location["lat"], location["lon"], ctx.start_date, ctx.end_date
        )
        chx_df = self._get_chx_with_components(ctx.station, ctx.start_date, ctx.end_date)

        if weather_df is None or weather_df.empty:
            return AgentResult(
                agent_name=self.name,
                findings=[Finding(
                    factor="Weather Data Unavailable",
                    severity="low",
                    evidence="Open-Meteo API returned no data for this location/period.",
                    detail="Weather correlation could not be performed. "
                           "Possible causes: API limits, date range too recent, or network issues.",
                    component="external",
                )],
                summary="Weather analysis skipped: could not retrieve weather data.",
            )

        chx_text = chx_df.to_string(index=False, max_colwidth=30) if not chx_df.empty else "No CHX data"
        weather_text = weather_df.to_string(index=False, max_colwidth=30)

        interpretation = call_llm([
            {"role": "system", "content": "You are a weather-correlation specialist for EV charging infrastructure."},
            {"role": "user", "content": self._build_interpret_prompt(
                ctx.station, location, ctx.start_date, ctx.end_date,
                chx_text, weather_text,
            )},
        ])

        findings = [
            Finding(
                factor=f.get("factor", "Unknown"),
                severity=f.get("severity", "low"),
                evidence=f.get("evidence", ""),
                detail=f.get("detail", ""),
                component=f.get("component", "external"),
            )
            for f in interpretation.get("findings", [])
        ]

        raw_data = {"weather": weather_df}
        if not chx_df.empty:
            raw_data["chx_trend"] = chx_df

        return AgentResult(
            agent_name=self.name,
            findings=findings,
            summary=interpretation.get("summary", "No conclusion reached."),
            raw_data=raw_data,
        )

    def _fetch_weather(self, lat: float, lon: float, start_date: str, end_date: str) -> pd.DataFrame | None:
        try:
            resp = requests.get(OPEN_METEO_URL, params={
                "latitude": lat, "longitude": lon,
                "start_date": start_date, "end_date": end_date,
                "daily": ",".join([
                    "temperature_2m_max", "temperature_2m_min", "temperature_2m_mean",
                    "precipitation_sum", "windspeed_10m_max", "snowfall_sum",
                    "weathercode",
                ]),
                "temperature_unit": "fahrenheit",
                "windspeed_unit": "mph",
                "precipitation_unit": "inch",
                "timezone": "America/New_York",
            }, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            daily = data.get("daily", {})
            if not daily or not daily.get("time"):
                return None
            return pd.DataFrame(daily).rename(columns={"time": "date"})
        except Exception:
            return None

    def _get_chx_with_components(self, station: str, start_date: str, end_date: str) -> pd.DataFrame:
        """Get daily CHX with component-level detail for correlation."""
        from agents.base import build_buckets_at_station_cte

        cte = build_buckets_at_station_cte(
            station,
            start_date,
            end_date,
            select_columns="""b.date, b.chx_score, b.fault_count,
                b.ccs_successful_count, b.cha_successful_count, b.nacs_successful_count,
                b.ccs_failed_count, b.cha_failed_count, b.nacs_failed_count,
                b.detected_downtime_plug1, b.inferred_downtime_plug1, b.open_secs""",
        )
        return execute_sql(
            f"""{cte}
            SELECT
                date,
                AVG(chx_score) AS avg_chx,
                SUM(fault_count) AS faults,
                SUM(ccs_successful_count + cha_successful_count + nacs_successful_count) AS sessions,
                SUM(ccs_failed_count + cha_failed_count + nacs_failed_count) AS failed,
                SUM(detected_downtime_plug1) / NULLIF(SUM(open_secs), 0) AS det_dt_ratio,
                SUM(inferred_downtime_plug1) / NULLIF(SUM(open_secs), 0) AS inf_dt_ratio
            FROM buckets_at_station
            GROUP BY date ORDER BY date
            """
        )

    def _build_interpret_prompt(
        self, station, location, start_date, end_date, chx_text, weather_text
    ) -> str:
        return f"""\
You are a weather-correlation specialist for EV charging stations.

You have two datasets for the same date range:
1. Daily CHX scores with fault/session/downtime breakdowns
2. Daily weather data for the station's location

Your job: find temporal correlations between weather events and CHX drops.
Write for a site manager — clear sentences, no jargon.

Known causal pathways:
- Extreme cold (< 20°F): connector freeze → detected downtime ↑, failed sessions ↑
- Extreme heat (> 100°F): thermal throttling → inferred downtime ↑, short sessions ↑
- Heavy precipitation (> 1 inch/day): water ingress → detected downtime ↑
- High wind (> 40 mph): power outages → inferred downtime ↑
- Snow/ice accumulation: blocked access → zero-session days → early-exit CHX=0

Station: {station}
Address: {location.get('street', '')}, {location['city']}, {location['state']} {location.get('zip', '')}
Period: {start_date} to {end_date}

CHX + Component Data:
{chx_text}

Weather Data:
{weather_text}

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label (e.g. 'Cold Snap Correlation')",
      "severity": "critical|high|medium|low|normal",
      "evidence": "specific dates, temperatures, and corresponding CHX values",
      "detail": "1-2 sentence causal explanation",
      "component": "detected_downtime|inferred_downtime|ccs_nacs_success|early_exit|external"
    }}
  ],
  "summary": "2-3 sentence overall weather correlation assessment"
}}
"""
