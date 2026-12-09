import asyncio
import json
import logging
from contextlib import suppress
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.retrieval.service import answer_from_documents

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/organizations", tags=["document-retrieval"])


class AskDocumentsRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None
    request_id: UUID | None = None
    regenerate_message_id: UUID | None = None

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        question = value.strip()
        if not question:
            raise ValueError("Question must not be blank.")
        return question


class CitationResponse(BaseModel):
    source_id: str
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    title: str
    file_name: str
    version_number: int
    chunk_index: int
    location: dict[str, str | int]
    excerpt: str


class AskDocumentsResponse(BaseModel):
    conversation_id: UUID
    answer: str
    citations: list[CitationResponse]
    evidence_status: str
    follow_up_questions: list[str]


@router.post("/{organization_id}/ask", response_model=AskDocumentsResponse)
async def ask_documents(
    organization_id: UUID,
    request: AskDocumentsRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    return await answer_from_documents(
        organization_id,
        request.question.strip(),
        user,
        settings,
        request.conversation_id,
        request_id=request.request_id if request.regenerate_message_id is None else None,
        regenerate_user_message_id=request.regenerate_message_id,
    )


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n"


@router.post("/{organization_id}/ask/stream")
async def ask_documents_stream(
    organization_id: UUID,
    request: AskDocumentsRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    async def stream():
        progress_queue: asyncio.Queue[str] = asyncio.Queue()

        async def report_progress(stage: str) -> None:
            await progress_queue.put(stage)

        work = asyncio.create_task(
            answer_from_documents(
                organization_id,
                request.question.strip(),
                user,
                settings,
                request.conversation_id,
                progress=report_progress,
                request_id=(request.request_id if request.regenerate_message_id is None else None),
                regenerate_user_message_id=request.regenerate_message_id,
            )
        )
        try:
            while not work.done():
                try:
                    stage = await asyncio.wait_for(progress_queue.get(), timeout=0.25)
                    yield _sse("progress", {"stage": stage})
                except TimeoutError:
                    yield ": keep-alive\n\n"

            while not progress_queue.empty():
                yield _sse("progress", {"stage": progress_queue.get_nowait()})

            result = work.result()
            yield _sse("saved", {"conversation_id": result["conversation_id"]})
            answer = result["answer"]
            for offset in range(0, len(answer), 96):
                yield _sse("delta", {"text": answer[offset : offset + 96]})
                await asyncio.sleep(0)
            yield _sse("done", result)
        except HTTPException as error:
            yield _sse("error", {"status": error.status_code, "detail": error.detail})
        except asyncio.CancelledError:
            work.cancel()
            raise
        except Exception:
            logger.exception("Unexpected error while streaming a grounded answer")
            yield _sse(
                "error",
                {"status": 500, "detail": "The answer stream could not be completed."},
            )
        finally:
            if not work.done():
                work.cancel()
                with suppress(asyncio.CancelledError):
                    await work

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
