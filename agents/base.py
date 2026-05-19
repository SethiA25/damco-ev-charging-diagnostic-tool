"""
Agent framework: protocol, structured I/O, SQL execution with self-correction.

Design decisions:
- ABC-based agent protocol so every agent is type-safe and swappable
- SQL execution with one self-correction retry (same pattern as the chat agent)
- Parameterized queries via DuckDB's $variable syntax where possible
- Dataclass-based message passing between orchestrator and agents
"""

from __future__ import annotations

import json
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "db" / "ev_charging.duckdb"

_client: OpenAI | None = None
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

METADATA_BUCKETS_JOIN = """\
INNER JOIN metadata m
    ON m.charger_id = b.charger_id
   AND m.md_network = b.network"""

CANONICAL_BUCKETS_AT_STATION_CTE = """\
CANONICAL PATTERN (required for every station-specific buckets query):
WITH buckets_at_station AS (
    SELECT b.<columns>
    FROM buckets b
    INNER JOIN metadata m
        ON m.charger_id = b.charger_id AND m.md_network = b.network
    WHERE CAST(m.station AS VARCHAR) = '<station_id>'
      AND m.afdc_status != 'R'
      AND m.country = 'US'
      AND b.date >= '<start_date>' AND b.date <= '<end_date>'
)
SELECT ... FROM buckets_at_station ...
-- Chargers are discovered from metadata rows for that station only.
-- Never filter buckets.charger_id using the station number or a LIKE pattern on it."""

EXTERNAL_CONTEXT_LOCATION_RULE = """\
STATION LOCATION (weather & local news agents only):
- Read site location ONLY from metadata for that station (metadata.station), or from
  location_override passed in the investigation context (same field names).
- Weather needs: metadata.lat AND metadata.lon, OR geocodable metadata.city + metadata.state.
- Local news needs: metadata.city AND metadata.state (street/zip optional for better queries).
- Never invent coordinates, never parse station id as an address, never use buckets for location.
- Operational agents (fault, session, traffic, pricing) do not need lat/lon."""

SCHEMA_REMINDER = f"""\
STATION & JOIN RULES (required in every query):
- Site id column is metadata.station (VARCHAR). There is NO metadata.station_id.
- charger_id is assigned per network and is unrelated to metadata.station numerically.
- Resolve chargers only through metadata, then join buckets (same for all stations).

{EXTERNAL_CONTEXT_LOCATION_RULE}

{CANONICAL_BUCKETS_AT_STATION_CTE}
"""


def sql_escape_literal(value: str) -> str:
    return value.replace("'", "''")


def _to_json_safe(value: Any) -> Any:
    """Convert pandas/numpy scalars to native Python for JSON serialization."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item") and callable(getattr(value, "item")):
        try:
            return value.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(value, dict):
        return {k: _to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_safe(v) for v in value]
    return value


def json_safe_dumps(obj: Any, **kwargs: Any) -> str:
    return json.dumps(_to_json_safe(obj), **kwargs)


def station_metadata_filter(metadata_alias: str = "m", include_country: bool = True) -> str:
    """Standard metadata filters after joining buckets (caller adds station equality)."""
    parts = [f"{metadata_alias}.afdc_status != 'R'"]
    if include_country:
        parts.append(f"{metadata_alias}.country = 'US'")
    return " AND ".join(parts)


def station_equals_filter(station: str, metadata_alias: str = "m") -> str:
    s = sql_escape_literal(station)
    return f"CAST({metadata_alias}.station AS VARCHAR) = '{s}'"


def build_buckets_at_station_cte(
    station: str,
    start_date: str,
    end_date: str,
    *,
    select_columns: str = "b.*",
    cte_name: str = "buckets_at_station",
) -> str:
    """SQL WITH clause: bucket rows for any station via metadata join (no charger_id guessing)."""
    s = sql_escape_literal(station)
    start = sql_escape_literal(start_date)
    end = sql_escape_literal(end_date)
    meta = station_metadata_filter()
    return f"""\
WITH {cte_name} AS (
    SELECT {select_columns}
    FROM buckets b
    {METADATA_BUCKETS_JOIN}
    WHERE CAST(m.station AS VARCHAR) = '{s}'
      AND {meta}
      AND b.date >= '{start}' AND b.date <= '{end}'
)"""


def geocode_city_state(city: str, state: str) -> tuple[float, float] | None:
    """Resolve city/state to coordinates via Open-Meteo (no API key)."""
    import requests

    city = (city or "").strip()
    state = (state or "").strip()
    if not city or not state:
        return None
    query = f"{city}, {state}, United States"
    try:
        resp = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": query, "count": 1, "language": "en", "format": "json"},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        if not results:
            return None
        hit = results[0]
        return float(hit["latitude"]), float(hit["longitude"])
    except Exception:
        return None


def merge_station_metadata(
    base: dict[str, Any] | None,
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge DB metadata with optional UI overrides (non-empty values win)."""
    merged = dict(base or {})
    if override:
        for key, value in override.items():
            if value is not None and str(value).strip() != "":
                merged[key] = value
    return merged


def resolve_station_location(
    station_metadata: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Resolve lat/lon for weather (and address fields for display).

    Returns (location_dict, skip_reason). location_dict has lat, lon, city, state, street, zip.
    """
    meta = station_metadata or {}
    city = str(meta.get("city") or "").strip()
    state = str(meta.get("state") or "").strip()
    street = str(meta.get("street") or "").strip()
    zip_code = str(meta.get("zip") or "").strip()
    lat, lon = meta.get("lat"), meta.get("lon")

    lat_f, lon_f = None, None
    if lat is not None and lon is not None:
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            lat_f, lon_f = None, None

    if lat_f is None or lon_f is None:
        geocoded = geocode_city_state(city, state)
        if geocoded:
            lat_f, lon_f = geocoded

    if lat_f is None or lon_f is None:
        missing = []
        if not meta.get("lat") or not meta.get("lon"):
            missing.append("metadata.lat and metadata.lon")
        if not city or not state:
            missing.append("metadata.city and metadata.state (for geocoding)")
        gap = " or ".join(missing) if missing else "location fields"
        return None, (
            f"Station '{meta.get('station', '?')}' has no usable location in metadata ({gap}). "
            "Weather and news require lat/lon or a city/state address on the station's metadata rows."
        )

    return {
        "lat": lat_f,
        "lon": lon_f,
        "city": city,
        "state": state,
        "street": street,
        "zip": zip_code,
    }, None


def news_location_ready(station_metadata: dict[str, Any] | None) -> tuple[bool, str | None]:
    """Local news needs city + state on metadata (or override)."""
    meta = station_metadata or {}
    city = meta.get("city")
    state = meta.get("state")
    if city and state:
        return True, None
    return False, (
        f"Station '{meta.get('station', '?')}' has no metadata.city / metadata.state. "
        "Local news search requires a city and state on the station's metadata rows."
    )


def external_context_location_gap(station_metadata: dict[str, Any] | None) -> str | None:
    """
    Short UI message when weather/news cannot run. None if both can run.
    """
    meta = station_metadata or {}
    if not meta.get("station") or int(meta.get("charger_count") or 0) == 0:
        return None
    loc_ok, _ = resolve_station_location(meta)
    news_ok, _ = news_location_ready(meta)
    if loc_ok and news_ok:
        return None
    station = meta.get("station", "?")
    lines = [
        f"Station **{station}** has no site location in metadata, so **weather** and **local news** "
        "will be skipped unless you provide it above."
    ]
    if not loc_ok:
        lines.append(
            "- **Weather** needs `metadata.lat` + `metadata.lon`, or **City** + **State** (geocoded)."
        )
    if not news_ok:
        lines.append("- **Local news** needs **City** + **State**.")
    lines.append(
        "Open **Site location** → choose **Address** or **Coordinates**, enter the site, then **Run Diagnosis** again."
    )
    return "\n".join(lines)


def fetch_station_metadata_summary(station: str) -> dict[str, Any]:
    """Location and charger count for a station from metadata (empty dict if unknown)."""
    s = sql_escape_literal(station)
    df = execute_sql(
        f"""
        SELECT
            CAST(MIN(m.station) AS VARCHAR) AS station,
            MIN(m.network) AS network,
            CAST(MIN(m.street) AS VARCHAR) AS street,
            CAST(MIN(m.city) AS VARCHAR) AS city,
            CAST(MIN(m.state) AS VARCHAR) AS state,
            CAST(MIN(m.zip) AS VARCHAR) AS zip,
            MIN(m.lat) AS lat,
            MIN(m.lon) AS lon,
            COUNT(DISTINCT m.charger_id || '|' || m.md_network) AS charger_count
        FROM metadata m
        WHERE {station_equals_filter(station, "m")}
          AND m.afdc_status != 'R'
        """
    )
    if df.empty:
        return {}
    row = df.iloc[0]
    # Aggregate with zero matching rows still returns one NULL row — treat as unknown station.
    charger_count = row.get("charger_count")
    if pd.isna(charger_count) or int(charger_count) == 0:
        return {}
    station_val = row.get("station")
    if station_val is None or (isinstance(station_val, float) and pd.isna(station_val)):
        return {}
    if str(station_val).strip() == "":
        return {}
    return {k: _to_json_safe(v) for k, v in row.items()}


def query_daily_chx_trend(station: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Daily station-level average CHX (all chargers at site via metadata)."""
    cte = build_buckets_at_station_cte(
        station, start_date, end_date, select_columns="b.date, b.chx_score"
    )
    return execute_sql(
        f"""{cte}
        SELECT date, ROUND(AVG(chx_score), 2) AS avg_chx
        FROM buckets_at_station
        GROUP BY date
        ORDER BY date
        """
    )


def query_weekly_chx_trend(station: str, start_date: str, end_date: str) -> pd.DataFrame:
    """ISO-week station-level average CHX (all chargers at site via metadata)."""
    cte = build_buckets_at_station_cte(
        station, start_date, end_date, select_columns="b.date, b.chx_score"
    )
    return execute_sql(
        f"""{cte}
        SELECT
            strftime(date, '%G-W%V') AS iso_week,
            MIN(date) AS min_day,
            MAX(date) AS max_day,
            COUNT(*) AS charger_days,
            ROUND(AVG(chx_score), 2) AS avg_chx
        FROM buckets_at_station
        GROUP BY iso_week
        ORDER BY iso_week
        """
    )


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI()
    return _client


# ── Structured data types ────────────────────────────────────────────────────

@dataclass
class Finding:
    """A single diagnostic observation produced by a specialist agent."""
    factor: str
    severity: str         # "critical" | "high" | "medium" | "low" | "normal"
    evidence: str
    detail: str
    component: str = ""   # CHX component this relates to (e.g. "detected_downtime")
    sql_used: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class InvestigationContext:
    """Input passed from orchestrator to each specialist agent."""
    station: str
    start_date: str
    end_date: str
    chx_decomposition: Any = None  # CHXDelta from chx_decomposer
    focus_components: list[str] = field(default_factory=list)
    station_metadata: dict[str, Any] = field(default_factory=dict)
    # Optional lat/lon or address fields when metadata rows lack location (UI override).
    location_override: dict[str, Any] = field(default_factory=dict)

    @property
    def effective_metadata(self) -> dict[str, Any]:
        meta = merge_station_metadata(self.station_metadata, self.location_override or None)
        if self.station:
            meta = {**meta, "station": self.station}
        return meta


@dataclass
class AgentResult:
    """Structured output from a specialist agent's investigation."""
    agent_name: str
    findings: list[Finding]
    summary: str
    raw_data: dict[str, pd.DataFrame] = field(default_factory=dict)
    error: str | None = None


# ── SQL execution with self-correction ───────────────────────────────────────

def station_has_metadata(station: str) -> bool:
    """True if at least one metadata row exists for this station id."""
    df = execute_sql(
        f"SELECT 1 FROM metadata m "
        f"WHERE {station_equals_filter(station, 'm')} AND m.afdc_status != 'R' LIMIT 1"
    )
    return not df.empty


def station_has_bucket_rows(station: str, start_date: str, end_date: str) -> bool:
    """True if buckets join to metadata for this station in the date window."""
    start = sql_escape_literal(start_date)
    end = sql_escape_literal(end_date)
    df = execute_sql(
        f"""
        SELECT 1
        FROM buckets b
        {METADATA_BUCKETS_JOIN}
        WHERE {station_equals_filter(station, "m")}
          AND {station_metadata_filter()}
          AND b.date >= '{start}' AND b.date <= '{end}'
        LIMIT 1
        """
    )
    return not df.empty


def execute_sql(sql: str) -> pd.DataFrame:
    """Run read-only SQL against DuckDB and return a DataFrame."""
    sql = _fix_station_column_refs(_sanitize_sql(sql))
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(sql).fetchdf()
    finally:
        con.close()


def execute_sql_parameterized(sql: str, params: dict) -> pd.DataFrame:
    """Run parameterized SQL to avoid injection in known queries."""
    sql = _fix_station_column_refs(_sanitize_sql(sql))
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(sql, params).fetchdf()
    finally:
        con.close()


def execute_sql_with_retry(
    sql: str,
    system_prompt: str,
    original_request: str,
) -> tuple[pd.DataFrame, str]:
    """
    Execute SQL with one self-correction retry on failure.

    If the query fails, sends the error back to the LLM for a corrected query.
    Returns (dataframe, final_sql_used).
    """
    try:
        df = execute_sql(sql)
        return df, sql
    except Exception as first_err:
        retry_prompt = (
            f"The SQL you generated failed with this error:\n{first_err}\n\n"
            f"Original SQL:\n{sql}\n\n"
            f"Original request:\n{original_request}\n\n"
            f"{SCHEMA_REMINDER}\n"
            "Return a corrected JSON response with the fixed SQL."
        )
        try:
            correction = call_llm([
                {"role": "system", "content": system_prompt},
                {"role": "assistant", "content": json.dumps({"sql": sql})},
                {"role": "user", "content": retry_prompt},
            ])
            fixed_sql = correction.get("sql", correction.get("queries", {}).get("fixed", ""))
            if isinstance(fixed_sql, dict):
                fixed_sql = list(fixed_sql.values())[0] if fixed_sql else ""
            if fixed_sql:
                df = execute_sql(fixed_sql)
                return df, fixed_sql
        except Exception:
            pass
        raise first_err


# ── LLM calling ──────────────────────────────────────────────────────────────

def call_llm(messages: list[dict], temperature: float = 0) -> dict:
    """Call OpenAI with JSON output and return parsed dict."""
    response = _get_client().chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=temperature,
        max_tokens=4096,
        response_format={"type": "json_object"},
    )
    raw = (response.choices[0].message.content or "").strip()
    if not raw:
        raise ValueError("LLM returned an empty response")
    raw = re.sub(r"^```(?:json)?\s*\n?", "", raw)
    raw = re.sub(r"\n?```\s*$", "", raw)
    return json.loads(raw)


# ── Abstract agent protocol ──────────────────────────────────────────────────

class BaseAgent(ABC):
    """
    Protocol for all specialist diagnostic agents.

    Each agent implements investigate() which receives a structured context
    (including which CHX components to focus on) and returns findings.

    The two-phase pattern (plan SQL → execute → interpret) is standardized
    in _run_investigation() so subclasses only define their prompts and
    which queries to run.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable agent name for display."""
        ...

    @property
    @abstractmethod
    def system_prompt(self) -> str:
        """System prompt for the SQL-planning LLM call."""
        ...

    @property
    @abstractmethod
    def interpret_prompt_template(self) -> str:
        """Template for the interpretation LLM call. Uses {station}, {start_date}, {end_date}, {results_text}."""
        ...

    def investigate(self, ctx: InvestigationContext) -> AgentResult:
        """Run the full investigation pipeline with error handling."""
        try:
            return self._run_investigation(ctx)
        except Exception as e:
            return AgentResult(
                agent_name=self.name,
                findings=[],
                summary="",
                error=str(e),
            )

    def _run_investigation(self, ctx: InvestigationContext) -> AgentResult:
        """
        Standard two-phase investigation:
        1. Ask LLM to generate investigation SQL queries
        2. Execute each query (with self-correction retry)
        3. Ask LLM to interpret the results into findings
        """
        # Phase 1: Generate queries
        focus_hint = ""
        if ctx.focus_components:
            focus_hint = (
                f"\n\nCHX DECOMPOSITION INSIGHT: The components contributing most to the "
                f"score drop are: {', '.join(ctx.focus_components)}. "
                f"Pay special attention to metrics related to these components."
            )

        meta_hint = ""
        if ctx.effective_metadata:
            meta_hint = f"\nStation metadata (from DB): {json_safe_dumps(ctx.effective_metadata)}"

        plan = call_llm([
            {"role": "system", "content": f"{self.system_prompt}\n\n{SCHEMA_REMINDER}"},
            {"role": "user", "content": (
                f"Investigate station '{ctx.station}' from {ctx.start_date} to {ctx.end_date}. "
                f"Generate the investigation queries. Use the canonical buckets_at_station CTE "
                f"for every query that reads buckets.{meta_hint}{focus_hint}"
            )},
        ])

        queries = plan.get("queries", {})

        # Phase 2: Execute with retry
        results: dict[str, pd.DataFrame] = {}
        results_text_parts: list[str] = []

        for query_name, sql in queries.items():
            try:
                df, used_sql = execute_sql_with_retry(
                    sql,
                    system_prompt=self.system_prompt,
                    original_request=f"Query '{query_name}' for station '{ctx.station}'",
                )
                results[query_name] = df
                preview = df.to_string(index=False, max_colwidth=40) if not df.empty else "(empty result)"
                results_text_parts.append(f"=== {query_name} ===\n{preview}\n")
            except Exception as e:
                results_text_parts.append(f"=== {query_name} ===\nERROR: {e}\n")

        # Phase 3: Interpret results
        interpretation = call_llm([
            {"role": "system", "content": f"You are a {self.name} specialist."},
            {"role": "user", "content": self.interpret_prompt_template.format(
                station=ctx.station,
                start_date=ctx.start_date,
                end_date=ctx.end_date,
                results_text="\n".join(results_text_parts),
            )},
        ])

        findings = [
            Finding(
                factor=f.get("factor", "Unknown"),
                severity=f.get("severity", "low"),
                evidence=f.get("evidence", ""),
                detail=f.get("detail", ""),
                component=f.get("component", ""),
                sql_used=queries.get(f.get("query_name", ""), ""),
            )
            for f in interpretation.get("findings", [])
        ]

        return AgentResult(
            agent_name=self.name,
            findings=findings,
            summary=interpretation.get("summary", "No conclusion reached."),
            raw_data=results,
        )


# ── Utilities ────────────────────────────────────────────────────────────────

def _sanitize_sql(sql: str) -> str:
    return (
        sql
        .replace("\u2265", ">=").replace("\u2264", "<=").replace("\u2260", "!=")
        .replace("\u2018", "'").replace("\u2019", "'")
        .replace("\u201c", '"').replace("\u201d", '"')
    )


def _fix_station_column_refs(sql: str) -> str:
    """Rewrite common LLM mistakes (station_id) before execution."""
    fixes = [
        (r"\bmetadata\.station_id\b", "CAST(metadata.station AS VARCHAR)"),
        (r"\bm\.station_id\b", "CAST(m.station AS VARCHAR)"),
        (r"\bb\.station_id\b", "CAST(m.station AS VARCHAR)"),
    ]
    for pattern, repl in fixes:
        sql = re.sub(pattern, repl, sql, flags=re.IGNORECASE)
    return sql
