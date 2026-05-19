"""
Weekly CHX Anomaly Detection Agent

Uses statistical methods (IQR + week-over-week drop) on ISO-week CHX rollups,
then explains flagged weeks and what to investigate (operations + external events).
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from agents.base import (
    AgentResult,
    BaseAgent,
    Finding,
    InvestigationContext,
    _to_json_safe,
    build_buckets_at_station_cte,
    call_llm,
    execute_sql,
    query_weekly_chx_trend,
)


@dataclass
class WeeklyAnomaly:
    iso_week: str
    min_day: str
    max_day: str
    avg_chx: float
    method: str  # iqr | wow_drop | both
    detail: str
    wow_delta: float | None = None


def detect_weekly_chx_anomalies(
    weekly: pd.DataFrame,
    *,
    iqr_multiplier: float = 1.5,
    wow_drop_threshold: float = 5.0,
    min_weeks_for_iqr: int = 4,
) -> tuple[pd.DataFrame, list[WeeklyAnomaly]]:
    """
    Flag unusually low CHX weeks.

    - IQR: avg_chx below Q1 - multiplier * IQR (needs at least min_weeks_for_iqr rows)
    - Week-over-week: drop vs prior week >= wow_drop_threshold points
    """
    if weekly is None or weekly.empty:
        return weekly, []

    df = weekly.sort_values("iso_week").reset_index(drop=True).copy()
    anomalies: list[WeeklyAnomaly] = []
    flagged_weeks: set[str] = set()

    if len(df) >= min_weeks_for_iqr:
        q1 = df["avg_chx"].quantile(0.25)
        q3 = df["avg_chx"].quantile(0.75)
        iqr = q3 - q1
        lower_fence = q1 - iqr_multiplier * iqr
        for _, row in df.iterrows():
            if row["avg_chx"] < lower_fence:
                flagged_weeks.add(row["iso_week"])
                anomalies.append(WeeklyAnomaly(
                    iso_week=row["iso_week"],
                    min_day=str(row["min_day"])[:10],
                    max_day=str(row["max_day"])[:10],
                    avg_chx=float(row["avg_chx"]),
                    method="iqr",
                    detail=(
                        f"CHX {row['avg_chx']:.1f} below IQR lower fence {lower_fence:.1f} "
                        f"(Q1={q1:.1f}, Q3={q3:.1f})"
                    ),
                ))

    for i in range(1, len(df)):
        prev = df.iloc[i - 1]
        cur = df.iloc[i]
        delta = float(cur["avg_chx"]) - float(prev["avg_chx"])
        if delta <= -wow_drop_threshold:
            if cur["iso_week"] not in flagged_weeks:
                flagged_weeks.add(cur["iso_week"])
                anomalies.append(WeeklyAnomaly(
                    iso_week=cur["iso_week"],
                    min_day=str(cur["min_day"])[:10],
                    max_day=str(cur["max_day"])[:10],
                    avg_chx=float(cur["avg_chx"]),
                    method="wow_drop",
                    wow_delta=delta,
                    detail=(
                        f"CHX fell {abs(delta):.1f} pts vs prior week "
                        f"({prev['avg_chx']:.1f} → {cur['avg_chx']:.1f})"
                    ),
                ))
            else:
                for a in anomalies:
                    if a.iso_week == cur["iso_week"]:
                        a.method = "both"
                        a.wow_delta = delta
                        break

    df["is_anomaly"] = df["iso_week"].isin(flagged_weeks)
    return df, anomalies


def query_week_operational_snapshot(
    station: str, week_start: str, week_end: str
) -> dict[str, float | int]:
    """Operational totals for one flagged week (metadata join)."""
    cte = build_buckets_at_station_cte(
        station,
        week_start,
        week_end,
        select_columns="""b.chx_score, b.fault_count,
            b.ccs_successful_count, b.cha_successful_count, b.nacs_successful_count,
            b.ccs_failed_count, b.cha_failed_count, b.nacs_failed_count,
            b.detected_downtime_plug1, b.inferred_downtime_plug1, b.open_secs""",
    )
    row = execute_sql(
        f"""{cte}
        SELECT
            ROUND(AVG(chx_score), 2) AS avg_chx,
            SUM(fault_count) AS faults,
            SUM(ccs_successful_count + cha_successful_count + nacs_successful_count) AS ok_sessions,
            SUM(ccs_failed_count + cha_failed_count + nacs_failed_count) AS failed_sessions,
            ROUND(100.0 * SUM(detected_downtime_plug1) / NULLIF(SUM(open_secs), 0), 2) AS det_dt_pct,
            ROUND(100.0 * SUM(inferred_downtime_plug1) / NULLIF(SUM(open_secs), 0), 2) AS inf_dt_pct
        FROM buckets_at_station
        """
    )
    if row.empty:
        return {}
    r = row.iloc[0]
    return {k: _to_json_safe(v) for k, v in r.items()}


class AnomalyAgent(BaseAgent):
    """Detect abnormal CHX weeks and narrate likely causes."""

    @property
    def name(self) -> str:
        return "Weekly Anomaly Detection Agent"

    @property
    def system_prompt(self) -> str:
        return ""

    @property
    def interpret_prompt_template(self) -> str:
        return ""

    def _run_investigation(self, ctx: InvestigationContext) -> AgentResult:
        weekly = query_weekly_chx_trend(ctx.station, ctx.start_date, ctx.end_date)
        if weekly.empty:
            return AgentResult(
                agent_name=self.name,
                findings=[Finding(
                    factor="No weekly CHX data",
                    severity="medium",
                    evidence="No buckets joined to metadata for this station/period.",
                    detail="Anomaly scan requires weekly CHX from the standard metadata→buckets join.",
                    component="external",
                )],
                summary="Anomaly detection skipped: no weekly CHX series.",
            )

        weekly_flagged, anomalies = detect_weekly_chx_anomalies(weekly)

        if not anomalies:
            return AgentResult(
                agent_name=self.name,
                findings=[Finding(
                    factor="No weekly CHX anomalies",
                    severity="normal",
                    evidence=f"Scanned {len(weekly)} ISO weeks using IQR and week-over-week drop rules.",
                    detail="No weeks were statistically unusual vs the rest of this window.",
                    component="external",
                )],
                summary=(
                    f"No anomalous weeks detected across {len(weekly)} weeks "
                    f"({ctx.start_date} to {ctx.end_date})."
                ),
                raw_data={"weekly_chx": weekly_flagged},
            )

        week_snapshots: list[str] = []
        for a in anomalies:
            snap = query_week_operational_snapshot(ctx.station, a.min_day, a.max_day)
            snap_text = ", ".join(f"{k}={v}" for k, v in snap.items()) if snap else "no ops data"
            week_snapshots.append(
                f"- {a.iso_week} ({a.min_day} to {a.max_day}): CHX={a.avg_chx:.1f}, "
                f"flag={a.method}, {a.detail}; ops: {snap_text}"
            )

        baseline = weekly_flagged[~weekly_flagged["is_anomaly"]]["avg_chx"].mean()
        weekly_text = weekly_flagged.to_string(index=False, max_colwidth=30)

        meta = ctx.effective_metadata
        address = ", ".join(
            str(meta.get(k) or "")
            for k in ("street", "city", "state", "zip")
            if meta.get(k)
        )

        interpretation = call_llm([
            {"role": "system", "content": (
                "You interpret weekly CHX anomaly flags for EV charging site managers. "
                "Link each bad week to operational metrics and suggest external checks "
                "(weather, local news, pricing) for that week's dates."
            )},
            {"role": "user", "content": f"""\
Station: {ctx.station}
Site: {address or "unknown"}
Period: {ctx.start_date} to {ctx.end_date}
Typical CHX (non-anomaly weeks): {baseline:.1f}

ALL WEEKS (is_anomaly column):
{weekly_text}

FLAGGED WEEKS + OPERATIONS:
{chr(10).join(week_snapshots)}

For each flagged week, explain in plain English:
1. How abnormal it was vs baseline
2. Which operational signals (sessions, failures, downtime) support a cause
3. What external events to check that week (weather cold/heat, outages, news)

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label including week e.g. 'CHX dip week 2026-W06'",
      "severity": "critical|high|medium|low",
      "evidence": "CHX value, IQR/WoW rule, ops metrics, date range",
      "detail": "2-3 sentences plain English; end with what to verify externally",
      "component": "external|detected_downtime|inferred_downtime|ccs_nacs_success"
    }}
  ],
  "summary": "3-4 sentence overview of which weeks were abnormal and likely themes"
}}
"""},
        ])

        findings = [
            Finding(
                factor=f.get("factor", "Weekly anomaly"),
                severity=f.get("severity", "medium"),
                evidence=f.get("evidence", ""),
                detail=f.get("detail", ""),
                component=f.get("component", "external"),
            )
            for f in interpretation.get("findings", [])
        ]

        return AgentResult(
            agent_name=self.name,
            findings=findings,
            summary=interpretation.get("summary", "Anomaly scan complete."),
            raw_data={
                "weekly_chx": weekly_flagged,
                "anomalies": pd.DataFrame([
                    {
                        "iso_week": a.iso_week,
                        "min_day": a.min_day,
                        "max_day": a.max_day,
                        "avg_chx": a.avg_chx,
                        "method": a.method,
                        "detail": a.detail,
                    }
                    for a in anomalies
                ]),
            },
        )
