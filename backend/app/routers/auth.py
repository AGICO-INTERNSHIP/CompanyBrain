from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth import AuthenticatedUser, get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


class AuthenticatedUserResponse(BaseModel):
    id: str
    email: str | None


@router.get("/me", response_model=AuthenticatedUserResponse)
async def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthenticatedUserResponse:
    return AuthenticatedUserResponse(id=str(user.id), email=user.email)
