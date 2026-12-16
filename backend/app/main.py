import logging

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers.auth import router as auth_router
from app.routers.bulk_invites import router as bulk_invites_router
from app.routers.hr import router as hr_router
from app.routers.ingestion import router as ingestion_router
from app.routers.organizations import router as organizations_router
from app.routers.retrieval import router as retrieval_router

settings = get_settings()
logger = logging.getLogger(__name__)

app = FastAPI(
    title="CompanyBrain API",
    version="0.1.0",
    description="Secure enterprise knowledge management and retrieval API",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(organizations_router, prefix="/api/v1")
app.include_router(bulk_invites_router, prefix="/api/v1")
app.include_router(ingestion_router, prefix="/api/v1")
app.include_router(retrieval_router, prefix="/api/v1")
app.include_router(hr_router, prefix="/api/v1")


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.app_env}


@app.get("/health/ready", tags=["system"])
def readiness() -> dict[str, str | bool]:
    if not settings.supabase_url or not settings.supabase_publishable_key:
        logger.error("Supabase configuration is missing")
        raise HTTPException(status_code=503, detail="Supabase is not configured")
    return {
        "status": "configured",
        "identity_provider": "supabase",
        "gemini_embedding_enabled": settings.google_embedding_external_enabled,
        "gemini_generation_enabled": settings.google_generation_external_enabled,
        "gemini_api_key_configured": bool(settings.google_api_key),
    }
