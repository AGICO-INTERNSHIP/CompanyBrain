from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

ZERO = Decimal("0")


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def calculate_leave_balance(
    category: str,
    balance_rows: list[dict[str, Any]],
    leave_requests: list[dict[str, Any]],
    as_of: date,
) -> dict[str, Any]:
    matching = [
        row
        for row in balance_rows
        if row.get("leave_category") == category and _effective(row, as_of)
    ]
    if not matching:
        return {
            "status": "missing_data",
            "category": category,
            "actual_available_days": None,
            "pending_days": 0,
            "projected_available_days": None,
            "uncertainty": "No effective leave entitlement was found.",
        }

    row = matching[-1]
    entitlement = _decimal(row.get("entitlement_days"))
    carry_forward = _decimal(row.get("carry_forward_days"))
    used = _decimal(row.get("used_days"))
    encashed = _decimal(row.get("encashed_days"))
    if None in (entitlement, carry_forward, used, encashed):
        return {
            "status": "missing_data",
            "category": category,
            "actual_available_days": None,
            "pending_days": 0,
            "projected_available_days": None,
            "uncertainty": "The leave entitlement or usage value is invalid or incomplete.",
        }

    pending = sum(
        (
            value
            for request in leave_requests
            if request.get("leave_category") == category
            and request.get("status") == "pending"
            and (value := _decimal(request.get("requested_days"))) is not None
        ),
        ZERO,
    )
    pending_request_count = sum(
        1
        for request in leave_requests
        if request.get("leave_category") == category and request.get("status") == "pending"
    )
    actual = max(ZERO, entitlement + carry_forward - used - encashed)
    projected = max(ZERO, actual - pending)
    return {
        "status": "calculated",
        "category": category,
        "entitlement_days": str(entitlement),
        "carry_forward_days": str(carry_forward),
        "approved_used_days": str(used),
        "encashed_days": str(encashed),
        "actual_available_days": str(actual),
        "pending_days": str(pending),
        "pending_request_count": pending_request_count,
        "projected_available_days": str(projected),
        "basis": "entitlement + carry-forward - approved used - encashed",
    }


def summarize_pending_leave(
    category: str,
    leave_requests: list[dict[str, Any]],
) -> dict[str, Any]:
    pending_requests = [
        request
        for request in leave_requests
        if request.get("leave_category") == category and request.get("status") == "pending"
    ]
    pending_days = sum(
        (
            value
            for request in pending_requests
            if (value := _decimal(request.get("requested_days"))) is not None
        ),
        ZERO,
    )
    return {
        "status": "calculated",
        "calculation_type": "pending_leave",
        "category": category,
        "pending_request_count": len(pending_requests),
        "pending_days": str(pending_days),
    }


def calculate_leave_encashment(
    category: str,
    balance: dict[str, Any],
    policy_rule: dict[str, Any] | None,
    basic_salary: Decimal | None,
) -> dict[str, Any]:
    if balance.get("status") != "calculated":
        return {
            "status": "insufficient_policy",
            "uncertainty": (
                "Leave encashment cannot be calculated until the employee balance is complete."
            ),
        }
    if policy_rule is None:
        return {
            "status": "insufficient_policy",
            "uncertainty": "No approved effective policy rule was found for leave encashment.",
        }

    value = policy_rule.get("rule_value")
    if not isinstance(value, dict):
        return {"status": "insufficient_policy", "uncertainty": "The encashment policy is invalid."}
    eligible = value.get("eligible_categories")
    if not isinstance(eligible, list) or category not in eligible:
        return {
            "status": "insufficient_policy",
            "uncertainty": (
                "The approved policy does not establish eligibility for this leave category."
            ),
        }

    minimum_service_months = value.get("minimum_service_months")
    encashment_limit = _decimal(value.get("maximum_encashable_days"))
    salary_divisor = _decimal(value.get("monthly_salary_divisor"))
    if encashment_limit is None or salary_divisor is None or salary_divisor <= ZERO:
        return {
            "status": "insufficient_policy",
            "uncertainty": "The encashment policy is incomplete.",
        }
    if basic_salary is None:
        return {"status": "missing_data", "uncertainty": "A basic salary component is required."}

    available = _decimal(balance.get("actual_available_days"))
    if available is None:
        return {"status": "missing_data", "uncertainty": "The available balance is missing."}
    eligible_days = min(available, encashment_limit)
    amount = (basic_salary / salary_divisor * eligible_days).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return {
        "status": "calculated",
        "advisory": True,
        "leave_category": category,
        "eligible_days": str(eligible_days),
        "amount": str(amount),
        "currency_basis": "basic_salary / monthly_salary_divisor",
        "minimum_service_months": minimum_service_months,
        "policy_rule_id": policy_rule.get("id"),
    }


def calculate_probation(joining_date: date, end_date: date | None, as_of: date) -> dict[str, Any]:
    if end_date is None:
        return {"status": "missing_data", "uncertainty": "No probation end date was found."}
    return {
        "status": "calculated",
        "service_months": max(
            0, (as_of.year - joining_date.year) * 12 + as_of.month - joining_date.month
        ),
        "probation_completed": as_of >= end_date,
        "probation_end_date": end_date.isoformat(),
        "advisory": True,
    }


def attendance_late_count(rows: list[dict[str, Any]], start: date, end: date) -> dict[str, Any]:
    count = 0
    for row in rows:
        raw = row.get("attendance_date")
        if not isinstance(raw, str):
            continue
        try:
            attendance_date = date.fromisoformat(raw)
        except ValueError:
            continue
        if start <= attendance_date <= end and row.get("status") == "late":
            count += 1
    return {
        "status": "calculated",
        "late_arrival_count": count,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
    }


def evaluate_salary_advance(
    profile: dict[str, Any],
    advances: list[dict[str, Any]],
    basic_salary: Decimal | None,
    policy_rule: dict[str, Any] | None,
    joining_date: date,
    as_of: date,
) -> dict[str, Any]:
    if policy_rule is None:
        return {
            "status": "insufficient_policy",
            "uncertainty": "No approved effective salary-advance policy was found.",
        }
    value = policy_rule.get("rule_value")
    if not isinstance(value, dict):
        return {
            "status": "insufficient_policy",
            "uncertainty": "The salary-advance policy is invalid.",
        }
    minimum_months = value.get("minimum_service_months")
    maximum_multiplier = _decimal(value.get("maximum_basic_salary_multiplier"))
    if not isinstance(minimum_months, int) or maximum_multiplier is None:
        return {
            "status": "insufficient_policy",
            "uncertainty": "The salary-advance policy is incomplete.",
        }

    service_months = max(
        0, (as_of.year - joining_date.year) * 12 + as_of.month - joining_date.month
    )
    open_advances = [row for row in advances if row.get("status") in ("requested", "approved")]
    eligible = service_months >= minimum_months and basic_salary is not None and not open_advances
    maximum_amount = (
        (basic_salary * maximum_multiplier).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if basic_salary is not None
        else None
    )
    return {
        "status": "calculated",
        "advisory": True,
        "eligible": eligible,
        "service_months": service_months,
        "minimum_service_months": minimum_months,
        "maximum_amount": str(maximum_amount) if maximum_amount is not None else None,
        "open_advance_count": len(open_advances),
        "policy_rule_id": policy_rule.get("id"),
        "disclaimer": "Advisory calculation only; not an approval or commitment.",
    }


def _effective(row: dict[str, Any], as_of: date) -> bool:
    raw_from = row.get("effective_from")
    raw_to = row.get("effective_to")
    try:
        effective_from = date.fromisoformat(raw_from) if isinstance(raw_from, str) else date.min
        effective_to = date.fromisoformat(raw_to) if isinstance(raw_to, str) else date.max
    except ValueError:
        return False
    return effective_from <= as_of <= effective_to
