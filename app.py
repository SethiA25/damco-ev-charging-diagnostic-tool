"""
Streamlit UI for the EV Charging Station Health Diagnostics System.

Two modes:
1. Chat Mode  — Original text-to-SQL assistant for ad-hoc questions
2. Diagnose Mode — Multi-agent root-cause analysis for station reliability drops

Run with:  streamlit run app.py
"""

import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd

from agent import ask
from agents.orchestrator import StationDiagnostician
from agents.base import (
    execute_sql,
    external_context_location_gap,
    fetch_station_metadata_summary,
    merge_station_metadata,
    news_location_ready,
    resolve_station_location,
    station_has_metadata,
)

st.set_page_config(
    page_title="EV Station Diagnostics",
    page_icon="⚡",
    layout="wide",
)

SEVERITY_COLORS = {
    "critical": "#dc2626",
    "high": "#ea580c",
    "medium": "#ca8a04",
    "low": "#2563eb",
    "normal": "#16a34a",
}

SEVERITY_ICONS = {
    "critical": "🔴",
    "high": "🟠",
    "medium": "🟡",
    "low": "🔵",
    "normal": "🟢",
}

COMPONENT_LABELS = {
    "retry": "Retry Rate (10%)",
    "ccs_nacs_success": "CCS/NACS Success (30-40%)",
    "cha_success": "CHAdeMO Success (0-10%)",
    "detected_downtime": "Detected Downtime (25%)",
    "inferred_downtime": "Inferred Downtime (25%)",
}


# ── Sidebar ──────────────────────────────────────────────────────────────────

with st.sidebar:
    st.title("⚡ EV Station Diagnostics")
    st.markdown("Multi-agent reliability analysis for EV charging infrastructure.")
    st.divider()

    mode = st.radio(
        "Mode",
        ["Diagnose", "Chat"],
        index=0,
        help="**Diagnose**: Multi-agent root-cause analysis\n\n**Chat**: Ad-hoc SQL questions",
    )

    st.divider()

    if mode == "Chat":
        st.subheader("Try these")
        EXAMPLES = [
            ("Infrastructure", "How many stations and ports does Tesla have in the US?"),
            ("Utilization", "Monthly utilization trend for Electrify America in 2025"),
            ("Pricing", "Which state has the highest average charging price?"),
            ("Amenities", "How many stations are near a restaurant vs supermarket?"),
            ("Metro Areas", "Top 10 MSAs by number of charging stations"),
            ("Nearest Station", "Find me the nearest station to Times Square NYC with best reliability"),
        ]
        for label, example in EXAMPLES:
            if st.button(f"**{label}:** {example}", key=example, use_container_width=True):
                st.session_state["pending_question"] = example

    if mode == "Diagnose":
        st.subheader("How it works")
        st.markdown("""
**Phase 1 — CHX Decomposition** (math, no LLM)
  Break the score into 5 weighted components.
  Identify which component(s) drove the drop.

**Phase 2 — Agent Dispatch** (parallel)
  4 agents investigate concurrently, each
  focused on the degraded components:
  - Fault Agent → downtime (50% of CHX)
  - Session Agent → success/retry (50%)
  - Traffic Agent → volume amplification
  - Weather Agent → external correlation

**Phase 3 — Weighted Synthesis** (LLM)
  Findings weighted by component relevance.
  Math-grounded root-cause diagnosis.
        """)

    st.divider()
    if st.button("Clear session"):
        for key in ["messages", "chat_history", "diagnosis"]:
            st.session_state.pop(key, None)
        st.rerun()

    st.divider()
    st.caption("Powered by GPT-4o + DuckDB + Multi-Agent Architecture")


# ── Chat state ───────────────────────────────────────────────────────────────

if "messages" not in st.session_state:
    st.session_state["messages"] = []
if "chat_history" not in st.session_state:
    st.session_state["chat_history"] = []


# ── Chart helper ─────────────────────────────────────────────────────────────

def render_chart(chart_type: str, df, x_col: str | None, y_col: str | None):
    if df is None or df.empty or chart_type == "none":
        return
    cols = df.columns.tolist()
    x = x_col if x_col and x_col in cols else cols[0]
    y = y_col if y_col and y_col in cols else (cols[1] if len(cols) > 1 else cols[0])
    try:
        if chart_type == "bar":
            fig = px.bar(df, x=x, y=y)
        elif chart_type == "line":
            fig = px.line(df, x=x, y=y)
        elif chart_type == "pie":
            fig = px.pie(df, names=x, values=y)
        elif chart_type == "table":
            st.dataframe(df, use_container_width=True)
            return
        else:
            st.dataframe(df, use_container_width=True)
            return
        fig.update_layout(margin=dict(l=20, r=20, t=30, b=20))
        st.plotly_chart(fig, use_container_width=True)
    except Exception:
        st.dataframe(df, use_container_width=True)


# ── Chat Mode ─────────────────────────────────────────────────────────────

def render_chat_mode():
    for msg in st.session_state["messages"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["display"])

    pending = st.session_state.pop("pending_question", None)
    if pending:
        _handle_chat_question(pending)

    user_input = st.chat_input("Ask a question about EV charging...")
    if user_input:
        _handle_chat_question(user_input)


def _handle_chat_question(question: str):
    st.session_state["messages"].append({"role": "user", "display": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            result = ask(question, st.session_state["chat_history"])
        if result["error"]:
            st.error(result["error"])
            display_text = f"Error: {result['error']}"
        else:
            st.markdown(result["summary"])
            with st.expander("View SQL", expanded=False):
                st.code(result["sql"], language="sql")
            df = result["dataframe"]
            chart = result["chart_type"]
            if df is not None and not df.empty:
                if df.shape[0] <= 2:
                    st.dataframe(df, use_container_width=True)
                else:
                    render_chart(chart, df, result["x_col"], result["y_col"])
                    if chart not in ("table", "none"):
                        with st.expander("View data table", expanded=False):
                            st.dataframe(df, use_container_width=True)
            display_text = result["summary"]
        st.session_state["messages"].append({"role": "assistant", "display": display_text})
        st.session_state["chat_history"].append({"role": "user", "content": question})
        st.session_state["chat_history"].append({"role": "assistant", "content": result.get("sql", "")})


# ── Diagnose Mode ─────────────────────────────────────────────────────────

def render_diagnose_mode():
    st.header("Station Health Diagnostics")
    st.markdown("Investigate why a station's reliability score changed using multi-agent root-cause analysis.")

    col1, col2, col3, col4 = st.columns([2, 1, 1, 1])
    with col1:
        station_id = st.text_input(
            "Station ID",
            placeholder="e.g. 12345",
            help="Site id from metadata.station (not station_id). Must exist in loaded metadata to join buckets.",
        )
    with col2:
        start_date = st.date_input("Start Date", value=pd.Timestamp("2026-03-01"))
    with col3:
        end_date = st.date_input("End Date", value=pd.Timestamp("2026-03-31"))
    with col4:
        st.markdown("<br>", unsafe_allow_html=True)
        run_diagnosis = st.button("Run Diagnosis", type="primary", use_container_width=True)

    location_override: dict = {}
    station_key = (station_id or "").strip()
    has_meta = station_has_metadata(station_key) if station_key else False
    db_meta = fetch_station_metadata_summary(station_key) if has_meta else {}

    if station_key and not has_meta:
        st.warning(
            f"Station **{station_key}** is not in the loaded **metadata** table (no chargers mapped). "
            "CHX and operational agents need `metadata.station` → `charger_id` + `md_network`. "
            "For a working demo, try stations **1001**–**1010** (after `python generate_demo_data.py` "
            "and `python setup_database.py`). Lat/lon below only helps weather/news if you still run diagnosis."
        )

    needs_location = bool(has_meta and external_context_location_gap(db_meta))

    if needs_location and station_key:
        st.info(
            f"Station **{station_key}** is in metadata but has **no city/state or lat/lon**. "
            "Enter site location below for weather (coordinates or city+state) and news (city+state)."
        )

    with st.expander(
        "Site location (weather & local news)",
        expanded=needs_location,
    ):
        st.caption(
            "Uses **metadata** when present. If this station has no address in metadata, "
            "choose **Address** or **Coordinates** and fill in the site before running."
        )
        loc_mode = st.radio(
            "Provide",
            ["Use metadata only", "Coordinates (lat/lon)", "Address (city & state)"],
            horizontal=True,
            label_visibility="collapsed",
            index=1 if needs_location else 0,
        )
        if loc_mode == "Coordinates (lat/lon)":
            lc1, lc2 = st.columns(2)
            with lc1:
                lat_in = st.text_input("Latitude", placeholder="28.331400")
            with lc2:
                lon_in = st.text_input("Longitude", placeholder="-81.566900")
            try:
                if lat_in.strip() and lon_in.strip():
                    location_override = {
                        "lat": float(lat_in.strip()),
                        "lon": float(lon_in.strip()),
                        "station": station_key,
                    }
            except ValueError:
                st.caption("Enter valid decimal degrees for latitude and longitude.")
        elif loc_mode == "Address (city & state)":
            ac1, ac2, ac3 = st.columns([2, 1, 1])
            with ac1:
                city_in = st.text_input("City", placeholder="Kissimmee")
            with ac2:
                state_in = st.text_input("State", placeholder="FL", max_chars=2)
            with ac3:
                zip_in = st.text_input("ZIP", placeholder="34746")
            street_in = st.text_input("Street (optional)", placeholder="4795 W Irlo Bronson Memorial Hwy")
            if city_in and state_in:
                location_override = {
                    "station": station_key,
                    "city": city_in.strip(),
                    "state": state_in.strip().upper(),
                    "street": street_in.strip() or None,
                    "zip": zip_in.strip() or None,
                }

    if station_key and location_override:
        preview = merge_station_metadata(
            db_meta if has_meta else {"station": station_key},
            location_override,
        )
        preview = {**preview, "station": station_key}
        loc, _ = resolve_station_location(preview)
        news_ok, _ = news_location_ready(preview)
        if loc:
            st.success("Coordinates set — **weather** will run on the next diagnosis.")
        if news_ok:
            st.success("Address set — **local news** will run on the next diagnosis.")
        elif loc and not news_ok:
            st.caption("News still needs **city + state** (coordinates alone are not enough).")

    with st.expander("Find stations with CHX drops", expanded=False):
        st.markdown("Stations with the largest recent CHX score declines:")
        if st.button("Search for declining stations"):
            with st.spinner("Scanning..."):
                try:
                    drop_df = execute_sql("""
                        WITH daily_chx AS (
                            SELECT
                                m.station, MIN(m.network) AS network,
                                MIN(m.city) AS city, MIN(m.state) AS state,
                                b.date, AVG(b.chx_score) AS avg_chx
                            FROM buckets b
                            JOIN metadata m ON m.charger_id = b.charger_id AND m.md_network = b.network
                            WHERE m.afdc_status != 'R' AND m.country = 'US'
                              AND b.date >= '2026-03-01' AND b.date <= '2026-03-31'
                            GROUP BY m.station, b.date
                        ),
                        station_halves AS (
                            SELECT station, MIN(network) AS network,
                                MIN(city) AS city, MIN(state) AS state,
                                AVG(CASE WHEN date <= '2026-03-15' THEN avg_chx END) AS first_half_chx,
                                AVG(CASE WHEN date > '2026-03-15' THEN avg_chx END) AS second_half_chx,
                                COUNT(*) AS data_days
                            FROM daily_chx GROUP BY station
                            HAVING COUNT(*) >= 14
                               AND first_half_chx IS NOT NULL
                               AND second_half_chx IS NOT NULL
                        )
                        SELECT station, network, city, state,
                            ROUND(first_half_chx, 1) AS chx_early,
                            ROUND(second_half_chx, 1) AS chx_late,
                            ROUND(second_half_chx - first_half_chx, 1) AS chx_delta,
                            data_days
                        FROM station_halves
                        WHERE second_half_chx - first_half_chx < -5
                        ORDER BY chx_delta ASC LIMIT 20
                    """)
                    if drop_df.empty:
                        st.info("No stations with significant CHX drops found in this period.")
                    else:
                        st.dataframe(drop_df, use_container_width=True)
                except Exception as e:
                    st.error(f"Error: {e}")

    if run_diagnosis and station_id:
        _run_diagnosis(
            station_id.strip(),
            str(start_date)[:10],
            str(end_date)[:10],
            location_override if location_override else None,
        )

    if "diagnosis" in st.session_state:
        _render_diagnosis(st.session_state["diagnosis"])


def _run_diagnosis(
    station: str,
    start_date: str,
    end_date: str,
    location_override: dict | None = None,
):
    diagnostician = StationDiagnostician()
    with st.status("Running multi-agent diagnosis...", expanded=True) as status:
        st.write("**Phase 1:** Decomposing CHX score into 5 weighted components...")
        st.write("**Phase 2:** Dispatching 7 specialist agents in parallel...")
        st.write("  - Fault · Session · Traffic · Weather · News · Pricing")
        st.write("  - Weekly anomaly detection (IQR + week-over-week CHX drops)")
        st.write("**Phase 3:** Synthesizing + executive brief (plain-language story)...")
        if location_override:
            st.write("  - Using site location override for weather & news agents")

        diagnosis = diagnostician.diagnose(
            station, start_date, end_date, location_override=location_override,
        )

        status.update(label="Diagnosis complete!", state="complete", expanded=False)

    st.session_state["diagnosis"] = diagnosis
    st.rerun()


def _render_diagnosis(diagnosis):
    """Render the full diagnostic report with CHX decomposition."""

    st.subheader(f"Diagnosis: Station {diagnosis.station}")
    st.caption(f"{diagnosis.start_date} to {diagnosis.end_date}")

    if diagnosis.coverage_warning:
        if "weather" in diagnosis.coverage_warning.lower() and "news" in diagnosis.coverage_warning.lower():
            st.info(diagnosis.coverage_warning)
        else:
            st.warning(diagnosis.coverage_warning)

    if diagnosis.station_metadata:
        addr = ", ".join(
            str(diagnosis.station_metadata.get(k) or "")
            for k in ("street", "city", "state", "zip")
            if diagnosis.station_metadata.get(k)
        )
        if addr:
            st.caption(f"Site: {addr}")

    # ── Executive brief (plain language) ─────────────────────────────────
    if diagnosis.executive_brief:
        brief = diagnosis.executive_brief
        st.subheader("What happened (executive brief)")
        st.markdown(f"### {brief.headline}")
        st.markdown(brief.what_happened)

        if brief.operational_drivers:
            st.markdown("**Operational drivers**")
            for item in brief.operational_drivers:
                title = item.get("title", "Driver")
                st.markdown(f"- **{title}:** {item.get('explanation', '')}")

        if brief.external_factors:
            st.markdown("**External context (weather, news, grid, etc.)**")
            for item in brief.external_factors:
                src = item.get("source", "external")
                title = item.get("title", "Factor")
                st.markdown(f"- **{title}** _({src})_: {item.get('explanation', '')}")

        if brief.pricing_notes:
            st.markdown("**Pricing**")
            st.markdown(brief.pricing_notes)

        if brief.recommended_actions:
            st.markdown("**Recommended next steps**")
            for i, action in enumerate(brief.recommended_actions, 1):
                st.markdown(f"{i}. {action}")

        st.divider()

    # ── Header metrics ───────────────────────────────────────────────────
    metric_cols = st.columns(4)
    with metric_cols[0]:
        st.metric(
            "Previous CHX",
            f"{diagnosis.chx_previous:.1f}" if diagnosis.chx_previous is not None else "N/A",
        )
    with metric_cols[1]:
        st.metric(
            "Current CHX",
            f"{diagnosis.chx_current:.1f}" if diagnosis.chx_current is not None else "N/A",
            delta=f"{diagnosis.chx_delta:+.1f}" if diagnosis.chx_delta is not None else None,
            delta_color="normal",
        )
    with metric_cols[2]:
        crit_count = sum(1 for f in diagnosis.root_causes if f.severity in ("critical", "high"))
        st.metric("Critical/High Issues", crit_count)
    with metric_cols[3]:
        confidence_icons = {"high": "🟢", "medium": "🟡", "low": "🔴"}
        st.metric(
            "Confidence",
            f"{confidence_icons.get(diagnosis.confidence, '⚪')} {diagnosis.confidence.title()}",
        )

    # ── CHX Component Decomposition ──────────────────────────────────────
    if diagnosis.chx_decomposition:
        st.subheader("CHX Component Decomposition")
        st.markdown(
            "Each bar shows how many points a component contributes to the total CHX score. "
            "Red delta arrows show which components drove the change."
        )

        decomp = diagnosis.chx_decomposition

        _render_component_waterfall(decomp)

        # Early exit rate (only when we have real bucket data)
        has_decomp_data = decomp.before.has_data or decomp.after.has_data
        if has_decomp_data and (
            decomp.before.early_exit_pct > 0 or decomp.after.early_exit_pct > 0
        ):
            ee_cols = st.columns(2)
            with ee_cols[0]:
                st.metric(
                    "Early-Exit Rate (before)",
                    f"{decomp.before.early_exit_pct:.1f}%",
                    help="% of charger-days where CHX was forced to 0 (no open time, or only failed sessions)",
                )
            with ee_cols[1]:
                delta = decomp.after.early_exit_pct - decomp.before.early_exit_pct
                st.metric(
                    "Early-Exit Rate (after)",
                    f"{decomp.after.early_exit_pct:.1f}%",
                    delta=f"{delta:+.1f}%",
                    delta_color="inverse",
                )

    # ── Weekly CHX (metadata join, all chargers at station) ─────────────
    if getattr(diagnosis, "chx_weekly", None) is not None and not diagnosis.chx_weekly.empty:
        st.subheader("Weekly CHX (ISO week)")
        st.caption(
            "Station rollup via metadata → buckets (charger_id + md_network). "
            "Same logic for every station id."
        )
        st.dataframe(diagnosis.chx_weekly, use_container_width=True, hide_index=True)

    # ── CHX trend chart ──────────────────────────────────────────────────
    if diagnosis.chx_trend is not None and not diagnosis.chx_trend.empty:
        st.subheader("CHX Score Trend")
        fig = px.line(
            diagnosis.chx_trend, x="date", y="avg_chx",
            title="Daily Average CHX Score",
        )
        fig.add_hline(y=70, line_dash="dash", line_color="orange", annotation_text="Warning")
        fig.add_hline(y=50, line_dash="dash", line_color="red", annotation_text="Critical")
        fig.update_layout(margin=dict(l=20, r=20, t=40, b=20), yaxis_range=[0, 100])
        st.plotly_chart(fig, use_container_width=True)

    # ── Synthesis ────────────────────────────────────────────────────────
    st.subheader("Root-Cause Synthesis")
    st.markdown(diagnosis.synthesis)

    # ── Recommendations ──────────────────────────────────────────────────
    if diagnosis.recommendations:
        st.subheader("Recommendations")
        for i, rec in enumerate(diagnosis.recommendations, 1):
            st.markdown(f"**{i}.** {rec}")

    # ── All Findings ─────────────────────────────────────────────────────
    st.subheader("All Findings")
    if not diagnosis.root_causes:
        st.info("No significant findings detected by any agent.")
    else:
        for finding in diagnosis.root_causes:
            icon = SEVERITY_ICONS.get(finding.severity, "⚪")
            comp_label = COMPONENT_LABELS.get(finding.component, finding.component or "general")
            with st.expander(
                f"{icon} **[{finding.severity.upper()}]** {finding.factor} — _{comp_label}_",
                expanded=finding.severity in ("critical", "high"),
            ):
                st.markdown(f"**Evidence:** {finding.evidence}")
                st.markdown(f"**Detail:** {finding.detail}")
                if finding.sql_used:
                    with st.expander("SQL used"):
                        st.code(finding.sql_used, language="sql")

    # ── Agent-by-agent detail ────────────────────────────────────────────
    st.subheader("Agent Investigation Reports")
    agent_tabs = st.tabs([r.agent_name for r in diagnosis.agent_results])
    for tab, result in zip(agent_tabs, diagnosis.agent_results):
        with tab:
            if result.error:
                st.error(f"Agent error: {result.error}")
            else:
                st.markdown(result.summary)
                if result.findings:
                    for f in result.findings:
                        icon = SEVERITY_ICONS.get(f.severity, "⚪")
                        st.markdown(f"{icon} **{f.factor}** ({f.severity}) — {f.evidence}")


def _render_component_waterfall(decomp):
    """Render a grouped bar chart comparing before/after CHX component contributions."""
    components = []
    before_vals = []
    after_vals = []
    deltas = []

    for comp_name in ["retry", "ccs_nacs_success", "cha_success", "detected_downtime", "inferred_downtime"]:
        label = COMPONENT_LABELS.get(comp_name, comp_name)
        before_val = decomp.before.component_contributions.get(comp_name, 0)
        after_val = decomp.after.component_contributions.get(comp_name, 0)
        delta = decomp.component_deltas.get(comp_name, 0)

        components.append(label)
        before_vals.append(before_val)
        after_vals.append(after_val)
        deltas.append(delta)

    fig = go.Figure()
    fig.add_trace(go.Bar(
        name="Before (1st half)",
        x=components, y=before_vals,
        marker_color="#3b82f6",
        text=[f"{v:.1f}" for v in before_vals],
        textposition="outside",
    ))
    fig.add_trace(go.Bar(
        name="After (2nd half)",
        x=components, y=after_vals,
        marker_color=["#dc2626" if d < -1 else "#16a34a" if d > 1 else "#6b7280" for d in deltas],
        text=[f"{v:.1f} ({d:+.1f})" for v, d in zip(after_vals, deltas)],
        textposition="outside",
    ))

    fig.update_layout(
        barmode="group",
        title="CHX Component Contributions (points out of 100)",
        yaxis_title="Points",
        margin=dict(l=20, r=20, t=40, b=20),
        height=400,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.plotly_chart(fig, use_container_width=True)


# ── Main Routing ──────────────────────────────────────────────────────────

if mode == "Chat":
    render_chat_mode()
else:
    render_diagnose_mode()
