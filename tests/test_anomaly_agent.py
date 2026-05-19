"""Tests for weekly CHX anomaly detection (pure math)."""

import pandas as pd

from agents.anomaly_agent import detect_weekly_chx_anomalies


def test_detects_iqr_low_outlier():
    weekly = pd.DataFrame([
        {"iso_week": "2026-W05", "min_day": "2026-02-01", "max_day": "2026-02-01",
         "charger_days": 10, "avg_chx": 98.0},
        {"iso_week": "2026-W06", "min_day": "2026-02-02", "max_day": "2026-02-08",
         "charger_days": 70, "avg_chx": 90.3},
        {"iso_week": "2026-W07", "min_day": "2026-02-09", "max_day": "2026-02-15",
         "charger_days": 70, "avg_chx": 95.1},
        {"iso_week": "2026-W08", "min_day": "2026-02-16", "max_day": "2026-02-22",
         "charger_days": 70, "avg_chx": 94.2},
        {"iso_week": "2026-W09", "min_day": "2026-02-23", "max_day": "2026-02-28",
         "charger_days": 60, "avg_chx": 95.7},
    ])
    flagged, anomalies = detect_weekly_chx_anomalies(weekly)
    assert flagged["is_anomaly"].any()
    weeks = {a.iso_week for a in anomalies}
    assert "2026-W06" in weeks


def test_detects_week_over_week_drop():
    weekly = pd.DataFrame([
        {"iso_week": "2026-W01", "min_day": "2026-01-01", "max_day": "2026-01-07",
         "charger_days": 70, "avg_chx": 95.0},
        {"iso_week": "2026-W02", "min_day": "2026-01-08", "max_day": "2026-01-14",
         "charger_days": 70, "avg_chx": 88.0},
    ])
    _, anomalies = detect_weekly_chx_anomalies(weekly, min_weeks_for_iqr=10)
    assert any(a.method in ("wow_drop", "both") for a in anomalies)
