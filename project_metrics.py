"""Pure Decimal-based milestone progress and Earned Value Management (EVM) calculations."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Mapping

from portfolio_config import (
    BUDGET_APPROACHING_THRESHOLD,
    CPI_WARN_THRESHOLD,
    MIN_FORECAST_ELAPSED_RATIO,
    SPI_WARN_THRESHOLD,
)

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")


def _to_decimal(val) -> Decimal | None:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val))


def _q2(val: Decimal | None) -> Decimal | None:
    if val is None:
        return None
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q3(val: Decimal | None) -> Decimal | None:
    if val is None:
        return None
    return val.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def calculate_milestone_progress(
    milestones: Iterable[Mapping],
    as_of: date,
) -> dict[str, Decimal | None]:
    items = list(milestones)
    if not items:
        return {"planned_progress": None, "actual_progress": None}

    total_weight = ZERO
    weighted_planned = ZERO
    weighted_actual = ZERO

    for m in items:
        weight = _to_decimal(m.get("weight"))
        completion = _to_decimal(m.get("completion_pct"))
        planned_start: date = m["planned_start"]
        planned_end: date = m["planned_end"]
        status = m.get("status")
        actual_completion_date = m.get("actual_completion_date")

        if weight is None or weight <= ZERO:
            raise ValueError("Milestone weight must be greater than zero")
        if completion is None or completion < ZERO or completion > HUNDRED:
            raise ValueError("Milestone completion_pct must be between 0 and 100")
        if planned_end < planned_start:
            raise ValueError("Milestone planned_end must be >= planned_start")
        if status == "Completed" and (completion != HUNDRED or actual_completion_date is None):
            raise ValueError("Completed milestone requires 100% completion and actual_completion_date")
        if status is not None and status != "Completed" and completion >= HUNDRED:
            raise ValueError("Non-completed milestone must have completion_pct < 100")

        if planned_end == planned_start:
            planned_ratio = ONE if as_of >= planned_end else ZERO
        else:
            total_days = Decimal((planned_end - planned_start).days)
            elapsed_days = Decimal((as_of - planned_start).days)
            raw_ratio = elapsed_days / total_days
            planned_ratio = max(ZERO, min(ONE, raw_ratio))

        actual_ratio = completion / HUNDRED

        total_weight += weight
        weighted_planned += weight * planned_ratio
        weighted_actual += weight * actual_ratio

    return {
        "planned_progress": weighted_planned / total_weight,
        "actual_progress": weighted_actual / total_weight,
    }


def calculate_evm(
    bac: Decimal | int | float | None,
    planned_progress: Decimal | None,
    actual_progress: Decimal | None,
    actual_cost: Decimal | int | float | None,
    planned_duration_days: int | None = None,
    elapsed_days: int | None = None,
) -> dict:
    bac_d = _to_decimal(bac)
    ac_d = _to_decimal(actual_cost)
    pp = _to_decimal(planned_progress)
    ap = _to_decimal(actual_progress)

    pv = _q2(bac_d * pp) if (bac_d is not None and pp is not None) else None
    ev = _q2(bac_d * ap) if (bac_d is not None and ap is not None) else None
    cv = _q2(ev - ac_d) if (ev is not None and ac_d is not None) else None
    sv = _q2(ev - pv) if (ev is not None and pv is not None) else None

    cpi = _q3(ev / ac_d) if (ev is not None and ac_d is not None and ac_d > ZERO) else None
    spi = _q3(ev / pv) if (ev is not None and pv is not None and pv > ZERO) else None

    # Use unrounded ratio for EAC when available so BAC / (EV / AC) = BAC * AC / EV
    if bac_d is not None and ev is not None and ac_d is not None and ev > ZERO and ac_d > ZERO:
        raw_cpi = ev / ac_d
        eac = _q2(bac_d / raw_cpi)
    else:
        eac = None

    eac_optimistic = _q2(ac_d + (bac_d - ev)) if (ac_d is not None and bac_d is not None and ev is not None) else None
    vac = _q2(bac_d - eac) if (bac_d is not None and eac is not None) else None

    forecast_duration_days = None
    forecast_status = "Too early to forecast"
    if (
        spi is not None
        and spi > ZERO
        and planned_duration_days is not None
        and planned_duration_days > 0
        and elapsed_days is not None
    ):
        elapsed_ratio = Decimal(elapsed_days) / Decimal(planned_duration_days)
        if elapsed_ratio >= MIN_FORECAST_ELAPSED_RATIO:
            raw_spi = ev / pv
            forecast_duration_days = _q2(Decimal(planned_duration_days) / raw_spi)
            forecast_status = "Available"

    return {
        "bac": _q2(bac_d),
        "pv": pv,
        "ev": ev,
        "ac": _q2(ac_d),
        "cv": cv,
        "sv": sv,
        "cpi": cpi,
        "spi": spi,
        "eac": eac,
        "eac_optimistic": eac_optimistic,
        "vac": vac,
        "forecast_duration_days": forecast_duration_days,
        "forecast_status": forecast_status,
    }


def calculate_budget_metrics(
    bac: Decimal | int | float | None,
    actual_cost: Decimal | int | float | None,
) -> dict:
    bac_d = _q2(_to_decimal(bac))
    ac_d = _q2(_to_decimal(actual_cost))

    if bac_d is not None and ac_d is not None:
        remaining = _q2(bac_d - ac_d)
        is_over = ac_d > bac_d
        over_amt = _q2(ac_d - bac_d) if is_over else None
        utilization_pct = _q2((ac_d / bac_d) * HUNDRED) if bac_d > ZERO else None
    else:
        remaining = None
        is_over = False
        over_amt = None
        utilization_pct = None

    return {
        "bac": bac_d,
        "actual_cost": ac_d,
        "remaining_budget": remaining,
        "budget_utilization_pct": utilization_pct,
        "is_over_budget": is_over,
        "over_budget_amount": over_amt,
    }


def classify_spend_state(
    has_plan: bool,
    cost_tracking_started: bool,
    actual_cost: Decimal | int | float | None,
) -> str:
    """Return one of four distinct spend states."""
    if not has_plan:
        return "Not configured"
    if not cost_tracking_started or actual_cost is None:
        return "Not reported"
    if _to_decimal(actual_cost) == ZERO:
        return "Confirmed zero"
    return "Recorded"


def classify_budget_state(
    bac: Decimal | int | float | None,
    actual_cost: Decimal | int | float | None,
    budget_utilization_pct: Decimal | int | float | None,
    budget_approaching_threshold: Decimal = BUDGET_APPROACHING_THRESHOLD,
) -> str:
    """Return human-readable budget state without conflating missing vs zero."""
    bac_d = _to_decimal(bac)
    ac_d = _to_decimal(actual_cost)
    util_d = _to_decimal(budget_utilization_pct)

    if bac_d is None:
        return "Not configured"
    if ac_d is None:
        return "Not reported"
    if ac_d > bac_d:
        return "Over budget"
    if util_d is not None and util_d >= budget_approaching_threshold:
        return "Approaching budget"
    return "Within budget"


def classify_project_health(
    plan_status: str | None,
    current_end_date: date | None,
    as_of: date,
    milestone_count: int,
    overdue_milestone_count: int,
    bac: Decimal | int | float | None,
    budget_utilization_pct: Decimal | int | float | None,
    cpi: Decimal | int | float | None,
    spi: Decimal | int | float | None,
    eac: Decimal | int | float | None,
    unresolved_high_risk_count: int = 0,
    cpi_warn_threshold: Decimal = CPI_WARN_THRESHOLD,
    spi_warn_threshold: Decimal = SPI_WARN_THRESHOLD,
    budget_approaching_threshold: Decimal = BUDGET_APPROACHING_THRESHOLD,
) -> dict:
    """Classify a project's executive delivery health using centralized rules."""
    if plan_status is None:
        return {"health": "Not planned", "reasons": ["No project plan configured."]}

    if plan_status in ("Completed", "Cancelled", "On Hold"):
        return {"health": plan_status, "reasons": [f"Plan status is {plan_status}."]}

    delayed_reasons: list[str] = []
    if current_end_date is not None and current_end_date < as_of:
        delayed_reasons.append(f"Current deadline ({current_end_date.isoformat()}) has passed.")
    if overdue_milestone_count > 0:
        delayed_reasons.append(f"{overdue_milestone_count} milestone(s) are overdue.")
    if delayed_reasons:
        return {"health": "Delayed", "reasons": delayed_reasons}

    bac_d = _to_decimal(bac)
    util_d = _to_decimal(budget_utilization_pct)
    cpi_d = _to_decimal(cpi)
    spi_d = _to_decimal(spi)
    eac_d = _to_decimal(eac)

    at_risk_reasons: list[str] = []
    if spi_d is not None and spi_d < spi_warn_threshold:
        at_risk_reasons.append(f"Schedule pace index ({_q3(spi_d)}) is below {spi_warn_threshold}.")
    if cpi_d is not None and cpi_d < cpi_warn_threshold:
        at_risk_reasons.append(f"Cost efficiency index ({_q3(cpi_d)}) is below {cpi_warn_threshold}.")
    if util_d is not None and util_d >= budget_approaching_threshold:
        at_risk_reasons.append(
            f"Budget utilization ({_q2(util_d)}%) is at or above {budget_approaching_threshold}%."
        )
    if bac_d is not None and eac_d is not None and eac_d > bac_d:
        at_risk_reasons.append(f"Forecast cost ({_q2(eac_d)}) exceeds budget ({_q2(bac_d)}).")
    if unresolved_high_risk_count > 0:
        at_risk_reasons.append(f"{unresolved_high_risk_count} unresolved high-exposure risk(s).")
    if at_risk_reasons:
        return {"health": "At Risk", "reasons": at_risk_reasons}

    missing_reasons: list[str] = []
    if milestone_count == 0:
        missing_reasons.append("No milestones configured.")
    if bac_d is None:
        missing_reasons.append("Approved budget (BAC) is not configured.")
    if missing_reasons:
        return {"health": "Not enough data", "reasons": missing_reasons}

    return {"health": "On Track", "reasons": ["Budget and milestones are on track with no warning signals."]}


def calculate_utilization(
    total_allocation_pct: Decimal | int | None,
    active_employee_count: int,
) -> dict[str, Decimal | None]:
    """Compute FTE and utilization from SUM(allocation_pct) / (active_employees * 100)."""
    alloc = _to_decimal(total_allocation_pct) or ZERO
    fte = _q2(alloc / HUNDRED)
    if active_employee_count <= 0:
        return {"fte": fte, "utilization_ratio": None, "utilization_pct": None}
    ratio = alloc / (Decimal(active_employee_count) * HUNDRED)
    return {
        "fte": fte,
        "utilization_ratio": _q2(ratio),
        "utilization_pct": _q2(ratio * HUNDRED),
    }
