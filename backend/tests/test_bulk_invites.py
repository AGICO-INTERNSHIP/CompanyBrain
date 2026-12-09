from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.main import app
from app.routers import bulk_invites

TEST_USER_ID = uuid4()
TEST_ORGANIZATION_ID = uuid4()
TEST_EMPLOYEE_ROLE_ID = uuid4()
TEST_DEPARTMENT_ID = uuid4()
TEST_INVITED_USER_ID = uuid4()
TEST_MEMBERSHIP_ID = uuid4()
TEST_SERVICE_KEY = "server-only-test-secret"
TEST_SETTINGS = Settings(
    supabase_url="https://project.example.supabase.co",
    supabase_publishable_key="sb_publishable_test",
    supabase_service_role_key=SecretStr(TEST_SERVICE_KEY),
)


@pytest.fixture
def client() -> TestClient:
    app.dependency_overrides[get_settings] = lambda: TEST_SETTINGS
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id=TEST_USER_ID,
        email="admin@example.com",
        access_token="test-access-token",
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_bulk_invite_assigns_only_the_employee_role(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, object, dict[str, str] | None]] = []

    async def fake_permission(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str],
    ) -> httpx.Response:
        assert method == "POST"
        assert path == "/rest/v1/rpc/has_org_permission"
        assert access_token == "test-access-token"
        assert json_body == {
            "p_organization_id": str(TEST_ORGANIZATION_ID),
            "p_permission_key": "users.manage",
        }
        return httpx.Response(200, json=True)

    async def fake_admin_request(
        method: str,
        path: str,
        settings: Settings,
        service_key: SecretStr,
        json_body: object = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        calls.append((method, path, json_body, extra_headers))
        assert service_key.get_secret_value() == TEST_SERVICE_KEY
        if method == "GET":
            return httpx.Response(200, json=[{"id": str(TEST_EMPLOYEE_ROLE_ID)}])
        if path == "/auth/v1/invite":
            return httpx.Response(200, json={"id": str(TEST_INVITED_USER_ID)})
        if path == "/rest/v1/organization_memberships?select=id":
            return httpx.Response(201, json=[{"id": str(TEST_MEMBERSHIP_ID)}])
        return httpx.Response(201)

    monkeypatch.setattr(bulk_invites, "supabase_request", fake_permission)
    monkeypatch.setattr(bulk_invites, "admin_request", fake_admin_request)

    response = client.post(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/members/bulk-invites",
        content="email,name\njane@example.com,Jane Smith\n",
        headers={"Content-Type": "text/csv"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "invited": 1,
        "failed": 0,
        "results": [{
            "row": 2,
            "email": "jane@example.com",
            "status": "invited",
            "message": "Invitation sent; employee membership and role assigned.",
        }],
    }
    assert calls == [
        (
            "GET",
            (
                f"/rest/v1/roles?organization_id=eq.{TEST_ORGANIZATION_ID}"
                "&role_key=eq.employee&select=id"
            ),
            None,
            None,
        ),
        (
            "POST",
            "/auth/v1/invite",
            {"email": "jane@example.com", "data": {"display_name": "Jane Smith"}},
            None,
        ),
        (
            "POST",
            "/rest/v1/organization_memberships?select=id",
            {
                "organization_id": str(TEST_ORGANIZATION_ID),
                "user_id": str(TEST_INVITED_USER_ID),
                "status": "active",
                "created_by": str(TEST_USER_ID),
            },
            {"Prefer": "return=representation"},
        ),
        (
            "POST",
            "/rest/v1/membership_roles",
            {
                "organization_id": str(TEST_ORGANIZATION_ID),
                "membership_id": str(TEST_MEMBERSHIP_ID),
                "role_id": str(TEST_EMPLOYEE_ROLE_ID),
                "assigned_by": str(TEST_USER_ID),
            },
            None,
        ),
    ]
    assert TEST_SERVICE_KEY not in response.text


def test_bulk_invite_rejects_callers_without_users_manage(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def deny_permission(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: dict[str, str],
    ) -> httpx.Response:
        return httpx.Response(200, json=False)

    async def unexpected_admin_request(*args: object, **kwargs: object) -> httpx.Response:
        pytest.fail("Supabase Auth admin must not be called for unauthorized users")

    monkeypatch.setattr(bulk_invites, "supabase_request", deny_permission)
    monkeypatch.setattr(bulk_invites, "admin_request", unexpected_admin_request)

    response = client.post(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/members/bulk-invites",
        content="email\njane@example.com\n",
        headers={"Content-Type": "text/csv"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "users.manage permission is required"


def test_bulk_invite_reports_invalid_and_duplicate_rows(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_permission(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, json=True)

    async def fake_admin_request(
        method: str,
        path: str,
        settings: Settings,
        service_key: SecretStr,
        json_body: object = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        if method == "GET":
            return httpx.Response(200, json=[{"id": str(TEST_EMPLOYEE_ROLE_ID)}])
        if path == "/auth/v1/invite":
            return httpx.Response(200, json={"id": str(TEST_INVITED_USER_ID)})
        if path == "/rest/v1/organization_memberships?select=id":
            return httpx.Response(201, json=[{"id": str(TEST_MEMBERSHIP_ID)}])
        return httpx.Response(201)

    monkeypatch.setattr(bulk_invites, "supabase_request", allow_permission)
    monkeypatch.setattr(bulk_invites, "admin_request", fake_admin_request)

    response = client.post(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/members/bulk-invites",
        content=(
            "email,name\n"
            "jane@example.com,Jane\n"
            "not-an-email,Invalid\n"
            "jane@example.com,Duplicate\n"
        ),
        headers={"Content-Type": "text/csv"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["invited"] == 1
    assert payload["failed"] == 2
    assert [row["status"] for row in payload["results"]] == ["invited", "failed", "failed"]
    assert payload["results"][1]["message"] == "Enter a valid email address."
    assert payload["results"][2]["message"] == "Email appears more than once in this CSV."


def test_bulk_invite_can_assign_an_existing_department(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def allow_permission(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, json=True)

    async def fake_admin_request(
        method: str,
        path: str,
        settings: Settings,
        service_key: SecretStr,
        json_body: object = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        calls.append(path)
        if path.startswith("/rest/v1/roles?"):
            return httpx.Response(200, json=[{"id": str(TEST_EMPLOYEE_ROLE_ID)}])
        if path.startswith("/rest/v1/departments?"):
            return httpx.Response(
                200,
                json=[{"id": str(TEST_DEPARTMENT_ID), "name": "Engineering"}],
            )
        if path == "/auth/v1/invite":
            return httpx.Response(200, json={"id": str(TEST_INVITED_USER_ID)})
        if path == "/rest/v1/organization_memberships?select=id":
            return httpx.Response(201, json=[{"id": str(TEST_MEMBERSHIP_ID)}])
        return httpx.Response(201)

    monkeypatch.setattr(bulk_invites, "supabase_request", allow_permission)
    monkeypatch.setattr(bulk_invites, "admin_request", fake_admin_request)

    response = client.post(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/members/bulk-invites",
        content="email,name,department\njane@example.com,Jane Smith,Engineering\n",
        headers={"Content-Type": "text/csv"},
    )

    assert response.status_code == 200
    assert response.json()["invited"] == 1
    assert "/rest/v1/department_members" in calls


def test_bulk_invite_requires_server_only_auth_admin_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_permission(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, json=True)

    async def unexpected_admin_request(*args: object, **kwargs: object) -> httpx.Response:
        pytest.fail("Supabase Auth admin must not be called without its server-only key")

    monkeypatch.setattr(bulk_invites, "supabase_request", allow_permission)
    monkeypatch.setattr(bulk_invites, "admin_request", unexpected_admin_request)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        supabase_url="https://project.example.supabase.co",
        supabase_publishable_key="sb_publishable_test",
    )

    response = client.post(
        f"/api/v1/organizations/{TEST_ORGANIZATION_ID}/members/bulk-invites",
        content="email\njane@example.com\n",
        headers={"Content-Type": "text/csv"},
    )

    assert response.status_code == 503
    assert "credentials are not configured" in response.json()["detail"]


def test_invite_csv_limits_batches_before_any_invitations() -> None:
    csv_text = "email\n" + "".join(f"user{index}@example.com\n" for index in range(101))

    with pytest.raises(HTTPException) as caught:
        bulk_invites.parse_invite_csv(csv_text)

    assert caught.value.status_code == 413
