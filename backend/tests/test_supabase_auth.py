from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import Settings, get_settings
from app.main import app
from app.routers import organizations

TEST_USER_ID = uuid4()
TEST_ORGANIZATION_ID = uuid4()
TEST_TOKEN = "test-access-token"
TEST_SETTINGS = Settings(
    supabase_url="https://project.example.supabase.co",
    supabase_publishable_key="sb_publishable_test",
)


@pytest.fixture
def client() -> TestClient:
    app.dependency_overrides[get_settings] = lambda: TEST_SETTINGS
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def response(status_code: int, payload: object) -> httpx.Response:
    return httpx.Response(status_code, json=payload)


def test_me_requires_a_bearer_token(client: TestClient) -> None:
    result = client.get("/api/v1/auth/me")

    assert result.status_code == 401
    assert result.headers["www-authenticate"] == "Bearer"


def test_me_uses_supabase_verified_identity_and_does_not_return_token(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        assert method == "GET"
        assert path == "/auth/v1/user"
        assert access_token == TEST_TOKEN
        assert settings.supabase_publishable_key == "sb_publishable_test"
        assert json_body is None
        return response(200, {"id": str(TEST_USER_ID), "email": "person@example.com"})

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    result = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {TEST_TOKEN}"})

    assert result.status_code == 200
    assert result.json() == {"id": str(TEST_USER_ID), "email": "person@example.com"}
    assert TEST_TOKEN not in result.text


def test_invalid_supabase_token_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        return response(401, {"message": "invalid token"})

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    result = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {TEST_TOKEN}"})

    assert result.status_code == 401
    assert result.json()["detail"] == "Invalid or expired access token"


def test_supabase_auth_outage_is_not_treated_as_anonymous(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        return response(503, {"message": "unavailable"})

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    result = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {TEST_TOKEN}"})

    assert result.status_code == 503


def test_permission_check_uses_user_jwt_and_returns_default_deny(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str, dict[str, str] | None]] = []

    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        calls.append((method, path, access_token, json_body))
        if path == "/auth/v1/user":
            return response(200, {"id": str(TEST_USER_ID), "email": None})
        return response(200, False)

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    monkeypatch.setattr(organizations, "supabase_request", fake_request)
    result = client.get(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/permissions/documents.read",
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    )

    assert result.status_code == 200
    assert result.json() == {"allowed": False}
    assert calls == [
        ("GET", "/auth/v1/user", TEST_TOKEN, None),
        (
            "POST",
            "/rest/v1/rpc/has_org_permission",
            TEST_TOKEN,
            {
                "p_organization_id": str(TEST_ORGANIZATION_ID),
                "p_permission_key": "documents.read",
            },
        ),
    ]


def test_permission_check_rejects_malformed_permission_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        return response(200, {"id": str(TEST_USER_ID), "email": None})

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    monkeypatch.setattr(organizations, "supabase_request", fake_request)
    result = client.get(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/permissions/bad%20key",
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    )

    assert result.status_code == 422


def test_invalid_user_payload_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        return response(200, {"id": "not-a-uuid", "email": None})

    monkeypatch.setattr(auth, "supabase_request", fake_request)
    result = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {TEST_TOKEN}"})

    assert result.status_code == 502


def test_missing_supabase_configuration_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_PUBLISHABLE_KEY", raising=False)
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    with TestClient(app) as client:
        result = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {TEST_TOKEN}"},
        )
    app.dependency_overrides.clear()

    assert result.status_code == 503
    assert result.json()["detail"] == "Supabase is not configured"
