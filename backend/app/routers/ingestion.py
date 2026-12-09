from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.ingestion.service import process_document_version

router = APIRouter(prefix="/organizations", tags=["document-ingestion"])


class ProcessDocumentVersionResponse(BaseModel):
    job_id: UUID
    status: str
    chunk_count: int


@router.post(
    "/{organization_id}/documents/{document_id}/versions/{version_id}/process",
    response_model=ProcessDocumentVersionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def process_version(
    organization_id: UUID,
    document_id: UUID,
    version_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProcessDocumentVersionResponse:
    result = await process_document_version(
        organization_id,
        document_id,
        version_id,
        user,
        settings,
    )
    return ProcessDocumentVersionResponse(**result)
