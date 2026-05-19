"""
Station Health Diagnostician — Orchestrator Agent

Three-phase diagnostic pipeline:

Phase 1: CHX Decomposition (pure math, no LLM)
  - Breaks the score into 5 weighted components for "before" and "after" periods
  - Identifies which component(s) mathematically drove the score change
  - This is the key architectural decision: use math where math suffices

Phase 2: Parallel Agent Dispatch (ThreadPoolExecutor)
  - Seven specialist agents investigate concurrently
  - Each agent receives the CHX decomposition so it knows where to focus
  - Agents are CHX-component-aware: fault/session carry direct mappings; others
    attach external or indirect context via AGENT_COMPONENT_MAP

Phase 3: Weighted Synthesis (LLM)
  - Findings are ranked by severity AND by relevance to the CHX components
    that actually dropped
  - If detected_downtime dropped 15 points but session success only dropped 2,
    the fault agent's findings carry more weight regardless of severity labels
  - The synthesizer gets the mathematical decomposition to ground its reasoning

Architecture notes:
- Agents run in parallel via threads (not asyncio) because each agent makes
  blocking HTTP calls to OpenAI. Threads are simpler and equally effective
  for I/O-bound work.
- The orchestrator owns the investigation lifecycle. Agents are stateless
  functions that receive context and return results.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pandas as pd

from agents.base import AgentResult, Finding, InvestigationContext, call_llm
from agents.chx_decomposer import CHXDelta, compare_periods, decompose
from agents.anomaly_agent import AnomalyAgent
from agents.fault_agent import FaultAgent
from agents.news_context_agent import NewsContextAgent
from agents.pricing_agent import PricingAgent
from agents.session_agent import SessionAgent
from agents.traffic_agent import TrafficAgent
from agents.weather_agent import WeatherAgent

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "normal": 4}

# Agent registry: maps agent class to the CHX components it investigates.
# Used for weighted synthesis — an agent's findings matter more when its
# target components are the ones that dropped.
AGENT_COMPONENT_MAP = {
    "Fault & Downtime Agent": ["detected_downtime", "inferred_downtime"],
    "Session Quality Agent": ["retry", "ccs_nacs_success", "cha_success"],
    "Traffic & Utilization Agent": [],  # Indirect effect on all components
    "Weather Correlation Agent": [],    # External factor, affects all
    "Local News & Events Agent": [],
    "Pricing & Demand Agent": [],
    "Weekly Anomaly Detection Agent": [],
}


@dataclass
class ExecutiveBrief:
    """Plain-language story for leadership / site managers."""
    headline: str
    what_happened: str
    operational_drivers: list[dict[str, str]]
    external_factors: list[dict[str, str]]
    pricing_notes: str
    recommended_actions: list[str]


@dataclass
class Diagnosis:
    """Final synthesized diagnosis from all agents."""
    station: str
    start_date: str
    end_date: str
    chx_current: float | None
    chx_previous: float | None
    chx_delta: float | None
    chx_decomposition: CHXDelta | None
    root_causes: list[Finding]
    agent_results: list[AgentResult]
    synthesis: str
    confidence: str
    recommendations: list[str]
    chx_trend: pd.DataFrame | None = None
    chx_weekly: pd.DataFrame | None = None
    coverage_warning: str | None = None
    executive_brief: ExecutiveBrief | None = None
    station_metadata: dict | None = None


class StationDiagnostician:
    """Orchestrates the three-phase diagnostic pipeline."""

    _agents = [
        FaultAgent(),
        SessionAgent(),
        TrafficAgent(),
        WeatherAgent(),
        PricingAgent(),
        NewsContextAgent(),
        AnomalyAgent(),
    ]

    def __init__(self, lookback_days: int = 30):
        self.lookback_days = lookback_days

    def diagnose(
        self,
        station: str,
        start_date: str | None = None,
        end_date: str | None = None,
        location_override: dict | None = None,
    ) -> Diagnosis:
        if not end_date:
            end_date = datetime.now().strftime("%Y-%m-%d")
        if not start_date:
            start_dt = datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=self.lookback_days)
            start_date = start_dt.strftime("%Y-%m-%d")

        # ── Phase 1: Mathematical CHX decomposition ──────────────────────
        midpoint = self._compute_midpoint(start_date, end_date)
        chx_delta = self._decompose_chx(station, start_date, midpoint, midpoint, end_date)

        focus_components = []
        if chx_delta:
            focus_components = [
                comp for comp, delta in chx_delta.ranked_drivers
                if delta < -1.0  # Only components that dropped > 1 point
            ]

        from agents.base import (
            fetch_station_metadata_summary,
            merge_station_metadata,
            news_location_ready,
            resolve_station_location,
        )

        station_meta = fetch_station_metadata_summary(station)
        effective_meta = merge_station_metadata(station_meta, location_override)
        chx_trend = self._get_chx_trend(station, start_date, end_date)
        chx_weekly = self._get_weekly_chx(station, start_date, end_date)
        coverage_warning = self._coverage_warning(
            chx_delta, chx_trend, station, start_date, end_date, effective_meta,
        )

        # ── Phase 2: Parallel agent dispatch ─────────────────────────────
        ctx = InvestigationContext(
            station=station,
            start_date=start_date,
            end_date=end_date,
            chx_decomposition=chx_delta,
            focus_components=focus_components,
            station_metadata=station_meta,
            location_override=location_override or {},
        )
        agent_results = self._run_agents_parallel(ctx)

        # ── Phase 3: Weighted synthesis ──────────────────────────────────
        all_findings = []
        for result in agent_results:
            if not result.error:
                all_findings.extend(result.findings)

        all_findings.sort(key=lambda f: SEVERITY_ORDER.get(f.severity, 99))

        synthesis = self._synthesize(
            station, start_date, end_date,
            chx_delta, agent_results, all_findings, coverage_warning,
            chx_weekly, effective_meta,
        )
        executive_brief = self._build_executive_brief(
            station, start_date, end_date, effective_meta,
            chx_delta, chx_weekly, coverage_warning,
            agent_results, all_findings, synthesis,
        )

        chx_prev = (
            chx_delta.before.total_chx
            if chx_delta and chx_delta.before.has_data
            else None
        )
        chx_curr = (
            chx_delta.after.total_chx
            if chx_delta and chx_delta.after.has_data
            else None
        )
        chx_diff = (
            chx_delta.total_delta
            if chx_delta and chx_delta.before.has_data and chx_delta.after.has_data
            else None
        )

        return Diagnosis(
            station=station,
            start_date=start_date,
            end_date=end_date,
            chx_current=chx_curr,
            chx_previous=chx_prev,
            chx_delta=chx_diff,
            chx_decomposition=chx_delta,
            root_causes=all_findings,
            agent_results=agent_results,
            synthesis=synthesis.get("synthesis", "Unable to synthesize findings."),
            confidence=synthesis.get("confidence", "low"),
            recommendations=synthesis.get("recommendations", []),
            chx_trend=chx_trend,
            chx_weekly=chx_weekly,
            coverage_warning=coverage_warning,
            executive_brief=executive_brief,
            station_metadata=effective_meta or None,
        )

    def _compute_midpoint(self, start_date: str, end_date: str) -> str:
        s = datetime.strptime(start_date, "%Y-%m-%d")
        e = datetime.strptime(end_date, "%Y-%m-%d")
        mid = s + (e - s) / 2
        return mid.strftime("%Y-%m-%d")

    def _decompose_chx(
        self, station: str,
        before_start: str, before_end: str,
        after_start: str, after_end: str,
    ) -> CHXDelta | None:
        try:
            return compare_periods(station, before_start, before_end, after_start, after_end)
        except Exception:
            return None

    def _sql_escape(self, s: str) -> str:
        return s.replace("'", "''")

    def _coverage_warning(
        self,
        chx_delta: CHXDelta | None,
        chx_trend: pd.DataFrame | None,
        station: str,
        start_date: str,
        end_date: str,
        station_meta: dict | None = None,
    ) -> str | None:
        from agents.base import station_has_metadata

        if not station_has_metadata(station):
            return (
                f"Station {station} is not in the local `metadata` table. "
                "CHX 0.0 and agent errors here are a data gap, not measured reliability. "
                "Resolve chargers via metadata (charger_id + md_network); do not filter "
                "buckets.charger_id by station number."
            )

        if chx_delta is None:
            if chx_trend is None or chx_trend.empty:
                return (
                    f"No daily `buckets` rows joined to `metadata` for station {station} "
                    f"({start_date} to {end_date}) in DuckDB."
                )
        elif not chx_delta.before.has_data and not chx_delta.after.has_data:
            return (
                f"No daily `buckets` rows for station {station} in this window after joining "
                "on charger_id + md_network. Weekly CHX from another system will not match until "
                "those rows are loaded. Use `metadata.station` (not `station_id`) to filter sites."
            )
        elif not chx_delta.before.has_data or not chx_delta.after.has_data:
            return (
                "Partial coverage: one half of the comparison window has no bucket rows — "
                "decomposition deltas may be misleading."
            )

        from agents.base import external_context_location_gap

        gap = external_context_location_gap(station_meta)
        if gap:
            return gap

        return None

    def _get_chx_trend(self, station: str, start_date: str, end_date: str) -> pd.DataFrame | None:
        from agents.base import query_daily_chx_trend
        try:
            df = query_daily_chx_trend(station, start_date, end_date)
            return df if not df.empty else None
        except Exception:
            return None

    def _get_weekly_chx(self, station: str, start_date: str, end_date: str) -> pd.DataFrame | None:
        from agents.base import query_weekly_chx_trend
        try:
            df = query_weekly_chx_trend(station, start_date, end_date)
            return df if not df.empty else None
        except Exception:
            return None

    def _run_agents_parallel(self, ctx: InvestigationContext) -> list[AgentResult]:
        results: list[AgentResult] = []

        with ThreadPoolExecutor(max_workers=7) as pool:
            futures = {
                pool.submit(agent.investigate, ctx): agent.name
                for agent in self._agents
            }
            for future in as_completed(futures):
                agent_name = futures[future]
                try:
                    result = future.result(timeout=120)
                    results.append(result)
                except Exception as e:
                    results.append(AgentResult(
                        agent_name=agent_name,
                        findings=[],
                        summary="",
                        error=f"Agent timed out or crashed: {e}",
                    ))

        return results

    def _synthesize(
        self,
        station: str,
        start_date: str,
        end_date: str,
        chx_delta: CHXDelta | None,
        agent_results: list[AgentResult],
        all_findings: list[Finding],
        coverage_warning: str | None = None,
        chx_weekly: pd.DataFrame | None = None,
        station_meta: dict | None = None,
    ) -> dict:
        # Build CHX decomposition context for the synthesizer
        decomp_text = "CHX decomposition unavailable."
        if chx_delta:
            hdr: list[str] = []
            if not chx_delta.before.has_data and not chx_delta.after.has_data:
                hdr.append(
                    "NO IN-DATABASE ROWS for this station/date window — numeric CHX 0.0 is a sentinel, "
                    "not a measured score. Do not infer low traffic or 100% early-exit from this."
                )
            elif not chx_delta.before.has_data or not chx_delta.after.has_data:
                hdr.append(
                    "PARTIAL COVERAGE: one comparison half has no bucket rows; treat deltas as unreliable."
                )
            if chx_delta.before.has_data or chx_delta.after.has_data:
                hdr.append(
                    f"CHX Score: {chx_delta.before.total_chx:.1f} → {chx_delta.after.total_chx:.1f} "
                    f"(Δ = {chx_delta.total_delta:+.1f})"
                )
                hdr.append(
                    "Per-component breakdown (points contributed to total, max possible in parens):"
                )
                for comp, delta in chx_delta.ranked_drivers:
                    before_val = chx_delta.before.component_contributions.get(comp, 0)
                    after_val = chx_delta.after.component_contributions.get(comp, 0)
                    hdr.append(f"  {comp}: {before_val:.1f} → {after_val:.1f} (Δ = {delta:+.1f})")
                if chx_delta.before.has_data and chx_delta.after.has_data:
                    if chx_delta.before.early_exit_pct > 0 or chx_delta.after.early_exit_pct > 0:
                        hdr.append(
                            f"Early-exit rate (charger-days with CHX=0): "
                            f"{chx_delta.before.early_exit_pct:.1f}% → "
                            f"{chx_delta.after.early_exit_pct:.1f}%"
                        )
            decomp_text = "\n".join(hdr) if hdr else decomp_text
        cov = ""
        if coverage_warning:
            cov = f"\n\n═══ DATA COVERAGE (CRITICAL) ═══\n{coverage_warning}\n"

        findings_text = "\n".join(
            f"- [{f.severity.upper()}] {f.factor} (component: {f.component or 'general'}): "
            f"{f.evidence} — {f.detail}"
            for f in all_findings
        ) or "No significant findings from any agent."

        agent_summaries = "\n".join(
            f"**{r.agent_name}**: {r.summary or r.error or 'No results'}"
            for r in agent_results
        )

        weekly_text = "Weekly CHX not available."
        if chx_weekly is not None and not chx_weekly.empty:
            weekly_text = chx_weekly.to_string(index=False, max_colwidth=30)

        address = "Address unknown (metadata missing)."
        if station_meta:
            address = ", ".join(
                str(station_meta.get(k) or "")
                for k in ("street", "city", "state", "zip")
                if station_meta.get(k)
            ) or address

        prompt = f"""\
You are the chief diagnostician for EV charging station reliability.
You have the mathematical CHX decomposition AND investigation reports from specialist agents
(operations, weather, local news, pricing, weekly anomalies).

Station: {station}
Site: {address}
Period: {start_date} to {end_date}

WEEKLY CHX:
{weekly_text}

═══ MATHEMATICAL CHX DECOMPOSITION ═══
{decomp_text}{cov}

═══ AGENT INVESTIGATION SUMMARIES ═══
{agent_summaries}

═══ ALL FINDINGS (sorted by severity) ═══
{findings_text}

YOUR TASK:
Synthesize a root-cause diagnosis that is GROUNDED in the mathematical decomposition.
The decomposition tells you WHAT changed (which components dropped and by how much).
The agent findings tell you WHY those components changed.

Rules:
1. State whether CHX improved or declined using the decomposition Δ (positive = improved).
2. Start with component(s) that moved CHX the most (largest absolute component deltas).
3. Weight agent findings by relevance to those components; ignore findings that contradict
   the decomposition (e.g. "100% downtime" or "reliability drop" when CHX rose).
4. If early-exit rate increased significantly, highlight this — whole charger-days scored zero.
5. If DATA COVERAGE says no rows, say diagnosis is inconclusive — do not blame traffic or early-exit.
6. Weather/news need metadata.lat/lon or metadata.city/state — if skipped, say location was missing.
7. Never recommend hand-editing CSV files; location belongs on metadata.station rows.
8. Be specific: charger IDs, dates, percentages grounded in query results.

RESPONSE FORMAT (JSON):
{{
  "synthesis": "4-6 sentence diagnosis in plain English. Tie operational data to weather/news/pricing when agents found links.",
  "confidence": "high|medium|low",
  "recommendations": ["specific actionable recommendation 1", "recommendation 2", "..."]
}}
"""

        try:
            return call_llm([
                {"role": "system", "content": (
                    "You are a chief diagnostician for EV charging reliability. "
                    "Explain clearly for site managers."
                )},
                {"role": "user", "content": prompt},
            ])
        except Exception:
            return {
                "synthesis": "Synthesis failed. Review the CHX decomposition and individual agent findings above.",
                "confidence": "low",
                "recommendations": [],
            }

    def _build_executive_brief(
        self,
        station: str,
        start_date: str,
        end_date: str,
        station_meta: dict | None,
        chx_delta: CHXDelta | None,
        chx_weekly: pd.DataFrame | None,
        coverage_warning: str | None,
        agent_results: list[AgentResult],
        all_findings: list[Finding],
        synthesis: dict,
    ) -> ExecutiveBrief | None:
        """Plain-language narrative tying operations, weather, news, and pricing."""
        weekly_text = (
            chx_weekly.to_string(index=False, max_colwidth=30)
            if chx_weekly is not None and not chx_weekly.empty
            else "No weekly CHX in database for this station/period."
        )
        address = ", ".join(
            str(station_meta.get(k) or "")
            for k in ("street", "city", "state", "zip")
            if station_meta and station_meta.get(k)
        ) or f"Station {station}"

        decomp_line = "CHX decomposition unavailable."
        if chx_delta and (chx_delta.before.has_data or chx_delta.after.has_data):
            decomp_line = (
                f"CHX moved from {chx_delta.before.total_chx:.1f} to "
                f"{chx_delta.after.total_chx:.1f} (Δ {chx_delta.total_delta:+.1f}). "
                f"Primary component shift: {chx_delta.primary_driver}."
            )

        agent_blocks = "\n".join(
            f"### {r.agent_name}\n{r.summary or r.error or 'No summary'}\n"
            for r in agent_results
        )
        findings_text = "\n".join(
            f"- {f.factor}: {f.detail} ({f.evidence})" for f in all_findings[:12]
        ) or "No findings."

        prompt = f"""\
Write an executive brief for EV charging site leadership.

Station: {station}
Address: {address}
Period: {start_date} to {end_date}

DATA COVERAGE: {coverage_warning or "OK"}

CHX SUMMARY: {decomp_line}

WEEKLY CHX:
{weekly_text}

TECHNICAL SYNTHESIS (for reference):
{synthesis.get("synthesis", "")}

AGENT REPORTS:
{agent_blocks}

KEY FINDINGS:
{findings_text}

Write so a non-technical regional manager understands what happened and why.
Separate operational causes from external (weather, news, grid, pricing).
If data is missing, say what is unknown — do not invent charger IDs.

RESPONSE FORMAT (JSON):
{{
  "headline": "one compelling sentence",
  "what_happened": "2-4 short paragraphs in plain English",
  "operational_drivers": [
    {{"title": "...", "explanation": "..."}}
  ],
  "external_factors": [
    {{"title": "...", "explanation": "...", "source": "weather|news|pricing|grid"}}
  ],
  "pricing_notes": "paragraph or 'No pricing impact identified'",
  "recommended_actions": ["action 1", "action 2"]
}}
"""
        try:
            raw = call_llm([
                {"role": "system", "content": "You write clear executive briefs for EV charging operators."},
                {"role": "user", "content": prompt},
            ])
            return ExecutiveBrief(
                headline=raw.get("headline", "Station reliability review"),
                what_happened=raw.get("what_happened", synthesis.get("synthesis", "")),
                operational_drivers=raw.get("operational_drivers") or [],
                external_factors=raw.get("external_factors") or [],
                pricing_notes=raw.get("pricing_notes", ""),
                recommended_actions=raw.get("recommended_actions")
                or synthesis.get("recommendations", []),
            )
        except Exception:
            return None
