from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        extra="ignore",
    )

    app_env: str = "development"
    app_secret_key: str = Field(default="development-only-change-me")
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000"

    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    supabase_service_role_key: SecretStr | None = None

    embedding_provider: Literal["google"] = "google"
    google_embedding_external_enabled: bool = False
    google_api_key: str | None = None
    gemini_embedding_model: Literal["gemini-embedding-2"] = "gemini-embedding-2"
    gemini_embedding_dimensions: int = Field(default=768, ge=768, le=768)

    google_generation_external_enabled: bool = False
    llm_provider: Literal["gemini", "anthropic"] = "gemini"
    gemini_model: Literal["gemini-3.5-flash-lite"] = "gemini-3.5-flash-lite"
    anthropic_generation_external_enabled: bool = False
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-4-5"
    conversation_context_max_messages: int = Field(default=6, ge=1, le=10)
    conversation_context_max_chars: int = Field(default=2400, ge=500, le=5000)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
