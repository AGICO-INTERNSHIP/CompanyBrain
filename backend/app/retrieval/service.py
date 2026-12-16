import json
import logging
import re
from collections.abc import Awaitable, Callable
from math import isfinite
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import HTTPException

from app.auth import AuthenticatedUser, supabase_request
from app.config import Settings
from app.hr.orchestration import classify_hr_intent, orchestrate_hr_context
from app.ingestion.embeddings import embed_search_query
from app.ingestion.errors import IngestionError
from app.retrieval.generation import (
    cited_source_ids,
    expand_retrieval_queries,
    generate_grounded_answer,
    rewrite_contextual_query,
)
from app.retrieval.providers import validate_generation_configuration

logger = logging.getLogger(__name__)
RETRIEVAL_LIMIT = 8
MAX_SEARCH_QUERIES = 3
EXCERPT_LENGTH = 360
CONTEXT_LENGTH = 5000
LOCATION_FIELDS = ("page", "heading", "sheet", "slide", "section")
CONTEXTUAL_REFERENCE_PATTERN = re.compile(
    r"\b(?:it|they|them|their|these|those|this|that|same|previous|last|former|latter|"
    r"earlier|above|instead)\b|\bwhat about\b",
    re.IGNORECASE,
)
ProgressCallback = Callable[[str], Awaitable[None]]


def hr_context_required(question: str) -> bool:
    return classify_hr_intent(question) in ("employee", "combined")


def _generation_employee_context(hr_context: dict[str, Any]) -> dict[str, Any] | None:
    calculations = hr_context.get("calculations")
    if not calculations and not hr_context.get("uncertainty"):
        return None
    context: dict[str, Any] = {
        "intent": hr_context.get("intent"),
        "calculations": calculations if isinstance(calculations, list) else [],
    }
    if isinstance(hr_context.get("uncertainty"), str):
        context["uncertainty"] = hr_context["uncertainty"]
    return context


def _format_employee_calculations(hr_context: dict[str, Any]) -> str:
    calculations = hr_context.get("calculations")
    if not isinstance(calculations, list):
        calculations = []

    pending_lines: list[str] = []
    balance_lines: list[str] = []
    other_lines: list[str] = []
    category_names = {"annual": "annual", "sick": "sick", "casual": "casual"}

    for calculation in calculations:
        if not isinstance(calculation, dict):
            continue
        category = calculation.get("category")
        if calculation.get("calculation_type") == "pending_leave":
            if isinstance(category, str) and category in category_names:
                count = calculation.get("pending_request_count")
                pending_days = calculation.get("pending_days")
                if isinstance(count, int) and isinstance(pending_days, str):
                    request_word = "request" if count == 1 else "requests"
                    pending_lines.append(
                        f"You have {count} pending {category_names[category]} leave "
                        f"{request_word} ({pending_days} days). Pending requests are not "
                        "approved and are not deducted from your available balance."
                    )
            continue
        if calculation.get("status") != "calculated":
            if (
                isinstance(category, str)
                and category in category_names
                and isinstance(calculation.get("uncertainty"), str)
            ):
                balance_lines.append(
                    f"Your {category_names[category]} leave balance could not be calculated: "
                    f"{calculation['uncertainty']}"
                )
            continue
        if isinstance(category, str) and category in category_names:
            category_label = category_names[category]
            available = calculation.get("actual_available_days")
            entitlement = calculation.get("entitlement_days")
            carry_forward = calculation.get("carry_forward_days")
            used = calculation.get("approved_used_days")
            encashed = calculation.get("encashed_days")
            if all(isinstance(value, str) for value in (available, entitlement, used, encashed)):
                carry = carry_forward if isinstance(carry_forward, str) else "0"
                balance_lines.append(
                    f"Your actual {category_label} leave balance is {available} days "
                    f"({entitlement} entitlement + {carry} carry-forward - {used} approved "
                    f"used - {encashed} encashed), using the entitlement recorded in your "
                    "employee profile. Ask HR to reconcile it if the handbook states a "
                    "different entitlement."
                )
        elif "late_arrival_count" in calculation:
            other_lines.append(
                f"You had {calculation['late_arrival_count']} recorded late arrival(s) "
                f"from {calculation.get('period_start')} to {calculation.get('period_end')}."
            )
        elif "probation_completed" in calculation:
            completion = (
                "completed"
                if calculation["probation_completed"]
                else "not completed"
            )
            other_lines.append(
                f"Your probation is {completion}; the recorded end date is "
                f"{calculation.get('probation_end_date')}."
            )
        elif "eligible" in calculation and "maximum_amount" in calculation:
            eligibility = "eligible" if calculation["eligible"] else "not currently eligible"
            amount = calculation.get("maximum_amount")
            amount_text = f"; the policy maximum is {amount}" if amount is not None else ""
            other_lines.append(
                f"The salary-advance advisory result is that you are {eligibility}"
                f"{amount_text}. This is not an approval."
            )

    lines = pending_lines + balance_lines + other_lines
    if lines:
        return "Based on your employee profile: " + " ".join(lines)

    uncertainty = hr_context.get("uncertainty")
    if isinstance(uncertainty, str) and uncertainty:
        return f"I couldn’t calculate this from your employee profile: {uncertainty}"
    for calculation in calculations:
        if isinstance(calculation, dict) and isinstance(calculation.get("uncertainty"), str):
            return (
                "I couldn’t calculate this from your employee profile: "
                f"{calculation['uncertainty']}"
            )
    return ""


def _combine_employee_answer(document_answer: str, employee_answer: str) -> str:
    if document_answer in (
        "I couldn’t find relevant indexed documents to answer this question.",
        "I couldn’t verify an answer from the available document evidence.",
    ):
        return employee_answer
    return f"{document_answer}\n\n{employee_answer}"


def _citation_excerpt(content: str, quotes: list[str]) -> str | None:
    normalized_content = " ".join(content.split())
    excerpts: list[str] = []
    for quote in quotes:
        start = normalized_content.find(quote)
        if start < 0:
            return None
        end = start + len(quote)
        padding = max(0, EXCERPT_LENGTH - len(quote)) // 2
        excerpt_start = max(0, start - padding)
        excerpt_end = min(len(normalized_content), end + padding)
        excerpt = normalized_content[excerpt_start:excerpt_end]
        if excerpt_start:
            excerpt = f"… {excerpt}"
        if excerpt_end < len(normalized_content):
            excerpt = f"{excerpt} …"
        if excerpt not in excerpts:
            excerpts.append(excerpt)
    return " ".join(excerpts)


def _response_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="A retrieval service returned invalid data.",
        ) from exc


async def _has_document_access(
    organization_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> bool:
    for permission in ("documents.read", "documents.manage"):
        response = await supabase_request(
            "POST",
            "/rest/v1/rpc/has_org_permission",
            user.access_token,
            settings,
            json_body={
                "p_organization_id": str(organization_id),
                "p_permission_key": permission,
            },
        )
        if response.status_code == 401:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired access token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if response.status_code == 403:
            raise HTTPException(status_code=403, detail="Document access is not permitted.")
        if response.status_code >= 500:
            logger.error("Supabase permission check returned status %s", response.status_code)
            raise HTTPException(status_code=503, detail="Document permissions are unavailable.")
        if response.status_code != 200:
            logger.error("Supabase permission check returned status %s", response.status_code)
            raise HTTPException(
                status_code=503,
                detail="Document permissions could not be checked.",
            )
        has_permission = _response_json(response)
        if not isinstance(has_permission, bool):
            raise HTTPException(
                status_code=502,
                detail="Supabase returned invalid document permissions.",
            )
        if has_permission:
            return True
    return False


async def _ensure_conversation_access(
    organization_id: UUID,
    conversation_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> None:
    response = await supabase_request(
        "GET",
        "/rest/v1/conversations"
        f"?select=id&id=eq.{conversation_id}&organization_id=eq.{organization_id}",
        user.access_token,
        settings,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Conversation access is not permitted.")
    if response.status_code >= 500:
        logger.error("Supabase conversation lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")
    if response.status_code != 200:
        logger.error("Supabase conversation lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")
    payload = _response_json(response)
    if (
        not isinstance(payload, list)
        or not payload
        or not isinstance(payload[0], dict)
        or payload[0].get("id") != str(conversation_id)
    ):
        raise HTTPException(status_code=404, detail="Conversation was not found.")


async def _load_recent_user_questions(
    organization_id: UUID,
    conversation_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> list[str]:
    query = urlencode(
        {
            "select": "role,content",
            "organization_id": f"eq.{organization_id}",
            "conversation_id": f"eq.{conversation_id}",
            "role": "eq.user",
            "order": "position.desc",
            "limit": str(settings.conversation_context_max_messages),
        }
    )
    response = await supabase_request(
        "GET",
        f"/rest/v1/messages?{query}",
        user.access_token,
        settings,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Conversation access is not permitted.")
    if response.status_code >= 500:
        logger.error("Supabase conversation context returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")
    if response.status_code != 200:
        logger.error("Supabase conversation context returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")

    payload = _response_json(response)
    if not isinstance(payload, list) or len(payload) > settings.conversation_context_max_messages:
        raise HTTPException(
            status_code=502,
            detail="Supabase returned invalid conversation context.",
        )

    previous_questions: list[str] = []
    remaining_chars = settings.conversation_context_max_chars
    for row in payload:
        if (
            not isinstance(row, dict)
            or row.get("role") != "user"
            or not isinstance(row.get("content"), str)
        ):
            raise HTTPException(
                status_code=502,
                detail="Supabase returned invalid conversation context.",
            )
        content = " ".join(row["content"].split())
        if not content:
            continue
        bounded_content = content[-remaining_chars:]
        previous_questions.append(bounded_content)
        remaining_chars -= len(bounded_content)
        if remaining_chars <= 0:
            break
    previous_questions.reverse()
    return previous_questions


async def _persist_exchange(
    organization_id: UUID,
    conversation_id: UUID | None,
    question: str,
    answer: str,
    citations: list[dict[str, Any]],
    user: AuthenticatedUser,
    settings: Settings,
    request_id: UUID | None = None,
) -> tuple[UUID, bool, UUID | None]:
    rpc_name = (
        "append_conversation_exchange_idempotent"
        if request_id is not None
        else "append_conversation_exchange"
    )
    request_body: dict[str, Any] = {
        "p_organization_id": str(organization_id),
        "p_conversation_id": str(conversation_id) if conversation_id else None,
        "p_title": question[:120],
        "p_question": question,
        "p_answer": answer,
        "p_citations": [
            {"source_id": citation["source_id"], "chunk_id": citation["chunk_id"]}
            for citation in citations
        ],
    }
    if request_id is not None:
        request_body["p_request_id"] = str(request_id)
    response = await supabase_request(
        "POST",
        f"/rest/v1/rpc/{rpc_name}",
        user.access_token,
        settings,
        json_body=request_body,
        timeout=15.0,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Conversation access is not permitted.")
    if response.status_code == 404:
        raise HTTPException(
            status_code=503,
            detail="Conversation storage is unavailable. Verify that migration 008 was applied.",
        )
    if response.status_code >= 500:
        logger.error("Supabase conversation write returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history could not be saved.")
    if response.status_code != 200:
        logger.error("Supabase conversation write returned status %s", response.status_code)
        raise HTTPException(status_code=502, detail="Conversation history could not be saved.")

    payload = _response_json(response)
    if request_id is not None:
        if not isinstance(payload, dict):
            raise HTTPException(
                status_code=502,
                detail="Supabase returned an invalid conversation exchange result.",
            )
        try:
            saved_conversation_id = UUID(payload["conversation_id"])
            assistant_message_id = UUID(payload["assistant_message_id"])
            replayed = payload["replayed"]
            if not isinstance(replayed, bool):
                raise ValueError("Invalid idempotency state.")
            return saved_conversation_id, replayed, assistant_message_id
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Supabase returned an invalid conversation exchange result.",
            ) from exc
    try:
        return UUID(payload), False, None
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Supabase returned an invalid conversation identifier.",
        ) from exc


async def _load_persisted_exchange(
    organization_id: UUID,
    conversation_id: UUID,
    assistant_message_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any]:
    message_response = await supabase_request(
        "GET",
        "/rest/v1/messages?"
        + urlencode(
            {
                "select": "id,content",
                "organization_id": f"eq.{organization_id}",
                "id": f"eq.{assistant_message_id}",
            }
        ),
        user.access_token,
        settings,
    )
    if message_response.status_code != 200:
        logger.error(
            "Supabase idempotent exchange lookup returned status %s",
            message_response.status_code,
        )
        raise HTTPException(status_code=503, detail="Saved conversation history is unavailable.")
    messages = _response_json(message_response)
    if (
        not isinstance(messages, list)
        or len(messages) != 1
        or not isinstance(messages[0], dict)
        or messages[0].get("id") != str(assistant_message_id)
        or not isinstance(messages[0].get("content"), str)
    ):
        raise HTTPException(status_code=502, detail="Supabase returned invalid saved history.")

    citations_response = await supabase_request(
        "GET",
        "/rest/v1/message_citations?"
        + urlencode(
            {
                "select": (
                    "source_id,chunk_id,document_id,version_id,title,file_name,"
                    "version_number,chunk_index,location,excerpt"
                ),
                "organization_id": f"eq.{organization_id}",
                "message_id": f"eq.{assistant_message_id}",
                "order": "source_id.asc",
            }
        ),
        user.access_token,
        settings,
    )
    if citations_response.status_code != 200:
        logger.error(
            "Supabase saved citation lookup returned status %s",
            citations_response.status_code,
        )
        raise HTTPException(status_code=503, detail="Saved answer sources are unavailable.")
    citation_rows = _response_json(citations_response)
    if not isinstance(citation_rows, list) or len(citation_rows) > RETRIEVAL_LIMIT:
        raise HTTPException(status_code=502, detail="Supabase returned invalid saved citations.")

    citations: list[dict[str, Any]] = []
    for row in citation_rows:
        if not isinstance(row, dict):
            raise HTTPException(
                status_code=502, detail="Supabase returned invalid saved citations."
            )
        try:
            citations.append(
                {
                    "source_id": row["source_id"],
                    "chunk_id": str(UUID(row["chunk_id"])) if row["chunk_id"] else None,
                    "document_id": str(UUID(row["document_id"])),
                    "version_id": str(UUID(row["version_id"])),
                    "title": row["title"],
                    "file_name": row["file_name"],
                    "version_number": row["version_number"],
                    "chunk_index": row["chunk_index"],
                    "location": row["location"],
                    "excerpt": row["excerpt"],
                }
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Supabase returned invalid saved citation metadata.",
            ) from exc
    answer = messages[0]["content"]
    return {
        "conversation_id": str(conversation_id),
        "answer": answer,
        "citations": citations,
        "evidence_status": (
            "grounded"
            if citations
            else "personalized"
            if "Based on your employee profile:" in answer
            else "insufficient"
        ),
        "follow_up_questions": [],
    }


def _validate_search_results(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or len(payload) > RETRIEVAL_LIMIT:
        raise HTTPException(status_code=502, detail="Supabase returned invalid search results.")

    results: list[dict[str, Any]] = []
    required_strings = ("content", "document_title", "file_name")
    required_uuids = ("chunk_id", "document_id", "version_id")
    for row in payload:
        if not isinstance(row, dict):
            raise HTTPException(status_code=502, detail="Supabase returned invalid search results.")
        try:
            for field in required_uuids:
                UUID(row[field])
            if any(not isinstance(row.get(field), str) for field in required_strings):
                raise ValueError("Invalid source text.")
            if (
                not isinstance(row.get("chunk_index"), int)
                or not isinstance(row.get("version_number"), int)
                or not isinstance(row.get("metadata"), dict)
            ):
                raise ValueError("Invalid source metadata.")
            similarity = row.get("similarity")
            rank_score = row.get("rank_score")
            if (
                similarity is not None
                and (
                    not isinstance(similarity, int | float)
                    or isinstance(similarity, bool)
                    or not isfinite(similarity)
                    or not 0 <= similarity <= 1
                )
            ) or (
                not isinstance(rank_score, int | float)
                or isinstance(rank_score, bool)
                or not isfinite(rank_score)
                or rank_score < 0
            ):
                raise ValueError("Invalid search score.")
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Supabase returned invalid document source metadata.",
            ) from exc
        results.append(row)
    return results


async def _search_query(
    organization_id: UUID,
    query: str,
    user: AuthenticatedUser,
    settings: Settings,
) -> list[dict[str, Any]]:
    try:
        query_embedding = await embed_search_query(query, settings)
    except IngestionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.public_message) from exc

    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/search_document_chunks",
        user.access_token,
        settings,
        json_body={
            "p_organization_id": str(organization_id),
            "p_query": query,
            "p_query_embedding": json.dumps(
                query_embedding,
                separators=(",", ":"),
                allow_nan=False,
            ),
            "p_match_count": RETRIEVAL_LIMIT,
            "p_min_similarity": 0.25,
        },
        timeout=30.0,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Document access is not permitted.")
    if response.status_code >= 500:
        logger.error("Supabase search RPC returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Document search is unavailable.")
    if response.status_code != 200:
        logger.error("Supabase search RPC returned status %s", response.status_code)
        raise HTTPException(
            status_code=503,
            detail="Document search is unavailable. Verify that migration 007 was applied.",
        )
    return _validate_search_results(_response_json(response))


def _query_term_coverage(query: str, matches: list[dict[str, Any]]) -> float:
    query_terms = {token.casefold() for token in re.findall(r"[\w]+", query) if len(token) > 2}
    if not query_terms:
        return 0.0
    content_terms = {
        token.casefold()
        for row in matches[:3]
        for token in re.findall(r"[\w]+", row["content"])
        if len(token) > 2
    }
    return len(query_terms & content_terms) / len(query_terms)


def _needs_corrective_search(query: str, matches: list[dict[str, Any]]) -> bool:
    if not matches:
        return True
    top_similarity = matches[0].get("similarity")
    if isinstance(top_similarity, int | float) and top_similarity < 0.5:
        return True
    if top_similarity is None:
        return _query_term_coverage(query, matches) < 0.2
    return False


def _merge_search_results(
    result_sets: list[list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}
    similarities: dict[str, list[float]] = {}
    for results in result_sets:
        for rank, row in enumerate(results, start=1):
            chunk_id = row["chunk_id"]
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (60 + rank)
            similarity = row.get("similarity")
            if isinstance(similarity, int | float):
                similarities.setdefault(chunk_id, []).append(float(similarity))
            if chunk_id not in merged:
                merged[chunk_id] = row

    ranked_ids = sorted(
        merged,
        key=lambda chunk_id: (
            scores[chunk_id],
            max(similarities.get(chunk_id, [0.0])),
            chunk_id,
        ),
        reverse=True,
    )
    return [merged[chunk_id] for chunk_id in ranked_ids[:RETRIEVAL_LIMIT]]


def _citation_location(metadata: dict[str, Any]) -> dict[str, str | int]:
    return {
        key: metadata[key]
        for key in LOCATION_FIELDS
        if isinstance(metadata.get(key), str | int) and not isinstance(metadata.get(key), bool)
    }


async def _lookup_exchange_request(
    organization_id: UUID,
    request_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> tuple[UUID, UUID] | None:
    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/get_conversation_exchange_request",
        user.access_token,
        settings,
        json_body={
            "p_organization_id": str(organization_id),
            "p_request_id": str(request_id),
        },
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Conversation access is not permitted.")
    if response.status_code == 404:
        raise HTTPException(
            status_code=503,
            detail=(
                "Idempotent conversation storage is unavailable. Verify that migration 014 "
                "was applied."
            ),
        )
    if response.status_code != 200:
        logger.error("Supabase exchange lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")
    payload = _response_json(response)
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="Supabase returned invalid saved history.")
    try:
        return UUID(payload["conversation_id"]), UUID(payload["assistant_message_id"])
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=502, detail="Supabase returned invalid saved history."
        ) from exc


async def _load_original_question(
    organization_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    user: AuthenticatedUser,
    settings: Settings,
) -> str:
    response = await supabase_request(
        "GET",
        "/rest/v1/messages?"
        + urlencode(
            {
                "select": "id,role,content",
                "organization_id": f"eq.{organization_id}",
                "conversation_id": f"eq.{conversation_id}",
                "id": f"eq.{message_id}",
            }
        ),
        user.access_token,
        settings,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code != 200:
        logger.error("Supabase question lookup returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="Conversation history is unavailable.")
    payload = _response_json(response)
    if (
        not isinstance(payload, list)
        or len(payload) != 1
        or not isinstance(payload[0], dict)
        or payload[0].get("role") != "user"
        or not isinstance(payload[0].get("content"), str)
    ):
        raise HTTPException(status_code=404, detail="The question to regenerate was not found.")
    return payload[0]["content"]


async def _persist_regenerated_answer(
    organization_id: UUID,
    conversation_id: UUID,
    user_message_id: UUID,
    answer: str,
    citations: list[dict[str, Any]],
    user: AuthenticatedUser,
    settings: Settings,
) -> None:
    response = await supabase_request(
        "POST",
        "/rest/v1/rpc/regenerate_conversation_answer",
        user.access_token,
        settings,
        json_body={
            "p_organization_id": str(organization_id),
            "p_conversation_id": str(conversation_id),
            "p_user_message_id": str(user_message_id),
            "p_answer": answer,
            "p_citations": [
                {"source_id": citation["source_id"], "chunk_id": citation["chunk_id"]}
                for citation in citations
            ],
        },
        timeout=15.0,
    )
    if response.status_code == 401:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Conversation access is not permitted.")
    if response.status_code != 200:
        logger.error("Supabase answer regeneration returned status %s", response.status_code)
        raise HTTPException(status_code=503, detail="The saved answer could not be updated.")


async def answer_from_documents(
    organization_id: UUID,
    question: str,
    user: AuthenticatedUser,
    settings: Settings,
    conversation_id: UUID | None = None,
    progress: ProgressCallback | None = None,
    request_id: UUID | None = None,
    regenerate_user_message_id: UUID | None = None,
) -> dict[str, Any]:
    async def report(stage: str) -> None:
        if progress is not None:
            await progress(stage)

    if not await _has_document_access(organization_id, user, settings):
        raise HTTPException(
            status_code=403,
            detail="Document access is required to search this organization.",
        )
    await report("checking_access")
    if conversation_id is not None:
        await _ensure_conversation_access(organization_id, conversation_id, user, settings)

    if regenerate_user_message_id is not None:
        if conversation_id is None:
            raise HTTPException(
                status_code=422,
                detail="A conversation is required to regenerate a saved answer.",
            )
        question = await _load_original_question(
            organization_id,
            conversation_id,
            regenerate_user_message_id,
            user,
            settings,
        )
    if request_id is not None and regenerate_user_message_id is None:
        saved_exchange = await _lookup_exchange_request(
            organization_id,
            request_id,
            user,
            settings,
        )
        if saved_exchange is not None:
            await report("loading_saved_answer")
            return await _load_persisted_exchange(
                organization_id,
                saved_exchange[0],
                saved_exchange[1],
                user,
                settings,
            )

    try:
        hr_context = await orchestrate_hr_context(
            organization_id,
            question,
            user,
            settings,
        )
    except HTTPException as exc:
        logger.info("Employee HR context unavailable: status=%s", exc.status_code)
        if hr_context_required(question):
            raise
        hr_context = {"intent": "policy", "profile": None, "calculations": []}
    except Exception:
        logger.info("Employee HR context could not be loaded.", exc_info=True)
        if hr_context_required(question):
            raise HTTPException(
                status_code=503,
                detail="Employee HR information is unavailable; the personalized answer "
                "could not be verified.",
            ) from None
        hr_context = {"intent": "policy", "profile": None, "calculations": []}

    if not settings.google_embedding_external_enabled:
        raise HTTPException(
            status_code=503,
            detail="External Gemini query embedding is disabled. Enable it only after reviewing "
            "the query data-processing disclosure.",
        )
    validate_generation_configuration(settings)

    retrieval_query = question
    previous_questions: list[str] = []
    if conversation_id is not None and CONTEXTUAL_REFERENCE_PATTERN.search(question):
        previous_questions = await _load_recent_user_questions(
            organization_id,
            conversation_id,
            user,
            settings,
        )
    contextual_question: str | None = None
    if previous_questions:
        contextual_question = await rewrite_contextual_query(
            question,
            previous_questions,
            settings,
        )
        retrieval_query = contextual_question

    await report("searching_documents")
    result_sets = [await _search_query(organization_id, retrieval_query, user, settings)]
    if _needs_corrective_search(retrieval_query, result_sets[0]):
        await report("refining_search")
        alternatives = await expand_retrieval_queries(
            question,
            retrieval_query,
            settings,
        )
        for alternative in alternatives[: MAX_SEARCH_QUERIES - 1]:
            result_sets.append(await _search_query(organization_id, alternative, user, settings))
    matches = _merge_search_results(result_sets)
    employee_answer = _format_employee_calculations(hr_context)

    if not matches:
        answer = employee_answer or (
            "I couldn’t find relevant indexed documents to answer this question."
        )
        citations: list[dict[str, Any]] = []
        follow_up_questions: list[str] = []
        evidence_status = "personalized" if employee_answer else "insufficient"
    else:
        await report("checking_evidence")
        sources = [
            {
                "source_id": f"S{index}",
                "title": row["document_title"],
                "file_name": row["file_name"],
                "version_number": row["version_number"],
                "chunk_index": row["chunk_index"],
                "location": _citation_location(row["metadata"]),
                "excerpt": row["content"][:CONTEXT_LENGTH],
            }
            for index, row in enumerate(matches, start=1)
        ]
        employee_context = _generation_employee_context(hr_context)
        if contextual_question:
            if employee_context:
                grounded_answer = await generate_grounded_answer(
                    question,
                    sources,
                    settings,
                    contextual_question=contextual_question,
                    employee_context=employee_context,
                )
            else:
                grounded_answer = await generate_grounded_answer(
                    question,
                    sources,
                    settings,
                    contextual_question=contextual_question,
                )
        elif employee_context:
            grounded_answer = await generate_grounded_answer(
                question,
                sources,
                settings,
                employee_context=employee_context,
            )
        else:
            grounded_answer = await generate_grounded_answer(question, sources, settings)
        answer = grounded_answer.answer
        if employee_answer:
            answer = _combine_employee_answer(answer, employee_answer)
        follow_up_questions = grounded_answer.follow_up_questions
        source_by_id = {source["source_id"]: source for source in sources}
        citations = []
        for source_id in cited_source_ids(answer, len(sources)):
            source = source_by_id[source_id]
            row = matches[int(source_id[1:]) - 1]
            excerpt = _citation_excerpt(
                row["content"],
                grounded_answer.source_quotes.get(source_id, []),
            )
            if excerpt is None:
                logger.warning(
                    "Omitting citation %s because its quote did not match retrieved content.",
                    source_id,
                )
                continue
            citations.append(
                {
                    "source_id": source_id,
                    "chunk_id": row["chunk_id"],
                    "document_id": row["document_id"],
                    "version_id": row["version_id"],
                    "title": row["document_title"],
                    "file_name": row["file_name"],
                    "version_number": row["version_number"],
                    "chunk_index": row["chunk_index"],
                    "location": source["location"],
                    "excerpt": excerpt,
                }
            )
        valid_source_ids = {citation["source_id"] for citation in citations}
        answer = re.sub(
            r"\s*\[(S\d+)\]",
            lambda match: match.group(0) if match.group(1) in valid_source_ids else "",
            answer,
        )
        if valid_source_ids:
            evidence_status = (
                "grounded"
                if isinstance(matches[0].get("similarity"), int | float)
                and matches[0]["similarity"] >= 0.5
                else "limited"
            )
        else:
            evidence_status = "personalized" if employee_answer else "insufficient"
            follow_up_questions = []

    await report("saving_answer")
    if regenerate_user_message_id is not None and conversation_id is not None:
        await _persist_regenerated_answer(
            organization_id,
            conversation_id,
            regenerate_user_message_id,
            answer,
            citations,
            user,
            settings,
        )
        saved_conversation_id = conversation_id
    else:
        saved_conversation_id, replayed, assistant_message_id = await _persist_exchange(
            organization_id,
            conversation_id,
            question,
            answer,
            citations,
            user,
            settings,
            request_id,
        )
        if replayed and assistant_message_id is not None:
            return await _load_persisted_exchange(
                organization_id,
                saved_conversation_id,
                assistant_message_id,
                user,
                settings,
            )
    return {
        "conversation_id": str(saved_conversation_id),
        "answer": answer,
        "citations": citations,
        "evidence_status": evidence_status,
        "follow_up_questions": follow_up_questions,
    }
