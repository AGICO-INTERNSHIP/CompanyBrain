-- CompanyBrain complete Supabase setup
-- Fresh Supabase projects only. Run this entire file once in the Supabase SQL Editor.
-- This file combines migrations 001 through 012 in their original order.
-- After it succeeds on a fresh project, apply migrations 013, 014, and 015 individually.
-- Do not run this on a project where any of migrations 001 through 012 were already applied.
-- For existing projects, apply only the next unapplied migration in ./migrations.

-- ============================================================================
-- Source migration: 20261203140000_001_identity_and_access_schema.sql
-- ============================================================================

-- Migration 001: install pgvector and create the identity/authorization schema.
-- Run this file first in the Supabase SQL Editor or with `supabase db push`.

create schema if not exists extensions;
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;
grant usage on schema private to authenticated;

do $$
declare
    installed_schema text;
begin
    select n.nspname
      into installed_schema
      from pg_extension as e
      join pg_namespace as n on n.oid = e.extnamespace
     where e.extname = 'vector';

    if installed_schema is null then
        execute 'create extension vector with schema extensions';
    elsif installed_schema <> 'extensions' then
        execute 'alter extension vector set schema extensions';
    end if;
end;
$$;

create table public.organizations (
    id uuid primary key default gen_random_uuid(),
    name text not null check (length(trim(name)) between 1 and 160),
    slug text not null unique check (slug ~ '^[a-z0-9]+([a-z0-9-]*[a-z0-9])?$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.profiles (
    id uuid primary key references auth.users (id) on delete cascade,
    display_name text check (display_name is null or length(display_name) <= 120),
    avatar_url text check (avatar_url is null or length(avatar_url) <= 2048),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.organization_memberships (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    user_id uuid not null references auth.users (id) on delete cascade,
    status text not null default 'active'
        check (status in ('invited', 'active', 'suspended', 'revoked')),
    created_by uuid default auth.uid() references auth.users (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, user_id),
    unique (organization_id, id)
);

create table public.departments (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    name text not null check (length(trim(name)) between 1 and 120),
    description text check (description is null or length(description) <= 1000),
    is_active boolean not null default true,
    created_by uuid default auth.uid() references auth.users (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id),
    unique (organization_id, name)
);

create table public.department_members (
    organization_id uuid not null,
    department_id uuid not null,
    membership_id uuid not null,
    created_at timestamptz not null default now(),
    primary key (department_id, membership_id),
    foreign key (organization_id, department_id)
        references public.departments (organization_id, id) on delete cascade,
    foreign key (organization_id, membership_id)
        references public.organization_memberships (organization_id, id) on delete cascade
);

create table public.roles (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    role_key text not null check (role_key ~ '^[a-z][a-z0-9_]{1,63}$'),
    name text not null check (length(trim(name)) between 1 and 120),
    description text check (description is null or length(description) <= 1000),
    is_system boolean not null default false,
    created_by uuid default auth.uid() references auth.users (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, role_key),
    unique (organization_id, id)
);

create table public.permissions (
    permission_key text primary key check (permission_key ~ '^[a-z][a-z0-9_.-]{1,95}$'),
    description text not null
);

create table public.membership_roles (
    organization_id uuid not null,
    membership_id uuid not null,
    role_id uuid not null,
    assigned_by uuid references auth.users (id) on delete set null,
    created_at timestamptz not null default now(),
    primary key (membership_id, role_id),
    foreign key (organization_id, membership_id)
        references public.organization_memberships (organization_id, id) on delete cascade,
    foreign key (organization_id, role_id)
        references public.roles (organization_id, id) on delete cascade
);

create table public.role_permissions (
    organization_id uuid not null,
    role_id uuid not null,
    permission_key text not null references public.permissions (permission_key) on delete restrict,
    created_at timestamptz not null default now(),
    primary key (role_id, permission_key),
    foreign key (organization_id, role_id)
        references public.roles (organization_id, id) on delete cascade
);

create index organization_memberships_user_status_idx
    on public.organization_memberships (user_id, status, organization_id);
create index department_members_membership_idx
    on public.department_members (membership_id, organization_id);
create index membership_roles_membership_idx
    on public.membership_roles (membership_id, organization_id);
create index membership_roles_role_idx
    on public.membership_roles (role_id, organization_id);
create index role_permissions_permission_idx
    on public.role_permissions (permission_key, organization_id);
create index roles_org_system_idx
    on public.roles (organization_id, is_system);

insert into public.permissions (permission_key, description) values
    ('organization.read', 'Read basic organization details'),
    ('organization.manage', 'Update organization settings'),
    ('departments.read', 'Read organization departments'),
    ('departments.manage', 'Create and manage departments'),
    ('users.read', 'Read organization member directory'),
    ('users.manage', 'Manage organization memberships'),
    ('roles.read', 'Read organization roles and permissions'),
    ('roles.manage', 'Create and manage custom roles'),
    ('roles.assign', 'Assign eligible roles to other members'),
    ('documents.read', 'Read document content when document policy grants access'),
    ('documents.manage', 'Manage document metadata and lifecycle'),
    ('documents.permissions.manage', 'Manage document-level access policies'),
    ('audit.read', 'Read organization audit events'),
    ('settings.manage', 'Manage organization-level system settings')
on conflict (permission_key) do nothing;

create or replace function private.handle_new_auth_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
    insert into public.profiles (id, display_name)
    values (
        new.id,
        nullif(left(trim(coalesce(new.raw_user_meta_data ->> 'display_name', '')), 120), '')
    )
    on conflict (id) do nothing;
    return new;
end;
$$;

create trigger on_auth_user_created
    after insert on auth.users
    for each row execute function private.handle_new_auth_user();

insert into public.profiles (id, display_name)
select
    u.id,
    nullif(left(trim(coalesce(u.raw_user_meta_data ->> 'display_name', '')), 120), '')
from auth.users as u
on conflict (id) do nothing;


-- ============================================================================
-- Source migration: 20261203141000_002_authorization_functions_and_default_roles.sql
-- ============================================================================

-- Migration 002: add authorization helpers and safe default roles.
-- Run only after migration 001 succeeds.

create or replace function private.is_org_member(p_organization_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as m
        where m.organization_id = p_organization_id
          and m.user_id = (select auth.uid())
          and m.status = 'active'
    );
$$;

create or replace function private.has_org_permission(
    p_organization_id uuid,
    p_permission_key text
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as m
        join public.membership_roles as mr
          on mr.organization_id = m.organization_id
         and mr.membership_id = m.id
        join public.roles as r
          on r.organization_id = mr.organization_id
         and r.id = mr.role_id
        join public.role_permissions as rp
          on rp.organization_id = r.organization_id
         and rp.role_id = r.id
        where m.organization_id = p_organization_id
          and m.user_id = (select auth.uid())
          and m.status = 'active'
          and rp.permission_key = p_permission_key
    );
$$;

create or replace function private.can_read_department_members(
    p_organization_id uuid,
    p_department_id uuid
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as manager
        join public.membership_roles as mr
          on mr.organization_id = manager.organization_id
         and mr.membership_id = manager.id
        join public.roles as r
          on r.organization_id = mr.organization_id
         and r.id = mr.role_id
        join public.department_members as dm
          on dm.organization_id = manager.organization_id
         and dm.membership_id = manager.id
        where manager.organization_id = p_organization_id
          and manager.user_id = (select auth.uid())
          and manager.status = 'active'
          and dm.department_id = p_department_id
          and r.role_key = 'department_manager'
    );
$$;

create or replace function private.can_read_membership(
    p_organization_id uuid,
    p_membership_id uuid
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as target
        where target.organization_id = p_organization_id
          and target.id = p_membership_id
          and (
              target.user_id = (select auth.uid())
              or (
                  target.status = 'active'
                  and (
                      private.has_org_permission(p_organization_id, 'users.read')
                      or exists (
                          select 1
                          from public.department_members as dm
                          where dm.organization_id = target.organization_id
                            and dm.membership_id = target.id
                            and private.can_read_department_members(
                                dm.organization_id,
                                dm.department_id
                            )
                      )
                  )
              )
          )
    );
$$;

create or replace function private.can_view_profile(p_target_user_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select p_target_user_id = (select auth.uid())
        or exists (
            select 1
            from public.organization_memberships as target
            where target.user_id = p_target_user_id
              and target.status = 'active'
              and private.can_read_membership(target.organization_id, target.id)
        );
$$;

create or replace function private.can_assign_role(
    p_organization_id uuid,
    p_membership_id uuid,
    p_role_id uuid
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select private.has_org_permission(p_organization_id, 'roles.assign')
       and exists (
            select 1
            from public.organization_memberships as target
            join public.roles as target_role
              on target_role.organization_id = target.organization_id
            where target.organization_id = p_organization_id
              and target.id = p_membership_id
              and target.user_id <> (select auth.uid())
              and target.status = 'active'
              and target_role.id = p_role_id
              and target_role.role_key <> 'org_admin'
       );
$$;

create or replace function private.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

create trigger organizations_set_updated_at
    before update on public.organizations
    for each row execute function private.set_updated_at();
create trigger profiles_set_updated_at
    before update on public.profiles
    for each row execute function private.set_updated_at();
create trigger memberships_set_updated_at
    before update on public.organization_memberships
    for each row execute function private.set_updated_at();
create trigger departments_set_updated_at
    before update on public.departments
    for each row execute function private.set_updated_at();
create trigger roles_set_updated_at
    before update on public.roles
    for each row execute function private.set_updated_at();

create or replace function private.seed_organization_roles(p_organization_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
    insert into public.roles (organization_id, role_key, name, description, is_system)
    values
        (p_organization_id, 'org_admin', 'Organization administrator',
         'Manage organization settings, people, departments, and custom roles.', true),
        (p_organization_id, 'hr_admin', 'HR administrator',
         'Read organization member information and departments.', true),
        (p_organization_id, 'department_manager', 'Department manager',
         'Read rosters for assigned departments.', true),
        (p_organization_id, 'employee', 'Employee',
         'Read basic organization and department information.', true)
    on conflict (organization_id, role_key) do nothing;

    insert into public.role_permissions (organization_id, role_id, permission_key)
    select p_organization_id, r.id, grants.permission_key
    from public.roles as r
    join (
        values
            ('org_admin', 'organization.read'),
            ('org_admin', 'organization.manage'),
            ('org_admin', 'departments.read'),
            ('org_admin', 'departments.manage'),
            ('org_admin', 'users.read'),
            ('org_admin', 'users.manage'),
            ('org_admin', 'roles.read'),
            ('org_admin', 'roles.manage'),
            ('org_admin', 'roles.assign'),
            ('org_admin', 'audit.read'),
            ('org_admin', 'settings.manage'),
            ('hr_admin', 'organization.read'),
            ('hr_admin', 'departments.read'),
            ('hr_admin', 'users.read'),
            ('department_manager', 'organization.read'),
            ('department_manager', 'departments.read'),
            ('employee', 'organization.read'),
            ('employee', 'departments.read')
    ) as grants(role_key, permission_key)
      on grants.role_key = r.role_key
    where r.organization_id = p_organization_id
      and r.is_system
    on conflict (role_id, permission_key) do nothing;
end;
$$;

create or replace function private.on_organization_created_seed_roles()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
    perform private.seed_organization_roles(new.id);
    return new;
end;
$$;

create trigger seed_roles_after_organization_created
    after insert on public.organizations
    for each row execute function private.on_organization_created_seed_roles();

do $$
declare
    existing_organization record;
begin
    for existing_organization in select id from public.organizations loop
        perform private.seed_organization_roles(existing_organization.id);
    end loop;
end;
$$;

create or replace function public.has_org_permission(
    p_organization_id uuid,
    p_permission_key text
)
returns boolean
language sql
stable
security invoker
set search_path = ''
as $$
    select private.has_org_permission(p_organization_id, p_permission_key);
$$;

revoke all on function private.is_org_member(uuid) from public, anon;
revoke all on function private.has_org_permission(uuid, text) from public, anon;
revoke all on function private.can_view_profile(uuid) from public, anon;
revoke all on function private.can_read_department_members(uuid, uuid) from public, anon;
revoke all on function private.can_read_membership(uuid, uuid) from public, anon;
revoke all on function private.can_assign_role(uuid, uuid, uuid) from public, anon;
revoke all on function private.seed_organization_roles(uuid) from public, anon, authenticated;
revoke all on function private.handle_new_auth_user() from public, anon, authenticated;
revoke all on function private.on_organization_created_seed_roles() from public, anon, authenticated;
revoke all on function private.set_updated_at() from public, anon, authenticated;
revoke all on function public.has_org_permission(uuid, text) from public, anon;

grant execute on function private.is_org_member(uuid) to authenticated;
grant execute on function private.has_org_permission(uuid, text) to authenticated;
grant execute on function private.can_view_profile(uuid) to authenticated;
grant execute on function private.can_read_department_members(uuid, uuid) to authenticated;
grant execute on function private.can_read_membership(uuid, uuid) to authenticated;
grant execute on function private.can_assign_role(uuid, uuid, uuid) to authenticated;
grant execute on function public.has_org_permission(uuid, text) to authenticated;


-- ============================================================================
-- Source migration: 20261203142000_003_rls_policies_and_grants.sql
-- ============================================================================

-- Migration 003: enforce tenant isolation and permission checks in Postgres.
-- Run only after migrations 001 and 002 succeed.

alter table public.organizations enable row level security;
alter table public.organizations force row level security;
alter table public.profiles enable row level security;
alter table public.profiles force row level security;
alter table public.organization_memberships enable row level security;
alter table public.organization_memberships force row level security;
alter table public.departments enable row level security;
alter table public.departments force row level security;
alter table public.department_members enable row level security;
alter table public.department_members force row level security;
alter table public.roles enable row level security;
alter table public.roles force row level security;
alter table public.permissions enable row level security;
alter table public.permissions force row level security;
alter table public.membership_roles enable row level security;
alter table public.membership_roles force row level security;
alter table public.role_permissions enable row level security;
alter table public.role_permissions force row level security;

create policy "organization members can read their organizations"
    on public.organizations for select to authenticated
    using ((select private.is_org_member(id)));

create policy "organization administrators can update organizations"
    on public.organizations for update to authenticated
    using ((select private.has_org_permission(id, 'organization.manage')))
    with check ((select private.has_org_permission(id, 'organization.manage')));

create policy "users can read permitted profiles"
    on public.profiles for select to authenticated
    using ((select private.can_view_profile(id)));

create policy "users can update their own profile"
    on public.profiles for update to authenticated
    using (id = (select auth.uid()))
    with check (id = (select auth.uid()));

create policy "organization members can read departments"
    on public.departments for select to authenticated
    using ((select private.is_org_member(organization_id)));

create policy "department administrators can create departments"
    on public.departments for insert to authenticated
    with check (
        created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'departments.manage'))
    );

create policy "department administrators can update departments"
    on public.departments for update to authenticated
    using ((select private.has_org_permission(organization_id, 'departments.manage')))
    with check ((select private.has_org_permission(organization_id, 'departments.manage')));

create policy "department administrators can delete departments"
    on public.departments for delete to authenticated
    using ((select private.has_org_permission(organization_id, 'departments.manage')));

create policy "members can read their membership rows"
    on public.organization_memberships for select to authenticated
    using ((select private.can_read_membership(organization_id, id)));

create policy "organization administrators can add memberships"
    on public.organization_memberships for insert to authenticated
    with check (
        created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'users.manage'))
    );

create policy "organization administrators can update other memberships"
    on public.organization_memberships for update to authenticated
    using (
        user_id <> (select auth.uid())
        and (select private.has_org_permission(organization_id, 'users.manage'))
    )
    with check (
        user_id <> (select auth.uid())
        and (select private.has_org_permission(organization_id, 'users.manage'))
    );

create policy "organization administrators can remove other memberships"
    on public.organization_memberships for delete to authenticated
    using (
        user_id <> (select auth.uid())
        and (select private.has_org_permission(organization_id, 'users.manage'))
    );

create policy "organization members can read roles"
    on public.roles for select to authenticated
    using ((select private.is_org_member(organization_id)));

create policy "authorized administrators can create custom roles"
    on public.roles for insert to authenticated
    with check (
        not is_system
        and created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'roles.manage'))
    );

create policy "authorized administrators can update custom roles"
    on public.roles for update to authenticated
    using (
        not is_system
        and (select private.has_org_permission(organization_id, 'roles.manage'))
    )
    with check (
        not is_system
        and (select private.has_org_permission(organization_id, 'roles.manage'))
    );

create policy "authorized administrators can delete custom roles"
    on public.roles for delete to authenticated
    using (
        not is_system
        and (select private.has_org_permission(organization_id, 'roles.manage'))
    );

create policy "authenticated users can read the permission catalog"
    on public.permissions for select to authenticated
    using (true);

create policy "members can read role assignments"
    on public.membership_roles for select to authenticated
    using (
        exists (
            select 1
            from public.organization_memberships as m
            where m.organization_id = membership_roles.organization_id
              and m.id = membership_roles.membership_id
              and (
                  m.user_id = (select auth.uid())
                  or (select private.has_org_permission(
                      membership_roles.organization_id,
                      'users.read'
                  ))
              )
        )
    );

create policy "authorized administrators can assign eligible roles"
    on public.membership_roles for insert to authenticated
    with check (
        assigned_by = (select auth.uid())
        and (select private.can_assign_role(
            organization_id,
            membership_id,
            role_id
        ))
    );

create policy "authorized administrators can revoke eligible roles"
    on public.membership_roles for delete to authenticated
    using ((select private.can_assign_role(
        organization_id,
        membership_id,
        role_id
    )));

create policy "members can read role permissions"
    on public.role_permissions for select to authenticated
    using ((select private.is_org_member(organization_id)));

create policy "authorized administrators can grant custom role permissions"
    on public.role_permissions for insert to authenticated
    with check (
        (select private.has_org_permission(organization_id, 'roles.manage'))
        and exists (
            select 1
            from public.roles as r
            where r.organization_id = role_permissions.organization_id
              and r.id = role_permissions.role_id
              and not r.is_system
        )
    );

create policy "authorized administrators can revoke custom role permissions"
    on public.role_permissions for delete to authenticated
    using (
        (select private.has_org_permission(organization_id, 'roles.manage'))
        and exists (
            select 1
            from public.roles as r
            where r.organization_id = role_permissions.organization_id
              and r.id = role_permissions.role_id
              and not r.is_system
        )
    );

create policy "organization members can read department membership"
    on public.department_members for select to authenticated
    using (
        (select private.is_org_member(organization_id))
        and (
            (select private.can_read_membership(organization_id, membership_id))
            or (select private.can_read_department_members(organization_id, department_id))
        )
    );

create policy "authorized administrators can add department membership"
    on public.department_members for insert to authenticated
    with check (
        (select private.has_org_permission(organization_id, 'departments.manage'))
        or (select private.has_org_permission(organization_id, 'users.manage'))
    );

create policy "authorized administrators can remove department membership"
    on public.department_members for delete to authenticated
    using (
        (select private.has_org_permission(organization_id, 'departments.manage'))
        or (select private.has_org_permission(organization_id, 'users.manage'))
    );

revoke all on public.organizations,
    public.profiles,
    public.organization_memberships,
    public.departments,
    public.department_members,
    public.roles,
    public.permissions,
    public.membership_roles,
    public.role_permissions
from anon, authenticated;

grant select on public.organizations,
    public.organization_memberships,
    public.departments,
    public.roles,
    public.permissions,
    public.membership_roles,
    public.role_permissions
to authenticated;
grant select, update (display_name, avatar_url) on public.profiles to authenticated;
grant execute on function public.has_org_permission(uuid, text) to authenticated;
grant insert (organization_id, name, description),
    update (name, description, is_active)
on public.departments to authenticated;
grant insert (organization_id, user_id, status),
    update (status),
    delete
on public.organization_memberships to authenticated;
grant update (name, slug) on public.organizations to authenticated;
grant insert (organization_id, role_key, name, description),
    update (name, description),
    delete
on public.roles to authenticated;
grant insert (organization_id, membership_id, role_id, assigned_by),
    delete
on public.membership_roles to authenticated;
grant insert (organization_id, role_id, permission_key),
    delete
on public.role_permissions to authenticated;
grant insert (organization_id, department_id, membership_id),
    delete
on public.department_members to authenticated;


-- ============================================================================
-- Source migration: 20261203143000_004_private_document_storage.sql
-- ============================================================================

-- Migration 004: provision private Supabase Storage for organization documents.
-- Run only after migrations 001, 002, and 003 succeed.
-- Object paths must be <organization UUID>/<document UUID>/<filename>.

insert into storage.buckets (id, name, public)
values ('companybrain-documents', 'companybrain-documents', false)
on conflict (id) do update
set name = excluded.name,
    public = false;

create policy "organization members can read authorized document objects"
    on storage.objects for select to authenticated
    using (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (
                (select private.has_org_permission(
                    ((storage.foldername(name))[1])::uuid,
                    'documents.read'
                ))
                or (select private.has_org_permission(
                    ((storage.foldername(name))[1])::uuid,
                    'documents.manage'
                ))
            )
            else false
        end
    );

create policy "authorized users can upload organization document objects"
    on storage.objects for insert to authenticated
    with check (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.has_org_permission(
                ((storage.foldername(name))[1])::uuid,
                'documents.manage'
            ))
            else false
        end
    );

create policy "authorized users can update organization document objects"
    on storage.objects for update to authenticated
    using (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.has_org_permission(
                ((storage.foldername(name))[1])::uuid,
                'documents.manage'
            ))
            else false
        end
    )
    with check (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.has_org_permission(
                ((storage.foldername(name))[1])::uuid,
                'documents.manage'
            ))
            else false
        end
    );

create policy "authorized users can delete organization document objects"
    on storage.objects for delete to authenticated
    using (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.has_org_permission(
                ((storage.foldername(name))[1])::uuid,
                'documents.manage'
            ))
            else false
        end
    );


-- ============================================================================
-- Source migration: 20261203144000_005_document_catalog_and_versions.sql
-- ============================================================================

-- Migration 005: add organization-scoped document metadata and immutable versions.
-- Run only after migrations 001 through 004 succeed.

update storage.buckets
set file_size_limit = 52428800,
    allowed_mime_types = array[
        'application/pdf',
        'application/msword',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.ms-excel',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.ms-powerpoint',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation',
        'text/plain',
        'text/markdown',
        'text/csv'
    ]::text[]
where id = 'companybrain-documents';

do $$
begin
    if not exists (
        select 1
        from storage.buckets
        where id = 'companybrain-documents'
          and file_size_limit = 52428800
    ) then
        raise exception 'The companybrain-documents bucket from migration 004 was not found';
    end if;
end;
$$;

create table public.documents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations (id) on delete cascade,
    title text not null check (length(trim(title)) between 1 and 200),
    description text check (description is null or length(description) <= 2000),
    created_by uuid not null default auth.uid()
        references auth.users (id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id)
);

create table public.document_versions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    version_number integer not null check (version_number > 0),
    storage_path text not null unique,
    file_name text not null check (length(trim(file_name)) between 1 and 255),
    content_type text not null,
    byte_size bigint not null check (byte_size between 1 and 52428800),
    created_by uuid not null default auth.uid()
        references auth.users (id) on delete restrict,
    created_at timestamptz not null default now(),
    foreign key (organization_id, document_id)
        references public.documents (organization_id, id) on delete cascade,
    unique (organization_id, document_id, version_number),
    check (
        storage_path ~ (
            '^' || organization_id::text || '/'
            || document_id::text || '/' || id::text || '/[^/]+$'
        )
    ),
    check (content_type in (
        'application/pdf',
        'application/msword',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.ms-excel',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.ms-powerpoint',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation',
        'text/plain',
        'text/markdown',
        'text/csv'
    ))
);

create index documents_organization_updated_idx
    on public.documents (organization_id, updated_at desc);
create index document_versions_document_version_idx
    on public.document_versions (organization_id, document_id, version_number desc);

create or replace function private.assign_document_version_number()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    perform 1
    from public.documents as d
    where d.organization_id = new.organization_id
      and d.id = new.document_id
    for update;

    if not found then
        raise exception 'Document does not exist in this organization';
    end if;

    select coalesce(max(v.version_number), 0) + 1
      into new.version_number
      from public.document_versions as v
     where v.organization_id = new.organization_id
       and v.document_id = new.document_id;

    return new;
end;
$$;

create trigger document_versions_assign_number
    before insert on public.document_versions
    for each row execute function private.assign_document_version_number();

create trigger documents_set_updated_at
    before update on public.documents
    for each row execute function private.set_updated_at();

alter table public.documents enable row level security;
alter table public.documents force row level security;
alter table public.document_versions enable row level security;
alter table public.document_versions force row level security;

create policy "users with document permission can read document metadata"
    on public.documents for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'documents.read'))
        or (select private.has_org_permission(organization_id, 'documents.manage'))
    );

create policy "authorized users can create document metadata"
    on public.documents for insert to authenticated
    with check (
        created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'documents.manage'))
    );

create policy "authorized users can update document metadata"
    on public.documents for update to authenticated
    using ((select private.has_org_permission(organization_id, 'documents.manage')))
    with check ((select private.has_org_permission(organization_id, 'documents.manage')));

create policy "authorized users can remove empty document metadata"
    on public.documents for delete to authenticated
    using (
        (select private.has_org_permission(organization_id, 'documents.manage'))
        and not exists (
            select 1
            from public.document_versions as v
            where v.organization_id = documents.organization_id
              and v.document_id = documents.id
        )
    );

create policy "users with document permission can read document versions"
    on public.document_versions for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'documents.read'))
        or (select private.has_org_permission(organization_id, 'documents.manage'))
    );

create policy "authorized users can create document versions"
    on public.document_versions for insert to authenticated
    with check (
        created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'documents.manage'))
        and exists (
            select 1
            from public.documents as d
            where d.organization_id = document_versions.organization_id
              and d.id = document_versions.document_id
        )
    );

revoke all on public.documents, public.document_versions from public, anon, authenticated;
grant select on public.documents, public.document_versions to authenticated;
grant insert (organization_id, title, description, created_by)
    on public.documents to authenticated;
grant update (title, description) on public.documents to authenticated;
grant delete on public.documents to authenticated;
grant insert (
    id,
    organization_id,
    document_id,
    storage_path,
    file_name,
    content_type,
    byte_size,
    created_by
)
on public.document_versions to authenticated;
revoke all on function private.assign_document_version_number()
    from public, anon, authenticated;


-- ============================================================================
-- Source migration: 20261203145000_006_document_ingestion.sql
-- ============================================================================

-- Migration 006: add document extraction, chunking, and vector-index storage.
-- Run only after migrations 001 through 005 succeed.

update storage.buckets
set allowed_mime_types = array[
    'application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'text/plain',
    'text/markdown',
    'text/csv'
]::text[]
where id = 'companybrain-documents';

do $$
begin
    if not exists (
        select 1
        from storage.buckets
        where id = 'companybrain-documents'
    ) then
        raise exception 'The companybrain-documents bucket from migration 004 was not found';
    end if;
end;
$$;

alter table public.document_versions
    add column processing_status text not null default 'pending'
        check (processing_status in ('pending', 'processing', 'ready', 'failed')),
    add column processing_error text
        check (processing_error is null or length(processing_error) <= 500),
    add column processed_at timestamptz,
    add constraint document_versions_org_document_id_key
        unique (organization_id, document_id, id);

create table public.processing_jobs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    version_id uuid not null,
    created_by uuid not null default auth.uid()
        references auth.users (id) on delete restrict,
    status text not null default 'queued'
        check (status in ('queued', 'processing', 'ready', 'failed')),
    stage text not null default 'queued'
        check (stage in ('queued', 'extracting', 'chunking', 'embedding', 'indexing', 'ready', 'failed')),
    chunk_count integer not null default 0 check (chunk_count >= 0),
    error_summary text check (error_summary is null or length(error_summary) <= 500),
    created_at timestamptz not null default now(),
    started_at timestamptz,
    completed_at timestamptz,
    foreign key (organization_id, document_id)
        references public.documents (organization_id, id) on delete cascade,
    foreign key (organization_id, document_id, version_id)
        references public.document_versions (organization_id, document_id, id) on delete cascade,
    unique (organization_id, id)
);

create unique index processing_jobs_one_active_per_version_idx
    on public.processing_jobs (organization_id, version_id)
    where status in ('queued', 'processing');
create index processing_jobs_version_created_idx
    on public.processing_jobs (organization_id, version_id, created_at desc);

create table public.document_chunks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    document_id uuid not null,
    version_id uuid not null,
    chunk_index integer not null check (chunk_index >= 0),
    content text not null check (length(trim(content)) > 0),
    metadata jsonb not null default '{}'::jsonb,
    content_hash text not null check (content_hash ~ '^[0-9a-f]{64}$'),
    embedding_model text not null check (length(trim(embedding_model)) between 1 and 100),
    embedding extensions.vector(768) not null,
    search_vector tsvector generated always as (to_tsvector('english', content)) stored,
    created_at timestamptz not null default now(),
    foreign key (organization_id, document_id, version_id)
        references public.document_versions (organization_id, document_id, id) on delete cascade,
    unique (organization_id, version_id, chunk_index)
);

create index document_chunks_version_idx
    on public.document_chunks (organization_id, document_id, version_id, chunk_index);
create index document_chunks_search_vector_idx
    on public.document_chunks using gin (search_vector);
create index document_chunks_embedding_hnsw_idx
    on public.document_chunks using hnsw (embedding extensions.vector_cosine_ops);

alter table public.processing_jobs enable row level security;
alter table public.processing_jobs force row level security;
alter table public.document_chunks enable row level security;
alter table public.document_chunks force row level security;

create policy "users with document permission can read processing jobs"
    on public.processing_jobs for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'documents.read'))
        or (select private.has_org_permission(organization_id, 'documents.manage'))
    );

create policy "document managers can create processing jobs"
    on public.processing_jobs for insert to authenticated
    with check (
        created_by = (select auth.uid())
        and (select private.has_org_permission(organization_id, 'documents.manage'))
        and exists (
            select 1
            from public.document_versions as v
            where v.organization_id = processing_jobs.organization_id
              and v.document_id = processing_jobs.document_id
              and v.id = processing_jobs.version_id
        )
    );

create policy "document managers can update processing jobs"
    on public.processing_jobs for update to authenticated
    using ((select private.has_org_permission(organization_id, 'documents.manage')))
    with check ((select private.has_org_permission(organization_id, 'documents.manage')));

create policy "users can read ready chunks for authorized documents"
    on public.document_chunks for select to authenticated
    using (
        exists (
            select 1
            from public.document_versions as v
            where v.organization_id = document_chunks.organization_id
              and v.document_id = document_chunks.document_id
              and v.id = document_chunks.version_id
              and v.processing_status = 'ready'
        )
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    );

revoke all on public.processing_jobs, public.document_chunks from public, anon, authenticated;
grant select on public.processing_jobs, public.document_chunks to authenticated;
grant insert (organization_id, document_id, version_id, created_by)
    on public.processing_jobs to authenticated;
grant update (stage)
    on public.processing_jobs to authenticated;
create or replace function public.replace_document_version_chunks(
    p_organization_id uuid,
    p_document_id uuid,
    p_version_id uuid,
    p_chunks jsonb,
    p_embedding_model text,
    p_reset boolean
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_inserted integer;
begin
    if auth.uid() is null
       or not private.has_org_permission(p_organization_id, 'documents.manage') then
        raise exception 'Document management permission is required'
            using errcode = '42501';
    end if;

    if p_chunks is null
       or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) = 0
       or jsonb_array_length(p_chunks) > 32
       or p_embedding_model is null
       or length(trim(p_embedding_model)) not between 1 and 100
       or p_reset is null then
        raise exception 'Invalid chunk batch';
    end if;
    if exists (
        select 1
        from jsonb_array_elements(p_chunks) as chunks(item)
        where jsonb_typeof(item) <> 'object'
           or jsonb_typeof(item -> 'chunk_index') <> 'number'
           or jsonb_typeof(item -> 'content') <> 'string'
           or length(trim(item ->> 'content')) not between 1 and 20000
           or jsonb_typeof(item -> 'embedding') <> 'string'
           or length(item ->> 'embedding') > 20000
           or (
               item ? 'metadata'
               and jsonb_typeof(item -> 'metadata') <> 'object'
           )
    ) then
        raise exception 'Invalid chunk data';
    end if;

    if not exists (
        select 1
        from public.document_versions as v
        where v.organization_id = p_organization_id
          and v.document_id = p_document_id
          and v.id = p_version_id
    ) then
        raise exception 'Document version does not exist'
            using errcode = '23503';
    end if;

    if p_reset then
        delete from public.document_chunks as c
        where c.organization_id = p_organization_id
          and c.document_id = p_document_id
          and c.version_id = p_version_id;
    end if;

    insert into public.document_chunks (
        organization_id,
        document_id,
        version_id,
        chunk_index,
        content,
        metadata,
        content_hash,
        embedding_model,
        embedding
    )
    select
        p_organization_id,
        p_document_id,
        p_version_id,
        (item ->> 'chunk_index')::integer,
        item ->> 'content',
        coalesce(item -> 'metadata', '{}'::jsonb),
        item ->> 'content_hash',
        p_embedding_model,
        (item ->> 'embedding')::extensions.vector
    from jsonb_array_elements(p_chunks) as chunks(item);

    get diagnostics v_inserted = row_count;
    return v_inserted;
end;
$$;

create or replace function public.start_document_processing_job(p_job_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
begin
    select *
      into v_job
      from public.processing_jobs
     where id = p_job_id
     for update;
    if not found
       or auth.uid() is null
       or not private.has_org_permission(v_job.organization_id, 'documents.manage') then
        raise exception 'Document management permission is required'
            using errcode = '42501';
    end if;
    if v_job.status <> 'queued' then
        raise exception 'Processing job is not queued';
    end if;

    update public.processing_jobs
       set status = 'processing',
           stage = 'extracting',
           started_at = now()
     where id = p_job_id;
    update public.document_versions
       set processing_status = 'processing',
           processing_error = null,
           processed_at = null
     where organization_id = v_job.organization_id
       and document_id = v_job.document_id
       and id = v_job.version_id;
end;
$$;

create or replace function public.finish_document_processing_job(
    p_job_id uuid,
    p_status text,
    p_chunk_count integer,
    p_error text default null
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
begin
    select *
      into v_job
      from public.processing_jobs
     where id = p_job_id
     for update;
    if not found
       or auth.uid() is null
       or not private.has_org_permission(v_job.organization_id, 'documents.manage') then
        raise exception 'Document management permission is required'
            using errcode = '42501';
    end if;
    if (
        v_job.status <> 'processing'
        and not (v_job.status = 'queued' and p_status = 'failed')
    )
       or p_status is null
       or p_status not in ('ready', 'failed')
       or p_chunk_count is null
       or p_chunk_count < 0
       or (p_error is not null and length(p_error) > 500) then
        raise exception 'Invalid processing result';
    end if;
    if p_status = 'ready' and (
        p_chunk_count = 0
        or not exists (
            select 1
            from public.document_chunks as c
            where c.organization_id = v_job.organization_id
              and c.document_id = v_job.document_id
              and c.version_id = v_job.version_id
        )
    ) then
        raise exception 'A version cannot be ready without indexed chunks';
    end if;

    update public.processing_jobs
       set status = p_status,
           stage = p_status,
           chunk_count = p_chunk_count,
           error_summary = case when p_status = 'failed' then p_error else null end,
           completed_at = now()
     where id = p_job_id;
    update public.document_versions
       set processing_status = p_status,
           processing_error = case when p_status = 'failed' then p_error else null end,
           processed_at = case when p_status = 'ready' then now() else null end
     where organization_id = v_job.organization_id
       and document_id = v_job.document_id
       and id = v_job.version_id;
end;
$$;

revoke all on function public.replace_document_version_chunks(uuid, uuid, uuid, jsonb, text, boolean)
    from public, anon;
revoke all on function public.start_document_processing_job(uuid) from public, anon;
revoke all on function public.finish_document_processing_job(uuid, text, integer, text)
    from public, anon;
grant execute on function public.replace_document_version_chunks(uuid, uuid, uuid, jsonb, text, boolean)
    to authenticated;
grant execute on function public.start_document_processing_job(uuid) to authenticated;
grant execute on function public.finish_document_processing_job(uuid, text, integer, text)
    to authenticated;


-- ============================================================================
-- Source migration: 20261203150000_007_secure_document_retrieval.sql
-- ============================================================================

-- Migration 007: add tenant-scoped hybrid document search for grounded answers.
-- Run only after migrations 001 through 006 succeed.

create or replace function public.search_document_chunks(
    p_organization_id uuid,
    p_query text,
    p_query_embedding extensions.vector(768),
    p_match_count integer default 8,
    p_min_similarity double precision default 0.25
)
returns table (
    chunk_id uuid,
    document_id uuid,
    version_id uuid,
    chunk_index integer,
    content text,
    metadata jsonb,
    document_title text,
    file_name text,
    version_number integer,
    similarity double precision,
    rank_score double precision
)
language plpgsql
stable
security invoker
set search_path = ''
as $$
begin
    if auth.uid() is null
       or p_organization_id is null
       or not (
           private.has_org_permission(p_organization_id, 'documents.read')
           or private.has_org_permission(p_organization_id, 'documents.manage')
       ) then
        raise exception 'Document access is required'
            using errcode = '42501';
    end if;

    if p_query is null
       or length(trim(p_query)) not between 1 and 2000
       or p_query_embedding is null
       or p_match_count is null
       or p_match_count not between 1 and 10
       or p_min_similarity is null
       or p_min_similarity not between 0 and 1 then
        raise exception 'Invalid document search request'
            using errcode = '22023';
    end if;

    return query
    with query_terms as (
        select pg_catalog.websearch_to_tsquery('english', p_query) as value
    ),
    vector_candidates as (
        select
            c.id,
            pg_catalog.row_number() over (
                order by c.embedding operator(extensions.<=>) p_query_embedding
            ) as candidate_rank,
            (
                1.0 - (
                    c.embedding operator(extensions.<=>) p_query_embedding
                )
            )::double precision as vector_similarity
        from public.document_chunks as c
        join public.document_versions as v
          on v.organization_id = c.organization_id
         and v.document_id = c.document_id
         and v.id = c.version_id
        where c.organization_id = p_organization_id
          and v.processing_status = 'ready'
          and (
              1.0 - (
                  c.embedding operator(extensions.<=>) p_query_embedding
              )
          ) >= p_min_similarity
        order by c.embedding operator(extensions.<=>) p_query_embedding
        limit p_match_count * 4
    ),
    text_candidates as (
        select
            c.id,
            pg_catalog.row_number() over (
                order by pg_catalog.ts_rank_cd(c.search_vector, query_terms.value) desc
            ) as candidate_rank
        from public.document_chunks as c
        join public.document_versions as v
          on v.organization_id = c.organization_id
         and v.document_id = c.document_id
         and v.id = c.version_id
        cross join query_terms
        where c.organization_id = p_organization_id
          and v.processing_status = 'ready'
          and c.search_vector @@ query_terms.value
        order by pg_catalog.ts_rank_cd(c.search_vector, query_terms.value) desc
        limit p_match_count * 4
    ),
    ranked_candidates as (
        select id, candidate_rank, vector_similarity
        from vector_candidates
        union all
        select id, candidate_rank, null::double precision
        from text_candidates
    ),
    fused_candidates as (
        select
            id,
            pg_catalog.sum(
                1.0 / (60.0 + candidate_rank::double precision)
            )::double precision as fused_score,
            pg_catalog.max(vector_similarity)::double precision as similarity
        from ranked_candidates
        group by id
    )
    select
        c.id,
        c.document_id,
        c.version_id,
        c.chunk_index,
        c.content,
        c.metadata,
        d.title,
        v.file_name,
        v.version_number,
        f.similarity,
        f.fused_score
    from fused_candidates as f
    join public.document_chunks as c
      on c.id = f.id
     and c.organization_id = p_organization_id
    join public.documents as d
      on d.organization_id = c.organization_id
     and d.id = c.document_id
    join public.document_versions as v
      on v.organization_id = c.organization_id
     and v.document_id = c.document_id
     and v.id = c.version_id
    where v.processing_status = 'ready'
    order by f.fused_score desc, f.similarity desc nulls last
    limit p_match_count;
end;
$$;

revoke all on function public.search_document_chunks(
    uuid,
    text,
    extensions.vector,
    integer,
    double precision
) from public, anon, authenticated;
grant execute on function public.search_document_chunks(
    uuid,
    text,
    extensions.vector,
    integer,
    double precision
) to authenticated;


-- ============================================================================
-- Source migration: 20261203151000_008_persistent_conversations.sql
-- ============================================================================

-- Migration 008: persist user-owned, organization-scoped grounded conversations.
-- Run only after migrations 001 through 007 succeed.

create table public.conversations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null
        references public.organizations (id) on delete cascade,
    owner_id uuid not null default auth.uid()
        references auth.users (id) on delete cascade,
    title text not null check (length(trim(title)) between 1 and 120),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    last_message_at timestamptz not null default now(),
    unique (organization_id, id)
);

create index conversations_owner_recent_idx
    on public.conversations (organization_id, owner_id, last_message_at desc);

create table public.messages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    conversation_id uuid not null,
    position integer not null check (position > 0),
    role text not null check (role in ('user', 'assistant')),
    content text not null check (length(trim(content)) between 1 and 8000),
    created_at timestamptz not null default now(),
    unique (organization_id, id),
    unique (organization_id, conversation_id, position),
    foreign key (organization_id, conversation_id)
        references public.conversations (organization_id, id) on delete cascade
);

create index messages_conversation_created_idx
    on public.messages (organization_id, conversation_id, position);

create table public.message_citations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    message_id uuid not null,
    source_id text not null check (source_id ~ '^S[1-8]$'),
    document_id uuid not null,
    version_id uuid not null,
    chunk_id uuid references public.document_chunks (id) on delete set null,
    title text not null,
    file_name text not null,
    version_number integer not null check (version_number > 0),
    chunk_index integer not null check (chunk_index >= 0),
    location jsonb not null default '{}'::jsonb
        check (jsonb_typeof(location) = 'object'),
    excerpt text not null check (length(excerpt) <= 360),
    created_at timestamptz not null default now(),
    foreign key (organization_id, message_id)
        references public.messages (organization_id, id) on delete cascade,
    unique (organization_id, message_id, source_id)
);

create index message_citations_message_idx
    on public.message_citations (organization_id, message_id);

alter table public.conversations enable row level security;
alter table public.conversations force row level security;
alter table public.messages enable row level security;
alter table public.messages force row level security;
alter table public.message_citations enable row level security;
alter table public.message_citations force row level security;

create policy "document readers can read their own conversations"
    on public.conversations for select to authenticated
    using (
        owner_id = (select auth.uid())
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    );

create policy "document readers can read their conversation messages"
    on public.messages for select to authenticated
    using (
        exists (
            select 1
            from public.conversations as c
            where c.organization_id = messages.organization_id
              and c.id = messages.conversation_id
              and c.owner_id = (select auth.uid())
        )
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    );

create policy "document readers can read citations for their conversations"
    on public.message_citations for select to authenticated
    using (
        exists (
            select 1
            from public.messages as m
            join public.conversations as c
              on c.organization_id = m.organization_id
             and c.id = m.conversation_id
            where m.organization_id = message_citations.organization_id
              and m.id = message_citations.message_id
              and m.role = 'assistant'
              and c.owner_id = (select auth.uid())
        )
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    );

revoke all on public.conversations, public.messages, public.message_citations
    from public, anon, authenticated;
grant select on public.conversations, public.messages, public.message_citations to authenticated;

create or replace function public.append_conversation_exchange(
    p_organization_id uuid,
    p_conversation_id uuid,
    p_title text,
    p_question text,
    p_answer text,
    p_citations jsonb
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_user_id uuid := auth.uid();
    v_conversation_id uuid;
    v_assistant_message_id uuid;
    v_next_position integer;
    v_expected_citations integer;
    v_inserted_citations integer;
begin
    if v_user_id is null
       or p_organization_id is null
       or not (
           private.has_org_permission(p_organization_id, 'documents.read')
           or private.has_org_permission(p_organization_id, 'documents.manage')
       ) then
        raise exception 'Document access is required'
            using errcode = '42501';
    end if;

    if p_title is null
       or length(trim(p_title)) not between 1 and 120
       or p_question is null
       or length(trim(p_question)) not between 1 and 2000
       or p_answer is null
       or length(trim(p_answer)) not between 1 and 8000
       or p_citations is null
       or jsonb_typeof(p_citations) <> 'array'
       or jsonb_array_length(p_citations) > 8 then
        raise exception 'Invalid conversation exchange'
            using errcode = '22023';
    end if;

    if exists (
        select 1
        from jsonb_array_elements(p_citations) as citation(value)
        where jsonb_typeof(citation.value) <> 'object'
           or jsonb_typeof(citation.value -> 'source_id') <> 'string'
           or (citation.value ->> 'source_id') !~ '^S[1-8]$'
           or jsonb_typeof(citation.value -> 'chunk_id') <> 'string'
    ) or (
        select count(distinct citation.value ->> 'source_id')
        from jsonb_array_elements(p_citations) as citation(value)
    ) <> jsonb_array_length(p_citations) then
        raise exception 'Invalid conversation citations'
            using errcode = '22023';
    end if;

    if p_conversation_id is null then
        insert into public.conversations (
            organization_id,
            owner_id,
            title
        )
        values (
            p_organization_id,
            v_user_id,
            left(trim(p_title), 120)
        )
        returning id into v_conversation_id;
    else
        select c.id
        into v_conversation_id
        from public.conversations as c
        where c.organization_id = p_organization_id
          and c.id = p_conversation_id
          and c.owner_id = v_user_id
        for update;

        if v_conversation_id is null then
            raise exception 'Conversation was not found'
                using errcode = '42501';
        end if;
    end if;

    select coalesce(max(m.position), 0) + 1
    into v_next_position
    from public.messages as m
    where m.organization_id = p_organization_id
      and m.conversation_id = v_conversation_id;

    insert into public.messages (
        organization_id,
        conversation_id,
        position,
        role,
        content
    )
    values (
        p_organization_id,
        v_conversation_id,
        v_next_position,
        'user',
        trim(p_question)
    );

    insert into public.messages (
        organization_id,
        conversation_id,
        position,
        role,
        content
    )
    values (
        p_organization_id,
        v_conversation_id,
        v_next_position + 1,
        'assistant',
        trim(p_answer)
    )
    returning id into v_assistant_message_id;

    v_expected_citations := jsonb_array_length(p_citations);

    insert into public.message_citations (
        organization_id,
        message_id,
        source_id,
        document_id,
        version_id,
        chunk_id,
        title,
        file_name,
        version_number,
        chunk_index,
        location,
        excerpt
    )
    select
        p_organization_id,
        v_assistant_message_id,
        citation.value ->> 'source_id',
        chunk.document_id,
        chunk.version_id,
        chunk.id,
        document.title,
        version.file_name,
        version.version_number,
        chunk.chunk_index,
        pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object(
            'page', chunk.metadata -> 'page',
            'heading', chunk.metadata -> 'heading',
            'sheet', chunk.metadata -> 'sheet',
            'slide', chunk.metadata -> 'slide',
            'section', chunk.metadata -> 'section'
        )),
        left(chunk.content, 360)
    from jsonb_array_elements(p_citations) as citation(value)
    join public.document_chunks as chunk
      on chunk.id = (citation.value ->> 'chunk_id')::uuid
     and chunk.organization_id = p_organization_id
    join public.document_versions as version
      on version.organization_id = chunk.organization_id
     and version.document_id = chunk.document_id
     and version.id = chunk.version_id
     and version.processing_status = 'ready'
    join public.documents as document
      on document.organization_id = chunk.organization_id
     and document.id = chunk.document_id;

    get diagnostics v_inserted_citations = row_count;
    if v_inserted_citations <> v_expected_citations then
        raise exception 'Conversation citation no longer references ready evidence'
            using errcode = '22023';
    end if;

    update public.conversations
    set updated_at = now(),
        last_message_at = now()
    where organization_id = p_organization_id
      and id = v_conversation_id;

    return v_conversation_id;
end;
$$;

revoke all on function public.append_conversation_exchange(
    uuid,
    uuid,
    text,
    text,
    text,
    jsonb
) from public, anon, authenticated;
grant execute on function public.append_conversation_exchange(
    uuid,
    uuid,
    text,
    text,
    text,
    jsonb
) to authenticated;


-- ============================================================================
-- Source migration: 20261203162000_009_admin_audit_and_durable_indexing.sql
-- ============================================================================

-- Migration 009: add append-only audit events and a leased Supabase-backed indexing queue.
-- Run only after migrations 001 through 008 succeed.

alter table public.processing_jobs
    add column attempt_count integer not null default 0
        check (attempt_count >= 0),
    add column max_attempts integer not null default 3
        check (max_attempts between 1 and 10),
    add column lease_expires_at timestamptz,
    add column claimed_by uuid;

create index processing_jobs_queue_idx
    on public.processing_jobs (status, created_at)
    where status in ('queued', 'processing');

create table public.audit_logs (
    id bigint generated always as identity primary key,
    organization_id uuid references public.organizations (id) on delete set null,
    actor_id uuid references auth.users (id) on delete set null,
    action text not null check (action in ('created', 'updated', 'deleted')),
    entity_type text not null check (length(entity_type) between 1 and 80),
    entity_id uuid,
    created_at timestamptz not null default now()
);

create index audit_logs_organization_recent_idx
    on public.audit_logs (organization_id, created_at desc, id desc);
create index audit_logs_actor_recent_idx
    on public.audit_logs (actor_id, created_at desc)
    where actor_id is not null;

alter table public.audit_logs enable row level security;
alter table public.audit_logs force row level security;

create policy "audit readers can read organization events"
    on public.audit_logs for select to authenticated
    using (
        organization_id is not null
        and (select private.has_org_permission(organization_id, 'audit.read'))
    );

revoke all on public.audit_logs from public, anon, authenticated;
grant select on public.audit_logs to authenticated;

create or replace function private.write_audit_log()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_row jsonb;
    v_organization_id uuid;
    v_entity_id uuid;
begin
    if tg_op = 'DELETE' then
        v_row := to_jsonb(old);
    else
        v_row := to_jsonb(new);
    end if;

    v_organization_id := nullif(v_row ->> 'organization_id', '')::uuid;
    v_entity_id := coalesce(
        nullif(v_row ->> 'id', ''),
        nullif(v_row ->> 'membership_id', ''),
        nullif(v_row ->> 'department_id', ''),
        nullif(v_row ->> 'document_id', ''),
        nullif(v_row ->> 'version_id', ''),
        nullif(v_row ->> 'conversation_id', ''),
        nullif(v_row ->> 'role_id', '')
    )::uuid;

    insert into public.audit_logs (
        organization_id,
        actor_id,
        action,
        entity_type,
        entity_id
    )
    values (
        v_organization_id,
        auth.uid(),
        case tg_op
            when 'INSERT' then 'created'
            when 'UPDATE' then 'updated'
            else 'deleted'
        end,
        tg_table_name,
        v_entity_id
    );
    return null;
end;
$$;

revoke all on function private.write_audit_log() from public, anon, authenticated;

create trigger audit_organization_memberships
    after insert or update or delete on public.organization_memberships
    for each row execute function private.write_audit_log();
create trigger audit_departments
    after insert or update or delete on public.departments
    for each row execute function private.write_audit_log();
create trigger audit_department_members
    after insert or update or delete on public.department_members
    for each row execute function private.write_audit_log();
create trigger audit_roles
    after insert or update or delete on public.roles
    for each row execute function private.write_audit_log();
create trigger audit_membership_roles
    after insert or update or delete on public.membership_roles
    for each row execute function private.write_audit_log();
create trigger audit_role_permissions
    after insert or update or delete on public.role_permissions
    for each row execute function private.write_audit_log();
create trigger audit_documents
    after insert or update or delete on public.documents
    for each row execute function private.write_audit_log();
create trigger audit_document_versions
    after insert or update or delete on public.document_versions
    for each row execute function private.write_audit_log();
create trigger audit_processing_jobs
    after insert or update or delete on public.processing_jobs
    for each row execute function private.write_audit_log();
create trigger audit_conversations
    after insert or update or delete on public.conversations
    for each row execute function private.write_audit_log();
create trigger audit_messages
    after insert or update or delete on public.messages
    for each row execute function private.write_audit_log();

create or replace function private.has_org_permission_for_user(
    p_user_id uuid,
    p_organization_id uuid,
    p_permission_key text
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as m
        join public.membership_roles as mr
          on mr.organization_id = m.organization_id
         and mr.membership_id = m.id
        join public.role_permissions as rp
          on rp.organization_id = mr.organization_id
         and rp.role_id = mr.role_id
        where m.organization_id = p_organization_id
          and m.user_id = p_user_id
          and m.status = 'active'
          and rp.permission_key = p_permission_key
    );
$$;

revoke all on function private.has_org_permission_for_user(uuid, uuid, text)
    from public, anon, authenticated;

create or replace function private.can_read_membership(
    p_organization_id uuid,
    p_membership_id uuid
)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.organization_memberships as target
        where target.organization_id = p_organization_id
          and target.id = p_membership_id
          and (
              target.user_id = (select auth.uid())
              or private.has_org_permission(
                  p_organization_id,
                  'users.read'
              )
              or (
                  target.status = 'active'
                  and exists (
                      select 1
                      from public.department_members as dm
                      where dm.organization_id = target.organization_id
                        and dm.membership_id = target.id
                        and private.can_read_department_members(
                            dm.organization_id,
                            dm.department_id
                        )
                  )
              )
          )
    );
$$;

create or replace function private.can_view_profile(p_target_user_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select p_target_user_id = (select auth.uid())
        or exists (
            select 1
            from public.organization_memberships as target
            where target.user_id = p_target_user_id
              and private.can_read_membership(target.organization_id, target.id)
        );
$$;

create or replace function public.set_organization_membership_status(
    p_organization_id uuid,
    p_membership_id uuid,
    p_status text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_user_id uuid;
    v_current_status text;
begin
    if auth.uid() is null
       or not private.has_org_permission(p_organization_id, 'users.manage') then
        raise exception 'User management permission is required'
            using errcode = '42501';
    end if;

    if p_status is null or p_status not in ('active', 'suspended', 'revoked') then
        raise exception 'Invalid membership status'
            using errcode = '22023';
    end if;

    select m.user_id, m.status
      into v_user_id, v_current_status
      from public.organization_memberships as m
     where m.organization_id = p_organization_id
       and m.id = p_membership_id
     for update;
    if not found then
        raise exception 'Membership was not found'
            using errcode = 'P0002';
    end if;
    if not (
        (v_current_status = 'active' and p_status in ('suspended', 'revoked'))
        or (v_current_status = 'suspended' and p_status in ('active', 'revoked'))
        or (v_current_status = 'invited' and p_status = 'revoked')
    ) then
        raise exception 'Invalid membership status transition'
            using errcode = '22023';
    end if;

    if v_user_id = auth.uid() then
        raise exception 'Administrators cannot change their own membership'
            using errcode = '42501';
    end if;
    if exists (
        select 1
        from public.membership_roles as mr
        join public.roles as r
          on r.organization_id = mr.organization_id
         and r.id = mr.role_id
        where mr.organization_id = p_organization_id
          and mr.membership_id = p_membership_id
          and r.role_key = 'org_admin'
    ) then
        raise exception 'Organization administrator memberships cannot be changed here'
            using errcode = '42501';
    end if;

    update public.organization_memberships
       set status = p_status
     where organization_id = p_organization_id
       and id = p_membership_id;
end;
$$;

revoke all on function public.set_organization_membership_status(uuid, uuid, text)
    from public, anon;
revoke update (status) on public.organization_memberships from authenticated;
grant execute on function public.set_organization_membership_status(uuid, uuid, text)
    to authenticated;

drop policy "organization administrators can remove other memberships"
    on public.organization_memberships;
create policy "organization administrators can remove other memberships"
    on public.organization_memberships for delete to authenticated
    using (
        user_id <> (select auth.uid())
        and (select private.has_org_permission(organization_id, 'users.manage'))
        and not exists (
            select 1
            from public.membership_roles as mr
            join public.roles as r
              on r.organization_id = mr.organization_id
             and r.id = mr.role_id
            where mr.organization_id = organization_memberships.organization_id
              and mr.membership_id = organization_memberships.id
              and r.role_key = 'org_admin'
        )
    );

create or replace function public.claim_next_document_processing_job(
    p_worker_id uuid,
    p_lease_seconds integer default 1800
)
returns table (
    job_id uuid,
    organization_id uuid,
    document_id uuid,
    version_id uuid,
    storage_path text,
    file_name text,
    content_type text,
    byte_size bigint,
    attempt_count integer
)
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
    v_claimed public.processing_jobs%rowtype;
begin
    if coalesce(auth.role(), '') <> 'service_role' then
        raise exception 'Worker service credentials are required'
            using errcode = '42501';
    end if;
    if p_worker_id is null or p_lease_seconds not between 60 and 1800 then
        raise exception 'Invalid worker lease'
            using errcode = '22023';
    end if;

    for v_job in
        select j.*
        from public.processing_jobs as j
        where j.status = 'processing'
          and (j.lease_expires_at is null or j.lease_expires_at <= now())
        order by j.created_at
        for update skip locked
    loop
        if v_job.attempt_count >= v_job.max_attempts then
            update public.processing_jobs
               set status = 'failed',
                   stage = 'failed',
                   error_summary = 'The indexing worker stopped before completing the job.',
                   completed_at = now(),
                   lease_expires_at = null,
                   claimed_by = null
             where id = v_job.id;
            update public.document_versions
               set processing_status = 'failed',
                   processing_error = 'The indexing worker stopped before completing the job.',
                   processed_at = null
             where organization_id = v_job.organization_id
               and document_id = v_job.document_id
               and id = v_job.version_id;
        else
            update public.processing_jobs
               set status = 'queued',
                   stage = 'queued',
                   error_summary = 'The indexing worker stopped; the job was requeued.',
                   lease_expires_at = null,
                   claimed_by = null
             where id = v_job.id;
            update public.document_versions
               set processing_status = 'pending',
                   processing_error = 'The indexing worker stopped; the job was requeued.',
                   processed_at = null
             where organization_id = v_job.organization_id
               and document_id = v_job.document_id
               and id = v_job.version_id;
        end if;
    end loop;

    for v_job in
        select j.*
        from public.processing_jobs as j
        where j.status = 'queued'
          and not private.has_org_permission_for_user(
              j.created_by,
              j.organization_id,
              'documents.manage'
          )
        order by j.created_at
        for update skip locked
    loop
        update public.processing_jobs
           set status = 'failed',
               stage = 'failed',
               error_summary = 'Document-management access was revoked before indexing.',
               completed_at = now()
         where id = v_job.id;
        update public.document_versions
           set processing_status = 'failed',
               processing_error = 'Document-management access was revoked before indexing.',
               processed_at = null
         where organization_id = v_job.organization_id
           and document_id = v_job.document_id
           and id = v_job.version_id;
    end loop;

    select j.*
      into v_job
      from public.processing_jobs as j
     where j.status = 'queued'
       and private.has_org_permission_for_user(
           j.created_by,
           j.organization_id,
           'documents.manage'
       )
     order by j.created_at, j.id
     for update skip locked
     limit 1;
    if not found then
        return;
    end if;

    update public.processing_jobs as j
       set status = 'processing',
           stage = 'extracting',
           error_summary = null,
           attempt_count = j.attempt_count + 1,
           started_at = coalesce(j.started_at, now()),
           completed_at = null,
           claimed_by = p_worker_id,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds)
     where j.id = v_job.id
     returning j.* into v_claimed;

    update public.document_versions
       set processing_status = 'processing',
           processing_error = null,
           processed_at = null
     where organization_id = v_claimed.organization_id
       and document_id = v_claimed.document_id
       and id = v_claimed.version_id;

    return query
    select
        v_claimed.id,
        v_claimed.organization_id,
        v_claimed.document_id,
        v_claimed.version_id,
        v.storage_path,
        v.file_name,
        v.content_type,
        v.byte_size,
        v_claimed.attempt_count
    from public.document_versions as v
    where v.organization_id = v_claimed.organization_id
      and v.document_id = v_claimed.document_id
      and v.id = v_claimed.version_id;
end;
$$;

create or replace function public.update_document_processing_stage(
    p_job_id uuid,
    p_worker_id uuid,
    p_stage text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
    if coalesce(auth.role(), '') <> 'service_role' then
        raise exception 'Worker service credentials are required'
            using errcode = '42501';
    end if;
    if p_stage is null or p_stage not in ('extracting', 'chunking', 'embedding', 'indexing') then
        raise exception 'Invalid processing stage'
            using errcode = '22023';
    end if;

    update public.processing_jobs as j
       set stage = p_stage,
           lease_expires_at = now() + interval '30 minutes'
     where j.id = p_job_id
       and j.status = 'processing'
       and j.claimed_by = p_worker_id
       and j.lease_expires_at > now()
       and private.has_org_permission_for_user(
           j.created_by,
           j.organization_id,
           'documents.manage'
       );
    if not found then
        raise exception 'The processing job lease is no longer valid'
            using errcode = '42501';
    end if;
end;
$$;

create or replace function public.replace_document_version_chunks_for_job(
    p_job_id uuid,
    p_worker_id uuid,
    p_chunks jsonb,
    p_embedding_model text,
    p_reset boolean
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
    v_inserted integer;
begin
    if coalesce(auth.role(), '') <> 'service_role' then
        raise exception 'Worker service credentials are required'
            using errcode = '42501';
    end if;
    select j.*
      into v_job
      from public.processing_jobs as j
     where j.id = p_job_id
       and j.status = 'processing'
       and j.claimed_by = p_worker_id
       and j.lease_expires_at > now()
       and private.has_org_permission_for_user(
           j.created_by,
           j.organization_id,
           'documents.manage'
       )
     for update;
    if not found then
        raise exception 'The processing job lease is no longer valid'
            using errcode = '42501';
    end if;
    if p_chunks is null
       or jsonb_typeof(p_chunks) <> 'array'
       or jsonb_array_length(p_chunks) = 0
       or jsonb_array_length(p_chunks) > 32
       or p_embedding_model is null
       or length(trim(p_embedding_model)) not between 1 and 100
       or p_reset is null then
        raise exception 'Invalid chunk batch'
            using errcode = '22023';
    end if;
    if exists (
        select 1
        from jsonb_array_elements(p_chunks) as chunks(item)
        where jsonb_typeof(item) <> 'object'
           or jsonb_typeof(item -> 'chunk_index') <> 'number'
           or (item ->> 'chunk_index')::integer < 0
           or jsonb_typeof(item -> 'content') <> 'string'
           or length(trim(item ->> 'content')) not between 1 and 20000
           or jsonb_typeof(item -> 'content_hash') <> 'string'
           or (item ->> 'content_hash') !~ '^[0-9a-f]{64}$'
           or jsonb_typeof(item -> 'embedding') <> 'string'
           or length(item ->> 'embedding') > 20000
           or (
               item ? 'metadata'
               and jsonb_typeof(item -> 'metadata') <> 'object'
           )
    ) then
        raise exception 'Invalid chunk data'
            using errcode = '22023';
    end if;

    if p_reset then
        delete from public.document_chunks as c
         where c.organization_id = v_job.organization_id
           and c.document_id = v_job.document_id
           and c.version_id = v_job.version_id;
    end if;

    insert into public.document_chunks (
        organization_id,
        document_id,
        version_id,
        chunk_index,
        content,
        metadata,
        content_hash,
        embedding_model,
        embedding
    )
    select
        v_job.organization_id,
        v_job.document_id,
        v_job.version_id,
        (item ->> 'chunk_index')::integer,
        item ->> 'content',
        coalesce(item -> 'metadata', '{}'::jsonb),
        item ->> 'content_hash',
        p_embedding_model,
        (item ->> 'embedding')::extensions.vector
    from jsonb_array_elements(p_chunks) as chunks(item);

    get diagnostics v_inserted = row_count;
    return v_inserted;
end;
$$;

create or replace function public.finish_document_processing_job_for_worker(
    p_job_id uuid,
    p_worker_id uuid,
    p_status text,
    p_chunk_count integer,
    p_error text default null
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
    v_final_status text;
    v_stored_count integer;
begin
    if coalesce(auth.role(), '') <> 'service_role' then
        raise exception 'Worker service credentials are required'
            using errcode = '42501';
    end if;
    select j.*
      into v_job
      from public.processing_jobs as j
     where j.id = p_job_id
       and j.status = 'processing'
       and j.claimed_by = p_worker_id
       and j.lease_expires_at > now()
       and private.has_org_permission_for_user(
           j.created_by,
           j.organization_id,
           'documents.manage'
       )
     for update;
    if not found then
        raise exception 'The processing job lease is no longer valid'
            using errcode = '42501';
    end if;
    if p_status not in ('ready', 'failed')
       or p_chunk_count is null
       or p_chunk_count < 0
       or (p_error is not null and length(p_error) > 500) then
        raise exception 'Invalid processing result'
            using errcode = '22023';
    end if;

    if p_status = 'ready' then
        select count(*)::integer
          into v_stored_count
          from public.document_chunks as c
         where c.organization_id = v_job.organization_id
           and c.document_id = v_job.document_id
           and c.version_id = v_job.version_id;
        if p_chunk_count = 0 or v_stored_count <> p_chunk_count then
            raise exception 'A version cannot be ready without all indexed chunks'
                using errcode = '22023';
        end if;
        v_final_status := 'ready';
    elsif v_job.attempt_count >= v_job.max_attempts then
        v_final_status := 'failed';
    else
        v_final_status := 'queued';
    end if;

    update public.processing_jobs
       set status = v_final_status,
           stage = case when v_final_status = 'queued' then 'queued' else v_final_status end,
           chunk_count = case when v_final_status = 'ready' then p_chunk_count else 0 end,
           error_summary = case when v_final_status = 'ready' then null else p_error end,
           completed_at = case when v_final_status = 'queued' then null else now() end,
           lease_expires_at = null,
           claimed_by = null
     where id = p_job_id;

    update public.document_versions
       set processing_status = case
               when v_final_status = 'queued' then 'pending'
               else v_final_status
           end,
           processing_error = case
               when v_final_status = 'ready' then null
               else p_error
           end,
           processed_at = case when v_final_status = 'ready' then now() else null end
     where organization_id = v_job.organization_id
       and document_id = v_job.document_id
       and id = v_job.version_id;

    return v_final_status;
end;
$$;

revoke all on function public.claim_next_document_processing_job(uuid, integer)
    from public, anon, authenticated;
revoke all on function public.update_document_processing_stage(uuid, uuid, text)
    from public, anon, authenticated;
revoke all on function public.replace_document_version_chunks_for_job(uuid, uuid, jsonb, text, boolean)
    from public, anon, authenticated;
revoke all on function public.finish_document_processing_job_for_worker(uuid, uuid, text, integer, text)
    from public, anon, authenticated;

grant execute on function public.claim_next_document_processing_job(uuid, integer) to service_role;
grant execute on function public.update_document_processing_stage(uuid, uuid, text) to service_role;
grant execute on function public.replace_document_version_chunks_for_job(uuid, uuid, jsonb, text, boolean)
    to service_role;
grant execute on function public.finish_document_processing_job_for_worker(uuid, uuid, text, integer, text)
    to service_role;

-- Verification:
-- select column_name from information_schema.columns
-- where table_schema = 'public' and table_name = 'processing_jobs'
--   and column_name in ('attempt_count', 'max_attempts', 'lease_expires_at', 'claimed_by');
-- select to_regclass('public.audit_logs') as audit_logs,
--        to_regprocedure('public.claim_next_document_processing_job(uuid,integer)') as worker_claim,
--        to_regprocedure('public.finish_document_processing_job_for_worker(uuid,uuid,text,integer,text)')
--            as worker_finish;


-- ============================================================================
-- Source migration: 20261203170000_010_bulk_invite_audit_actor.sql
-- ============================================================================

create or replace function private.write_audit_log()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_row jsonb;
    v_organization_id uuid;
    v_entity_id uuid;
    v_actor_id uuid;
begin
    if tg_op = 'DELETE' then
        v_row := to_jsonb(old);
    else
        v_row := to_jsonb(new);
    end if;

    v_organization_id := nullif(v_row ->> 'organization_id', '')::uuid;
    v_entity_id := coalesce(
        nullif(v_row ->> 'id', ''),
        nullif(v_row ->> 'membership_id', ''),
        nullif(v_row ->> 'department_id', ''),
        nullif(v_row ->> 'document_id', ''),
        nullif(v_row ->> 'version_id', ''),
        nullif(v_row ->> 'conversation_id', ''),
        nullif(v_row ->> 'role_id', '')
    )::uuid;
    v_actor_id := coalesce(
        auth.uid(),
        nullif(v_row ->> 'created_by', '')::uuid,
        nullif(v_row ->> 'assigned_by', '')::uuid
    );

    if v_actor_id is null and tg_table_name = 'department_members' then
        select membership.created_by
        into v_actor_id
        from public.organization_memberships as membership
        where membership.organization_id = v_organization_id
          and membership.id = nullif(v_row ->> 'membership_id', '')::uuid;
    end if;

    insert into public.audit_logs (
        organization_id,
        actor_id,
        action,
        entity_type,
        entity_id
    )
    values (
        v_organization_id,
        v_actor_id,
        case tg_op
            when 'INSERT' then 'created'
            when 'UPDATE' then 'updated'
            else 'deleted'
        end,
        tg_table_name,
        v_entity_id
    );
    return null;
end;
$$;

revoke all on function private.write_audit_log() from public, anon, authenticated;


-- ============================================================================
-- Source migration: 20261204110000_011_fix_worker_claim_column_ambiguity.sql
-- ============================================================================

create or replace function public.claim_next_document_processing_job(
    p_worker_id uuid,
    p_lease_seconds integer default 1800
)
returns table (
    job_id uuid,
    organization_id uuid,
    document_id uuid,
    version_id uuid,
    storage_path text,
    file_name text,
    content_type text,
    byte_size bigint,
    attempt_count integer
)
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_job public.processing_jobs%rowtype;
    v_claimed public.processing_jobs%rowtype;
begin
    if coalesce(auth.role(), '') <> 'service_role' then
        raise exception 'Worker service credentials are required'
            using errcode = '42501';
    end if;
    if p_worker_id is null or p_lease_seconds not between 60 and 1800 then
        raise exception 'Invalid worker lease'
            using errcode = '22023';
    end if;

    for v_job in
        select j.*
        from public.processing_jobs as j
        where j.status = 'processing'
          and (j.lease_expires_at is null or j.lease_expires_at <= now())
        order by j.created_at
        for update skip locked
    loop
        if v_job.attempt_count >= v_job.max_attempts then
            update public.processing_jobs as processing_job
               set status = 'failed',
                   stage = 'failed',
                   error_summary = 'The indexing worker stopped before completing the job.',
                   completed_at = now(),
                   lease_expires_at = null,
                   claimed_by = null
             where processing_job.id = v_job.id;
            update public.document_versions as document_version
               set processing_status = 'failed',
                   processing_error = 'The indexing worker stopped before completing the job.',
                   processed_at = null
             where document_version.organization_id = v_job.organization_id
               and document_version.document_id = v_job.document_id
               and document_version.id = v_job.version_id;
        else
            update public.processing_jobs as processing_job
               set status = 'queued',
                   stage = 'queued',
                   error_summary = 'The indexing worker stopped; the job was requeued.',
                   lease_expires_at = null,
                   claimed_by = null
             where processing_job.id = v_job.id;
            update public.document_versions as document_version
               set processing_status = 'pending',
                   processing_error = 'The indexing worker stopped; the job was requeued.',
                   processed_at = null
             where document_version.organization_id = v_job.organization_id
               and document_version.document_id = v_job.document_id
               and document_version.id = v_job.version_id;
        end if;
    end loop;

    for v_job in
        select j.*
        from public.processing_jobs as j
        where j.status = 'queued'
          and not private.has_org_permission_for_user(
              j.created_by,
              j.organization_id,
              'documents.manage'
          )
        order by j.created_at
        for update skip locked
    loop
        update public.processing_jobs as processing_job
           set status = 'failed',
               stage = 'failed',
               error_summary = 'Document-management access was revoked before indexing.',
               completed_at = now()
         where processing_job.id = v_job.id;
        update public.document_versions as document_version
           set processing_status = 'failed',
               processing_error = 'Document-management access was revoked before indexing.',
               processed_at = null
         where document_version.organization_id = v_job.organization_id
           and document_version.document_id = v_job.document_id
           and document_version.id = v_job.version_id;
    end loop;

    select j.*
      into v_job
      from public.processing_jobs as j
     where j.status = 'queued'
       and private.has_org_permission_for_user(
           j.created_by,
           j.organization_id,
           'documents.manage'
       )
     order by j.created_at, j.id
     for update skip locked
     limit 1;
    if not found then
        return;
    end if;

    update public.processing_jobs as processing_job
       set status = 'processing',
           stage = 'extracting',
           error_summary = null,
           attempt_count = processing_job.attempt_count + 1,
           started_at = coalesce(processing_job.started_at, now()),
           completed_at = null,
           claimed_by = p_worker_id,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds)
     where processing_job.id = v_job.id
     returning processing_job.* into v_claimed;

    update public.document_versions as document_version
       set processing_status = 'processing',
           processing_error = null,
           processed_at = null
     where document_version.organization_id = v_claimed.organization_id
       and document_version.document_id = v_claimed.document_id
       and document_version.id = v_claimed.version_id;

    return query
    select
        v_claimed.id,
        v_claimed.organization_id,
        v_claimed.document_id,
        v_claimed.version_id,
        version.storage_path,
        version.file_name,
        version.content_type,
        version.byte_size,
        v_claimed.attempt_count
    from public.document_versions as version
    where version.organization_id = v_claimed.organization_id
      and version.document_id = v_claimed.document_id
      and version.id = v_claimed.version_id;
end;
$$;


-- ============================================================================
-- Source migration: 20261204120000_012_complete_document_deletion.sql
-- ============================================================================

alter table public.documents
    add column deletion_started_at timestamptz,
    add column deletion_started_by uuid
        references auth.users (id) on delete set null;

create or replace function private.reject_document_mutations_during_deletion()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_deletion_started_at timestamptz;
begin
    select d.deletion_started_at
      into v_deletion_started_at
      from public.documents as d
     where d.organization_id = new.organization_id
       and d.id = new.document_id
     for update;

    if not found then
        raise exception 'Document does not exist in this organization'
            using errcode = '23503';
    end if;
    if v_deletion_started_at is not null then
        raise exception 'Document deletion is in progress'
            using errcode = '55000';
    end if;

    return new;
end;
$$;

create trigger document_versions_reject_deletion
    before insert on public.document_versions
    for each row execute function private.reject_document_mutations_during_deletion();

create trigger processing_jobs_reject_deletion
    before insert on public.processing_jobs
    for each row execute function private.reject_document_mutations_during_deletion();

revoke all on function private.reject_document_mutations_during_deletion()
    from public, anon, authenticated;

create or replace function private.can_upload_document_object(
    p_organization_id uuid,
    p_document_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_deletion_started_at timestamptz;
begin
    if auth.uid() is null
       or not private.has_org_permission(p_organization_id, 'documents.manage') then
        return false;
    end if;

    select d.deletion_started_at
      into v_deletion_started_at
      from public.documents as d
     where d.organization_id = p_organization_id
       and d.id = p_document_id
     for update;

    if not found then
        return false;
    end if;

    return v_deletion_started_at is null;
end;
$$;

revoke all on function private.can_upload_document_object(uuid, uuid)
    from public, anon;
grant execute on function private.can_upload_document_object(uuid, uuid)
    to authenticated;

drop policy "organization members can read authorized document objects"
    on storage.objects;
create policy "organization members can read authorized document objects"
    on storage.objects for select to authenticated
    using (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             and (storage.foldername(name))[2] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then exists (
                select 1
                from public.documents as d
                where d.organization_id = ((storage.foldername(name))[1])::uuid
                  and d.id = ((storage.foldername(name))[2])::uuid
                  and (
                      (select private.has_org_permission(
                          ((storage.foldername(name))[1])::uuid,
                          'documents.manage'
                      ))
                      or (
                          d.deletion_started_at is null
                          and (select private.has_org_permission(
                              ((storage.foldername(name))[1])::uuid,
                              'documents.read'
                          ))
                      )
                  )
            )
            else false
        end
    );

drop policy "authorized users can upload organization document objects"
    on storage.objects;
create policy "authorized users can upload organization document objects"
    on storage.objects for insert to authenticated
    with check (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             and (storage.foldername(name))[2] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.can_upload_document_object(
                ((storage.foldername(name))[1])::uuid,
                ((storage.foldername(name))[2])::uuid
            ))
            else false
        end
    );

drop policy "authorized users can update organization document objects"
    on storage.objects;
create policy "authorized users can update organization document objects"
    on storage.objects for update to authenticated
    using (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             and (storage.foldername(name))[2] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.can_upload_document_object(
                ((storage.foldername(name))[1])::uuid,
                ((storage.foldername(name))[2])::uuid
            ))
            else false
        end
    )
    with check (
        bucket_id = 'companybrain-documents'
        and case
            when (storage.foldername(name))[1] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             and (storage.foldername(name))[2] ~*
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
            then (select private.can_upload_document_object(
                ((storage.foldername(name))[1])::uuid,
                ((storage.foldername(name))[2])::uuid
            ))
            else false
        end
    );

create or replace function public.begin_document_deletion(
    p_organization_id uuid,
    p_document_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_document public.documents%rowtype;
    v_storage_paths jsonb;
begin
    if auth.uid() is null
       or not private.has_org_permission(p_organization_id, 'documents.manage') then
        raise exception 'Document-management access is required'
            using errcode = '42501';
    end if;

    select d.*
      into v_document
      from public.documents as d
     where d.organization_id = p_organization_id
       and d.id = p_document_id
     for update;
    if not found then
        raise exception 'Document does not exist'
            using errcode = 'P0002';
    end if;

    if v_document.deletion_started_at is null then
        update public.documents
           set deletion_started_at = now(),
               deletion_started_by = auth.uid()
         where organization_id = p_organization_id
           and id = p_document_id;
    end if;

    delete from public.processing_jobs
     where organization_id = p_organization_id
       and document_id = p_document_id;

    delete from public.document_chunks
     where organization_id = p_organization_id
       and document_id = p_document_id;

    select coalesce(
        jsonb_agg(o.name order by o.name),
        '[]'::jsonb
    )
      into v_storage_paths
      from storage.objects as o
     where o.bucket_id = 'companybrain-documents'
       and pg_catalog.starts_with(
           o.name,
           p_organization_id::text || '/' || p_document_id::text || '/'
       );

    return jsonb_build_object(
        'document_id', p_document_id,
        'storage_paths', v_storage_paths
    );
end;
$$;

revoke all on function public.begin_document_deletion(uuid, uuid)
    from public, anon, service_role;
grant execute on function public.begin_document_deletion(uuid, uuid)
    to authenticated;

create or replace function public.finish_document_deletion(
    p_organization_id uuid,
    p_document_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_document public.documents%rowtype;
    v_removed_conversations integer;
begin
    if auth.uid() is null
       or not private.has_org_permission(p_organization_id, 'documents.manage') then
        raise exception 'Document-management access is required'
            using errcode = '42501';
    end if;

    select d.*
      into v_document
      from public.documents as d
     where d.organization_id = p_organization_id
       and d.id = p_document_id
     for update;
    if not found then
        raise exception 'Document does not exist'
            using errcode = 'P0002';
    end if;
    if v_document.deletion_started_at is null then
        raise exception 'Document deletion has not been started'
            using errcode = '55000';
    end if;

    if exists (
        select 1
        from storage.objects as o
        where o.bucket_id = 'companybrain-documents'
          and pg_catalog.starts_with(
              o.name,
              p_organization_id::text || '/' || p_document_id::text || '/'
          )
    ) then
        raise exception 'Document Storage objects still remain'
            using errcode = '55000';
    end if;

    delete from public.conversations as c
    where c.organization_id = p_organization_id
      and exists (
          select 1
          from public.messages as m
          join public.message_citations as mc
            on mc.organization_id = m.organization_id
           and mc.message_id = m.id
          where m.organization_id = c.organization_id
            and m.conversation_id = c.id
            and mc.document_id = p_document_id
      );
    get diagnostics v_removed_conversations = row_count;

    delete from public.message_citations as mc
     where mc.organization_id = p_organization_id
       and mc.document_id = p_document_id;

    delete from public.documents as d
     where d.organization_id = p_organization_id
       and d.id = p_document_id
       and d.deletion_started_at is not null;

    if not found then
        raise exception 'Document could not be removed'
            using errcode = '55000';
    end if;

    return jsonb_build_object(
        'deleted', true,
        'removed_conversations', v_removed_conversations
    );
end;
$$;

revoke all on function public.finish_document_deletion(uuid, uuid)
    from public, anon, service_role;
grant execute on function public.finish_document_deletion(uuid, uuid)
    to authenticated;
