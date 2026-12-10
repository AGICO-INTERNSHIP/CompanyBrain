from __future__ import annotations

import asyncio
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.worker import (
    ClaimedJob,
    IndexingWorker,
    WorkerAPIError,
    WorkerHealthHandler,
    WorkerSettings,
)


def _worker_settings(**overrides: object) -> WorkerSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "supabase_url": "https://project.example.supabase.co",
        "supabase_publishable_key": "sb_publishable_test",
        "supabase_service_role_key": SecretStr("service-role-test"),
        "google_embedding_external_enabled": True,
        "google_api_key": SecretStr("google-test"),
    }
    values.update(overrides)
    return WorkerSettings(**values)


def _job_payload() -> dict[str, object]:
    organization_id = uuid4()
    document_id = uuid4()
    version_id = uuid4()
    return {
        "job_id": str(uuid4()),
        "organization_id": str(organization_id),
        "document_id": str(document_id),
        "version_id": str(version_id),
        "storage_path": f"{organization_id}/{document_id}/{version_id}/policy.txt",
        "file_name": "policy.txt",
        "content_type": "text/plain",
        "byte_size": 128,
        "attempt_count": 1,
    }


def test_claimed_job_payload_is_validated_and_parsed() -> None:
    job = ClaimedJob.from_payload([_job_payload()])

    assert job is not None
    assert job.file_name == "policy.txt"
    assert job.attempt_count == 1
    assert ClaimedJob.from_payload([]) is None


def test_claimed_job_rejects_storage_path_outside_its_tenant_document() -> None:
    payload = _job_payload()
    payload["storage_path"] = f"{uuid4()}/other-document/version/policy.txt"

    with pytest.raises(WorkerAPIError, match="path is invalid"):
        ClaimedJob.from_payload([payload])


def test_worker_health_endpoint() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), WorkerHealthHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)

    try:
        connection.request("GET", "/health")
        response = connection.getresponse()

        assert response.status == 200
        assert response.getheader("Content-Type") == "application/json"
        assert response.read() == b'{"status":"ok"}'
    finally:
        connection.close()
        server.shutdown()
        thread.join()
        server.server_close()


def test_worker_uses_service_role_only_for_its_supabase_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[dict[str, object]] = []

    class MockClient:
        async def __aenter__(self) -> MockClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def request(
            self,
            method: str,
            url: str,
            headers: dict[str, str],
            json: object = None,
        ) -> httpx.Response:
            requests.append({"method": method, "url": url, "headers": headers})
            return httpx.Response(200)

    monkeypatch.setattr("app.worker.httpx.AsyncClient", lambda **kwargs: MockClient())
    worker = IndexingWorker(_worker_settings(), uuid4())

    asyncio.run(worker._request("GET", "/rest/v1/processing_jobs"))

    headers = requests[0]["headers"]
    assert headers["Authorization"] == "Bearer service-role-test"
    assert headers["apikey"] == "sb_publishable_test"


def test_worker_refuses_to_start_until_external_embedding_is_enabled() -> None:
    with pytest.raises(ValueError, match="must be enabled"):
        IndexingWorker(_worker_settings(google_embedding_external_enabled=False))


def test_worker_logs_supabase_rpc_error_details_without_logging_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker = IndexingWorker(_worker_settings(), uuid4())

    async def failed_request(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "code": "42501",
                "message": "Worker service credentials are required",
                "hint": "service-role-test",
            },
        )

    worker._request = failed_request
    with pytest.raises(WorkerAPIError):
        asyncio.run(worker._rpc("claim_next_document_processing_job", {}))

    assert "code=42501" in caplog.text
    assert "Worker service credentials are required" in caplog.text
    assert "service-role-test" not in caplog.text
    assert "google-test" not in caplog.text
