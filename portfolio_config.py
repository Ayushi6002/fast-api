"""Centralized configuration for Workforce & Project Portfolio Management."""
from decimal import Decimal, ROUND_HALF_UP

CURRENCY_SYMBOL = "₹"
LOCALE = "en-IN"


def format_inr(value: Decimal | int | str | None) -> str:
    """Format a numeric amount using Indian digit grouping (e.g. ₹1,00,000.00)."""
    if value is None:
        return "Not configured"
    amt = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if amt < 0 else ""
    whole, frac = f"{abs(amt):.2f}".split(".")
    if len(whole) > 3:
        last3 = whole[-3:]
        rest = whole[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        whole_fmt = ",".join(reversed(groups)) + "," + last3
    else:
        whole_fmt = whole
    return f"{sign}{CURRENCY_SYMBOL}{whole_fmt}.{frac}"

MANAGEMENT_ROLES = frozenset({"admin", "management"})

CPI_WARN_THRESHOLD = Decimal("0.95")
SPI_WARN_THRESHOLD = Decimal("0.95")
BUDGET_APPROACHING_THRESHOLD = Decimal("85")
MIN_FORECAST_ELAPSED_RATIO = Decimal("0.10")

DEADLINE_WINDOWS_DAYS = (7, 15, 30)
UNRESOLVED_RISK_STATUSES = frozenset({"Open"})
CRITICAL_RISK_SEVERITY = "Critical"
HIGH_RISK_SEVERITY = "High"
HIGH_RISK_LIKELIHOOD = "High"

PLAN_STATUSES = ("Not Started", "Active", "On Hold", "Completed", "Cancelled")
PLAN_PRIORITIES = ("Low", "Medium", "High", "Critical")

EXPENSE_CATEGORIES = (
    "Cloud & Infrastructure",
    "Software & Licenses",
    "Hardware",
    "External Services",
    "Travel & Operations",
    "Other",
)

MILESTONE_STATUSES = ("Not Started", "In Progress", "Completed", "Blocked")
RISK_SEVERITIES = ("Low", "Medium", "High", "Critical")
RISK_LIKELIHOODS = ("Low", "Medium", "High")
RISK_STATUSES = ("Open", "Mitigated", "Accepted", "Closed")
