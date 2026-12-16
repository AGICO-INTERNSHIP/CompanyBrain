import asyncio
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx

from app.auth import AuthenticatedUser
from app.config import Settings
from app.hr import employee_context


def test_employee_context_selects_existing_salary_columns(monkeypatch) -> None:
    user = AuthenticatedUser(uuid4(), "person@example.com", "user-token")
    organization_id = uuid4()
    profile_id = uuid4()
    settings = Settings(
        _env_file=None,
        supabase_url="https://project.example.supabase.co",
        supabase_publishable_key="sb_publishable_test",
    )
    requests: dict[str, dict[str, list[str]]] = {}

    async def fake_request(
        method: str,
        path: str,
        access_token: str,
        settings: Settings,
        json_body: object = None,
        timeout: float = 8.0,
        extra_headers: object = None,
    ) -> httpx.Response:
        table = path.split("?", maxsplit=1)[0].rsplit("/", maxsplit=1)[-1]
        requests[table] = parse_qs(urlsplit(path).query)
        if table == "employee_profiles":
            return httpx.Response(200, json=[{"id": str(profile_id)}])
        return httpx.Response(200, json=[])

    monkeypatch.setattr(employee_context, "supabase_request", fake_request)

    result = asyncio.run(
        employee_context.load_employee_context(organization_id, user, settings)
    )

    assert result is not None
    assert requests["salary_components"]["select"] == [
        "component_code,amount,currency_code,effective_from,effective_to"
    ]
    assert requests["salary_advances"]["select"] == ["status,requested_amount"]
