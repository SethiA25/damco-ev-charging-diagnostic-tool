"""
Tests for the CHX decomposition engine.

Validates that the mathematical decomposition matches the formula
implemented in setup_database.py's SQL view.
"""

import pytest
from agents.chx_decomposer import (
    decompose, compare_periods, CHXDecomposition, CHXDelta, CHXComponent,
)


class TestDecomposition:
    """Verify decomposition produces valid results for demo stations."""

    def test_healthy_station_high_chx(self):
        result = decompose("1005", "2026-03-01", "2026-03-31")
        assert isinstance(result, CHXDecomposition)
        assert result.total_chx > 90, f"Healthy station should have CHX > 90, got {result.total_chx}"
        assert len(result.components) == 5

    def test_fault_spike_station_has_lower_chx_in_second_half(self):
        before = decompose("1001", "2026-03-01", "2026-03-15")
        after = decompose("1001", "2026-03-16", "2026-03-31")
        assert after.total_chx < before.total_chx, (
            f"Fault spike station should degrade: before={before.total_chx}, after={after.total_chx}"
        )

    def test_component_contributions_sum_to_total(self):
        result = decompose("1005", "2026-03-01", "2026-03-31")
        component_sum = sum(result.component_contributions.values())
        assert abs(component_sum - result.total_chx) < 1.0, (
            f"Components ({component_sum:.2f}) should sum to total ({result.total_chx:.2f})"
        )

    def test_component_gaps_are_non_negative(self):
        result = decompose("1001", "2026-03-16", "2026-03-31")
        for comp, gap in result.component_gaps.items():
            assert gap >= -0.01, f"Gap for {comp} should be non-negative, got {gap}"

    def test_empty_station_returns_zero(self):
        result = decompose("99999", "2026-03-01", "2026-03-31")
        assert result.total_chx == 0.0
        assert result.components == []
        assert result.early_exit_pct == 0.0
        assert result.has_data is False


class TestComparePeriods:
    """Verify period comparison identifies correct primary drivers."""

    def test_fault_spike_primary_driver_is_downtime(self):
        delta = compare_periods("1001", "2026-03-01", "2026-03-15", "2026-03-16", "2026-03-31")
        assert isinstance(delta, CHXDelta)
        assert delta.total_delta < 0, "Fault spike should show negative delta"
        assert delta.primary_driver in ("detected_downtime", "inferred_downtime"), (
            f"Primary driver should be downtime, got {delta.primary_driver}"
        )

    def test_ccs_degradation_primary_driver_is_session_quality(self):
        delta = compare_periods("1002", "2026-03-01", "2026-03-15", "2026-03-16", "2026-03-31")
        assert delta.total_delta < 0
        assert delta.primary_driver in ("ccs_nacs_success", "retry"), (
            f"CCS degradation driver should be session-related, got {delta.primary_driver}"
        )

    def test_healthy_station_has_stable_score(self):
        delta = compare_periods("1005", "2026-03-01", "2026-03-15", "2026-03-16", "2026-03-31")
        assert abs(delta.total_delta) < 5.0, (
            f"Healthy station delta should be small, got {delta.total_delta}"
        )

    def test_ranked_drivers_sorted_ascending(self):
        delta = compare_periods("1001", "2026-03-01", "2026-03-15", "2026-03-16", "2026-03-31")
        values = [v for _, v in delta.ranked_drivers]
        assert values == sorted(values), "ranked_drivers should be sorted ascending (most negative first)"


class TestAgentProtocol:
    """Verify all agents implement the protocol correctly."""

    def test_all_agents_are_base_agent_subclasses(self):
        from agents.base import BaseAgent
        from agents.anomaly_agent import AnomalyAgent
        from agents.fault_agent import FaultAgent
        from agents.news_context_agent import NewsContextAgent
        from agents.pricing_agent import PricingAgent
        from agents.session_agent import SessionAgent
        from agents.traffic_agent import TrafficAgent
        from agents.weather_agent import WeatherAgent

        for cls in [
            FaultAgent, SessionAgent, TrafficAgent, WeatherAgent,
            PricingAgent, NewsContextAgent, AnomalyAgent,
        ]:
            agent = cls()
            assert isinstance(agent, BaseAgent), f"{cls.__name__} should be a BaseAgent"
            assert agent.name, f"{cls.__name__} should have a non-empty name"

    def test_investigation_context_accepts_decomposition(self):
        from agents.base import InvestigationContext
        delta = compare_periods("1001", "2026-03-01", "2026-03-15", "2026-03-16", "2026-03-31")
        ctx = InvestigationContext(
            station="1001",
            start_date="2026-03-01",
            end_date="2026-03-31",
            chx_decomposition=delta,
            focus_components=["detected_downtime", "inferred_downtime"],
        )
        assert ctx.focus_components == ["detected_downtime", "inferred_downtime"]
