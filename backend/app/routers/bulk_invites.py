import csv
import io
import logging
import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, SecretStr

from app.auth import AuthenticatedUser, get_current_user, supabase_request
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/organizations", tags=["organization onboarding"])

MAX_CSV_BYTES = 256_000
MAX_INVITES_PER_BATCH = 100
MAX_NAME_LENGTH = 120
EMAIL_PATTERN = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


@dataclass(frozen=True)
class InviteCandidate:
    row: int
    email: str
    display_name: str | None
    department_name: str | None
    error: str | None = None


class InviteRowResult(BaseModel):
    row: int
    email: str
    status: Literal["invited", "failed"]
    message: str


class BulkInviteResult(BaseModel):
    invited: int
    failed: int
    results: list[InviteRowResult]


class InviteServiceError(Exception):
    pass


def parse_invite_csv(csv_text: str) -> list[InviteCandidate]:
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="CSV file exceeds the 256 KB limit.")

    reader = csv.reader(io.StringIO(csv_text))
    try:
        headers = next(reader, None)
        if headers is None:
            raise HTTPException(status_code=422, detail="CSV file is empty.")
        normalized_headers = [header.strip().lower() for header in headers]
        if (
            len(normalized_headers) != len(set(normalized_headers))
            or "email" not in normalized_headers
            or set(normalized_headers) - {"email", "name", "department"}
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "CSV must have unique `email` and optional `name` and "
                    "`department` columns."
                ),
            )

        email_index = normalized_headers.index("email")
        name_index = normalized_headers.index("name") if "name" in normalized_headers else None
        department_index = (
            normalized_headers.index("department") if "department" in normalized_headers else None
        )
        candidates: list[InviteCandidate] = []
        seen_emails: set[str] = set()

        for values in reader:
            row_number = reader.line_num
            if not any(value.strip() for value in values):
                continue
            if len(candidates) >= MAX_INVITES_PER_BATCH:
                raise HTTPException(
                    status_code=413,
                    detail=f"A batch may contain at most {MAX_INVITES_PER_BATCH} non-empty rows.",
                )

            email = values[email_index].strip().lower() if email_index < len(values) else ""
            display_name = (
                values[name_index].strip() or None
                if name_index is not None and name_index < len(values)
                else None
            )
            department_name = (
                values[department_index].strip() or None
                if department_index is not None and department_index < len(values)
                else None
            )
            error = None
            if len(values) != len(normalized_headers):
                error = "CSV row does not match the header columns."
            elif not email or len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
                error = "Enter a valid email address."
            elif display_name is not None and len(display_name) > MAX_NAME_LENGTH:
                error = f"Name must be {MAX_NAME_LENGTH} characters or fewer."
            elif department_name is not None and len(department_name) > MAX_NAME_LENGTH:
                error = f"Department must be {MAX_NAME_LENGTH} characters or fewer."
            elif email in seen_emails:
                error = "Email appears more than once in this CSV."

            if email:
                seen_emails.add(email)
            candidates.append(
                InviteCandidate(row_number, email, display_name, department_name, error)
            )

    except csv.Error as exc:
        raise HTTPException(status_code=422, detail="CSV file could not be parsed.") from exc

    if not candidates:
        raise HTTPException(status_code=422, detail="CSV has no invite rows.")
    return candidates


async def require_users_manage(
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> None:
    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/has_org_permission",
        user.access_token,
        settings,
        {
            "p_organization_id": str(organization_id),
            "p_permission_key": "users.manage",
        },
    )
    if response.status_code in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid or expired access token")
    if response.status_code >= 500:
        logger.error("Supabase users.manage authorization returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Authorization service is unavailable")
    if response.status_code != 200:
        logger.error("Supabase users.manage authorization returned status %s", response.status_code)
        raise HTTPException(
            status_code=503,
            detail="Authorization migrations have not been applied",
        )
    try:
        allowed = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="Authorization service returned an invalid response",
        ) from exc
    if not isinstance(allowed, bool):
        raise HTTPException(
            status_code=502,
            detail="Authorization service returned an invalid response",
        )
    if not allowed:
        raise HTTPException(status_code=403, detail="users.manage permission is required")


async def admin_request(
    method: str,
    path: str,
    settings: Settings,
    service_key: SecretStr,
    json_body: Any = None,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response:
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise HTTPException(status_code=503, detail="Supabase is not configured")
    url = f"{settings.supabase_url.rstrip('/')}{path}"
    headers = {
        "apikey": settings.supabase_publishable_key,
        "Authorization": f"Bearer {service_key.get_secret_value()}",
    }
    if extra_headers:
        headers.update(extra_headers)
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            return await client.request(method, url, headers=headers, json=json_body)
    except httpx.RequestError as exc:
        logger.warning("Supabase invitation request failed: %s", type(exc).__name__)
        raise InviteServiceError from exc


def get_invited_user_id(response: httpx.Response) -> UUID:
    try:
        payload = response.json()
        return UUID(payload["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise InviteServiceError from exc


async def find_employee_role_id(
    organization_id: UUID,
    settings: Settings,
    service_key: SecretStr,
) -> UUID:
    query = urlencode({
        "organization_id": f"eq.{organization_id}",
        "role_key": "eq.employee",
        "select": "id",
    })
    try:
        response = await admin_request(
            "GET",
            f"/rest/v1/roles?{query}",
            settings,
            service_key,
        )
    except InviteServiceError as exc:
        raise HTTPException(
            status_code=503,
            detail="Organization roles could not be loaded.",
        ) from exc
    if response.status_code != 200:
        logger.error("Supabase employee-role lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Organization roles could not be loaded.")
    try:
        rows = response.json()
        if not isinstance(rows, list) or len(rows) != 1:
            raise ValueError
        return UUID(rows[0]["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Supabase returned invalid employee-role information.",
        ) from exc


async def find_department_ids(
    organization_id: UUID,
    settings: Settings,
    service_key: SecretStr,
) -> dict[str, UUID]:
    query = urlencode({
        "organization_id": f"eq.{organization_id}",
        "is_active": "eq.true",
        "select": "id,name",
    })
    try:
        response = await admin_request(
            "GET",
            f"/rest/v1/departments?{query}",
            settings,
            service_key,
        )
    except InviteServiceError as exc:
        raise HTTPException(
            status_code=503,
            detail="Organization departments could not be loaded.",
        ) from exc
    if response.status_code != 200:
        logger.error("Supabase department lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Organization departments could not be loaded.")
    try:
        rows = response.json()
        if not isinstance(rows, list):
            raise ValueError
        department_ids: dict[str, UUID] = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row["name"], str):
                raise ValueError
            department_ids[row["name"]] = UUID(row["id"])
        return department_ids
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Supabase returned invalid department information.",
        ) from exc


async def provision_invitee(
    candidate: InviteCandidate,
    organization_id: UUID,
    employee_role_id: UUID,
    department_id: UUID | None,
    actor_id: UUID,
    settings: Settings,
    service_key: SecretStr,
) -> InviteRowResult:
    try:
        invite_response = await admin_request(
            "POST",
            "/auth/v1/invite",
            settings,
            service_key,
            {
                "email": candidate.email,
                "data": {"display_name": candidate.display_name} if candidate.display_name else {},
            },
        )
    except InviteServiceError:
        logger.warning("Supabase could not confirm invitation for row %s", candidate.row)
        return InviteRowResult(
            row=candidate.row,
            email=candidate.email,
            status="failed",
            message="Invitation could not be confirmed; check Supabase Auth before retrying.",
        )

    if invite_response.status_code not in (200, 201):
        logger.warning(
            "Supabase rejected invitation for row %s with status %s",
            candidate.row,
            invite_response.status_code,
        )
        return InviteRowResult(
            row=candidate.row,
            email=candidate.email,
            status="failed",
            message=(
                f"Supabase could not send the invitation (HTTP {invite_response.status_code}). "
                "The address may already be registered."
            ),
        )
    try:
        invited_user_id = get_invited_user_id(invite_response)
    except InviteServiceError:
        logger.error("Supabase invitation response had no valid user ID for row %s", candidate.row)
        return InviteRowResult(
            row=candidate.row,
            email=candidate.email,
            status="failed",
            message="Invitation response was invalid; check Supabase Auth before retrying.",
        )

    membership_response: httpx.Response | None = None
    try:
        membership_response = await admin_request(
            "POST",
            "/rest/v1/organization_memberships?select=id",
            settings,
            service_key,
            {
                "organization_id": str(organization_id),
                "user_id": str(invited_user_id),
                "status": "active",
                "created_by": str(actor_id),
            },
            {"Prefer": "return=representation"},
        )
        if membership_response.status_code not in (200, 201, 204):
            raise InviteServiceError
        membership_rows = membership_response.json()
        if (
            not isinstance(membership_rows, list)
            or len(membership_rows) != 1
            or not isinstance(membership_rows[0], dict)
        ):
            raise InviteServiceError
        membership_id = UUID(membership_rows[0]["id"])

        assignment_response = await admin_request(
            "POST",
            "/rest/v1/membership_roles",
            settings,
            service_key,
            {
                "organization_id": str(organization_id),
                "membership_id": str(membership_id),
                "role_id": str(employee_role_id),
                "assigned_by": str(actor_id),
            },
        )
        if assignment_response.status_code not in (200, 201, 204):
            raise InviteServiceError
        if department_id is not None:
            department_response = await admin_request(
                "POST",
                "/rest/v1/department_members",
                settings,
                service_key,
                {
                    "organization_id": str(organization_id),
                    "department_id": str(department_id),
                    "membership_id": str(membership_id),
                },
            )
            if department_response.status_code not in (200, 201, 204):
                raise InviteServiceError
    except (InviteServiceError, ValueError, KeyError, TypeError):
        logger.error(
            "Invitation was sent but membership provisioning failed for row %s",
            candidate.row,
        )
        return InviteRowResult(
            row=candidate.row,
            email=candidate.email,
            status="failed",
            message=(
                "Invitation was sent, but organization setup failed. "
                "Review this user in Supabase before retrying."
            ),
        )

    return InviteRowResult(
        row=candidate.row,
        email=candidate.email,
        status="invited",
        message="Invitation sent; employee membership and role assigned.",
    )


@router.post(
    "/{organization_id}/members/bulk-invites",
    response_model=BulkInviteResult,
)
async def bulk_invite_members(
    organization_id: UUID,
    csv_text: Annotated[str, Body(media_type="text/csv")],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> BulkInviteResult:
    await require_users_manage(organization_id, user, settings)
    candidates = parse_invite_csv(csv_text)
    if settings.supabase_service_role_key is None:
        raise HTTPException(
            status_code=503,
            detail="Server-side Supabase invitation credentials are not configured.",
        )
    service_key = settings.supabase_service_role_key
    employee_role_id = await find_employee_role_id(organization_id, settings, service_key)
    department_ids: dict[str, UUID] = {}
    if any(candidate.department_name for candidate in candidates):
        department_ids = await find_department_ids(organization_id, settings, service_key)

    results: list[InviteRowResult] = []
    for candidate in candidates:
        if candidate.error:
            results.append(InviteRowResult(
                row=candidate.row,
                email=candidate.email,
                status="failed",
                message=candidate.error,
            ))
            continue
        department_id = None
        if candidate.department_name is not None:
            department_id = department_ids.get(candidate.department_name)
            if department_id is None:
                results.append(InviteRowResult(
                    row=candidate.row,
                    email=candidate.email,
                    status="failed",
                    message=(
                        f'Department "{candidate.department_name}" is not active '
                        "in this organization."
                    ),
                ))
                continue
        results.append(await provision_invitee(
            candidate,
            organization_id,
            employee_role_id,
            department_id,
            user.id,
            settings,
            service_key,
        ))

    invited = sum(result.status == "invited" for result in results)
    return BulkInviteResult(
        invited=invited,
        failed=len(results) - invited,
        results=results,
    )
