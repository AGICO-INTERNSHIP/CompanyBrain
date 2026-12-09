# Detailed Implementation Plan and Technical Decisions

## Initial dependencies

### Backend
- FastAPI, Uvicorn, Pydantic, Pydantic Settings, HTTPX
- Supabase Auth/PostgREST over the user's JWT
- Supabase Storage for private document files, authorized with the user's JWT and Storage RLS
- Google Gemini Embedding through HTTPX, and Gemini/Anthropic generation adapters; each external-processing feature is explicitly disabled by default
- pypdf, python-docx, openpyxl, python-pptx, tiktoken
- Durable Supabase-backed worker queue (implemented); OCR remains future work
- pytest, pytest-cov, httpx, Ruff

### Frontend
- Next.js 16.5, React 19, TypeScript
- TanStack Query, React Hook Form, Zod, shadcn/ui, Lucide React (Phase 6)

### Infrastructure
- Supabase Auth + PostgreSQL/pgvector
- Docker remains deferred to the final infrastructure phase; document files and the indexing queue use Supabase Storage/Postgres.

## Technical decisions

1. **PostgreSQL over a separate vector database:** keeps metadata, authorization, vector, and full-text search in one transactional system. Trade-off: tuning and operations remain one database's responsibility.
2. **Supabase Data API with per-user JWT:** RLS sees the verified user's `auth.uid()` for every request. Trade-off: application queries use PostgREST/RPC rather than arbitrary SQL; privileged provisioning remains a separate trusted operation.
3. **Background processing:** the API queues indexing jobs in Supabase. A separate worker claims leased jobs, retries failures, and writes chunks through service-role-only RPCs. Its service-role secret is isolated from the API and frontend.
4. **Provider abstraction:** separates grounded generation and query rewriting from orchestration; Gemini and Anthropic adapters are implemented. Google remains the query-embedding provider, and each generation provider has its own external-processing consent gate.
5. **Google Embedding 2 with 768 dimensions:** the initial embedding model. External processing is disabled until explicitly enabled; no local embedding fallback is implemented yet.
6. **Grounded answer generation:** the configured Gemini model (currently `gemini-3.5-flash-lite`) or Anthropic model receives the question and bounded excerpts from only the caller's authorized organization. Claims and citations are validated against retrieved evidence, corrective search is bounded, and responses are persisted idempotently before streaming.
7. **Database:** Supabase Postgres is the only project database. Local database configuration and use are intentionally excluded.

## Infrastructure status
- Supabase Auth and Supabase Postgres/pgvector are configured as the identity and database platform.
- Docker and local service containers are intentionally paused until the final infrastructure phase.
- Migrations 004–009 provision the private `companybrain-documents` bucket, Storage RLS, organization-scoped document metadata, immutable versions, durable processing jobs, chunks, pgvector/full-text search, persistent conversations, and audit history.
- The workspace provides authenticated uploads, version history, signed downloads, and indexing controls. Document permissions remain explicit and are not granted to default roles; document-level grants remain future work.
- The worker supports PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain text. Secure hybrid retrieval and cited answers are implemented in phase 5. Scanned-document OCR remains future work.
- Gemini embedding is disabled by default. Review external processing requirements before setting `GOOGLE_EMBEDDING_EXTERNAL_ENABLED=true` and adding a Google API key.
- Retrieval additionally requires `GOOGLE_GENERATION_EXTERNAL_ENABLED=true`; this separately enables sending questions and matched passages to Gemini for answer generation.
- Migration 007 provides the user-JWT, RLS-preserving hybrid search RPC. The project owner must apply it; the application does not apply schema changes.
- Migration 008 adds owner-scoped conversations, ordered messages, and bounded citation snapshots. The project owner must apply it after 007; conversation reads require the owner's current document permission.
- Migration 014 adds owner-scoped rename, feedback, and regeneration actions plus idempotent append/replay RPCs. The frontend and API require it before using the latest chat actions.
- Streaming answer events are proxied through the authenticated same-origin route. The API emits progress while working and only sends answer text after validation and persistence complete.
- Phase 6 chat history, signed-link previews, and the permission-aware administration dashboard are implemented. Migration 009 must be applied and the separate worker configured and started to process queued jobs.
- Production deployment, backups/restore, monitoring, and Docker are not configured. New Auth users are created through Supabase Auth before administrators can manage their organization membership.

## Phase 2 scope and current limitations
- Migrations 001–003 implement Auth-backed profiles, tenant memberships, departments, role/permission catalogs, and RLS.
- The first organization and its first administrator require project-owner bootstrap SQL; public self-enrollment is intentionally unavailable.
- Document-level grants remain deferred and must not be inferred from these organization roles.
