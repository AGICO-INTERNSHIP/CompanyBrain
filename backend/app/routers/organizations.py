import logging
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.auth import AuthenticatedUser, get_current_user, supabase_request
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/organizations", tags=["authorization"])
PERMISSION_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")


@router.get("/{organization_id}/permissions/{permission_key}")
async def check_permission(
    organization_id: UUID,
    permission_key: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, bool]:
    if not PERMISSION_KEY_PATTERN.fullmatch(permission_key):
        raise HTTPException(status_code=422, detail="Invalid permission key")

    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/has_org_permission",
        user.access_token,
        settings,
        {
            "p_organization_id": str(organization_id),
            "p_permission_key": permission_key,
        },
    )
    if response.status_code in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid or expired access token")
    if response.status_code >= 500:
        logger.error("Supabase authorization RPC returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Authorization service is unavailable")
    if response.status_code != 200:
        logger.error("Supabase authorization RPC returned status %s", response.status_code)
        raise HTTPException(
            status_code=503,
            detail="Authorization migrations have not been applied",
        )

    try:
        allowed = response.json()
    except ValueError as exc:
        logger.error("Supabase authorization RPC returned invalid JSON")
        raise HTTPException(
            status_code=502,
            detail="Authorization service returned an invalid response",
        ) from exc

    if not isinstance(allowed, bool):
        raise HTTPException(
            status_code=502,
            detail="Authorization service returned an invalid response",
        )
    return {"allowed": allowed}
