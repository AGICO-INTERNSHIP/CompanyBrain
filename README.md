# CompanyBrain

CompanyBrain is an enterprise knowledge-management and secure RAG platform. The implementation follows authorization-before-retrieval principles: the LLM may only receive chunks that the authenticated user's server-side authorization scope permits.

## Current implementation
- Supabase Auth sign-in with Next.js SSR cookie/session refresh.
- FastAPI validates access tokens with Supabase Auth and checks organization permissions through an RPC using the same user token.
- Document questions go through a same-origin Next.js API handler, which validates the Supabase cookie session and forwards its access token to FastAPI.
- The workspace lists organization documents and supports private Supabase Storage uploads, version history, and signed downloads, governed by user-session RLS.
- Authenticated indexing requests create durable Supabase jobs. A separate worker extracts supported documents, requests Gemini embeddings when explicitly enabled, and stores protected vectors in Supabase pgvector.
- The workspace supports user-owned, persistent cited conversations using organization-scoped hybrid retrieval. Search uses the caller's Supabase JWT/RLS; Google query embedding and the selected generation provider each require separate external-processing opt-ins.
- Referential follow-ups can resolve against a bounded window of prior user questions. The history read uses the caller's JWT/RLS, and contextual rewriting remains behind the selected generation provider's consent; prior assistant answers are not used as evidence.
- The retrieval service can use either Gemini or Anthropic for grounded generation and query refinement, performs bounded corrective searches, rejects unsupported claims, and persists each exchange idempotently before streaming the validated answer.
- Saved chats support title edits, message feedback, and answer regeneration; each action is owner-scoped by database RLS or an authenticated RPC.
- The workspace includes private signed-link previews for supported text-based files and an administration view for member access, indexing status, and audit history.
- Organization administrators can invite up to 100 employees per CSV batch; invitations and the employee role are provisioned server-side with per-row results.
- Ordered Supabase migrations provide pgvector, organization membership, departments, roles, permissions, document metadata/versioning, durable indexing jobs/chunks, audit events, persistent conversations, and RLS.
- Migration 015 adds tenant-scoped employee HR profiles, effective-dated approved policy rules, leave/attendance/salary/advance records, and employee/HR RLS controls.
- Default roles do not imply document-content access.

## Stack
- Next.js 16 + React 19 + TypeScript
- FastAPI + Pydantic + HTTPX
- Supabase Auth + Supabase Postgres + pgvector
- Supabase Storage for private document files
- The application has no local database; all database access goes through the configured Supabase project.
- File access must use the authenticated user's token and Storage object RLS policies; never expose or use a service-role key for user file operations.
- Supabase is the only database and file store. Docker remains paused; no local database or local object-storage service is used.
- The API uses a server-only service-role secret for the bulk-invitation feature, and the isolated indexing worker uses one in its own ignored `backend/.env.worker` file. Never put either secret in the browser or a `NEXT_PUBLIC_*` variable.

## Setup
1. Create a Supabase project and copy its project URL and publishable key.
2. Copy `.env.example` to `.env` and set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for FastAPI. Set `SUPABASE_SERVICE_ROLE_KEY` server-side to enable bulk invitations. Leave both Google external-processing flags false until the relevant data processing is approved.
3. Copy `frontend/.env.local.example` to `frontend/.env.local` and set `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, and `NEXT_PUBLIC_API_URL`.
4. For a new Supabase project, run [`supabase/complete_setup.sql`](supabase/complete_setup.sql) once in SQL Editor, then apply migrations 013 and 014 as described in [Supabase migration instructions](supabase/README.md). For an existing project, apply only the next unapplied individual migration. Never run the combined file on a project where any of migrations 001-012 have already been applied. Do not configure or start a local database.
5. Create an Auth user, then provision the first organization administrator using the bootstrap instructions in that guide.
6. Install dependencies with `npm install` in `frontend/` and `pip install -e .` in `backend/`.
7. Copy `backend/.env.worker.example` to `backend/.env.worker`, set the Supabase URL, publishable key, service-role secret, and approved Google embedding settings. Keep the worker secret restricted to the worker configuration; the API invite key is independently configured in the ignored root `.env`.
8. Start the frontend with `npm run dev` from `frontend/`, the API with `uvicorn app.main:app --reload` from `backend/`, and the durable indexing worker with `python -m app.worker` from `backend/`.

Docker configuration is intentionally paused and will be added in the final infrastructure phase.

Indexing supports PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain text; jobs remain queued until the separate worker is running. Migration 007 enables hybrid retrieval, migration 008 enables persistent conversation history, migration 009 enables audit history, administration controls, and durable indexing, migration 012 adds complete document deletion, and migrations 013-014 cover safe Storage cleanup and conversational actions/idempotency. Deletion removes Storage objects, indexed chunks, processing jobs, and conversations citing the removed document. Scanned-document OCR and legacy Office formats are not supported. Users can be invited from the administration page or created in Supabase Auth and provisioned separately. Production deployment, backup/restore procedures, and monitoring are not configured by this repository.

## Documentation
- [Architecture](docs/ARCHITECTURE.md)
- [Database schema](docs/DATABASE.md)
- [Security threat model](docs/SECURITY.md)
- [Access-control matrix](docs/ACCESS_CONTROL.md)
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [CI and production deployment](docs/CI_CD.md)
- [Apply Supabase migrations](supabase/README.md)

## Offline retrieval evaluation
The API includes a small JSONL-based evaluator for ranked chunk results. From `backend/`, run
`python -m app.retrieval.evaluation evaluations/retrieval_smoke.jsonl --k 5`. Each case records a
question, expected chunk IDs, and retrieved chunk IDs; the report includes recall@k, hit rate@k,
and mean reciprocal rank. Use a reviewed, representative dataset for release decisions; the
included smoke cases only verify the evaluator and are not a quality benchmark.
