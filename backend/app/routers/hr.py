from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import AuthenticatedUser, get_current_user, supabase_request
from app.config import Settings, get_settings
from app.hr.employee_context import load_employee_context

router = APIRouter(prefix="/organizations", tags=["employee-hr"])


class EmployeeProfileCreate(BaseModel):
    user_id: UUID
    employee_number: str = Field(min_length=1, max_length=64)
    employment_category: str
    employment_status: str
    joining_date: str
    probation_end_date: str | None = None
    department_id: UUID | None = None
    designation: str | None = Field(default=None, max_length=160)
    is_active: bool = True
    extra: dict[str, Any] = Field(default_factory=dict)


class LeaveBalanceCreate(BaseModel):
    employee_profile_id: UUID
    leave_category: str
    entitlement_days: float = Field(ge=0)
    carry_forward_days: float = Field(default=0, ge=0)
    used_days: float = Field(default=0, ge=0)
    encashed_days: float = Field(default=0, ge=0)
    effective_from: str
    effective_to: str | None = None


class LeaveRequestCreate(BaseModel):
    employee_profile_id: UUID
    leave_category: str
    start_date: str
    end_date: str
    requested_days: float = Field(gt=0)


class AttendanceCreate(BaseModel):
    employee_profile_id: UUID
    attendance_date: str
    status: str
    late_minutes: int | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=1000)


class SalaryComponentCreate(BaseModel):
    employee_profile_id: UUID
    component_code: str
    amount: float = Field(ge=0)
    currency_code: str
    effective_from: str
    effective_to: str | None = None


class SalaryAdvanceCreate(BaseModel):
    employee_profile_id: UUID
    requested_amount: float = Field(ge=0)


class HrPolicyRuleCreate(BaseModel):
    rule_key: str
    rule_value: dict[str, Any]
    effective_from: str
    effective_to: str | None = None
    source_document_id: UUID | None = None
    source_version_id: UUID | None = None
    source_chunk_id: UUID | None = None
    source_excerpt: str | None = Field(default=None, max_length=1000)


async def _require_permission(
    organization_id: UUID,
    permission: str,
    user: AuthenticatedUser,
    settings: Settings,
) -> None:
    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/has_org_permission",
        user.access_token,
        settings,
        json_body={
            "p_organization_id": str(organization_id),
            "p_permission_key": permission,
        },
    )
    if response.status_code in (401, 403):
        raise HTTPException(status_code=403, detail="The required HR permission is not granted.")
    if response.status_code != 200:
        raise HTTPException(status_code=503, detail="HR permissions are unavailable.")
    try:
        allowed = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502, detail="HR permissions returned an invalid response."
        ) from exc
    if allowed is not True:
        raise HTTPException(status_code=403, detail="The required HR permission is not granted.")


async def _insert(
    table: str,
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
    payload: dict[str, Any],
) -> list[dict[str, Any]]:
    response = await supabase_request(
        "POST",
        f"/rest/v1/{table}",
        user.access_token,
        settings,
        json_body={**payload, "organization_id": str(organization_id)},
        extra_headers={"Prefer": "return=representation"},
    )
    if response.status_code in (401, 403):
        raise HTTPException(status_code=403, detail="The HR record change was not permitted.")
    if response.status_code >= 500:
        raise HTTPException(status_code=503, detail="HR records are unavailable.")
    if response.status_code not in (200, 201):
        try:
            detail = response.json().get("message")
        except (ValueError, AttributeError):
            detail = None
        raise HTTPException(status_code=422, detail=detail or "The HR record was rejected.")
    try:
        value = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502, detail="Supabase returned an invalid HR record."
        ) from exc
    if not isinstance(value, list):
        raise HTTPException(status_code=502, detail="Supabase returned an invalid HR record.")
    return value


@router.get("/{organization_id}/hr/profile")
async def get_own_hr_profile(
    organization_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    profile = await load_employee_context(organization_id, user, settings)
    if profile is None:
        raise HTTPException(
            status_code=404, detail="No active employee profile is linked to this account."
        )
    return profile


@router.post("/{organization_id}/hr/employees")
async def create_employee_profile(
    organization_id: UUID,
    body: EmployeeProfileCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.profile.manage", user, settings)
    if body.employment_category not in {"full_time", "part_time", "contract", "intern"}:
        raise HTTPException(status_code=422, detail="Invalid employment category.")
    if body.employment_status not in {"active", "probation", "on_leave", "suspended", "terminated"}:
        raise HTTPException(status_code=422, detail="Invalid employment status.")
    return await _insert(
        "employee_profiles",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True),
    )


@router.post("/{organization_id}/hr/leave-balances")
async def create_leave_balance(
    organization_id: UUID,
    body: LeaveBalanceCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.records.manage", user, settings)
    if body.leave_category not in {"annual", "sick", "casual"}:
        raise HTTPException(status_code=422, detail="Invalid leave category.")
    return await _insert(
        "employee_leave_balances",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True),
    )


@router.post("/{organization_id}/hr/leave-requests")
async def create_leave_request(
    organization_id: UUID,
    body: LeaveRequestCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.records.manage", user, settings)
    if body.leave_category not in {"annual", "sick", "casual"}:
        raise HTTPException(status_code=422, detail="Invalid leave category.")
    return await _insert(
        "leave_requests",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True) | {"status": "pending"},
    )


@router.post("/{organization_id}/hr/attendance")
async def create_attendance(
    organization_id: UUID,
    body: AttendanceCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.records.manage", user, settings)
    if body.status not in {"present", "absent", "late", "remote", "on_leave", "holiday"}:
        raise HTTPException(status_code=422, detail="Invalid attendance status.")
    return await _insert(
        "attendance_records",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True),
    )


@router.post("/{organization_id}/hr/salary-components")
async def create_salary_component(
    organization_id: UUID,
    body: SalaryComponentCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.records.manage", user, settings)
    if not body.component_code or len(body.component_code) > 64:
        raise HTTPException(status_code=422, detail="Invalid salary component code.")
    if len(body.currency_code) != 3 or not body.currency_code.isupper():
        raise HTTPException(
            status_code=422, detail="Currency code must be a three-letter uppercase code."
        )
    return await _insert(
        "salary_components",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True),
    )


@router.post("/{organization_id}/hr/salary-advances")
async def create_salary_advance(
    organization_id: UUID,
    body: SalaryAdvanceCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.records.manage", user, settings)
    return await _insert(
        "salary_advances",
        organization_id,
        user,
        settings,
        body.model_dump(mode="json", exclude_none=True) | {"status": "requested"},
    )


@router.post("/{organization_id}/hr/policies")
async def create_approved_hr_policy(
    organization_id: UUID,
    body: HrPolicyRuleCreate,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[dict[str, Any]]:
    await _require_permission(organization_id, "hr.policy.manage", user, settings)
    now = datetime.now(UTC).isoformat()
    payload = body.model_dump(mode="json", exclude_none=True)
    payload.update(
        {
            "status": "approved",
            "approved_by": str(user.id),
            "approved_at": now,
        }
    )
    return await _insert("hr_policy_rules", organization_id, user, settings, payload)
