# CompanyBrain Agentic Architecture Assessment

## Assessment scope and repository state

This assessment is based on the checked-out application and SQL artifacts, not on features
described only in the product prompt or documentation. The repository currently has no
`supabase/migrations/` directory and no individual migration files. The ordered schema is present
as `supabase/complete_setup.sql`; `backend/alembic/versions/` is empty. The Supabase README
references individual SQL migration files that are not present in this checkout.

The working tree initially reported the project files as untracked. No existing application code
was changed while performing this assessment. The local `.env` and `backend/.env.worker` were
not opened or copied into this document.

## 1. Existing architecture and execution flow

### Question lifecycle

1. The workspace chat is rendered by `frontend/app/workspace/chats/page.tsx` and the shared
   `DocumentLibrary` component in `frontend/app/workspace/document-library.tsx`.
2. The browser obtains the current Supabase session and posts the question and optional
   `conversation_id` to `frontend/app/api/organizations/[organizationId]/ask/route.ts`.
3. That Next.js route checks the Supabase user/session and forwards the request to FastAPI.
4. `backend/app/routers/retrieval.py` validates the organization UUID, question length/content,
   and optional conversation UUID, and requires `get_current_user`.
5. `backend/app/auth.py` verifies the bearer access token against Supabase Auth and retains that
   request's token for downstream user-scoped PostgREST calls.
6. `backend/app/retrieval/service.py` checks `documents.read` or `documents.manage` with the
   caller's JWT before embedding or retrieval. For an existing conversation it checks that the
    caller can read the organization-scoped conversation before any external model call. For
    referential follow-ups, it now loads a bounded set of prior user questions through the same
    caller JWT and message RLS.
7. When a referential follow-up has prior user-question context, the service invokes the
    consent-gated `rewrite_contextual_query` stage. It uses the rewritten query for retrieval while
    retaining the original question for answer generation and persistence.
8. Query embedding uses `backend/app/ingestion/embeddings.py`. The service invokes the
    `search_document_chunks` RPC with the caller's JWT; this PostgreSQL invoker-rights function
    performs vector and full-text search and returns ready chunks allowed by RLS.
9. `backend/app/retrieval/generation.py` sends the question, optional contextualized query, and
    bounded retrieved excerpts to Gemini. It treats document text as untrusted, builds claims from
    JSON output, maps claims to
    retrieved sources, and the retrieval service retains citations only when their evidence quotes
    match the retrieved content.
10. `append_conversation_exchange` atomically persists the original user question, complete
    assistant answer, and validated citation identifiers/snapshots. The response is returned only
    after this write succeeds.
11. The frontend refreshes the conversation list and loads ordered messages and citation snapshots
    through its authenticated Supabase client, subject to database RLS.

### Document ingestion lifecycle

The UI uploads document metadata and bytes through the user's Supabase session and private Storage
bucket. `backend/app/routers/ingestion.py` and `backend/app/ingestion/service.py` check
`documents.manage`, validate the version/path, and enqueue a durable job under the user's JWT.
`backend/app/worker.py` separately claims a leased job with a service-role credential, validates
the tenant/document/version object path, downloads the file, extracts/chunks it, embeds batches,
and writes/finalizes through worker-only RPCs. The worker SQL checks role, lease, worker ID, and
the original job creator's current management permission.

## 2. Existing features that are implemented

- Supabase Auth with Next.js SSR cookie handling and server-verified claims.
- FastAPI bearer-token verification against Supabase Auth; permission checks use the same
  request's user JWT.
- Organization membership and permission checks, default role seeding, and RLS.
- Organization-scoped document metadata, immutable versions, private Storage, signed downloads,
  and supported text previews.
- Document ingestion for PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain text; extraction,
  chunking, hashes, 768-dimensional embeddings, and durable indexing jobs.
- Gemini query/document embedding and grounded answer generation, both gated by explicit external
  processing configuration.
- Contextual rewriting of referential follow-ups using a configurable, bounded set of prior user
  questions read under message RLS. Rewriting uses the generation consent gate and does not use
  prior assistant answers as factual evidence.
- PostgreSQL/pgvector semantic and English full-text retrieval with reciprocal-rank fusion (RRF).
- Persistent owner-scoped conversations, ordered messages, bounded citation snapshots, and an
  atomic exchange append RPC.
- Citation validation against retrieved source IDs and retrieved text; no citation is persisted
  unless the corresponding chunk remains ready.
- Organization administration for memberships/roles, invitation batches, indexing status, and
  audit-history display.
- Backend tests cover auth, permission denial, ingestion, worker safeguards, retrieval,
  citations, and bulk invitations. The frontend package has no test script or frontend test suite.

## 3. Existing features that are partially implemented

- **Conversation context:** the question endpoint now resolves common referential follow-ups from
  bounded prior user questions. It does not summarize long conversations, use prior assistant
  answers as evidence, or understand arbitrary conversational intent.
- **Citation interaction:** source labels jump to expandable citation snapshots with excerpts and
  page/section metadata. There is no citation-triggered authorized preview; the separate document
  library preview uses short-lived signed Storage links.
- **Answer formatting:** the chat renderer supports paragraphs, simple lists, bold text, and
  citation markers. It is not a general Markdown renderer and does not render code blocks or tables.
- **Search/generation validation:** retrieval is bounded and generation claims are mapped to
  sources; there is no evidence sufficiency/conflict evaluator, corrective retrieval, reranker, or
  multi-query strategy.
- **Auditability/observability:** SQL triggers record entity metadata and the worker logs job
  lifecycle/errors without document contents. There is no request-level timing, token/cost
  accounting, model usage record, retrieval evaluation dataset, or provider benchmark harness.
- **Administration/service credentials:** the isolated indexing worker uses a service-role key as
  intended. The API also supports a server-only service-role key for bulk invitations, so the
  README/architecture statements that the API never uses one are stale.

## 4. Missing capabilities

- Broader intent classification, query expansion, ambiguity/clarification handling, and contextual
  reasoning beyond referential follow-ups.
- Bounded multi-step orchestration and controlled tool registry.
- Rolling summaries and memory beyond the bounded previous-user-question window.
- Evidence sufficiency/conflict evaluation and corrective retrieval.
- Pluggable generation and reranking provider abstractions, task model selection, and provider
  comparison tooling.
- Progressive answer streaming, cancellation, and reconnect/idempotency behavior.
- Follow-up suggestions, response regeneration, helpfulness feedback, and conversation renaming.
- Citation-to-preview experience that revalidates current access.
- Complete Markdown/code/table rendering.
- Model usage, latency, cost, retrieval-quality measurements, and a repeatable RAG evaluation set.
- Document-level grants/classifications as actual database-enforced policy. The access-control
  guide describes these concepts, but the present schema has organization-level permission
  checks; `documents` has no classification column and there are no document grant tables.

## 5. Security and authorization observations

- `private.has_org_permission` derives access from an active membership, assigned role, and explicit
  permission grant. Default roles are not granted `documents.read` or `documents.manage`.
- `public.search_document_chunks` is `SECURITY INVOKER`, verifies the organization permission,
  restricts to ready versions and the requested organization, and is callable by authenticated
  users but not anonymous users.
- RLS is enabled and forced for the exposed application tables. Storage is private and its
  policies use organization permission checks.
- Conversation reads require both conversation ownership and current organization-level document
  permission. The append function is `SECURITY DEFINER` with an empty search path and validates
  owner, organization access, citation count, and ready source chunks.
- Follow-up context reads select only prior `user` messages, via the caller JWT, after checking
  conversation access; message RLS applies ownership and the current organization permission.
  The configured message and character budgets bound data sent to query rewriting.
- Worker RPCs are restricted to `service_role`; job lease and original creator authorization are
  revalidated at worker operation time.
- The application has no document-level allow/deny or classification enforcement despite the
  policy concepts described in `docs/ACCESS_CONTROL.md`. Do not claim those controls are active or
  extend the LLM's access scope until actual RLS/RPC policies are designed and applied.
- Conversation citation excerpts are retained as snapshots, so their current protection is
  owner plus organization permission, not a document-specific recheck. If document-level grants
  are introduced, history reads and context construction must revalidate each cited document.
- External query embedding and generation are independently gated. Any query-rewrite or
  conversation-context model call must remain behind an applicable external-processing opt-in.
- The API and frontend logs must not include request tokens, secrets, or document bodies.

## 6. Database and migration observations

- `supabase/complete_setup.sql` combines source migrations 001–012 in order. It provisions the
  identity/role model, document catalog/versioning, processing jobs/chunks, RRF search, persistent
  conversations/citations, audit events, worker leases/retries, and document deletion.
- The combined SQL uses private-schema authorization helpers with fixed empty search paths.
  Search runs as invoker; atomic conversation writes, protected worker operations, and document
  deletion use narrowly granted security-definer functions.
- Existing tables can support bounded recent-history reads; no summary or agent-run table is
  required for the first conversational improvement.
- The Supabase README says to apply individual migration files for incremental upgrades, but that
  directory/files are absent. The combined script is explicitly fresh-project-only; it must not be
  rerun on an existing project. This is a migration-operability blocker for deploying future SQL
  changes until incremental scripts are restored or the owner supplies the applied migration
  state.
- The combined SQL header now correctly identifies migrations 001–012.
- `backend/alembic/versions/` is empty; Supabase SQL, not Alembic, is the operative database
  schema.

## 7. Frontend interaction limitations

- The existing chat is embedded in the large `DocumentLibrary` component, which also owns document
  upload, history, preview, and organization selection. Extend it cautiously; extracting
  chat-specific subcomponents may be warranted only when adding the streaming UX.
- The question route and API expect a complete JSON response. No SSE or streamed response path
  exists.
- Messages are only rendered after the response completes and is persisted. There are basic
  searching/loading/error states, but no streaming stages or stop control.
- Citations expand to show excerpts, but do not open the corresponding source preview. No response
  copy/regenerate/feedback controls or generated follow-up prompts are present.
- The custom answer renderer is intentionally small; there is no Markdown rendering dependency.
- Existing state uses React hooks and request-generation refs to discard stale organization/history
  requests. Keep that concurrency behavior when adding `AbortController`/stream state.
- CSS is a single `frontend/app/globals.css` file with established workspace/chat styles.

## 8. Proposed target architecture

Keep the current trust boundaries and retrieval services. Add a request-scoped orchestration layer
between `backend/app/routers/retrieval.py` and `backend/app/retrieval/service.py` that:

1. Checks the same user/organization permission and conversation ownership before external calls.
2. Loads only a bounded set of recent messages with the caller's JWT and current RLS.
3. Uses conversation text only to resolve references; prior assistant answers are not evidence.
4. Rewrites a follow-up to a standalone retrieval query only when needed.
5. Runs the current RLS-protected hybrid search; optionally repeats it within a small explicit
   query/iteration limit for comparison or weak evidence.
6. Deduplicates candidates, evaluates evidence sufficiency/conflicts, and optionally invokes a
   configured reranker. The no-reranker/no-planner path remains the existing deterministic RAG
   path.
7. Generates claims only from current authorized evidence and validates citations using the current
   matching/quote rules.
8. Persists one complete exchange atomically before reporting completion. For streaming, stream
   safe status events and/or buffered text, but emit validated citations and a final success event
   only after generation validation and persistence; interrupted requests must not save partial
   assistant messages.

Use an explicit allowlisted tool registry only if orchestration truly needs model-selected tools.
The first implementation should not expose SQL, PostgREST, Storage, filesystem, role, or admin
operations to a model.

## 9. Required database changes

No schema change is required for bounded context loading, contextual query rewriting, or a
request-scoped evidence evaluator. Preserve the existing conversations/messages/citations and RLS
policies.

Potential later changes, only after operational migration files are restored:

- A rolling summary field/table with owner, organization, and current-permission RLS if summaries
  materially reduce prompt size.
- Feedback records linked to an assistant message with owner/organization-scoped RLS.
- Minimal model usage/agent run metadata, with no prompt, excerpt, token, or secret payloads.
- Document-level grants/classifications only as a separate authorization design with matching
  storage, retrieval, citation-history, and deletion policy changes.

Do not add tables solely to mirror transient orchestration state or raw tool calls.

## 10. Required API changes

- Extend `POST /api/v1/organizations/{organization_id}/ask` compatibly: retain the existing request
  fields and persisted response contract for non-streaming callers.
- Add an explicit streaming mode or sibling versioned route only after choosing its wire format,
  cancellation behavior, idempotency strategy, and final persistence event semantics.
- Keep auth, org membership/permission, conversation ownership, current evidence authorization,
  citation validation, and persistence in server-side services/RPCs.
- Add typed orchestration limits and safe status events; never return hidden reasoning or raw
  provider diagnostics.
- Add feedback/regeneration/rename endpoints only with owner checks, idempotency, rate limits, and
  an appropriate persistence contract.

## 11. Required frontend changes

- Extend the chat portion of `frontend/app/workspace/document-library.tsx` or extract focused
  chat components while preserving document library behavior and visual style.
- Add a streaming parser and abort/cancel lifecycle for the selected organization/conversation.
- Render safe status events, partial answer text, and final validated citation metadata without
  displaying partial citations as authoritative.
- Add source preview actions through an authenticated endpoint or current-session Storage request;
  never construct public/unrestricted URLs.
- Add grounded suggestions and response actions only after corresponding backend contracts exist.
- Improve Markdown only with a reviewed renderer/dependency and safe URL/HTML behavior; keep
  citations linked to server-provided source IDs.
- Keep the Next.js API proxy same-origin and ensure it forwards request cancellation and relevant
  streaming headers/body rather than buffering the entire response.

## 12. Dependency recommendations

- Do not add LangChain, LangGraph, LlamaIndex, a message broker, or another database.
- No dependency is required for a small custom orchestration layer or server-sent event framing.
- Consider a Markdown renderer only if the product chooses complete Markdown/code/table support;
  evaluate HTML sanitization, URL policy, bundle size, and citation rendering integration first.
- Keep Python dependencies in `backend/pyproject.toml` and frontend dependencies in
  `frontend/package.json`; no need for dependencies in the initial orchestration tranche.

## 13. Risks and backward-compatibility considerations

- External query rewriting introduces an additional provider call and sends user question/history
  to the configured provider. Gate it by consent, bound history, and skip it for simple questions.
- Search should use rewritten queries but the original user question must remain in message
  history and be available to answer generation.
- Any multi-query workflow must reuse the authenticated user's token and organization scope for
  every RPC, bound work/cost, and deduplicate only authorized returned chunks.
- Streaming can make persisted state inconsistent if interrupted; never persist partial assistant
  output or citations, and make retries safe against duplicate exchanges.
- Current document authorization is organization-level. The finer classification/grant matrix in
  docs is not enforced by this checkout and is a blocker for claiming document-level security.
- New database migration delivery is blocked by missing individual migration files and unknown
  remote applied state. Never apply the fresh-project combined script to upgrade a deployed
  database.
- The actual configured generation default is `gemini-3.5-flash-lite`, while some product/docs
  text says Gemini 2.5 Flash. Confirm model choice before changing it; preserve the checked-out
  default for compatible work.
- Some README and architecture statements about migration availability and API service-role use
  are stale and should be corrected alongside implementation.

## 14. Ordered implementation roadmap

| Phase | Deliverable | Existing surfaces | Database/dependency impact |
|---|---|---|---|
| A. Discovery and assessment | Completed; this document records verified flow and gaps | `README.md`, `docs/*`, `backend/app/*`, `frontend/app/*`, `supabase/complete_setup.sql`, tests | None |
| B1. Contextual follow-ups | Completed bounded history read, referential rewrite, original-question persistence, and tests | `backend/app/config.py`, `backend/app/retrieval/service.py`, `backend/app/retrieval/generation.py`, existing message RLS in `supabase/complete_setup.sql`, `backend/tests/test_document_retrieval.py`, `.env.example` | No schema/dependency change; both existing external-processing flags remain enforced |
| B2. Corrective retrieval | Bounded query list, authorized repeated hybrid RPCs, deduplication, evidence status and tests | `backend/app/retrieval/service.py`, `backend/app/ingestion/embeddings.py`, SQL `search_document_chunks` | No migration if existing RPC contract is retained; configurable limits |
| C. Provider boundary | Generation protocol and Gemini adapter; provider selection without consent bypass | `backend/app/config.py`, `backend/app/retrieval/generation.py`, tests, `.env.example` | No new provider until configured and tested; Claude requires explicit credentials/consent/config |
| D. Streaming | SSE/API contract, atomic final persistence, cancellation and reconnection tests | `backend/app/routers/retrieval.py`, retrieval service/provider, Next route, `document-library.tsx`, chat CSS | No migration if complete exchange remains atomic; no frontend framework change |
| E. Chat controls and citations | Follow-ups, copy/stop/regenerate/feedback, source preview, Markdown | `document-library.tsx`, `workspace-layout.tsx`, `globals.css`, API/RLS | Feedback persistence may need migration; preview must recheck current authorization |
| F. Evaluation and observability | Repeatable retrieval/answer dataset, safe durations/counts, provider comparisons | backend tests plus a small evaluation harness, retrieval/generation services, docs | Avoid content logging; usage table only if operationally justified |
| G. Authorization expansion (separate project decision) | Implement classifications, allow/deny grants, expiry, ownership | schema/RLS/helpers, storage policies, search RPC, citation history/preview, tests/docs | Requires restored incremental migrations and a reviewed policy model |
| H. Documentation and rollout | Corrected setup, env/API docs, migration and operational guidance | `README.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/SECURITY.md`, `supabase/README.md`, env examples | Owner applies only incremental migration after confirming remote state |

Phase B1 is the smallest safe implementation step after this assessment. It can reuse existing
RLS-protected messages and existing Gemini configuration without weakening or duplicating the
database authorization model. Streaming, alternate providers, and document-level authorization
should follow as independently tested phases rather than being combined into a high-risk rewrite.
