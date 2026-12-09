import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings

app = main.app

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "environment": "development"}


def test_readiness_reports_external_processing_flags_without_exposing_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        main,
        "settings",
        Settings(
            _env_file=None,
            supabase_url="https://project.example.supabase.co",
            supabase_publishable_key="sb_publishable_test",
            google_embedding_external_enabled=True,
            google_generation_external_enabled=True,
            google_api_key="test-key",
        ),
    )
    response = client.get("/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["gemini_embedding_enabled"] is True
    assert payload["gemini_generation_enabled"] is True
    assert payload["gemini_api_key_configured"] is True
    assert "test-key" not in response.text
