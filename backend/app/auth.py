import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    email: str | None
    access_token: str


async def supabase_request(
    method: str,
    path: str,
    access_token: str,
    settings: Settings,
    json_body: Any = None,
    timeout: float = 8.0,
    extra_headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise HTTPException(status_code=503, detail="Supabase is not configured")

    url = f"{settings.supabase_url.rstrip('/')}{path}"
    headers = {
        "apikey": settings.supabase_publishable_key,
        "Authorization": f"Bearer {access_token}",
    }
    if extra_headers:
        headers.update(extra_headers)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(method, url, headers=headers, json=json_body)
    except httpx.TimeoutException as exc:
        logger.warning("Supabase request timed out")
        raise HTTPException(status_code=503, detail="Identity service is unavailable") from exc
    except httpx.RequestError as exc:
        logger.warning("Supabase request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Identity service is unavailable") from exc


def _require_success(response: httpx.Response) -> None:
    if response.status_code in (401, 403):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code >= 500:
        logger.error("Supabase service returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Identity service is unavailable")
    if response.status_code != 200:
        logger.error("Supabase service returned unexpected status %s", response.status_code)
        raise HTTPException(status_code=502, detail="Identity service returned an invalid response")


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    response = await supabase_request(
        "GET",
        "/auth/v1/user",
        credentials.credentials,
        settings,
    )
    _require_success(response)

    try:
        payload = response.json()
        user_id = UUID(payload["id"])
        email = payload.get("email")
    except (ValueError, KeyError, TypeError) as exc:
        logger.error("Supabase Auth returned an invalid user response")
        raise HTTPException(
            status_code=502,
            detail="Identity service returned an invalid response",
        ) from exc

    if email is not None and not isinstance(email, str):
        raise HTTPException(status_code=502, detail="Identity service returned an invalid response")

    return AuthenticatedUser(id=user_id, email=email, access_token=credentials.credentials)
