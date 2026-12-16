-- Migration 015: production employee/HR context for the agentic HR vertical slice.
-- Run only after migrations 001 through 014 succeed. Do not rerun on an existing project.

insert into public.permissions (permission_key, description) values
    ('hr.profile.read', 'Read employee HR profiles within the organization'),
    ('hr.profile.manage', 'Create and update employee HR profiles'),
    ('hr.records.read', 'Read employee leave, attendance, salary, and advance records'),
    ('hr.records.manage', 'Create and update employee HR records'),
    ('hr.policy.manage', 'Approve and manage effective HR policy rules')
on conflict (permission_key) do nothing;

create table public.employee_profiles (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    user_id uuid not null references auth.users (id) on delete cascade,
    employee_number text not null check (length(trim(employee_number)) between 1 and 64),
    employment_category text not null
        check (employment_category in ('full_time', 'part_time', 'contract', 'intern')),
    employment_status text not null
        check (employment_status in ('active', 'probation', 'on_leave', 'suspended', 'terminated')),
    joining_date date not null,
    probation_end_date date,
    department_id uuid,
    designation text check (designation is null or length(designation) <= 160),
    is_active boolean not null default true,
    extra jsonb not null default '{}'::jsonb
        check (jsonb_typeof(extra) = 'object'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, id),
    unique (organization_id, user_id),
    unique (organization_id, employee_number),
    foreign key (organization_id, department_id)
        references public.departments (organization_id, id) on delete set null
);

create index employee_profiles_org_active_idx
    on public.employee_profiles (organization_id, is_active, employment_status);

alter table public.document_chunks
    add constraint document_chunks_org_id_key unique (organization_id, id),
    add constraint document_chunks_org_document_version_id_key
        unique (organization_id, document_id, version_id, id);

create table public.hr_policy_rules (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    rule_key text not null
        check (rule_key ~ '^[a-z][a-z0-9_.-]{1,95}$'),
    rule_value jsonb not null check (jsonb_typeof(rule_value) = 'object'),
    effective_from date not null,
    effective_to date,
    status text not null default 'draft'
        check (status in ('draft', 'approved', 'superseded', 'retired')),
    approved_by uuid references auth.users (id) on delete set null,
    approved_at timestamptz,
    source_document_id uuid,
    source_version_id uuid,
    source_chunk_id uuid,
    source_excerpt text check (source_excerpt is null or length(source_excerpt) <= 1000),
    created_by uuid not null default auth.uid() references auth.users (id) on delete restrict,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (effective_to is null or effective_to >= effective_from),
    check ((source_document_id is null and source_version_id is null)
           or (source_document_id is not null and source_version_id is not null)),
    check ((source_chunk_id is null)
           or (source_document_id is not null
               and source_version_id is not null
               and source_chunk_id is not null)),
    check ((status = 'approved' and approved_by is not null and approved_at is not null)
           or (status <> 'approved')),
    unique (organization_id, id),
    foreign key (organization_id, source_document_id)
        references public.documents (organization_id, id) on delete set null,
    foreign key (organization_id, source_document_id, source_version_id)
        references public.document_versions (organization_id, document_id, id)
        on delete set null,
    foreign key (
        organization_id, source_document_id, source_version_id, source_chunk_id
    ) references public.document_chunks (
        organization_id, document_id, version_id, id
    ) on delete set null
);

create index hr_policy_rules_org_lookup_idx
    on public.hr_policy_rules (organization_id, rule_key, status, effective_from, effective_to);

create table public.employee_leave_balances (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    employee_profile_id uuid not null,
    leave_category text not null check (leave_category in ('annual', 'sick', 'casual')),
    policy_rule_id uuid,
    entitlement_days numeric(8,3) not null check (entitlement_days >= 0),
    carry_forward_days numeric(8,3) not null default 0 check (carry_forward_days >= 0),
    used_days numeric(8,3) not null default 0 check (used_days >= 0),
    encashed_days numeric(8,3) not null default 0 check (encashed_days >= 0),
    effective_from date not null,
    effective_to date,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (effective_to is null or effective_to >= effective_from),
    unique (organization_id, id),
    foreign key (organization_id, employee_profile_id)
        references public.employee_profiles (organization_id, id) on delete cascade,
    foreign key (organization_id, policy_rule_id)
        references public.hr_policy_rules (organization_id, id) on delete restrict,
    unique (organization_id, employee_profile_id, leave_category, effective_from)
);

create index employee_leave_balances_lookup_idx
    on public.employee_leave_balances
       (organization_id, employee_profile_id, leave_category, effective_from, effective_to);

create table public.leave_requests (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    employee_profile_id uuid not null,
    leave_category text not null check (leave_category in ('annual', 'sick', 'casual')),
    start_date date not null,
    end_date date not null,
    requested_days numeric(8,3) not null check (requested_days >= 0),
    approved_days numeric(8,3) check (approved_days is null or approved_days >= 0),
    status text not null default 'pending'
        check (status in ('pending', 'approved', 'rejected', 'cancelled')),
    decided_by uuid references auth.users (id) on delete set null,
    decided_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (end_date >= start_date),
    check ((status = 'approved' and approved_days is not null)
           or (status <> 'approved')),
    unique (organization_id, id),
    foreign key (organization_id, employee_profile_id)
        references public.employee_profiles (organization_id, id) on delete cascade
);

create index leave_requests_lookup_idx
    on public.leave_requests
       (organization_id, employee_profile_id, leave_category, status, start_date);

create table public.attendance_records (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    employee_profile_id uuid not null,
    attendance_date date not null,
    status text not null
        check (status in ('present', 'absent', 'late', 'remote', 'on_leave', 'holiday')),
    late_minutes integer check (late_minutes is null or late_minutes >= 0),
    notes text check (notes is null or length(notes) <= 1000),
    source text not null default 'manual' check (source in ('manual', 'import', 'attendance_system')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (organization_id, employee_profile_id, attendance_date),
    unique (organization_id, id),
    foreign key (organization_id, employee_profile_id)
        references public.employee_profiles (organization_id, id) on delete cascade
);

create index attendance_records_lookup_idx
    on public.attendance_records
       (organization_id, employee_profile_id, attendance_date desc, status);

create table public.salary_components (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    employee_profile_id uuid not null,
    component_code text not null
        check (component_code ~ '^[a-z][a-z0-9_.-]{1,63}$'),
    amount numeric(14,2) not null check (amount >= 0),
    currency_code text not null check (currency_code ~ '^[A-Z]{3}$'),
    effective_from date not null,
    effective_to date,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (effective_to is null or effective_to >= effective_from),
    unique (organization_id, id),
    unique (organization_id, employee_profile_id, component_code, effective_from),
    foreign key (organization_id, employee_profile_id)
        references public.employee_profiles (organization_id, id) on delete cascade
);

create index salary_components_lookup_idx
    on public.salary_components
       (organization_id, employee_profile_id, component_code, effective_from, effective_to);

create table public.salary_advances (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    employee_profile_id uuid not null,
    requested_amount numeric(14,2) not null check (requested_amount >= 0),
    approved_amount numeric(14,2) check (approved_amount is null or approved_amount >= 0),
    status text not null default 'requested'
        check (status in ('requested', 'approved', 'rejected', 'settled', 'cancelled')),
    requested_at timestamptz not null default now(),
    decided_by uuid references auth.users (id) on delete set null,
    decided_at timestamptz,
    settled_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check ((status = 'approved' and approved_amount is not null)
           or (status <> 'approved')),
    unique (organization_id, id),
    foreign key (organization_id, employee_profile_id)
        references public.employee_profiles (organization_id, id) on delete cascade
);

create index salary_advances_lookup_idx
    on public.salary_advances
       (organization_id, employee_profile_id, status, requested_at desc);

create table public.hr_record_audit (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations (id) on delete cascade,
    employee_profile_id uuid,
    actor_id uuid references auth.users (id) on delete set null,
    action text not null check (action in ('created', 'updated', 'deleted', 'approved', 'rejected', 'cancelled')),
    entity_type text not null check (length(trim(entity_type)) between 1 and 100),
    entity_id uuid,
    before_value jsonb,
    after_value jsonb,
    source text not null default 'api' check (source in ('api', 'migration', 'import', 'system')),
    created_at timestamptz not null default now()
);

create index hr_record_audit_org_recent_idx
    on public.hr_record_audit (organization_id, created_at desc);
create index hr_record_audit_employee_recent_idx
    on public.hr_record_audit (organization_id, employee_profile_id, created_at desc);

alter table public.employee_profiles enable row level security;
alter table public.employee_profiles force row level security;
alter table public.hr_policy_rules enable row level security;
alter table public.hr_policy_rules force row level security;
alter table public.employee_leave_balances enable row level security;
alter table public.employee_leave_balances force row level security;
alter table public.leave_requests enable row level security;
alter table public.leave_requests force row level security;
alter table public.attendance_records enable row level security;
alter table public.attendance_records force row level security;
alter table public.salary_components enable row level security;
alter table public.salary_components force row level security;
alter table public.salary_advances enable row level security;
alter table public.salary_advances force row level security;
alter table public.hr_record_audit enable row level security;
alter table public.hr_record_audit force row level security;

create policy "employees can read own HR profile"
    on public.employee_profiles for select to authenticated
    using (
        user_id = (select auth.uid())
        and (select private.is_org_member(organization_id))
    );

create policy "HR readers can read organization profiles"
    on public.employee_profiles for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.profile.read'))
        or (select private.has_org_permission(organization_id, 'hr.profile.manage'))
    );

create policy "HR managers can manage employee profiles"
    on public.employee_profiles for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.profile.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.profile.manage')));

create policy "HR policy readers can read approved rules"
    on public.hr_policy_rules for select to authenticated
    using (
        (select private.is_org_member(organization_id))
        and (
            status = 'approved'
            or (select private.has_org_permission(organization_id, 'hr.policy.manage'))
        )
    );

create policy "HR policy managers can manage policy rules"
    on public.hr_policy_rules for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.policy.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.policy.manage')));

create policy "employees can read own HR records"
    on public.employee_leave_balances for select to authenticated
    using (
        exists (
            select 1 from public.employee_profiles as profile
            where profile.organization_id = employee_leave_balances.organization_id
              and profile.id = employee_leave_balances.employee_profile_id
              and profile.user_id = (select auth.uid())
        )
        and (select private.is_org_member(employee_leave_balances.organization_id))
    );

create policy "HR record readers can read leave balances"
    on public.employee_leave_balances for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.records.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

create policy "HR record managers can manage leave balances"
    on public.employee_leave_balances for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.records.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.records.manage')));

create policy "employees can read own leave requests"
    on public.leave_requests for select to authenticated
    using (
        exists (
            select 1 from public.employee_profiles as profile
            where profile.organization_id = leave_requests.organization_id
              and profile.id = leave_requests.employee_profile_id
              and profile.user_id = (select auth.uid())
        )
        and (select private.is_org_member(leave_requests.organization_id))
    );

create policy "HR record readers can read leave requests"
    on public.leave_requests for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.records.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

create policy "HR record managers can manage leave requests"
    on public.leave_requests for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.records.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.records.manage')));

create policy "employees can read own attendance"
    on public.attendance_records for select to authenticated
    using (
        exists (
            select 1 from public.employee_profiles as profile
            where profile.organization_id = attendance_records.organization_id
              and profile.id = attendance_records.employee_profile_id
              and profile.user_id = (select auth.uid())
        )
        and (select private.is_org_member(attendance_records.organization_id))
    );

create policy "HR record readers can read attendance"
    on public.attendance_records for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.records.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

create policy "HR record managers can manage attendance"
    on public.attendance_records for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.records.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.records.manage')));

create policy "employees can read own salary components"
    on public.salary_components for select to authenticated
    using (
        exists (
            select 1 from public.employee_profiles as profile
            where profile.organization_id = salary_components.organization_id
              and profile.id = salary_components.employee_profile_id
              and profile.user_id = (select auth.uid())
        )
        and (select private.is_org_member(salary_components.organization_id))
    );

create policy "HR record readers can read salary components"
    on public.salary_components for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.records.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

create policy "HR record managers can manage salary components"
    on public.salary_components for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.records.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.records.manage')));

create policy "employees can read own salary advances"
    on public.salary_advances for select to authenticated
    using (
        exists (
            select 1 from public.employee_profiles as profile
            where profile.organization_id = salary_advances.organization_id
              and profile.id = salary_advances.employee_profile_id
              and profile.user_id = (select auth.uid())
        )
        and (select private.is_org_member(salary_advances.organization_id))
    );

create policy "HR record readers can read salary advances"
    on public.salary_advances for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'hr.records.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

create policy "HR record managers can manage salary advances"
    on public.salary_advances for all to authenticated
    using ((select private.has_org_permission(organization_id, 'hr.records.manage')))
    with check ((select private.has_org_permission(organization_id, 'hr.records.manage')));

create policy "audit readers can read HR audit history"
    on public.hr_record_audit for select to authenticated
    using (
        (select private.has_org_permission(organization_id, 'audit.read'))
        or (select private.has_org_permission(organization_id, 'hr.records.manage'))
    );

revoke all on
    public.employee_profiles,
    public.hr_policy_rules,
    public.employee_leave_balances,
    public.leave_requests,
    public.attendance_records,
    public.salary_components,
    public.salary_advances,
    public.hr_record_audit
from public, anon, authenticated;

grant select, insert, update, delete on
    public.employee_profiles,
    public.hr_policy_rules,
    public.employee_leave_balances,
    public.leave_requests,
    public.attendance_records,
    public.salary_components,
    public.salary_advances
to authenticated;
grant select on public.hr_record_audit to authenticated;

create trigger employee_profiles_set_updated_at
    before update on public.employee_profiles
    for each row execute function private.set_updated_at();
create trigger hr_policy_rules_set_updated_at
    before update on public.hr_policy_rules
    for each row execute function private.set_updated_at();
create trigger employee_leave_balances_set_updated_at
    before update on public.employee_leave_balances
    for each row execute function private.set_updated_at();
create trigger leave_requests_set_updated_at
    before update on public.leave_requests
    for each row execute function private.set_updated_at();
create trigger attendance_records_set_updated_at
    before update on public.attendance_records
    for each row execute function private.set_updated_at();
create trigger salary_components_set_updated_at
    before update on public.salary_components
    for each row execute function private.set_updated_at();
create trigger salary_advances_set_updated_at
    before update on public.salary_advances
    for each row execute function private.set_updated_at();

create or replace function private.write_hr_audit_log()
returns trigger
language plpgsql
security definer
set search_path = ''
AS $$
declare
    v_row jsonb;
    v_org uuid;
    v_profile uuid;
    v_entity uuid;
begin
    if tg_op = 'DELETE' then
        v_row := to_jsonb(old);
    else
        v_row := to_jsonb(new);
    end if;
    v_org := nullif(v_row ->> 'organization_id', '')::uuid;
    v_profile := nullif(v_row ->> 'employee_profile_id', '')::uuid;
    v_entity := nullif(v_row ->> 'id', '')::uuid;
    if tg_table_name = 'employee_profiles' then
        v_profile := v_entity;
    end if;
    insert into public.hr_record_audit (
        organization_id, employee_profile_id, actor_id, action,
        entity_type, entity_id, before_value, after_value, source
    ) values (
        v_org,
        v_profile,
        auth.uid(),
        case tg_op when 'INSERT' then 'created' when 'UPDATE' then 'updated' else 'deleted' end,
        tg_table_name,
        v_entity,
        case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) else null end,
        case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) else null end,
        'api'
    );
    return null;
end;
$$;

revoke all on function private.write_hr_audit_log() from public, anon, authenticated;

create trigger audit_employee_profiles
    after insert or update or delete on public.employee_profiles
    for each row execute function private.write_hr_audit_log();
create trigger audit_hr_policy_rules
    after insert or update or delete on public.hr_policy_rules
    for each row execute function private.write_hr_audit_log();
create trigger audit_employee_leave_balances
    after insert or update or delete on public.employee_leave_balances
    for each row execute function private.write_hr_audit_log();
create trigger audit_leave_requests
    after insert or update or delete on public.leave_requests
    for each row execute function private.write_hr_audit_log();
create trigger audit_attendance_records
    after insert or update or delete on public.attendance_records
    for each row execute function private.write_hr_audit_log();
create trigger audit_salary_components
    after insert or update or delete on public.salary_components
    for each row execute function private.write_hr_audit_log();
create trigger audit_salary_advances
    after insert or update or delete on public.salary_advances
    for each row execute function private.write_hr_audit_log();

-- Verification:
-- select to_regclass('public.employee_profiles') as employee_profiles,
--        to_regclass('public.hr_policy_rules') as hr_policy_rules,
--        to_regclass('public.leave_requests') as leave_requests,
--        to_regclass('public.attendance_records') as attendance_records;
