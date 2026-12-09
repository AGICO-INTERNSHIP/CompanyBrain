from __future__ import annotations

import asyncio
import io
from uuid import uuid4

import httpx
import pytest
from docx import Document
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pptx import Presentation
from pypdf import PdfWriter

from app import auth
from app.auth import AuthenticatedUser
from app.config import Settings, get_settings
from app.ingestion import embeddings, service
from app.ingestion.chunking import (
    CHUNK_TOKEN_OVERLAP,
    CHUNK_TOKEN_TARGET,
    chunk_document_sections,
)
from app.ingestion.errors import IngestionError
from app.ingestion.extractors import TextSection, extract_document_text
from app.main import app

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
TEST_USER = AuthenticatedUser(uuid4(), "person@example.com", "user-token")


def _docx_bytes() -> bytes:
    document = Document()
    document.add_heading("Benefits", level=1)
    document.add_paragraph("Annual leave and health coverage.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Policy"
    worksheet.append(["Topic", "Value"])
    worksheet.append(["Leave", "Twenty days"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pptx_bytes() -> bytes:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 5, 1)
    shape.text = "Company policy"
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("name", "mime", "data", "expected"),
    [
        ("policy.txt", "text/plain", b"Keep this policy confidential.", "confidential"),
        ("policy.md", "text/markdown", b"# Policy\n\nKeep it current.", "current"),
        ("policy.csv", "text/csv", b"name,days\nleave,20\n", "leave"),
    ],
)
def test_extracts_supported_text_formats(
    name: str,
    mime: str,
    data: bytes,
    expected: str,
) -> None:
    sections = extract_document_text(data, name, mime)

    assert len(sections) == 1
    assert expected in sections[0].text


@pytest.mark.parametrize(
    ("name", "mime", "data", "expected"),
    [
        ("policy.docx", DOCX_MIME, _docx_bytes(), "Annual leave"),
        ("policy.xlsx", XLSX_MIME, _xlsx_bytes(), "Twenty days"),
        ("policy.pptx", PPTX_MIME, _pptx_bytes(), "Company policy"),
    ],
    ids=["docx", "xlsx", "pptx"],
)
def test_extracts_supported_office_formats(
    name: str,
    mime: str,
    data: bytes,
    expected: str,
) -> None:
    sections = extract_document_text(data, name, mime)

    assert any(expected in section.text for section in sections)


def test_rejects_legacy_office_file_and_content_type_mismatch() -> None:
    with pytest.raises(ValueError, match="Convert legacy Office files"):
        extract_document_text(b"legacy", "policy.doc", "application/msword")

    with pytest.raises(ValueError, match="do not match"):
        extract_document_text(b"content", "policy.pdf", "text/plain")


def test_rejects_empty_or_nonsearchable_documents() -> None:
    with pytest.raises(ValueError, match="empty or exceeds"):
        extract_document_text(b"", "policy.txt", "text/plain")

    with pytest.raises(ValueError, match="No searchable text"):
        extract_document_text(b" \n \t", "policy.txt", "text/plain")

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    pdf_buffer = io.BytesIO()
    writer.write(pdf_buffer)
    with pytest.raises(ValueError, match="No searchable text"):
        extract_document_text(pdf_buffer.getvalue(), "scanned.pdf", "application/pdf")


def test_chunking_uses_target_and_overlap_and_preserves_section_metadata() -> None:
    chunks = chunk_document_sections(
        [TextSection("Company policy and employee benefits. " * 900, {"page": 3})]
    )

    assert len(chunks) > 1
    assert chunks[0].metadata["page"] == 3
    assert chunks[0].metadata["token_start"] == 0
    assert chunks[1].metadata["token_start"] == (
        chunks[0].metadata["token_end"] - CHUNK_TOKEN_OVERLAP
    )
    assert chunks[0].metadata["token_end"] <= CHUNK_TOKEN_TARGET
    assert len(chunks[0].content_hash) == 64


def test_embedding_provider_checks_dimension_and_uses_retrieval_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_data: list[dict[str, object]] = []

    class MockClient:
        async def __aenter__(self) -> MockClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(
            self,
            url: str,
            headers: dict[str, str],
            json: dict[str, object],
        ) -> httpx.Response:
            assert headers["x-goog-api-key"] == "test-key"
            request_data.append(json)
            return httpx.Response(
                200,
                json={"embeddings": [{"values": [0.25] * 768}]},
            )

    monkeypatch.setattr("app.ingestion.embeddings.httpx.AsyncClient", lambda **kwargs: MockClient())
    settings = Settings(
        _env_file=None,
        google_api_key="test-key",
        gemini_embedding_dimensions=768,
    )

    result = asyncio.run(embeddings.embed_document_chunks(["policy content"], settings))

    assert len(result) == 1
    assert len(result[0]) == 768
    assert request_data[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"


def test_embedding_provider_rejects_wrong_dimensions() -> None:
    class MockClient:
        async def __aenter__(self) -> MockClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> httpx.Response:
            return httpx.Response(200, json={"embeddings": [{"values": [0.1]}]})

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("app.ingestion.embeddings.httpx.AsyncClient", lambda **kwargs: MockClient())
    try:
        with pytest.raises(IngestionError, match="invalid vector"):
            asyncio.run(
                embeddings.embed_document_chunks(
                    ["policy content"],
                    Settings(_env_file=None, google_api_key="test-key"),
                )
            )
    finally:
        monkeypatch.undo()


def test_ingestion_endpoint_requires_authentication() -> None:
    with TestClient(app) as client:
        result = client.post(
            f"/api/v1/organizations/{uuid4()}/documents/{uuid4()}/versions/{uuid4()}/process"
        )

    assert result.status_code == 401


def test_ingestion_checks_explicit_external_processing_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_manage_permission(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: object = None,
        timeout: float = 8.0,
        extra_headers: object = None,
    ) -> httpx.Response:
        return httpx.Response(200, json=True)

    monkeypatch.setattr(service, "supabase_request", allow_manage_permission)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        supabase_url="https://project.example.supabase.co",
        supabase_publishable_key="sb_publishable_test",
    )
    app.dependency_overrides[auth.get_current_user] = lambda: TEST_USER
    try:
        with TestClient(app) as client:
            result = client.post(
                f"/api/v1/organizations/{uuid4()}/documents/{uuid4()}/versions/{uuid4()}/process"
            )
    finally:
        app.dependency_overrides.clear()

    assert result.status_code == 503
    assert "External Gemini processing is disabled" in result.json()["detail"]


def test_indexing_stops_before_file_access_when_manage_permission_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: object = None,
        timeout: float = 8.0,
        extra_headers: object = None,
    ) -> httpx.Response:
        calls.append(path)
        assert access_token == TEST_USER.access_token
        return httpx.Response(200, json=False)

    monkeypatch.setattr(service, "supabase_request", fake_request)
    settings = Settings(
        _env_file=None,
        google_embedding_external_enabled=True,
        google_api_key="test-key",
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            service.process_document_version(
                uuid4(),
                uuid4(),
                uuid4(),
                TEST_USER,
                settings,
            )
        )

    assert error.value.status_code == 403
    assert calls == ["/rest/v1/rpc/has_org_permission"]


def test_indexing_uses_user_jwt_and_persists_a_queued_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    document_id = uuid4()
    version_id = uuid4()
    job_id = uuid4()
    storage_path = f"{organization_id}/{document_id}/{version_id}/handbook.txt"
    calls: list[tuple[str, str, str, object]] = []

    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: object = None,
        timeout: float = 8.0,
        extra_headers: object = None,
    ) -> httpx.Response:
        calls.append((method, path, access_token, json_body))
        if path == "/rest/v1/rpc/has_org_permission":
            return httpx.Response(200, json=True)
        if path.startswith("/rest/v1/document_versions?"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": str(version_id),
                        "organization_id": str(organization_id),
                        "document_id": str(document_id),
                        "storage_path": storage_path,
                        "file_name": "handbook.txt",
                        "content_type": "text/plain",
                        "byte_size": 16,
                    }
                ],
            )
        if method == "POST" and path.startswith("/rest/v1/processing_jobs"):
            return httpx.Response(201, json=[{"id": str(job_id)}])
        raise AssertionError(f"Unexpected Supabase request: {method} {path}")

    monkeypatch.setattr(service, "supabase_request", fake_request)
    settings = Settings(
        _env_file=None,
        google_embedding_external_enabled=True,
        google_api_key="test-key",
    )

    result = asyncio.run(
        service.process_document_version(
            organization_id,
            document_id,
            version_id,
            TEST_USER,
            settings,
        )
    )

    assert result == {"job_id": str(job_id), "status": "queued", "chunk_count": 0}
    assert all(call[2] == TEST_USER.access_token for call in calls)
    assert len(calls) == 3
    assert calls[-1][1] == "/rest/v1/processing_jobs?select=id"
    assert calls[-1][3] == {
        "organization_id": str(organization_id),
        "document_id": str(document_id),
        "version_id": str(version_id),
    }
