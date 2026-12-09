# CompanyBrain Architecture

## Product understanding
CompanyBrain is a multi-tenant enterprise knowledge platform for authorized document retrieval and grounded AI answers. It separates identity, document authorization, ingestion, retrieval, generation, and audit concerns. The LLM never decides or evaluates permissions.

## Runtime architecture

- **Next.js/React frontend:** organization document library and persistent cited-Q&A conversations.
- **FastAPI API:** validates user access tokens with Supabase Auth and uses the caller's token for authorization RPCs.
- **Supabase Auth + Supabase Postgres/pgvector:** identity, canonical data, vector/hybrid search, and Row-Level Security. The application does not use a local database.
- **Supabase Storage:** private organization document bucket with Storage object policies tied to organization permissions.
- **Document ingestion API:** FastAPI checks the caller's document-management permission and queues a job through the caller's JWT/RLS.
- **Indexing worker:** a separate process claims leased jobs from Supabase, downloads source files from the private Storage bucket, extracts/chunks/embeds them, and writes vectors through worker-only RPCs. It uses a service-role secret isolated to the worker configuration; OCR remains unsupported.
- **Workspace administration:** permission-gated member/role controls, job status, and append-oriented audit history are served from Supabase RLS. Private previews use short-lived signed Storage URLs.
- **Conversation actions:** title changes and owner-scoped feedback use authenticated PostgREST/RLS; answer regeneration uses an owner-checked RPC. The API persists answers before forwarding progress and answer events through the same-origin streaming proxy.
- **AI providers:** Gemini Embedding 2 creates document/query vectors; a Gemini or Anthropic generation adapter drafts answers from authorized retrieved passages. Embedding and each generation provider require separate explicit external-processing configuration.

```text
Browser -> Next.js (Supabase SSR/Auth)
             |-> Supabase Auth + PostgREST (user JWT, RLS)
             |-> FastAPI (validates JWT with Supabase Auth)
                       |-> Supabase Auth `/user` verification
                       |-> Supabase PostgREST RPC (same user JWT, RLS)
                       |-> Supabase Storage (private bucket, same user JWT, RLS)
                       |-> FastAPI -> Supabase durable indexing queue (user JWT/RLS)
                       |-> FastAPI retrieval -> Gemini query embedding + Gemini/Anthropic generation (explicit opt-ins)
                       |-> Supabase Postgres/pgvector and full-text hybrid search (user JWT, RLS)
Separate indexing worker -> Supabase queue/storage/chunk RPCs (isolated service-role secret)
```

## Trust boundaries
1. Browser input is untrusted.
2. User identity comes from a Supabase-verified access token; organization/department/role context comes from database rows.
3. Authorization is evaluated before retrieval in SQL and independently in application services.
4. Retrieval receives an authorization scope and can only return authorized chunks.
5. Retrieved document text is untrusted model context; prompt-injection content is never executable.
6. Citation source IDs are validated against retrieved chunks, and stored citation snapshots are
   readable only with the conversation owner's current organization-level document permission.
7. The indexing worker's service-role secret is kept out of the frontend and normal API process; job claims, leases, tenant paths, and current manager permissions are checked in database RPCs.

## RAG ingestion
Upload -> validate/type/size/MIME -> persist original -> enqueue in Supabase -> worker claims a lease -> EXTRACTING -> CHUNKING -> EMBEDDING -> INDEXING -> READY.

- PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain-text extraction is supported; scanned files requiring OCR are rejected with a clear status.
- Preserve page, heading, sheet, slide, filename, document, and version metadata.
- Use recursive, heading-aware chunking around 500 tokens with 75-token overlap.
- Store the embedding model with each chunk; the first index uses 768-dimensional Gemini Embedding 2 vectors.
- Never mix embedding models or dimensions in one vector index.
- Re-index all affected versions when embedding configuration changes.
- Keep chunks unavailable to Data API reads until indexing completes; failed jobs are retried up to their configured limit and can be queued again.
- If no worker is running, jobs remain in Supabase as queued; no local database or local broker is required.

## RAG retrieval
1. Authenticate and load the trusted identity context.
2. Verify organization-level `documents.read` or `documents.manage` before any external call.
3. For referential follow-ups, read a bounded window of earlier user questions through the caller's JWT/RLS and use the selected generation provider to rewrite a standalone retrieval query. Prior assistant answers are not used as evidence; this step requires the provider's external-processing opt-in.
4. Embed the original or contextualized query with the active compatible model.
5. Execute vector and full-text searches inside authorized document scope through an invoker-rights RPC.
6. If the first result set is weak, generate at most two bounded alternative queries, search through the same caller JWT/RLS path, then fuse and deduplicate candidates with reciprocal-rank fusion.
7. Assemble a bounded context with source metadata.
8. Generate structured claims, quote evidence, and optional follow-up questions with the selected provider.
9. Reject unsupported claims and citations that do not map to retrieved evidence.
10. Persist the user/assistant exchange and bounded citation snapshot in Supabase in one atomic RPC; request IDs make client retries idempotent.
   The conversation owner and current organization document permission are checked before write and
   again for history reads.
11. Stream progress and the validated, persisted answer through an authenticated same-origin proxy. A client disconnect cancels outstanding retrieval/generation work.

## Supabase identity and database access
- Supabase Auth issues the browser session; Next.js SSR refreshes and verifies claims.
- FastAPI validates bearer tokens by calling Supabase Auth `/auth/v1/user`. It never trusts caller-supplied role or organization claims.
- Data API calls use the user's publishable key and access token, so Postgres policies evaluate `auth.uid()` for the real user.
- Document files belong in the private `companybrain-documents` Supabase Storage bucket, with object paths scoped by organization UUID. Storage RLS checks the same user's organization permissions.
- The browser and ordinary user-data operations do not use a service-role key. The bulk-invitation API uses its server-only key only after checking the caller's `users.manage` permission; the indexing worker uses a separate isolated worker secret.
- Migrations are applied by the project owner using the ordered SQL files in `supabase/migrations/`.
- A private, non-API-exposed schema owns `SECURITY DEFINER` authorization helpers; only a safe permission-check wrapper is exposed through PostgREST.

## Implementation phases
0. Repository and architecture assessment.
1. Foundation: project structure, Supabase database schema, migrations, health checks.
2. Authentication and authorization: RBAC/ABAC, RLS, access tests.
3. Document management: organization-scoped metadata, immutable versions, and private Supabase Storage uploads/downloads are implemented; document-level permission grants remain future work.
4. RAG ingestion: text extraction, chunking, explicit Gemini embedding, processing jobs, and pgvector storage are implemented.
5. Secure retrieval and generation: RLS-scoped hybrid search and cited answers are implemented; reranking beyond reciprocal-rank fusion remains future work.
6. Chat and administration: user-owned persistent conversations, private previews, member/role administration, indexing status, and audit history are implemented.
7. Hardening: a leased Supabase-backed indexing queue and worker are implemented. OCR, deployment, backups/restore, production monitoring, and Docker remain to be configured.
