"""
Pricing & Demand Agent

Maps to indirect CHX impact: price changes can shift session volume and mix,
which amplifies success-rate and early-exit sensitivity.

Joins pricing through metadata only (never buckets ↔ pricing directly).
"""

from __future__ import annotations

from agents.base import BaseAgent

_CHX_CONTEXT = """\
CHX FORMULA CONTEXT (pricing is indirect):
- Higher prices can reduce utilization; low volume makes CHX more volatile.
- Member vs non-member spreads may change who charges and when.
- Time-of-use shifts can move load into weather-stress periods.
"""


class PricingAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "Pricing & Demand Agent"

    @property
    def system_prompt(self) -> str:
        return f"""\
You are a pricing analyst for EV charging stations.
Determine whether price or tariff changes could explain a CHX reliability change.

{_CHX_CONTEXT}

AVAILABLE VIEWS:
- pricing: charger-level tariffs (wavg_price, pricing_model, customer_type, start_date, end_date)
- metadata: station, charger_id, md_network, network, city, state

INVESTIGATION QUERIES (generate SQL for each):
1. price_trend: Weekly AVG(wavg_price) for non-member TOU/fixed tariffs at the station
   (join pricing → metadata, filter station, overlap date window with pricing start/end).

2. model_mix: COUNT(*) by pricing_model and customer_type for the station in the window.

3. price_vs_volume: Weekly avg price alongside weekly session count from buckets
   (use buckets_at_station CTE joined in a second CTE or subquery by week).

RULES:
- Start buckets queries with the canonical buckets_at_station CTE.
- Join pricing: metadata.charger_id = pricing.charger_id AND metadata.md_network = pricing.network
- Default filters: customer_type = 'non-member', pricing_model IN ('tou', 'fixed')
- Never join pricing directly to buckets.

RESPONSE FORMAT (JSON):
{{"queries": {{"price_trend": "SQL...", "model_mix": "SQL...", "price_vs_volume": "SQL..."}}}}
"""

    @property
    def interpret_prompt_template(self) -> str:
        return """\
You are a pricing analyst. Explain in plain language whether pricing could have affected reliability.

Station: {station}
Period: {start_date} to {end_date}

Query results:
{results_text}

Focus on: price increases/decreases, tariff model changes, and correlation with session drops.

RESPONSE FORMAT (JSON):
{{
  "findings": [
    {{
      "factor": "short label",
      "severity": "critical|high|medium|low|normal",
      "evidence": "specific $/kWh or % changes with dates",
      "detail": "1-2 sentences a site manager would understand",
      "component": "external|ccs_nacs_success|early_exit"
    }}
  ],
  "summary": "2-3 sentence plain-English pricing assessment"
}}
"""
