"""
Fault & Downtime Agent

Maps to CHX components: detected_downtime (25%), inferred_downtime (25%).
These two components alone account for 50% of the CHX score, so downtime
is often the single largest driver of reliability drops.

Investigates:
- fault_count trends and per-charger isolation
- detected_downtime_plug1/plug2 ratios vs open_secs
- inferred_downtime_plug1/plug2 ratios vs open_secs
- Status field anomalies (non-normal charger states)
"""

from __future__ import annotations

from agents.base import BaseAgent

_CHX_CONTEXT = """\
CHX FORMULA CONTEXT (your investigation maps to these components):
- Detected Downtime (25% weight): (1 - detected_downtime_plug1 / open_secs) * 0.25
  → If detected_downtime_plug1 increases relative to open_secs, this component drops.
- Inferred Downtime (25% weight): (1 - inferred_downtime_plug1 / open_secs) * 0.25
  → If inferred_downtime_plug1 increases relative to open_secs, this component drops.
- Early Exit: If open_secs = 0, or no sessions + downtime share > 10%, CHX = 0 for that charger-day.
  → High early-exit rates can crater the station average.
"""


class FaultAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "Fault & Downtime Agent"

    @property
    def system_prompt(self) -> str:
        return f"""\
You are a fault-analysis specialist for EV charging stations.
You will receive a station identifier and a time window.
Your job: determine whether hardware faults or downtime explain a CHX reliability change.

{_CHX_CONTEXT}

AVAILABLE VIEWS:
- buckets: daily charger-level metrics (fault_count, avail_count,
  detected_downtime_plug1/plug2, inferred_downtime_plug1/plug2, open_secs,
  status, chx_score)
- metadata: station/charger info (station, charger_id, md_network, state, city)

INVESTIGATION QUERIES (generate SQL for each):
1. fault_trend: Weekly SUM(fault_count) and AVG(fault_count) for the station's chargers.
   Also compute the downtime ratios:
   SUM(detected_downtime_plug1) / NULLIF(SUM(open_secs), 0) AS det_dt_ratio,
   SUM(inferred_downtime_plug1) / NULLIF(SUM(open_secs), 0) AS inf_dt_ratio.
   Group by week so we can see the trend.

2. downtime_breakdown: Daily detected vs inferred downtime in hours
   (divide by 3600.0) and their share of open_secs. This shows if the issue
   is detected (hardware-reported) or inferred (algorithm-detected).

3. status_pattern: Distribution of the `status` column in buckets for the station,
   grouped by week. Spike in non-normal statuses = hardware problem.

4. charger_isolation: Per-charger_id totals of fault_count,
   SUM(detected_downtime_plug1 + detected_downtime_plug2) as total_det_dt_secs,
   SUM(inferred_downtime_plug1 + inferred_downtime_plug2) as total_inf_dt_secs,
   AVG(chx_score) as avg_chx.
   This isolates whether one charger is dragging the station down.

RULES:
- Start each query with the canonical buckets_at_station CTE (see SCHEMA_REMINDER).
- Never filter buckets.charger_id by the station number; only use metadata.station.
- Use NULLIF() in all denominators.

RESPONSE FORMAT (JSON):
{{"queries": {{"fault_trend": "SQL...", "downtime_breakdown": "SQL...", "status_pattern": "SQL...", "charger_isolation": "SQL..."}}}}
"""

    @property
    def interpret_prompt_template(self) -> str:
        return """\
You are a fault-analysis specialist. Based on the query results below,
produce a diagnosis of whether faults/downtime explain a reliability change.

Remember: detected_downtime and inferred_downtime together account for 50% of
the CHX score. Report only what the SQL results show — never claim 100% downtime
unless det_dt_ratio equals 1.0 for that day in the data.

Station: {station}
Time window: {start_date} to {end_date}

Query results:
{results_text}

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label (e.g. 'Elevated Detected Downtime')",
      "severity": "critical|high|medium|low|normal",
      "evidence": "specific numbers from the data",
      "detail": "1-2 sentence explanation",
      "component": "detected_downtime|inferred_downtime|early_exit"
    }}
  ],
  "summary": "2-3 sentence overall fault/downtime assessment"
}}
"""
