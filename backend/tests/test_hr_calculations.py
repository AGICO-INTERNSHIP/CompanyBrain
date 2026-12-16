from datetime import date
from decimal import Decimal

from app.hr.calculations import (
    attendance_late_count,
    calculate_leave_balance,
    calculate_leave_encashment,
    calculate_probation,
    evaluate_salary_advance,
)


def test_leave_balance_separates_pending_and_actual():
    result = calculate_leave_balance(
        "annual",
        [
            {
                "leave_category": "annual",
                "entitlement_days": "20",
                "carry_forward_days": "2",
                "used_days": "7",
                "encashed_days": "1",
                "effective_from": "2026-01-01",
                "effective_to": None,
            }
        ],
        [{"leave_category": "annual", "status": "pending", "requested_days": "3"}],
        date(2026, 12, 16),
    )
    assert result["actual_available_days"] == "14"
    assert result["pending_days"] == "3"
    assert result["pending_request_count"] == 1
    assert result["projected_available_days"] == "11"


def test_leave_encashment_requires_approved_policy():
    balance = {"status": "calculated", "actual_available_days": "14"}
    result = calculate_leave_encashment("annual", balance, None, Decimal("100000"))
    assert result["status"] == "insufficient_policy"


def test_leave_encashment_uses_policy_cap_and_basic_salary():
    balance = {"status": "calculated", "actual_available_days": "14"}
    policy = {
        "id": "rule-1",
        "rule_value": {
            "eligible_categories": ["annual"],
            "maximum_encashable_days": "8",
            "monthly_salary_divisor": "30",
        },
    }
    result = calculate_leave_encashment("annual", balance, policy, Decimal("100000"))
    assert result["eligible_days"] == "8"
    assert result["amount"] == "26666.67"


def test_probation_and_attendance_are_deterministic():
    probation = calculate_probation(date(2026, 1, 1), date(2026, 7, 1), date(2026, 12, 16))
    assert probation["probation_completed"] is True
    attendance = attendance_late_count(
        [
            {"attendance_date": "2026-12-01", "status": "late"},
            {"attendance_date": "2026-12-08", "status": "late"},
            {"attendance_date": "2026-12-09", "status": "present"},
        ],
        date(2026, 12, 1),
        date(2026, 12, 31),
    )
    assert attendance["late_arrival_count"] == 2


def test_salary_advance_is_advisory_and_policy_gated():
    policy = {
        "id": "rule-2",
        "rule_value": {
            "minimum_service_months": 6,
            "maximum_basic_salary_multiplier": "1.0",
        },
    }
    result = evaluate_salary_advance(
        {}, [], Decimal("100000"), policy, date(2026, 1, 1), date(2026, 12, 16)
    )
    assert result["eligible"] is True
    assert result["maximum_amount"] == "100000.00"
    assert result["advisory"] is True
