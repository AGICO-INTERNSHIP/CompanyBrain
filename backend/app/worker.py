from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import Settings
from app.ingestion.chunking import chunk_document_sections
from app.ingestion.embeddings import embed_document_chunks
from app.ingestion.errors import IngestionError
from app.ingestion.extractors import extract_document_text

logger = logging.getLogger("companybrain.indexing_worker")
DOCUMENT_BUCKET = "companybrain-documents"
CHUNK_WRITE_BATCH_SIZE = 32
WORKER_LEASE_SECONDS = 1800
POLL_INTERVAL_SECONDS = 3


class WorkerHealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path not in ("/", "/health"):
            self.send_error(404)
            return

        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env.worker",
        extra="ignore",
    )

    supabase_url: str = Field(min_length=1)
    supabase_publishable_key: str = Field(min_length=1)
    supabase_service_role_key: SecretStr
    google_embedding_external_enabled: bool = False
    google_api_key: SecretStr | None = None
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_embedding_dimensions: int = Field(default=768, ge=768, le=768)

    def embedding_settings(self) -> Settings:
        return Settings(
            _env_file=None,
            supabase_url=self.supabase_url,
            supabase_publishable_key=self.supabase_publishable_key,
            google_embedding_external_enabled=self.google_embedding_external_enabled,
            google_api_key=(
                self.google_api_key.get_secret_value() if self.google_api_key else None
            ),
            gemini_embedding_model=self.gemini_embedding_model,
            gemini_embedding_dimensions=self.gemini_embedding_dimensions,
        )


class WorkerAPIError(Exception):
    pass


class ClaimedJobPayload(BaseModel):
    job_id: UUID
    organization_id: UUID
    document_id: UUID
    version_id: UUID
    storage_path: str = Field(min_length=1, max_length=1024)
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=255)
    byte_size: int = Field(gt=0, le=50 * 1024 * 1024)
    attempt_count: int = Field(ge=1, le=10)


@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID
    organization_id: UUID
    document_id: UUID
    version_id: UUID
    storage_path: str
    file_name: str
    content_type: str
    byte_size: int
    attempt_count: int

    @classmethod
    def from_payload(cls, value: Any) -> ClaimedJob | None:
        if not isinstance(value, list):
            raise WorkerAPIError("The queue service returned an invalid job list.")
        if not value:
            return None
        if len(value) != 1:
            raise WorkerAPIError("The queue service returned more than one claimed job.")
        try:
            parsed = ClaimedJobPayload.model_validate(value[0])
        except (ValueError, TypeError) as exc:
            raise WorkerAPIError("The queue service returned invalid job metadata.") from exc

        expected_prefix = (
            f"{parsed.organization_id}/{parsed.document_id}/{parsed.version_id}/"
        )
        if not parsed.storage_path.startswith(expected_prefix):
            raise WorkerAPIError("The queued document path is invalid.")

        return cls(**parsed.model_dump())


class IndexingWorker:
    def __init__(self, settings: WorkerSettings, worker_id: UUID | None = None) -> None:
        if not settings.google_embedding_external_enabled:
            raise ValueError("Google document embedding must be enabled for the indexing worker.")
        if settings.google_api_key is None:
            raise ValueError("Google API credentials are required by the indexing worker.")
        self.settings = settings
        self.embedding_settings = settings.embedding_settings()
        self.worker_id = worker_id or uuid4()
        self.base_url = settings.supabase_url.rstrip("/")
        self.service_role_key = settings.supabase_service_role_key.get_secret_value()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        headers = {
            "apikey": self.settings.supabase_publishable_key,
            "Authorization": f"Bearer {self.service_role_key}",
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                json=json_body,
            )
        return response

    async def _rpc(self, name: str, body: dict[str, Any]) -> Any:
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{name}",
            json_body=body,
            timeout=60.0,
        )
        if response.status_code not in (200, 204):
            error_code = "unknown"
            error_message = "No structured error message"
            error_hint = "none"
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    code = payload.get("code")
                    message = payload.get("message")
                    hint = payload.get("hint")
                    error_code = code[:80] if isinstance(code, str) else error_code
                    error_message = message[:500] if isinstance(message, str) else error_message
                    error_hint = hint[:500] if isinstance(hint, str) else error_hint
            except ValueError:
                pass

            secrets = [
                self.settings.supabase_service_role_key.get_secret_value(),
                (
                    self.settings.google_api_key.get_secret_value()
                    if self.settings.google_api_key
                    else ""
                ),
            ]
            for secret in secrets:
                if secret:
                    error_message = error_message.replace(secret, "[redacted]")
                    error_hint = error_hint.replace(secret, "[redacted]")
            logger.error(
                "Supabase worker RPC %s returned HTTP %s (code=%s, message=%s, hint=%s)",
                name,
                response.status_code,
                error_code,
                error_message,
                error_hint,
            )
            raise WorkerAPIError(f"Supabase worker operation {name} failed.")
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise WorkerAPIError(
                f"Supabase worker operation {name} returned invalid JSON."
            ) from exc

    async def claim_next_job(self) -> ClaimedJob | None:
        result = await self._rpc(
            "claim_next_document_processing_job",
            {
                "p_worker_id": str(self.worker_id),
                "p_lease_seconds": WORKER_LEASE_SECONDS,
            },
        )
        return ClaimedJob.from_payload(result)

    async def _set_stage(self, job: ClaimedJob, stage: str) -> None:
        await self._rpc(
            "update_document_processing_stage",
            {
                "p_job_id": str(job.job_id),
                "p_worker_id": str(self.worker_id),
                "p_stage": stage,
            },
        )

    async def _download(self, job: ClaimedJob) -> bytes:
        object_path = quote(job.storage_path, safe="/")
        response = await self._request(
            "GET",
            f"/storage/v1/object/{DOCUMENT_BUCKET}/{object_path}",
            timeout=120.0,
        )
        if response.status_code != 200:
            logger.error(
                "Supabase Storage returned HTTP %s for indexing job %s",
                response.status_code,
                job.job_id,
            )
            raise WorkerAPIError("The source document could not be downloaded.")
        if len(response.content) != job.byte_size:
            raise IngestionError(422, "The downloaded file size does not match its metadata.")
        return response.content

    async def _write_batch(
        self,
        job: ClaimedJob,
        chunks: list[Any],
        embeddings: list[list[float]],
        reset: bool,
    ) -> None:
        payload = [
            {
                "chunk_index": chunk.index,
                "content": chunk.content,
                "metadata": chunk.metadata,
                "content_hash": chunk.content_hash,
                "embedding": json.dumps(embedding, separators=(",", ":"), allow_nan=False),
            }
            for chunk, embedding in zip(chunks, embeddings, strict=True)
        ]
        await self._rpc(
            "replace_document_version_chunks_for_job",
            {
                "p_job_id": str(job.job_id),
                "p_worker_id": str(self.worker_id),
                "p_chunks": payload,
                "p_embedding_model": self.settings.gemini_embedding_model,
                "p_reset": reset,
            },
        )

    async def _finish(
        self,
        job: ClaimedJob,
        status: str,
        chunk_count: int,
        error: str | None,
    ) -> str:
        result = await self._rpc(
            "finish_document_processing_job_for_worker",
            {
                "p_job_id": str(job.job_id),
                "p_worker_id": str(self.worker_id),
                "p_status": status,
                "p_chunk_count": chunk_count,
                "p_error": error,
            },
        )
        if result not in ("ready", "queued", "failed"):
            raise WorkerAPIError("The queue service returned an invalid job status.")
        return result

    async def process_job(self, job: ClaimedJob) -> None:
        chunk_count = 0
        try:
            source = await self._download(job)
            try:
                sections = await asyncio.to_thread(
                    extract_document_text,
                    source,
                    job.file_name,
                    job.content_type,
                )
                chunks = await asyncio.to_thread(chunk_document_sections, sections)
            except ValueError as exc:
                raise IngestionError(422, str(exc)) from exc
            if not chunks:
                raise IngestionError(422, "No searchable text was found in the document.")

            await self._set_stage(job, "chunking")
            await self._set_stage(job, "embedding")
            embeddings = await embed_document_chunks(
                [chunk.content for chunk in chunks],
                self.embedding_settings,
            )
            if len(embeddings) != len(chunks):
                raise IngestionError(502, "The embedding provider returned an incomplete result.")

            await self._set_stage(job, "indexing")
            for offset in range(0, len(chunks), CHUNK_WRITE_BATCH_SIZE):
                chunk_batch = chunks[offset : offset + CHUNK_WRITE_BATCH_SIZE]
                embedding_batch = embeddings[offset : offset + CHUNK_WRITE_BATCH_SIZE]
                await self._write_batch(job, chunk_batch, embedding_batch, offset == 0)
                chunk_count += len(chunk_batch)

            final_status = await self._finish(job, "ready", chunk_count, None)
            if final_status != "ready":
                raise WorkerAPIError("The queue service did not complete the indexing job.")
            logger.info("Indexing job %s completed with %s chunks", job.job_id, chunk_count)
        except (IngestionError, WorkerAPIError, httpx.HTTPError, ValueError) as exc:
            safe_error = (
                exc.public_message
                if isinstance(exc, IngestionError)
                else "Document indexing could not be completed because a required service failed."
            )
            try:
                final_status = await self._finish(job, "failed", chunk_count, safe_error)
                logger.warning(
                    "Indexing job %s ended with status %s: %s",
                    job.job_id,
                    final_status,
                    safe_error,
                )
            except (WorkerAPIError, httpx.HTTPError):
                logger.exception("Could not finalize indexing job %s", job.job_id)

    async def run_forever(self) -> None:
        logger.info("Indexing worker %s started", self.worker_id)
        while True:
            try:
                job = await self.claim_next_job()
                if job is not None:
                    await self.process_job(job)
                    continue
            except (WorkerAPIError, httpx.HTTPError):
                logger.exception("Indexing worker could not claim a queued job")
            await asyncio.sleep(POLL_INTERVAL_SECONDS)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    worker = IndexingWorker(WorkerSettings())
    port = int(os.environ.get("PORT", "10000"))
    health_server = ThreadingHTTPServer(("0.0.0.0", port), WorkerHealthHandler)
    health_thread = threading.Thread(
        target=health_server.serve_forever,
        name="worker-health-server",
        daemon=True,
    )
    health_thread.start()
    logger.info("Worker health server listening on port %s", port)
    try:
        asyncio.run(worker.run_forever())
    finally:
        health_server.shutdown()
        health_server.server_close()


if __name__ == "__main__":
    main()
