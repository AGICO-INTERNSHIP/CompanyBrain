import math
from urllib.parse import quote

import httpx

from app.config import Settings
from app.ingestion.errors import IngestionError

EMBEDDING_BATCH_SIZE = 32


async def embed_document_chunks(texts: list[str], settings: Settings) -> list[list[float]]:
    if not settings.google_api_key:
        raise IngestionError(503, "Google Gemini embedding credentials are not configured.")

    model = settings.gemini_embedding_model.removeprefix("models/")
    model_path = quote(model, safe="._-")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_path}:batchEmbedContents"
    headers = {"x-goog-api-key": settings.google_api_key}
    embeddings: list[list[float]] = []

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
                batch = texts[offset : offset + EMBEDDING_BATCH_SIZE]
                requests = [
                    {
                        "model": f"models/{model}",
                        "content": {"parts": [{"text": text}]},
                        "taskType": "RETRIEVAL_DOCUMENT",
                        "outputDimensionality": settings.gemini_embedding_dimensions,
                    }
                    for text in batch
                ]
                response = await client.post(url, headers=headers, json={"requests": requests})
                if response.status_code != 200:
                    raise IngestionError(
                        502,
                        "Google Gemini could not create document embeddings. Check provider "
                        "availability and model configuration.",
                    )
                payload = response.json()
                batch_embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
                if not isinstance(batch_embeddings, list) or len(batch_embeddings) != len(batch):
                    raise IngestionError(502, "Google Gemini returned invalid embedding data.")

                for item in batch_embeddings:
                    values = item.get("values") if isinstance(item, dict) else None
                    if (
                        not isinstance(values, list)
                        or len(values) != settings.gemini_embedding_dimensions
                        or any(
                            not isinstance(value, (int, float)) or not math.isfinite(value)
                            for value in values
                        )
                    ):
                        raise IngestionError(502, "Google Gemini returned an invalid vector.")
                    embeddings.append([float(value) for value in values])
    except httpx.TimeoutException as exc:
        raise IngestionError(503, "Google Gemini embedding requests timed out.") from exc
    except httpx.RequestError as exc:
        raise IngestionError(503, "Google Gemini embedding service is unavailable.") from exc
    except ValueError as exc:
        raise IngestionError(502, "Google Gemini returned an invalid response.") from exc

    return embeddings


async def embed_search_query(text: str, settings: Settings) -> list[float]:
    if not settings.google_api_key:
        raise IngestionError(503, "Google Gemini embedding credentials are not configured.")

    model = settings.gemini_embedding_model.removeprefix("models/")
    model_path = quote(model, safe="._-")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_path}:embedContent"
    headers = {"x-goog-api-key": settings.google_api_key}
    request_body = {
        "model": f"models/{model}",
        "content": {"parts": [{"text": text}]},
        "taskType": "RETRIEVAL_QUERY",
        "outputDimensionality": settings.gemini_embedding_dimensions,
    }

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.post(url, headers=headers, json=request_body)
        if response.status_code != 200:
            raise IngestionError(
                502,
                "Google Gemini could not create a query embedding. Check provider availability "
                "and model configuration.",
            )
        payload = response.json()
    except httpx.TimeoutException as exc:
        raise IngestionError(503, "Google Gemini query embedding request timed out.") from exc
    except httpx.RequestError as exc:
        raise IngestionError(503, "Google Gemini embedding service is unavailable.") from exc
    except ValueError as exc:
        raise IngestionError(502, "Google Gemini returned an invalid response.") from exc

    embedding = payload.get("embedding") if isinstance(payload, dict) else None
    values = embedding.get("values") if isinstance(embedding, dict) else None
    if (
        not isinstance(values, list)
        or len(values) != settings.gemini_embedding_dimensions
        or any(
            not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in values
        )
    ):
        raise IngestionError(502, "Google Gemini returned an invalid query vector.")

    return [float(value) for value in values]
