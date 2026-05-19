"""
CHX Score Decomposition Engine

Pure math — no LLM. Decomposes the CHX reliability score into its 5 weighted
components and identifies which component(s) drove a score change.

CHX Formula (0–100 scale):
  CHX = (
      (1 - retry_pct)                              * 0.10   [Retry]
    + ccs_nacs_success_pct                          * W_cn   [CCS/NACS Success]
    + cha_success_pct                               * W_ch   [CHAdeMO Success]
    + (1 - detected_downtime_plug1 / open_secs)     * 0.25   [Detected Downtime]
    + (1 - inferred_downtime_plug1 / open_secs)     * 0.25   [Inferred Downtime]
  ) * 100

  Where W_cn = 0.3 and W_ch = 0.1 when CHAdeMO activity exists,
        W_cn = 0.4 and W_ch = 0.0 otherwise.

Early-exit rules set CHX = 0 when:
  - open_secs = 0
  - No successful sessions but failed sessions exist
  - No session activity and downtime share > 10%
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import pandas as pd

from agents.base import execute_sql


class CHXComponent(str, Enum):
    RETRY = "retry"
    CCS_NACS_SUCCESS = "ccs_nacs_success"
    CHA_SUCCESS = "cha_success"
    DETECTED_DOWNTIME = "detected_downtime"
    INFERRED_DOWNTIME = "inferred_downtime"
    EARLY_EXIT = "early_exit"


@dataclass
class ComponentScore:
    """One component's contribution to the total CHX score."""
    component: CHXComponent
    weight: float
    raw_value: float        # The metric itself (e.g. success_pct = 0.85)
    weighted_score: float   # raw_value * weight (before *100)
    max_possible: float     # weight (when raw_value = 1.0)


@dataclass
class CHXDecomposition:
    """Full breakdown of a station's CHX score over a time window."""
    station: str
    period_label: str
    total_chx: float
    components: list[ComponentScore]
    early_exit_pct: float   # % of charger-days that hit early-exit rules
    has_cha_activity: bool
    raw_metrics: dict       # numerators/denominators for debugging
    has_data: bool = True   # False when no bucket rows joined for this station/window

    @property
    def component_contributions(self) -> dict[str, float]:
        """Each component's share of the total score as a percentage of 100."""
        return {c.component.value: round(c.weighted_score * 100, 2) for c in self.components}

    @property
    def component_gaps(self) -> dict[str, float]:
        """How many points each component is losing vs its theoretical max."""
        return {
            c.component.value: round((c.max_possible - c.weighted_score) * 100, 2)
            for c in self.components
        }

    @property
    def primary_degradation(self) -> str:
        """The component losing the most points."""
        gaps = self.component_gaps
        if not gaps:
            return "unknown"
        return max(gaps, key=gaps.get)


@dataclass
class CHXDelta:
    """Comparison of CHX decomposition across two time periods."""
    before: CHXDecomposition
    after: CHXDecomposition
    total_delta: float
    component_deltas: dict[str, float]  # per-component change in weighted points

    @property
    def primary_driver(self) -> str:
        """The component most responsible for the CHX change."""
        if not self.component_deltas:
            return "unknown"
        return min(self.component_deltas, key=self.component_deltas.get)

    @property
    def ranked_drivers(self) -> list[tuple[str, float]]:
        """Components sorted by their contribution to the CHX drop (most negative first)."""
        return sorted(self.component_deltas.items(), key=lambda x: x[1])


_DECOMPOSE_SQL = """
-- All stations: chargers from metadata.station, join buckets on charger_id + md_network.
WITH charger_days AS (
    SELECT
        b.charger_id,
        b.network,
        b.date,
        b.open_secs,
        -- Session counts
        (b.ccs_successful_count + b.cha_successful_count + b.nacs_successful_count) AS successful,
        (b.ccs_failed_count + b.cha_failed_count + b.nacs_failed_count) AS failed,
        (b.retry_success_ccs_count + b.retry_success_cha_count + b.retry_success_nacs_count) AS retries,
        -- CCS+NACS
        (b.ccs_successful_count + b.nacs_successful_count) AS cn_success,
        (b.ccs_failed_count + b.nacs_failed_count) AS cn_failed,
        -- CHAdeMO
        b.cha_successful_count AS cha_success,
        b.cha_failed_count AS cha_failed,
        -- Downtime
        b.detected_downtime_plug1,
        b.detected_downtime_plug2,
        b.inferred_downtime_plug1,
        b.inferred_downtime_plug2,
        -- Pre-computed CHX for validation
        b.chx_score
    FROM buckets b
    INNER JOIN metadata m
        ON m.charger_id = b.charger_id AND m.md_network = b.network
    WHERE CAST(m.station AS VARCHAR) = CAST($station AS VARCHAR)
      AND m.afdc_status != 'R'
      AND m.country = 'US'
      AND b.date >= $start_date
      AND b.date <= $end_date
)
SELECT
    -- Aggregated numerators and denominators
    SUM(successful) AS total_successful,
    SUM(failed) AS total_failed,
    SUM(retries) AS total_retries,
    SUM(cn_success) AS total_cn_success,
    SUM(cn_failed) AS total_cn_failed,
    SUM(cha_success) AS total_cha_success,
    SUM(cha_failed) AS total_cha_failed,
    SUM(open_secs) AS total_open_secs,
    SUM(detected_downtime_plug1) AS total_det_dt_p1,
    SUM(detected_downtime_plug2) AS total_det_dt_p2,
    SUM(inferred_downtime_plug1) AS total_inf_dt_p1,
    SUM(inferred_downtime_plug2) AS total_inf_dt_p2,
    -- Early exit tracking
    COUNT(*) AS total_charger_days,
    SUM(CASE WHEN open_secs = 0 THEN 1 ELSE 0 END) AS early_exit_no_open,
    SUM(CASE
        WHEN successful = 0 AND failed > 0 THEN 1
        ELSE 0
    END) AS early_exit_only_failed,
    SUM(CASE
        WHEN successful = 0 AND failed = 0
             AND (detected_downtime_plug1 + detected_downtime_plug2) > 0.1 * NULLIF(open_secs, 0)
        THEN 1 ELSE 0
    END) AS early_exit_det_dt,
    SUM(CASE
        WHEN successful = 0 AND failed = 0
             AND (inferred_downtime_plug1 + inferred_downtime_plug2) > 0.1 * NULLIF(open_secs, 0)
        THEN 1 ELSE 0
    END) AS early_exit_inf_dt,
    -- Validation: average of pre-computed chx_score
    AVG(chx_score) AS avg_precomputed_chx
FROM charger_days
"""


def _safe_div(num: float, den: float, default: float = 1.0) -> float:
    return num / den if den > 0 else default


def decompose(station: str, start_date: str, end_date: str) -> CHXDecomposition:
    """
    Decompose a station's CHX score into its 5 weighted components.

    Uses parameterized SQL via DuckDB's $variable syntax to avoid injection.
    """
    import duckdb
    from agents.base import DB_PATH

    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        result = con.execute(
            _DECOMPOSE_SQL,
            {"station": station, "start_date": start_date, "end_date": end_date},
        ).fetchdf()
    finally:
        con.close()

    if result.empty or result.iloc[0]["total_charger_days"] == 0:
        return CHXDecomposition(
            station=station,
            period_label=f"{start_date} to {end_date}",
            total_chx=0.0,
            components=[],
            early_exit_pct=0.0,
            has_cha_activity=False,
            raw_metrics={},
            has_data=False,
        )

    r = result.iloc[0]
    raw = {k: float(r[k]) if pd.notna(r[k]) else 0.0 for k in result.columns}

    total_successful = raw["total_successful"]
    total_failed = raw["total_failed"]
    total_retries = raw["total_retries"]
    cn_success = raw["total_cn_success"]
    cn_failed = raw["total_cn_failed"]
    cha_success = raw["total_cha_success"]
    cha_failed = raw["total_cha_failed"]
    open_secs = raw["total_open_secs"]
    det_dt_p1 = raw["total_det_dt_p1"]
    inf_dt_p1 = raw["total_inf_dt_p1"]
    total_days = raw["total_charger_days"]
    early_exits = (
        raw["early_exit_no_open"] + raw["early_exit_only_failed"]
        + raw["early_exit_det_dt"] + raw["early_exit_inf_dt"]
    )

    has_cha = (cha_success + cha_failed) > 0
    w_cn = 0.3 if has_cha else 0.4
    w_ch = 0.1 if has_cha else 0.0

    retry_pct = _safe_div(total_retries, total_successful, default=0.0)
    cn_success_pct = _safe_div(cn_success, cn_success + cn_failed, default=1.0)
    cha_success_pct = _safe_div(cha_success, cha_success + cha_failed, default=1.0)
    det_dt_ratio = _safe_div(det_dt_p1, open_secs, default=0.0)
    inf_dt_ratio = _safe_div(inf_dt_p1, open_secs, default=0.0)

    components = [
        ComponentScore(
            component=CHXComponent.RETRY,
            weight=0.10,
            raw_value=1.0 - retry_pct,
            weighted_score=(1.0 - retry_pct) * 0.10,
            max_possible=0.10,
        ),
        ComponentScore(
            component=CHXComponent.CCS_NACS_SUCCESS,
            weight=w_cn,
            raw_value=cn_success_pct,
            weighted_score=cn_success_pct * w_cn,
            max_possible=w_cn,
        ),
        ComponentScore(
            component=CHXComponent.CHA_SUCCESS,
            weight=w_ch,
            raw_value=cha_success_pct,
            weighted_score=cha_success_pct * w_ch,
            max_possible=w_ch,
        ),
        ComponentScore(
            component=CHXComponent.DETECTED_DOWNTIME,
            weight=0.25,
            raw_value=1.0 - det_dt_ratio,
            weighted_score=(1.0 - det_dt_ratio) * 0.25,
            max_possible=0.25,
        ),
        ComponentScore(
            component=CHXComponent.INFERRED_DOWNTIME,
            weight=0.25,
            raw_value=1.0 - inf_dt_ratio,
            weighted_score=(1.0 - inf_dt_ratio) * 0.25,
            max_possible=0.25,
        ),
    ]

    total_chx = sum(c.weighted_score for c in components) * 100.0
    early_exit_pct = (early_exits / total_days * 100.0) if total_days > 0 else 0.0

    return CHXDecomposition(
        station=station,
        period_label=f"{start_date} to {end_date}",
        total_chx=round(total_chx, 2),
        components=components,
        early_exit_pct=round(early_exit_pct, 1),
        has_cha_activity=has_cha,
        raw_metrics=raw,
        has_data=True,
    )


def compare_periods(
    station: str,
    before_start: str, before_end: str,
    after_start: str, after_end: str,
) -> CHXDelta:
    """
    Decompose CHX for two periods and compute the per-component delta.

    This tells you exactly which component(s) drove the score change
    and by how many points — no LLM guessing required.
    """
    before = decompose(station, before_start, before_end)
    after = decompose(station, after_start, after_end)

    before_contribs = before.component_contributions
    after_contribs = after.component_contributions

    all_keys = set(list(before_contribs.keys()) + list(after_contribs.keys()))
    deltas = {
        k: round(after_contribs.get(k, 0) - before_contribs.get(k, 0), 2)
        for k in all_keys
    }

    return CHXDelta(
        before=before,
        after=after,
        total_delta=round(after.total_chx - before.total_chx, 2),
        component_deltas=deltas,
    )
