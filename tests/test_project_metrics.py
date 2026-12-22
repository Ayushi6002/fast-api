"""Unit tests for pure milestone progress and EVM calculations."""
from datetime import date
from decimal import Decimal
import pytest

from project_metrics import calculate_evm, calculate_milestone_progress


def test_evm_case_1_over_budget_behind_schedule():
    res = calculate_evm(
        bac=Decimal("300000"),
        planned_progress=Decimal("0.50"),
        actual_progress=Decimal("0.40"),
        actual_cost=Decimal("165000"),
        planned_duration_days=100,
        elapsed_days=50,
    )
    assert res["pv"] == Decimal("150000.00")
    assert res["ev"] == Decimal("120000.00")
    assert res["cpi"] == Decimal("0.727")
    assert res["spi"] == Decimal("0.800")
    assert res["eac"] == Decimal("412500.00")
    assert res["eac_optimistic"] == Decimal("345000.00")
    assert res["cv"] == Decimal("-45000.00")
    assert res["sv"] == Decimal("-30000.00")
    assert res["vac"] == Decimal("-112500.00")
    assert res["forecast_status"] == "Available"
    assert res["forecast_duration_days"] == Decimal("125.00")


def test_evm_case_2_on_budget_ahead_of_schedule():
    res = calculate_evm(
        bac=Decimal("300000"),
        planned_progress=Decimal("0.50"),
        actual_progress=Decimal("0.55"),
        actual_cost=Decimal("165000"),
        planned_duration_days=100,
        elapsed_days=50,
    )
    assert res["ev"] == Decimal("165000.00")
    assert res["cpi"] == Decimal("1.000")
    assert res["spi"] == Decimal("1.100")


def test_evm_missing_and_division_by_zero():
    res = calculate_evm(
        bac=Decimal("300000"),
        planned_progress=Decimal("0"),
        actual_progress=Decimal("0"),
        actual_cost=None,
        planned_duration_days=100,
        elapsed_days=5,
    )
    assert res["pv"] == Decimal("0.00")
    assert res["ev"] == Decimal("0.00")
    assert res["ac"] is None
    assert res["cpi"] is None
    assert res["spi"] is None
    assert res["eac"] is None
    assert res["forecast_status"] == "Too early to forecast"


def test_forecast_too_early_under_10_percent_elapsed():
    res = calculate_evm(
        bac=Decimal("100000"),
        planned_progress=Decimal("0.10"),
        actual_progress=Decimal("0.05"),
        actual_cost=Decimal("5000"),
        planned_duration_days=100,
        elapsed_days=9,
    )
    assert res["spi"] == Decimal("0.500")
    assert res["forecast_status"] == "Too early to forecast"
    assert res["forecast_duration_days"] is None


def test_milestone_progress_empty_returns_none():
    res = calculate_milestone_progress([], as_of=date(2026, 6, 1))
    assert res == {"planned_progress": None, "actual_progress": None}


def test_milestone_progress_weighted_and_zero_duration():
    milestones = [
        {
            "weight": Decimal("2"),
            "planned_start": date(2026, 1, 1),
            "planned_end": date(2026, 1, 11),
            "completion_pct": Decimal("100"),
            "status": "Completed",
            "actual_completion_date": date(2026, 1, 10),
        },
        {
            "weight": Decimal("2"),
            "planned_start": date(2026, 1, 11),
            "planned_end": date(2026, 1, 11),
            "completion_pct": Decimal("50"),
            "status": "In Progress",
            "actual_completion_date": None,
        },
    ]
    res = calculate_milestone_progress(milestones, as_of=date(2026, 1, 11))
    assert res["planned_progress"] == Decimal("1")
    assert res["actual_progress"] == Decimal("0.75")


def test_milestone_validation_rules():
    with pytest.raises(ValueError, match="Completed"):
        calculate_milestone_progress(
            [{
                "weight": 1,
                "planned_start": date(2026, 1, 1),
                "planned_end": date(2026, 1, 10),
                "completion_pct": 80,
                "status": "Completed",
                "actual_completion_date": date(2026, 1, 9),
            }],
            as_of=date(2026, 1, 5),
        )
