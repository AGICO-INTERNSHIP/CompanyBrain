import logging
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException

from app.auth import AuthenticatedUser, supabase_request
from app.config import Settings
from app.ingestion.errors import IngestionError

logger = logging.getLogger(__name__)
DOCUMENT_BUCKET = "companybrain-documents"
CHUNK_WRITE_BATCH_SIZE = 32


def _json_payload(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise IngestionError(502, "Supabase returned an invalid response.") from exc


def _check_response(
    response: httpx.Response,
    expected: tuple[int, ...],
    message: str,
) -> None:
    if response.status_code in expected:
        return
    if response.status_code in (401, 403):
        raise HTTPException(status_code=403, detail="Document management permission is required")
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="Document version was not found")
    logger.error("Ingestion dependency returned status %s", response.status_code)
    raise HTTPException(status_code=503, detail=message)


async def _call_rpc(
    name: str,
    body: dict[str, Any],
    user: AuthenticatedUser,
    settings: Settings,
) -> httpx.Response:
    return await supabase_request(
        "POST",
        f"/rest/v1/rpc/{name}",
        user.access_token,
        settings,
        json_body=body,
        timeout=30.0,
    )


async def _assert_document_manager(
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> None:
    response = await _call_rpc(
        "has_org_permission",
        {
            "p_organization_id": str(organization_id),
            "p_permission_key": "documents.manage",
        },
        user,
        settings,
    )
    _check_response(response, (200,), "Document permissions could not be checked.")
    if _json_payload(response) is not True:
        raise HTTPException(status_code=403, detail="Document management permission is required")


async def _get_version(
    organization_id: UUID,
    document_id: UUID,
    version_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any]:
    query = urlencode(
        {
            "id": f"eq.{version_id}",
            "organization_id": f"eq.{organization_id}",
            "document_id": f"eq.{document_id}",
            "select": (
                "id,organization_id,document_id,storage_path,file_name,content_type,byte_size"
            ),
        }
    )
    response = await supabase_request(
        "GET",
        f"/rest/v1/document_versions?{query}",
        user.access_token,
        settings,
    )
    _check_response(response, (200,), "Document metadata could not be loaded.")
    payload = _json_payload(response)
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
        raise HTTPException(status_code=404, detail="Document version was not found")

    version = payload[0]
    required = {
        "id": str(version_id),
        "organization_id": str(organization_id),
        "document_id": str(document_id),
    }
    if any(version.get(key) != value for key, value in required.items()):
        raise IngestionError(502, "Supabase returned inconsistent document metadata.")
    if (
        not isinstance(version.get("storage_path"), str)
        or not isinstance(version.get("file_name"), str)
        or not isinstance(version.get("content_type"), str)
        or not isinstance(version.get("byte_size"), int)
        or not 1 <= version["byte_size"] <= 50 * 1024 * 1024
    ):
        raise IngestionError(502, "Supabase returned invalid document metadata.")

    expected_prefix = f"{organization_id}/{document_id}/{version_id}/"
    if not version["storage_path"].startswith(expected_prefix):
        raise IngestionError(502, "The stored document path is invalid.")
    return version


async def _create_job(
    organization_id: UUID,
    document_id: UUID,
    version_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> UUID:
    response = await supabase_request(
        "POST",
        "/rest/v1/processing_jobs?select=id",
        user.access_token,
        settings,
        json_body={
            "organization_id": str(organization_id),
            "document_id": str(document_id),
            "version_id": str(version_id),
        },
        timeout=15.0,
        extra_headers={"Prefer": "return=representation"},
    )
    if response.status_code == 409:
        raise HTTPException(
            status_code=409,
            detail="This document version is already being indexed.",
        )
    _check_response(response, (200, 201), "A document processing job could not be created.")
    payload = _json_payload(response)
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
        raise IngestionError(502, "Supabase did not return a processing job.")
    try:
        return UUID(payload[0]["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise IngestionError(502, "Supabase returned an invalid processing job.") from exc


async def process_document_version(
    organization_id: UUID,
    document_id: UUID,
    version_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, str | int]:
    await _assert_document_manager(organization_id, user, settings)

    if not settings.google_embedding_external_enabled:
        raise HTTPException(
            status_code=503,
            detail="External Gemini processing is disabled. Enable it only after reviewing "
            "the document data-processing disclosure.",
        )
    if settings.embedding_provider != "google":
        raise HTTPException(
            status_code=503,
            detail="The configured embedding provider is not supported for document indexing.",
        )
    if not settings.google_api_key:
        raise HTTPException(
            status_code=503,
            detail="Google Gemini embedding credentials are not configured.",
        )

    await _get_version(
        organization_id,
        document_id,
        version_id,
        user,
        settings,
    )
    job_id = await _create_job(
        organization_id,
        document_id,
        version_id,
        user,
        settings,
    )
    return {"job_id": str(job_id), "status": "queued", "chunk_count": 0}
