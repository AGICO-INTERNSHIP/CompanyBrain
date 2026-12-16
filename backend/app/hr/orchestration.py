import re
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.auth import AuthenticatedUser
from app.config import Settings
from app.hr.calculations import (
    attendance_late_count,
    calculate_leave_balance,
    calculate_leave_encashment,
    calculate_probation,
    evaluate_salary_advance,
    summarize_pending_leave,
)
from app.hr.employee_context import _get_rows, load_employee_context

POLICY_ONLY_PATTERNS = (
    re.compile(r"\b(company|organization|policy|handbook|generally|does the company)\b", re.I),
)
PERSONAL_PATTERNS = (
    re.compile(r"\b(my|i|i'm|mine|am i|remaining|have i|eligible|pending)\b", re.I),
)
HR_TOPIC_PATTERN = re.compile(
    r"\b(leave|leaves|time off|sick|casual|annual|vacation|salary|pay|compensation|"
    r"advance|probation|joining|service length|attendance|late arrival|lateness|"
    r"punctual|encash(?:ment)?)\b",
    re.I,
)
LEAVE_CATEGORIES = {
    "annual": ("annual", "vacation"),
    "sick": ("sick", "medical"),
    "casual": ("casual",),
}


def classify_hr_intent(question: str) -> str:
    personal = bool(HR_TOPIC_PATTERN.search(question)) and any(
        pattern.search(question) for pattern in PERSONAL_PATTERNS
    )
    policy = any(pattern.search(question) for pattern in POLICY_ONLY_PATTERNS)
    if personal and policy:
        return "combined"
    if personal:
        return "employee"
    if policy:
        return "policy"
    return "policy"


async def orchestrate_hr_context(
    organization_id: UUID,
    question: str,
    user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any]:
    intent = classify_hr_intent(question)
    if intent == "policy":
        return {"intent": intent, "profile": None, "calculations": [], "policy_rules": []}

    profile = await load_employee_context(organization_id, user, settings)
    if profile is None:
        return {
            "intent": intent,
            "profile": None,
            "calculations": [],
            "policy_rules": [],
            "uncertainty": "No active employee profile is linked to this account.",
        }

    today = date.today()
    calculations: list[dict[str, Any]] = []
    lower = question.casefold()

    selected_categories = [
        category
        for category, terms in LEAVE_CATEGORIES.items()
        if any(term in lower for term in terms)
    ]
    if not selected_categories and re.search(r"\b(leaves?|time off)\b", lower):
        selected_categories = list(LEAVE_CATEGORIES)

    for category in selected_categories:
        if "leave" in lower or "time off" in lower or category in lower:
            leave_requests = profile.get("leave_requests", [])
            calculations.extend(
                [
                    calculate_leave_balance(
                        category,
                        profile.get("leave_balances", []),
                        leave_requests,
                        today,
                    ),
                    summarize_pending_leave(category, leave_requests),
                ]
            )

    if any(word in lower for word in ("encash", "encashment")):
        category = selected_categories[0] if selected_categories else "annual"
        balance = next((item for item in calculations if item.get("category") == category), None)
        if balance is None:
            balance = calculate_leave_balance(
                category,
                profile.get("leave_balances", []),
                profile.get("leave_requests", []),
                today,
            )
        policy = await _approved_rule(organization_id, user, settings, "leave_encashment", today)
        basic_salary = _basic_salary(profile)
        calculations.append(calculate_leave_encashment(category, balance, policy, basic_salary))

    if any(
        word in lower for word in ("probation", "joining", "service length", "length of service")
    ):
        try:
            joining = date.fromisoformat(profile["joining_date"])
            probation_raw = profile.get("probation_end_date")
            probation = (
                date.fromisoformat(probation_raw) if isinstance(probation_raw, str) else None
            )
        except (KeyError, ValueError, TypeError):
            calculations.append(
                {"status": "missing_data", "uncertainty": "Employment dates are incomplete."}
            )
        else:
            calculations.append(calculate_probation(joining, probation, today))

    if any(word in lower for word in ("late arrival", "lateness", "attendance", "punctual")):
        start = date(today.year, today.month, 1)
        calculations.append(
            attendance_late_count(profile.get("recent_attendance", []), start, today)
        )

    if any(word in lower for word in ("salary advance", "advance eligibility", "salary loan")):
        try:
            joining = date.fromisoformat(profile["joining_date"])
        except (KeyError, ValueError, TypeError):
            calculations.append(
                {"status": "missing_data", "uncertainty": "Joining date is missing."}
            )
        else:
            policy = await _approved_rule(organization_id, user, settings, "salary_advance", today)
            calculations.append(
                evaluate_salary_advance(
                    profile,
                    profile.get("salary_advances", []),
                    _basic_salary(profile),
                    policy,
                    joining,
                    today,
                )
            )

    projected_profile = _project_profile(profile, lower)
    return {
        "intent": intent,
        "profile": projected_profile,
        "calculations": calculations,
        "policy_rules": [],
    }


async def _approved_rule(
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
    rule_key: str,
    as_of: date,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "id,rule_key,rule_value,effective_from,effective_to,status,"
            "source_document_id,source_version_id,source_chunk_id,source_excerpt"
        ),
        "organization_id": f"eq.{organization_id}",
        "rule_key": f"eq.{rule_key}",
        "status": "eq.approved",
        "effective_from": f"lte.{as_of.isoformat()}",
        "order": "effective_from.desc",
        "limit": "1",
    }
    rows = await _get_rows("hr_policy_rules", organization_id, user, settings, params)
    if not rows:
        return None
    row = rows[0]
    effective_to = row.get("effective_to")
    if effective_to:
        try:
            if date.fromisoformat(effective_to) < as_of:
                return None
        except ValueError:
            return None
    return row


def _project_profile(profile: dict[str, Any], question_lower: str) -> dict[str, Any]:
    projected: dict[str, Any] = {
        key: profile.get(key)
        for key in (
            "employee_number",
            "employment_category",
            "employment_status",
            "joining_date",
            "probation_end_date",
            "department_id",
            "designation",
        )
    }
    if any(word in question_lower for word in ("leave", "encash", "annual", "sick", "casual")):
        projected["leave_balances"] = profile.get("leave_balances", [])[:20]
        projected["leave_requests"] = profile.get("leave_requests", [])[:50]
    if any(
        word in question_lower for word in ("attendance", "late arrival", "lateness", "punctual")
    ):
        projected["recent_attendance"] = profile.get("recent_attendance", [])[:31]
    if any(
        word in question_lower
        for word in ("salary", "advance", "basic pay", "compensation", "encash")
    ):
        projected["salary_components"] = profile.get("salary_components", [])[:50]
        projected["salary_advances"] = profile.get("salary_advances", [])[:20]
    return projected


def _basic_salary(profile: dict[str, Any]) -> Decimal | None:
    for row in profile.get("salary_components", []):
        if row.get("component_code") == "basic":
            try:
                return Decimal(str(row["amount"]))
            except (KeyError, TypeError, ArithmeticError):
                return None
    return None
