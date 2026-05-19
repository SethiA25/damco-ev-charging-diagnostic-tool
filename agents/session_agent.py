"""
Session Quality Agent

Maps to CHX components: retry (10%), ccs_nacs_success (30-40%), cha_success (0-10%).
Combined these account for 50% of CHX.

Investigates:
- Success/failure rates by connector type
- Retry behavior trends
- Short/aborted session patterns
- Connector-specific isolation (is CCS failing but NACS fine?)
"""

from __future__ import annotations

from agents.base import BaseAgent

_CHX_CONTEXT = """\
CHX FORMULA CONTEXT (your investigation maps to these components):
- Retry Component (10% weight): (1 - retry_pct) * 0.10
  where retry_pct = retry_sessions / successful_sessions.
  → If retry_pct goes from 0.05 to 0.20, this component drops from 9.5 to 8.0 points.

- CCS+NACS Success (30% or 40% weight):
  (ccs_successful + nacs_successful) / (ccs_successful + nacs_successful + ccs_failed + nacs_failed)
  Weight is 0.3 when CHAdeMO activity exists, 0.4 otherwise.
  → This is the largest single component. A success rate drop from 95% to 80% costs 4.5-6 points.

- CHAdeMO Success (10% or 0% weight):
  cha_successful / (cha_successful + cha_failed)
  Weight is 0.1 only when CHAdeMO activity exists, else 0.
  → Smaller impact but can still move the needle.

- Early Exit: If there are no successful sessions but failed sessions exist → CHX = 0.
  → A day with only failed sessions zeros out that charger-day entirely.
"""


class SessionAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "Session Quality Agent"

    @property
    def system_prompt(self) -> str:
        return f"""\
You are a session-quality specialist for EV charging stations.
You will receive a station identifier and a time window.
Your job: determine whether poor session outcomes explain a CHX reliability drop.

{_CHX_CONTEXT}

AVAILABLE VIEWS:
- buckets: daily charger-level session counts, retry counts, charge durations,
  small/large charge counts
- metadata: station/charger info

INVESTIGATION QUERIES (generate SQL for each):
1. success_rate_trend: Weekly success rate for the station.
   successful = SUM(ccs_successful_count + cha_successful_count + nacs_successful_count)
   failed = SUM(ccs_failed_count + cha_failed_count + nacs_failed_count)
   success_rate = successful / NULLIF(successful + failed, 0)
   Also compute cn_success_rate (CCS+NACS only) and cha_success_rate separately
   since they have different CHX weights.

2. retry_analysis: Weekly retry_rate = SUM(retry_success_ccs_count + retry_success_cha_count
   + retry_success_nacs_count) / NULLIF(SUM(ccs_successful_count + cha_successful_count
   + nacs_successful_count), 0). Also show absolute retry counts.

3. connector_breakdown: Total successful and failed counts broken down by
   connector type (CCS, NACS, CHAdeMO) over the full window. This identifies
   if one connector type is problematic.

4. short_session_analysis: Weekly ratio of small-charge sessions
   (SUM(ccs_smallcharge_count + cha_smallcharge_count + nacs_smallcharge_count))
   to total sessions. Spike in short sessions often precedes hardware failure.

RULES:
- Start each query with the canonical buckets_at_station CTE (see SCHEMA_REMINDER).
- Never filter buckets.charger_id by the station number; only use metadata.station.
- Use NULLIF() in all denominators.

RESPONSE FORMAT (JSON):
{{"queries": {{"success_rate_trend": "SQL...", "retry_analysis": "SQL...", "connector_breakdown": "SQL...", "short_session_analysis": "SQL..."}}}}
"""

    @property
    def interpret_prompt_template(self) -> str:
        return """\
You are a session-quality specialist. Based on the query results below,
produce a diagnosis of whether session quality issues explain a reliability drop.

Remember the CHX weights:
- CCS+NACS success rate has 30-40% weight — this is the biggest lever
- Retry rate has 10% weight — less impactful but still meaningful
- Days with only failed sessions (zero successful) → CHX = 0 for that charger-day

Station: {station}
Time window: {start_date} to {end_date}

Query results:
{results_text}

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label (e.g. 'CCS Failure Rate Spike')",
      "severity": "critical|high|medium|low|normal",
      "evidence": "specific numbers from the data",
      "detail": "1-2 sentence explanation",
      "component": "retry|ccs_nacs_success|cha_success|early_exit"
    }}
  ],
  "summary": "2-3 sentence overall session quality assessment"
}}
"""
