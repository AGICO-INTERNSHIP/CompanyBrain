-- Mock HR profile seed for employee UUID 5810bc0d-770d-46f8-93ea-03dd0d60aff7
-- Organization slug: companybrain
-- Run manually in Supabase SQL Editor after migration 015 succeeds.
-- This seed is intentionally isolated to the specified organization and user.

begin;

do $$
declare
    v_org_id uuid;
    v_user_id uuid := '5810bc0d-770d-46f8-93ea-03dd0d60aff7';
    v_profile_id uuid;
    v_leave_policy_id uuid;
    v_advance_policy_id uuid;
begin
    select id into v_org_id
    from public.organizations
    where slug = 'companybrain';

    if v_org_id is null then
        raise exception 'Organization slug companybrain was not found';
    end if;

    if not exists (
        select 1
        from auth.users
        where id = v_user_id
    ) then
        raise exception 'Auth user % was not found', v_user_id;
    end if;

    if not exists (
        select 1
        from public.organization_memberships
        where organization_id = v_org_id
          and user_id = v_user_id
          and status = 'active'
    ) then
        raise exception 'User % does not have an active membership in organization companybrain', v_user_id;
    end if;

    insert into public.employee_profiles (
        organization_id,
        user_id,
        employee_number,
        employment_category,
        employment_status,
        joining_date,
        probation_end_date,
        department_id,
        designation,
        is_active,
        extra
    ) values (
        v_org_id,
        v_user_id,
        'EMP-5810',
        'full_time',
        'active',
        date '2025-07-15',
        date '2026-01-15',
        null,
        'Software Engineer',
        true,
        jsonb_build_object(
            'mock_profile', true,
            'email_display_name', 'Mock Employee 5810'
        )
    )
    on conflict (organization_id, user_id) do update set
        employee_number = excluded.employee_number,
        employment_category = excluded.employment_category,
        employment_status = excluded.employment_status,
        joining_date = excluded.joining_date,
        probation_end_date = excluded.probation_end_date,
        department_id = excluded.department_id,
        designation = excluded.designation,
        is_active = excluded.is_active,
        extra = excluded.extra,
        updated_at = now()
    returning id into v_profile_id;

    delete from public.hr_policy_rules
    where organization_id = v_org_id
      and rule_key in ('leave_encashment', 'salary_advance')
      and effective_from = date '2026-01-01'
      and status = 'approved';

    insert into public.hr_policy_rules (
        organization_id,
        rule_key,
        rule_value,
        effective_from,
        effective_to,
        status,
        approved_by,
        approved_at,
        created_by,
        source_excerpt
    ) values (
        v_org_id,
        'leave_encashment',
        jsonb_build_object(
            'eligible_categories', jsonb_build_array('annual'),
            'maximum_encashable_days', 8,
            'monthly_salary_divisor', 30,
            'minimum_service_months', 6
        ),
        date '2026-01-01',
        null,
        'approved',
        v_user_id,
        now(),
        v_user_id,
        'Mock approved policy for leave encashment testing only.'
    )
    returning id into v_leave_policy_id;

    insert into public.hr_policy_rules (
        organization_id,
        rule_key,
        rule_value,
        effective_from,
        effective_to,
        status,
        approved_by,
        approved_at,
        created_by,
        source_excerpt
    ) values (
        v_org_id,
        'salary_advance',
        jsonb_build_object(
            'minimum_service_months', 6,
            'maximum_basic_salary_multiplier', 1.5
        ),
        date '2026-01-01',
        null,
        'approved',
        v_user_id,
        now(),
        v_user_id,
        'Mock approved policy for salary advance testing only.'
    )
    returning id into v_advance_policy_id;

    insert into public.employee_leave_balances (
        organization_id,
        employee_profile_id,
        leave_category,
        policy_rule_id,
        entitlement_days,
        carry_forward_days,
        used_days,
        encashed_days,
        effective_from,
        effective_to
    ) values
        (v_org_id, v_profile_id, 'annual', v_leave_policy_id, 20, 3, 7, 1, date '2026-01-01', null),
        (v_org_id, v_profile_id, 'sick', null, 10, 0, 2, 0, date '2026-01-01', null),
        (v_org_id, v_profile_id, 'casual', null, 5, 0, 1, 0, date '2026-01-01', null)
    on conflict (organization_id, employee_profile_id, leave_category, effective_from) do update set
        policy_rule_id = excluded.policy_rule_id,
        entitlement_days = excluded.entitlement_days,
        carry_forward_days = excluded.carry_forward_days,
        used_days = excluded.used_days,
        encashed_days = excluded.encashed_days,
        effective_to = excluded.effective_to,
        updated_at = now();

    delete from public.leave_requests
    where organization_id = v_org_id
      and employee_profile_id = v_profile_id
      and leave_category = 'annual'
      and start_date = date '2026-12-21'
      and end_date = date '2026-12-23';

    insert into public.leave_requests (
        organization_id,
        employee_profile_id,
        leave_category,
        start_date,
        end_date,
        requested_days,
        status
    ) values (
        v_org_id,
        v_profile_id,
        'annual',
        date '2026-12-21',
        date '2026-12-23',
        3,
        'pending'
    );

    insert into public.attendance_records (
        organization_id,
        employee_profile_id,
        attendance_date,
        status,
        late_minutes,
        source,
        notes
    ) values
        (v_org_id, v_profile_id, date '2026-12-01', 'late', 12, 'manual', 'Mock attendance record'),
        (v_org_id, v_profile_id, date '2026-12-08', 'late', 20, 'manual', 'Mock attendance record'),
        (v_org_id, v_profile_id, date '2026-12-12', 'late', 15, 'manual', 'Mock attendance record'),
        (v_org_id, v_profile_id, date '2026-12-15', 'present', null, 'manual', 'Mock attendance record')
    on conflict (organization_id, employee_profile_id, attendance_date) do update set
        status = excluded.status,
        late_minutes = excluded.late_minutes,
        source = excluded.source,
        notes = excluded.notes,
        updated_at = now();

    insert into public.salary_components (
        organization_id,
        employee_profile_id,
        component_code,
        amount,
        currency_code,
        effective_from,
        effective_to
    ) values (
        v_org_id,
        v_profile_id,
        'basic',
        100000,
        'PKR',
        date '2026-01-01',
        null
    )
    on conflict (organization_id, employee_profile_id, component_code, effective_from) do update set
        amount = excluded.amount,
        currency_code = excluded.currency_code,
        effective_to = excluded.effective_to,
        updated_at = now();

    raise notice 'Mock employee profile seed complete: profile_id=%, organization_id=%', v_profile_id, v_org_id;
end;
$$;

commit;

select
    ep.id as profile_id,
    ep.organization_id,
    ep.employee_number,
    ep.designation,
    ep.joining_date,
    ep.probation_end_date,
    ep.employment_status,
    elb.leave_category,
    elb.entitlement_days,
    elb.carry_forward_days,
    elb.used_days,
    elb.encashed_days
from public.employee_profiles ep
left join public.employee_leave_balances elb
  on elb.organization_id = ep.organization_id
 and elb.employee_profile_id = ep.id
where ep.user_id = '5810bc0d-770d-46f8-93ea-03dd0d60aff7'
  and ep.organization_id = (select id from public.organizations where slug = 'companybrain')
order by elb.leave_category;
