"""Centralized configuration for Workforce & Project Portfolio Management."""
from decimal import Decimal

CURRENCY_SYMBOL = "₹"
LOCALE = "en-IN"

MANAGEMENT_ROLES = frozenset({"admin", "management"})

CPI_WARN_THRESHOLD = Decimal("0.95")
SPI_WARN_THRESHOLD = Decimal("0.95")
BUDGET_APPROACHING_THRESHOLD = Decimal("85")
MIN_FORECAST_ELAPSED_RATIO = Decimal("0.10")

DEADLINE_WINDOWS_DAYS = (7, 15, 30)
UNRESOLVED_RISK_STATUSES = frozenset({"Open", "Accepted"})
HIGH_EXPOSURE_RISK_SEVERITIES = frozenset({"High", "Critical"})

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
