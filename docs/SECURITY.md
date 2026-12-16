# Security Threat Model

## Main threats
- Cross-tenant data access.
- Unauthorized document/chunk retrieval.
- Prompt injection in documents and user prompts.
- Unauthorized citation previews.
- Reuse or leakage of authentication context across requests.
- Privilege escalation through role/permission APIs.
- Malware or abusive file uploads.
- Provider data disclosure for confidential documents.
- Audit-log tampering or sensitive log leakage.
- Employee profile, payroll, leave, and attendance disclosure across users or organizations.

## Required controls
- Supabase Auth-verified identity and database-derived organization, department, and role context.
- Default-deny RBAC/ABAC and explicit deny precedence.
- Authorization before vector/full-text retrieval; never retrieve first and filter afterward.
- User-scoped PostgREST requests that preserve Supabase JWT claims for RLS.
- Service-role credentials restricted to trusted provisioning/background tasks and never exposed to the browser or ordinary API routes.
- Owner-run, ordered migrations; security-definer helpers live in a non-exposed schema with a fixed empty search path.
- Short-lived, single-purpose preview URLs or secure streaming endpoints with access revalidation.
- Provider abstraction and visible external/local processing mode.
- MIME, extension, size, checksum, and malware-scanning integration checks.
- Output citation validation against retrieved chunk IDs.
- Context isolation for document text and independent system instructions.
- Supabase-managed password/session handling, SSR cookie refresh, restricted CORS, rate limits, and audit events.
- No shared Supabase client stores a user session; the API forwards the current request's verified token.
- No full document content or credentials in logs.
- Migration 015 HR records use user-JWT/RLS isolation: employees can read only their own linked records, while record/profile/policy permissions are separate and must be explicitly granted.
- HR calculations use server-side deterministic code and approved effective-dated policy rules; missing/ambiguous policy is returned as uncertainty rather than guessed eligibility.

## Security test gates
The following tests must pass before chat or document retrieval is exposed:
1. regular employee vs HR-confidential;
2. personal record isolation;
3. department separation;
4. manager vs HR;
5. role immutability through user APIs;
6. direct API and modified-ID denial;
7. citation preview authorization;
8. deleted/revoked data denial;
9. cross-tenant denial;
10. unauthorized chunks absent from LLM context;
11. concurrent-request token isolation;
12. prompt-injection document/user prompts;
13. provider failure and fallback behavior.

## External processing disclosure
Gemini embedding is disabled by default. Enabling `GOOGLE_EMBEDDING_EXTERNAL_ENABLED` explicitly allows extracted document text to be sent to Google for embedding; configure the Google API key only after reviewing data-residency and data-use requirements. No local embedding fallback is implemented yet, so indexing fails closed while external processing is disabled.
