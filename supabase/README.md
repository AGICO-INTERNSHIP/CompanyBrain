# Apply the Supabase migrations

These are owner-run migrations for a fresh Supabase project. The application does not run schema changes automatically.

## Quick setup for a new project

For a brand-new Supabase project, open [`complete_setup.sql`](complete_setup.sql), copy the entire file into **Supabase Dashboard > SQL Editor**, and run it once. It contains migrations 001-012 in order. Then apply migrations 013, 014, and 015 individually, in order, as described below. This creates the current application schema, policies, storage bucket, and functions; you must still configure the application and provision the first organization administrator using the steps below.

Use this combined setup file only on a fresh project where none of migrations 001-012 have been applied. Do not run it after applying any of those individual migrations, and do not rerun it on a project that is already set up. SQL Editor executes the statements in sequence; if it reports an error, stop and investigate the reported statement before retrying.

For existing projects or incremental upgrades, use the individual migration files below and apply only the next migration that has not already succeeded. Confirm the remote database's migration state before applying changes; these files are not safe to rerun.

## Before migration 001

1. Create a Supabase project.
2. Open **SQL Editor** in the Supabase dashboard.
3. Keep the project's service-role key private. These migrations do not require putting it in the browser or API.

## Alternative: individual migration order

Apply these files **one at a time** in order, and do not run the next file until the current one completes successfully. This path is for incremental setup/upgrade and is an alternative to `complete_setup.sql`, not an additional step.

### 001 — Identity and access schema

Run [`20261203140000_001_identity_and_access_schema.sql`](migrations/20261203140000_001_identity_and_access_schema.sql).

Creates the `vector` extension in `extensions`, a non-exposed `private` schema, organizations, profiles, memberships, departments, roles, role grants, permission catalog, and the auth-user profile trigger.

Verify:

```sql
select extname, n.nspname as extension_schema
from pg_extension e
join pg_namespace n on n.oid = e.extnamespace
where extname = 'vector';

select to_regclass('public.organizations') as organizations,
       to_regclass('public.organization_memberships') as memberships,
       to_regclass('public.roles') as roles;
```

### 002 — Authorization helpers and system roles

Only after 001 succeeds, run [`20261203141000_002_authorization_functions_and_default_roles.sql`](migrations/20261203141000_002_authorization_functions_and_default_roles.sql).

Adds tenant/permission checks, department-manager directory scope, role-assignment guards, timestamp triggers, and default roles for each newly created organization. Default roles are deliberately not granted document-content permissions. Organization administrators cannot grant the `org_admin` system role through normal role-assignment policies.

Verify:

```sql
select to_regprocedure('private.is_org_member(uuid)') as membership_check,
       to_regprocedure('private.has_org_permission(uuid,text)') as permission_check,
       to_regprocedure('public.has_org_permission(uuid,text)') as safe_rpc;

select count(*) as organizations_without_default_roles
from public.organizations o
where not exists (
    select 1 from public.roles r
    where r.organization_id = o.id and r.role_key = 'org_admin'
);
```

### 003 — RLS policies and grants

Only after 002 succeeds, run [`20261203142000_003_rls_policies_and_grants.sql`](migrations/20261203142000_003_rls_policies_and_grants.sql).

Enables and forces RLS on every exposed application table. Grants only the SQL operations needed by authenticated users; row policies make the authorization decision.

Verify:

```sql
select n.nspname as schemaname,
       c.relname as tablename,
       c.relrowsecurity as rowsecurity,
       c.relforcerowsecurity as forcerowsecurity
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relkind = 'r'
  and c.relname in (
      'organizations', 'profiles', 'organization_memberships', 'departments',
      'department_members', 'roles', 'permissions', 'membership_roles', 'role_permissions'
  )
order by c.relname;
```

Each listed table should show RLS enabled and forced. Review policies in **Database → Policies** before inviting users.

### 004 — Private document storage

Migrations 001–003 have already been applied. Run [`20261203143000_004_private_document_storage.sql`](migrations/20261203143000_004_private_document_storage.sql) as the next migration.

Creates the private `companybrain-documents` Supabase Storage bucket and object policies. The first object-path component must be the organization UUID. After migration 005, the application uses `<organization UUID>/<document UUID>/<version UUID>/<filename>`. Reads require `documents.read` or `documents.manage`; uploads, updates, and deletes require `documents.manage` for the organization in the path. Default roles have neither permission, so storage access is denied until an administrator explicitly grants an appropriate permission. No service-role key or local storage service is needed.

Verify:

```sql
select id, name, public
from storage.buckets
where id = 'companybrain-documents';

select policyname, cmd
from pg_policies
where schemaname = 'storage'
  and tablename = 'objects'
  and policyname like '%organization document objects%'
order by cmd, policyname;
```

The bucket should be private (`public = false`) and the query should return policies for `SELECT`, `INSERT`, `UPDATE`, and `DELETE`. Do not make this bucket public or bypass its RLS policies.

### 005 — Document catalog and versions

After migration 004 succeeds, run [`20261203144000_005_document_catalog_and_versions.sql`](migrations/20261203144000_005_document_catalog_and_versions.sql).

Creates organization-scoped document metadata and immutable version records, assigns version numbers safely under concurrent uploads, and sets the bucket's 50 MB limit and accepted file types. The app writes document metadata and files using the signed-in user's Supabase session. RLS requires `documents.manage` to upload or change metadata and `documents.read` (or `documents.manage`) to list or download files. **This migration does not grant document permissions to any default role.**

Verify:

```sql
select
    c.relname as table_name,
    c.relrowsecurity as row_security,
    c.relforcerowsecurity as forced_row_security
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in ('documents', 'document_versions')
order by c.relname;

select name, public, file_size_limit, allowed_mime_types
from storage.buckets
where id = 'companybrain-documents';
```

Both tables should have row security enabled and forced. The bucket should remain private, with a 50 MB limit.

To allow an organization's existing `org_admin` role to manage its document library, a project owner can explicitly grant the permission below after reviewing that organization's access requirements. Replace the organization UUID; this is intentionally not applied automatically:

```sql
insert into public.role_permissions (organization_id, role_id, permission_key)
select r.organization_id, r.id, 'documents.manage'
from public.roles r
where r.organization_id = 'REPLACE_WITH_ORGANIZATION_UUID'
  and r.role_key = 'org_admin'
  and r.is_system
on conflict (role_id, permission_key) do nothing;
```

Alternatively, assign `documents.read` or `documents.manage` through an organization-specific custom role. Do not grant document permissions unless the role should be able to access the organization's files.

### 006 — Document ingestion and vector index

Only after migration 005 succeeds, run [`20261203145000_006_document_ingestion.sql`](migrations/20261203145000_006_document_ingestion.sql).

Adds extraction/index status to document versions, RLS-protected processing jobs, and document chunks with 768-dimensional pgvector embeddings and full-text search indexes. Chunk writes, job start, and final status changes use permission-checking RPCs. The Data API exposes chunks only after the version reaches `ready`. The bucket is restricted to formats the current parser supports: PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain text. Scanned files requiring OCR and legacy Office formats are not indexable.

Verify:

```sql
select
    c.relname as table_name,
    c.relrowsecurity as row_security,
    c.relforcerowsecurity as forced_row_security
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in ('processing_jobs', 'document_chunks')
order by c.relname;

select to_regprocedure('public.replace_document_version_chunks(uuid,uuid,uuid,jsonb,text,boolean)')
           as chunk_write_rpc,
       to_regprocedure('public.start_document_processing_job(uuid)') as job_start_rpc,
       to_regprocedure('public.finish_document_processing_job(uuid,text,integer,text)')
           as job_finish_rpc;

select id, public, file_size_limit, allowed_mime_types
from storage.buckets
where id = 'companybrain-documents';
```

Both tables should have row security enabled and forced. The vector dimension is fixed at 768 for this initial Gemini Embedding 2 index.

### 007 — Secure document retrieval

After migrations 001–006 have succeeded, run
[`20261203150000_007_secure_document_retrieval.sql`](migrations/20261203150000_007_secure_document_retrieval.sql)
as the next migration. It creates `public.search_document_chunks`, a caller-rights RPC that
combines vector and English full-text candidates using reciprocal-rank fusion. It only returns
ready chunks visible to the authenticated caller under `documents.read` or `documents.manage`.

Verify the RPC exists and that it is invoker-rights:

```sql
select
    p.oid::regprocedure as search_function,
    p.prosecdef as is_security_definer,
    has_function_privilege('authenticated', p.oid, 'EXECUTE') as authenticated_can_execute,
    has_function_privilege('anon', p.oid, 'EXECUTE') as anon_can_execute
from pg_proc as p
where p.oid = to_regprocedure(
    'public.search_document_chunks(uuid,text,extensions.vector,integer,double precision)'
);
```

Expected: `is_security_definer = false`, authenticated can execute, and anon cannot.

### 008 — Persistent conversations

After migration 007 succeeds, run
[`20261203151000_008_persistent_conversations.sql`](migrations/20261203151000_008_persistent_conversations.sql).
It creates user-owned conversations, ordered message turns, and source citation snapshots. Reads are
restricted to the owner and require the current organization-level `documents.read` or
`documents.manage` permission. A transaction-safe RPC appends each user/assistant exchange and
verifies that cited chunks are still ready and belong to that organization. Citation snapshots do
not include full document passages beyond the bounded excerpt used by the cited-answer UI. The
application sends only the authenticated user's JWT for document access; the app does not use a service-role key for browser operations.

Verify:

```sql
select
    c.relname as table_name,
    c.relrowsecurity as row_security,
    c.relforcerowsecurity as forced_row_security
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in ('conversations', 'messages', 'message_citations')
order by c.relname;

select to_regprocedure(
    'public.append_conversation_exchange(uuid,uuid,text,text,text,jsonb)'
) as append_conversation_rpc,
has_function_privilege(
    'authenticated',
    'public.append_conversation_exchange(uuid,uuid,text,text,text,jsonb)',
    'EXECUTE'
) as authenticated_can_append,
has_function_privilege(
    'anon',
    'public.append_conversation_exchange(uuid,uuid,text,text,text,jsonb)',
    'EXECUTE'
) as anon_can_append;
```

All three tables should show row security enabled and forced. The append function should exist,
authenticated should be able to execute it, and anon should not.

### 009 — Administration, audit history, and durable indexing

Only after migrations 001–008 succeed, run
[`20261203162000_009_admin_audit_and_durable_indexing.sql`](migrations/20261203162000_009_admin_audit_and_durable_indexing.sql).
It adds append-oriented audit event metadata and read policies, protects membership status
transitions, and adds a leased/retryable Supabase queue. Worker RPCs can only be executed by
`service_role`; the worker must run separately from the browser and FastAPI API.

Verify the schema, status RPC, and worker-only queue RPCs:

```sql
select column_name
from information_schema.columns
where table_schema = 'public'
  and table_name = 'processing_jobs'
  and column_name in ('attempt_count', 'max_attempts', 'lease_expires_at', 'claimed_by')
order by column_name;

select to_regclass('public.audit_logs') as audit_logs,
       to_regprocedure('public.set_organization_membership_status(uuid,uuid,text)')
           as membership_status_rpc,
       to_regprocedure('public.claim_next_document_processing_job(uuid,integer)')
           as worker_claim_rpc,
       has_function_privilege(
           'service_role',
           'public.claim_next_document_processing_job(uuid,integer)',
           'EXECUTE'
       ) as service_role_can_claim,
       not has_function_privilege(
           'authenticated',
           'public.claim_next_document_processing_job(uuid,integer)',
           'EXECUTE'
       ) as authenticated_cannot_claim;
```

The worker RPC should be executable by `service_role`, not `authenticated`; the membership
status RPC is for authorized authenticated administrators. Audit records include event type,
actor, entity identifiers, and timestamp, not document contents.

## Provision the first organization administrator

First create/invite the intended administrator in **Authentication → Users**. Copy that user's UUID. After all eleven migrations succeed, run the following in SQL Editor, replacing every placeholder:

```sql
do $bootstrap$
declare
    v_user_id uuid := 'REPLACE_WITH_AUTH_USER_UUID';
    v_org_name text := 'REPLACE_WITH_ORGANIZATION_NAME';
    v_org_slug text := 'replace-with-a-unique-lowercase-slug';
    v_org_id uuid;
    v_membership_id uuid;
    v_admin_role_id uuid;
begin
    if not exists (select 1 from auth.users where id = v_user_id) then
        raise exception 'The selected user does not exist in Supabase Auth';
    end if;

    insert into public.organizations (name, slug)
    values (v_org_name, v_org_slug)
    returning id into v_org_id;

    insert into public.organization_memberships (organization_id, user_id, status)
    values (v_org_id, v_user_id, 'active')
    returning id into v_membership_id;

    select id into strict v_admin_role_id
    from public.roles
    where organization_id = v_org_id and role_key = 'org_admin';

    insert into public.membership_roles (organization_id, membership_id, role_id)
    values (v_org_id, v_membership_id, v_admin_role_id);
end;
$bootstrap$;
```

The project owner runs this bootstrap; it does not expose organization creation or administrator self-enrollment through the public API. The user can then sign in at the frontend. Additional users can be invited in bulk by an organization administrator, or created in Supabase Auth and provisioned separately. Document access still requires an explicit document permission grant.

## Application configuration

Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for FastAPI, and `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, and `NEXT_PUBLIC_API_URL` for Next.js. The publishable/anon key is intended for clients and relies on RLS for both Postgres and Supabase Storage. **Never set a service-role key as a `NEXT_PUBLIC_*` variable.**

The API validates bearer tokens by calling Supabase Auth `/auth/v1/user`. Organization permission checks use the same user token against `public.has_org_permission`; the frontend uses its authenticated Supabase session for Storage and PostgREST operations. The bulk-invitation endpoint requires `users.manage` using the caller's token before it uses the server-only `SUPABASE_SERVICE_ROLE_KEY` to send invitations and create employee memberships. The service-role key is never sent to the browser. Supabase Auth redirect URLs must be configured to return invitees to the frontend.

The administration page accepts CSV files with a required `email` column and optional `name` and `department` columns, with up to 100 non-empty rows per request. Department values must exactly match an active department in the organization; the feature does not create departments. Every successful invite receives the existing organization's `employee` role. Configure `documents.read` on that role if invited employees should read organization documents; this permission is not granted automatically. Existing Auth users and partial provisioning failures are reported per row and may need manual review in Supabase.

After migration 009, run [`20261203170000_010_bulk_invite_audit_actor.sql`](migrations/20261203170000_010_bulk_invite_audit_actor.sql). This updates the audit trigger to use the authenticated actor when present and otherwise attribute server-provisioned membership and role changes to their recorded creator/assigner.

Verify:

```sql
select to_regprocedure('private.write_audit_log()') as audit_trigger_function;
```

### 011 — Fix worker queue-claim column ambiguity

After migrations 001–010 succeed, run
[`20261204110000_011_fix_worker_claim_column_ambiguity.sql`](migrations/20261204110000_011_fix_worker_claim_column_ambiguity.sql).
This qualifies target table columns in the durable worker's queue-claim function. It fixes
PostgreSQL error `42702` (`column reference "organization_id" is ambiguous`) reported when the
worker claims a queued document.

Verify the function exists:

```sql
select to_regprocedure('public.claim_next_document_processing_job(uuid,integer)')
    as worker_claim_rpc;
```

After applying it, restart the indexing worker. It should claim the queued job and report its
progress in the worker terminal and Administration → Document indexing.

### 012 — Complete document deletion

For projects that have already applied migrations 001–011, run
[`20261204120000_012_complete_document_deletion.sql`](migrations/20261204120000_012_complete_document_deletion.sql)
once. It adds a retryable deletion lifecycle: document managers can lock a document against new
versions and indexing, clear its jobs and indexed chunks, remove all Storage objects under its
document path, and then finalize the database deletion. Finalization refuses to succeed while any
Storage object remains and removes conversations containing citations to the document, including
their saved answer and citation snapshots.

Verify the RPCs:

```sql
select to_regprocedure('public.begin_document_deletion(uuid,uuid)') as begin_delete_rpc,
       to_regprocedure('public.finish_document_deletion(uuid,uuid)') as finish_delete_rpc;
```

Apply this migration before deploying the frontend that exposes document deletion. If Storage
cleanup is interrupted, the document remains excluded from AI search and the library offers a
retry action; do not report the removal as complete until that action succeeds.

### 013 — Allow Storage cleanup during document deletion

Projects that have already applied migration 012 should run
[`20261207120000_013_fix_document_storage_cleanup_policy.sql`](migrations/20261207120000_013_fix_document_storage_cleanup_policy.sql)
once. Storage object removal requires both `delete` and `select` permission. This policy keeps
objects hidden from readers after deletion starts while allowing document managers to select and
remove the remaining objects, including on retries.

### 014 — Conversation actions and idempotent answer persistence

After migration 013 succeeds, run
[`20261209120000_014_conversation_actions_and_idempotency.sql`](migrations/20261209120000_014_conversation_actions_and_idempotency.sql)
once. It adds request-key-backed idempotent answer persistence, an owner-scoped RPC for replay
lookup, an owner-only conversation-title update policy, RLS-protected message feedback, and an
owner-checked answer-regeneration RPC. User-facing RPCs run with the authenticated caller's JWT;
the private request-key table is not exposed to the Data API.

Verify:

```sql
select to_regclass('public.message_feedback') as message_feedback,
       to_regclass('private.conversation_exchange_requests') as exchange_requests,
       to_regprocedure('public.get_conversation_exchange_request(uuid,uuid)') as replay_lookup,
       to_regprocedure(
           'public.append_conversation_exchange_idempotent(uuid,uuid,text,text,text,jsonb,uuid)'
       ) as append_idempotent,
       to_regprocedure(
           'public.regenerate_conversation_answer(uuid,uuid,uuid,text,jsonb)'
       ) as regenerate_answer;
```

Apply migration 014 before deploying code that sends request identifiers or exposes rename,
feedback, and regeneration controls. Do not grant the private schema or its request table to
`anon` or `authenticated`.

### 015 — Employee and HR context

After migration 014 succeeds, run
[`20261216120000_015_employee_hr_context.sql`](migrations/20261216120000_015_employee_hr_context.sql)
once. It adds tenant-scoped employee profiles, effective HR policy rules, leave balances and
requests, attendance records, salary components and advances, HR permissions, RLS, and append-only
HR audit records. Pending leave requests are not included in actual balances.

Verify:

```sql
select to_regclass('public.employee_profiles') as employee_profiles,
       to_regclass('public.hr_policy_rules') as hr_policy_rules,
       to_regclass('public.employee_leave_balances') as leave_balances,
       to_regclass('public.leave_requests') as leave_requests,
       to_regclass('public.attendance_records') as attendance_records,
       to_regclass('public.hr_record_audit') as hr_audit;
```

Before deploying HR answers, grant `hr.profile.manage`, `hr.records.manage`, and/or
`hr.policy.manage` only to reviewed HR roles, and seed only approved, effective-dated policy rules
with source handbook metadata. No employee may edit another employee's HR records.

### Mock employee profile

After migration 015 and for testing only, run
[`seed_employee_hr_mock.sql`](seed_employee_hr_mock.sql) in the Supabase SQL Editor. The seed
creates an isolated mock profile for auth UUID `5810bc0d-770d-46f8-93ea-03dd0d60aff7` in the
`companybrain` organization. It requires that user to have an active organization membership and
adds mock annual/sick/casual balances, a pending annual leave request, December late-arrival
records, a PKR basic salary component, and approved test policy rules. The script is idempotent.
Do not run mock policy seeds in a production environment.

The invitation API also requires `SUPABASE_SERVICE_ROLE_KEY` in the ignored root `.env`. Set it only for the FastAPI server; do not copy it to `frontend/.env.local`.

The authenticated API queues indexing jobs; it does not process document bytes. After applying
migration 009, copy `backend/.env.worker.example` to `backend/.env.worker` and configure the
worker's Supabase URL, publishable key, service-role key, and Google embedding settings. Keep
`.env.worker` private and never place a service-role key in the frontend. The API's invitation
key belongs only in the ignored root `.env`; do not reuse it as a `NEXT_PUBLIC_*` setting.
Run the API and worker as separate processes from `backend/`:

```powershell
uvicorn app.main:app --reload
python -m app.worker
```

Jobs remain queued while the worker is stopped. The worker downloads files from the private
Supabase Storage bucket and writes chunks through service-role-only RPCs; it verifies the job
lease and the job creator's current `documents.manage` permission before processing continues.
Indexing uses Google Gemini Embedding 2. Add `GOOGLE_API_KEY` and set
`GOOGLE_EMBEDDING_EXTERNAL_ENABLED=true` only after reviewing data processing and residency
requirements; extracted document text and, for retrieval, user questions are sent to Google's
embedding API. The default is disabled.

Answer generation is a separate external-processing action. Set
`GOOGLE_GENERATION_EXTERNAL_ENABLED=true` when `LLM_PROVIDER=gemini`, or
`ANTHROPIC_GENERATION_EXTERNAL_ENABLED=true` when `LLM_PROVIDER=anthropic`, only after approving
that user questions and matching document passages may be sent to the configured provider.
`ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` configure the Anthropic adapter. These provider consent
flags default to false. Question answering runs in the authenticated API request and streams only
after a grounded response has been validated and persisted. Scanned-document OCR is not supported.
Persistent conversation history requires migration 008; idempotency, feedback, rename, and
regeneration controls require migration 014.

## Failure handling

These migration files are ordered and intended to run once. If a file errors, stop, retain the exact error, and inspect which statements committed before retrying; do not rerun a partially applied file blindly. Supabase SQL Editor may execute statements in one transaction, but check the project's migration history and object state before recovery.
