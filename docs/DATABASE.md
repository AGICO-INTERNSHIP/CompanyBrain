# Database Schema

## Core entities

- `organizations`: tenant boundary.
- `profiles`: user-facing profile fields linked to Supabase Auth identities.
- `organization_memberships`: tenant membership and membership status.
- `departments`: organizational units; membership and manager scope are separate relations.
- `department_members`: links department records to organization memberships.
- `roles`: system or custom roles scoped to an organization.
- `permissions`: global catalog of permission actions and resources.
- `membership_roles`: role assignments for organization memberships.
- `role_permissions`: permission grants attached to tenant-scoped roles.

## Document metadata and index entities

- `documents`: organization-scoped document metadata, created by migration 005.
- `document_versions`: immutable file-version metadata and private Supabase Storage paths, created by migration 005.

Migration 006 adds:
- `document_chunks`: extracted text, source-location metadata, content hash, model name, 768-dimensional vector, and full-text search vector. RLS exposes chunks only after their version has completed indexing and the caller has document permission.
- `processing_jobs`: organization-scoped extraction/indexing status, stage, chunk count, and safe error summary.

Migration 007 adds the `search_document_chunks` invoker-rights RPC. It runs vector and English
full-text search under the caller's JWT/RLS, fuses candidate ranks, and returns only ready chunks
from the requested organization to users with `documents.read` or `documents.manage`.

Migration 008 adds:
- `conversations`: organization-scoped, user-owned chat sessions.
- `messages`: ordered user and assistant turns.
- `message_citations`: bounded citation snapshots linked to the source chunk where it still exists.

Conversation and citation reads require ownership plus current organization-level document read or
management permission. The append RPC verifies the owner, permission, and ready source chunks before
atomically storing a complete question/answer exchange.

Migration 009 adds:
- `processing_jobs` lease, worker, retry-count, and maximum-attempt fields. Worker RPCs claim jobs, update stages, write chunk batches, and atomically finalize or retry the job.
- `audit_logs`: organization-scoped event metadata written by triggers for membership, department, role, document, indexing, and conversation changes. Users with `audit.read` may read their organization's audit events.
- A protected membership-status RPC and revised membership visibility/removal policies for administration.

Worker RPCs are executable only by Supabase's `service_role`; the worker runs separately from the API and frontend. It validates each claimed document's organization/document/version Storage path, and the database checks the lease and the original job creator's current `documents.manage` permission before writes.

Migration 015 adds production HR vertical-slice entities:
- `employee_profiles`: organization/user-linked employment profile and tenant-safe HR PII.
- `hr_policy_rules`: effective-dated, approved policy values with optional handbook document/version/chunk source metadata.
- `employee_leave_balances`, `leave_requests`: actual entitlement/usage plus separately tracked pending leave.
- `attendance_records`: attendance and late-arrival records.
- `salary_components`, `salary_advances`: effective compensation components and advance history.
- `hr_record_audit`: append-only HR mutation history; RLS limits reads to audit/HR roles.

The following entities are deferred to later authorization phases:
- `document_categories`: tenant/category taxonomy.
- `document_permissions`: deny-by-default default policy and optional expiration metadata.
- `role_document_grants`: role/document allow or deny rules.
- `department_document_grants`: department/document allow or deny rules.
- `user_document_grants`: user/document allow or deny rules.
- `document_ownership`: owner-specific access and management relationships.

## Deferred entities

- `embedding_configurations`: provider, model, dimensions, task format, active status.

## Operations and security

- `audit_logs`: append-oriented administrative/security event metadata, created by migration 009.
- `system_settings`: tenant or global encrypted/configured values without secrets in database where avoidable.

## Permission algorithm
A deny rule is always precedence. Document access requires:
1. matching organization;
2. no matching deny rule for the user, role, or department;
3. at least one matching allow rule or authorized ownership; and
4. grant/authorization validity at the transaction time.

Classification defaults are applied as fallback policy, but no classification bypasses explicit deny rules.

## RLS
Supabase Auth supplies `auth.uid()` from the verified JWT. All tenant-scoped tables carry `organization_id`; composite foreign keys prevent cross-tenant department and role assignments. RLS policies call authorization helpers in the non-exposed `private` schema. The FastAPI API forwards the same user JWT and never uses a service-role key for user operations.

The Supabase migrations create the identity, memberships, departments, custom-role schema, document metadata, immutable file versions, document-index tables, owner-scoped conversation tables, and audit history.

## Vector search
Migration 001 enables Supabase's `vector` extension in the `extensions` schema. Migration 006 fixes the initial index at 768 dimensions to match Gemini Embedding 2. Migration 007 uses reciprocal-rank fusion over vector and English full-text candidates. A future model or dimension change must provision a separate vector space and re-index documents rather than silently mixing vector spaces.

## Initial indexes
- organization foreign keys and created timestamps.
- document status/classification/category/department.
- versions by document and version number.
- chunks by document/version and organization.
- conversations by owner and latest message; messages by conversation and position.
- HNSW cosine index for vectors and GIN index for full-text search.
- Hybrid retrieval is performed by the migration 007 RPC; no local database or privileged service-role path is used.
- Indexing jobs are persisted in Supabase and are processed by a separately configured worker; jobs remain queued until it is running.
- grants by document, role, department, and user.
- audit event indexes.
