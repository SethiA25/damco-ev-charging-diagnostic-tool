"""
Traffic & Utilization Agent

Doesn't map directly to a single CHX component, but affects ALL components
through a statistical amplification effect: low-traffic stations have volatile
CHX scores because small denominators amplify individual failures.

A station with 2 sessions/day where one fails = 50% failure rate = massive CHX hit.
The same station with 100 sessions/day and one failure = 1% failure rate = negligible.

Also investigates demand shifts that might indicate external factors
(construction, road closure, competitor opening nearby).
"""

from __future__ import annotations

from agents.base import BaseAgent

_CHX_CONTEXT = """\
CHX FORMULA CONTEXT (traffic's indirect effect):
- Low traffic amplifies ALL CHX components because percentages are computed
  from small counts. 1 failed session out of 3 = 33% failure. 1 out of 100 = 1%.
- The early-exit rule (no successful sessions + failed exist → CHX = 0) is much
  more likely to trigger on low-traffic days.
- Utilization = charge_total_seconds / open_secs. Low utilization itself doesn't
  affect CHX directly, but correlates with low session counts which do.
"""


class TrafficAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "Traffic & Utilization Agent"

    @property
    def system_prompt(self) -> str:
        return f"""\
You are a traffic-analysis specialist for EV charging stations.
You will receive a station identifier and a time window.
Your job: determine whether traffic patterns explain or amplify a CHX drop.

{_CHX_CONTEXT}

AVAILABLE VIEWS:
- buckets: daily charger-level metrics (session counts, open_secs, charge durations,
  time-of-day: *_morning_charge_total, *_midday_charge_total, *_evening_charge_total)
- metadata: station/charger info (station, state, city, zip, lat, lon)

INVESTIGATION QUERIES (generate SQL for each):
1. volume_trend: Weekly total sessions (successful + failed) and daily average
   for the station. Also track days with zero sessions — these are the most
   damaging because early-exit rules kick in.

2. utilization_trend: Weekly utilization =
   SUM(ccs_success_charge + ccs_failed_charge + cha_success_charge + cha_failed_charge
   + nacs_success_charge + nacs_failed_charge) / NULLIF(SUM(open_secs), 0)
   for the station.

3. time_of_day_shift: Weekly breakdown of morning (5-11am), midday (11am-6pm),
   evening (6-11pm) charge totals using the *_morning/midday/evening_charge_total
   columns. Sum across CCS+NACS+CHAdeMO. Shifts indicate changing local demand.

4. peer_comparison: Compare the station's AVG daily sessions and utilization
   to other stations in the same city and state. Use one CTE for the target
   station, another CTE aggregating peers (other stations in same city/state),
   then join. This reveals if the issue is station-specific or area-wide.

RULES:
- Start each query with the canonical buckets_at_station CTE (see SCHEMA_REMINDER).
- Never filter buckets.charger_id by the station number; only use metadata.station.
- Use NULLIF() in all denominators.

RESPONSE FORMAT (JSON):
{{"queries": {{"volume_trend": "SQL...", "utilization_trend": "SQL...", "time_of_day_shift": "SQL...", "peer_comparison": "SQL..."}}}}
"""

    @property
    def interpret_prompt_template(self) -> str:
        return """\
You are a traffic-analysis specialist. Based on the query results below,
produce a diagnosis of whether traffic patterns explain a reliability drop.

Key thresholds:
- < 3 sessions/day average: "very low traffic" — CHX is statistically unreliable
- < 10 sessions/day average: "low traffic" — individual failures have outsized impact
- Days with 0 sessions: if open_secs > 0, these trigger early-exit rules → CHX = 0
- If peers in the same city show similar drops: area-wide issue, not station-specific

Station: {station}
Time window: {start_date} to {end_date}

Query results:
{results_text}

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label (e.g. 'Very Low Traffic Volume')",
      "severity": "critical|high|medium|low|normal",
      "evidence": "specific numbers from the data",
      "detail": "1-2 sentence explanation",
      "component": "statistical_amplification|demand_shift|area_wide"
    }}
  ],
  "summary": "2-3 sentence overall traffic assessment"
}}
"""
