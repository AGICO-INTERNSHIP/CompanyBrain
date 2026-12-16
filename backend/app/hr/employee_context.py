import logging
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import HTTPException

from app.auth import AuthenticatedUser, supabase_request
from app.config import Settings

logger = logging.getLogger(__name__)


def _payload(response, detail: str) -> list[dict[str, Any]]:
    if response.status_code in (401, 403):
        raise HTTPException(status_code=403, detail="HR information is not permitted.")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="HR information is unavailable.")
    if response.status_code == 404:
        return []
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail=detail)
    try:
        value = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=detail) from exc
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise HTTPException(status_code=502, detail=detail)
    return value


async def _get_rows(
    table: str,
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
    extra: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, str] = {
        "select": "id",
        "organization_id": f"eq.{organization_id}",
    }
    if extra:
        params.update(extra)
    response = await supabase_request(
        "GET",
        f"/rest/v1/{table}?{urlencode(params)}",
        user.access_token,
        settings,
    )
    return _payload(response, f"Supabase returned invalid {table} data.")


async def load_employee_context(
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any] | None:
    profiles = await _get_rows(
        "employee_profiles",
        organization_id,
        user,
        settings,
        {
            "select": (
                "id,employee_number,employment_category,employment_status,joining_date,"
                "probation_end_date,department_id,designation"
            ),
            "user_id": f"eq.{user.id}",
            "is_active": "eq.true",
            "limit": "1",
        },
    )
    if not profiles:
        return None
    profile = profiles[0]
    profile_id = profile.get("id")
    if not isinstance(profile_id, str):
        raise HTTPException(
            status_code=502, detail="Supabase returned an invalid employee profile."
        )

    balances = await _get_rows(
        "employee_leave_balances",
        organization_id,
        user,
        settings,
        {
            "select": (
                "leave_category,entitlement_days,carry_forward_days,used_days,encashed_days,"
                "effective_from,effective_to"
            ),
            "employee_profile_id": f"eq.{profile_id}",
            "limit": "20",
        },
    )
    requests = await _get_rows(
        "leave_requests",
        organization_id,
        user,
        settings,
        {
            "select": "leave_category,status,requested_days",
            "employee_profile_id": f"eq.{profile_id}",
            "limit": "50",
        },
    )
    attendance = await _get_rows(
        "attendance_records",
        organization_id,
        user,
        settings,
        {
            "select": "attendance_date,status",
            "employee_profile_id": f"eq.{profile_id}",
            "order": "attendance_date.desc",
            "limit": "31",
        },
    )
    salary = await _get_rows(
        "salary_components",
        organization_id,
        user,
        settings,
        {
            "select": "component_code,amount,currency_code,effective_from,effective_to",
            "employee_profile_id": f"eq.{profile_id}",
            "limit": "50",
        },
    )
    advances = await _get_rows(
        "salary_advances",
        organization_id,
        user,
        settings,
        {
            "select": "status,requested_amount",
            "employee_profile_id": f"eq.{profile_id}",
            "limit": "20",
        },
    )

    projected_profile = {
        "employee_number": profile.get("employee_number"),
        "employment_category": profile.get("employment_category"),
        "employment_status": profile.get("employment_status"),
        "joining_date": profile.get("joining_date"),
        "probation_end_date": profile.get("probation_end_date"),
        "department_id": profile.get("department_id"),
        "designation": profile.get("designation"),
        "leave_balances": balances,
        "leave_requests": requests,
        "recent_attendance": attendance,
        "salary_components": salary,
        "salary_advances": advances,
    }
    return projected_profile
