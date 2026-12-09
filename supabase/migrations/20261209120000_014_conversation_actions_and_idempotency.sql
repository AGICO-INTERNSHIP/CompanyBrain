-- Migration 014: add safe chat actions and idempotent exchange persistence.
-- Run only after migrations 001 through 013 succeed.

create table private.conversation_exchange_requests (
    organization_id uuid not null,
    owner_id uuid not null references auth.users (id) on delete cascade,
    request_id uuid not null,
    conversation_id uuid not null,
    assistant_message_id uuid not null,
    created_at timestamptz not null default now(),
    primary key (organization_id, owner_id, request_id),
    foreign key (organization_id, conversation_id)
        references public.conversations (organization_id, id) on delete cascade,
    foreign key (organization_id, assistant_message_id)
        references public.messages (organization_id, id) on delete cascade
);

create index conversation_exchange_requests_message_idx
    on private.conversation_exchange_requests (organization_id, assistant_message_id);

create or replace function public.get_conversation_exchange_request(
    p_organization_id uuid,
    p_request_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_request private.conversation_exchange_requests%rowtype;
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_request_id is null
       or not (
           private.has_org_permission(p_organization_id, 'documents.read')
           or private.has_org_permission(p_organization_id, 'documents.manage')
       ) then
        raise exception 'Document access is required'
            using errcode = '42501';
    end if;

    select request.*
      into v_request
      from private.conversation_exchange_requests as request
      join public.conversations as conversation
        on conversation.organization_id = request.organization_id
       and conversation.id = request.conversation_id
       and conversation.owner_id = auth.uid()
     where request.organization_id = p_organization_id
       and request.owner_id = auth.uid()
       and request.request_id = p_request_id;

    if not found then
        return null;
    end if;
    return pg_catalog.jsonb_build_object(
        'conversation_id', v_request.conversation_id,
        'assistant_message_id', v_request.assistant_message_id
    );
end;
$$;

revoke all on function public.get_conversation_exchange_request(uuid, uuid)
    from public, anon, authenticated, service_role;
grant execute on function public.get_conversation_exchange_request(uuid, uuid)
    to authenticated;

create or replace function public.append_conversation_exchange_idempotent(
    p_organization_id uuid,
    p_conversation_id uuid,
    p_title text,
    p_question text,
    p_answer text,
    p_citations jsonb,
    p_request_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_user_id uuid := auth.uid();
    v_conversation_id uuid;
    v_assistant_message_id uuid;
begin
    if v_user_id is null
       or p_organization_id is null
       or p_request_id is null
       or not (
           private.has_org_permission(p_organization_id, 'documents.read')
           or private.has_org_permission(p_organization_id, 'documents.manage')
       ) then
        raise exception 'An authenticated user and request identifier are required'
            using errcode = '42501';
    end if;

    perform pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(
            p_organization_id::text || ':' || v_user_id::text || ':' || p_request_id::text,
            0
        )
    );

    select request.conversation_id, request.assistant_message_id
      into v_conversation_id, v_assistant_message_id
      from private.conversation_exchange_requests as request
     where request.organization_id = p_organization_id
       and request.owner_id = v_user_id
       and request.request_id = p_request_id;

    if found then
        return pg_catalog.jsonb_build_object(
            'conversation_id', v_conversation_id,
            'assistant_message_id', v_assistant_message_id,
            'replayed', true
        );
    end if;

    v_conversation_id := public.append_conversation_exchange(
        p_organization_id,
        p_conversation_id,
        p_title,
        p_question,
        p_answer,
        p_citations
    );

    select message.id
      into v_assistant_message_id
      from public.messages as message
     where message.organization_id = p_organization_id
       and message.conversation_id = v_conversation_id
       and message.role = 'assistant'
     order by message.position desc
     limit 1;

    if v_assistant_message_id is null then
        raise exception 'The conversation exchange was not persisted'
            using errcode = '55000';
    end if;

    insert into private.conversation_exchange_requests (
        organization_id,
        owner_id,
        request_id,
        conversation_id,
        assistant_message_id
    )
    values (
        p_organization_id,
        v_user_id,
        p_request_id,
        v_conversation_id,
        v_assistant_message_id
    );

    return pg_catalog.jsonb_build_object(
        'conversation_id', v_conversation_id,
        'assistant_message_id', v_assistant_message_id,
        'replayed', false
    );
end;
$$;

revoke all on function public.append_conversation_exchange_idempotent(
    uuid, uuid, text, text, text, jsonb, uuid
) from public, anon, authenticated, service_role;
grant execute on function public.append_conversation_exchange_idempotent(
    uuid, uuid, text, text, text, jsonb, uuid
) to authenticated;

create policy "conversation owners can rename their conversations"
    on public.conversations for update to authenticated
    using (
        owner_id = (select auth.uid())
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    )
    with check (
        owner_id = (select auth.uid())
        and (
            (select private.has_org_permission(organization_id, 'documents.read'))
            or (select private.has_org_permission(organization_id, 'documents.manage'))
        )
    );

grant update (title) on public.conversations to authenticated;
create trigger conversations_set_updated_at
    before update on public.conversations
    for each row execute function private.set_updated_at();

create table public.message_feedback (
    organization_id uuid not null,
    message_id uuid not null,
    user_id uuid not null default auth.uid()
        references auth.users (id) on delete cascade,
    rating text not null check (rating in ('helpful', 'not_helpful')),
    created_at timestamptz not null default now(),
    primary key (organization_id, message_id, user_id),
    foreign key (organization_id, message_id)
        references public.messages (organization_id, id) on delete cascade
);

create index message_feedback_user_recent_idx
    on public.message_feedback (user_id, created_at desc);

alter table public.message_feedback enable row level security;
alter table public.message_feedback force row level security;

create policy "conversation owners can read their message feedback"
    on public.message_feedback for select to authenticated
    using (
        user_id = (select auth.uid())
        and exists (
            select 1
            from public.messages as message
            join public.conversations as conversation
              on conversation.organization_id = message.organization_id
             and conversation.id = message.conversation_id
            where message.organization_id = message_feedback.organization_id
              and message.id = message_feedback.message_id
              and message.role = 'assistant'
              and conversation.owner_id = (select auth.uid())
              and (
                  (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.read'
                  ))
                  or (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.manage'
                  ))
              )
        )
    );

create policy "conversation owners can submit their message feedback"
    on public.message_feedback for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and exists (
            select 1
            from public.messages as message
            join public.conversations as conversation
              on conversation.organization_id = message.organization_id
             and conversation.id = message.conversation_id
            where message.organization_id = message_feedback.organization_id
              and message.id = message_feedback.message_id
              and message.role = 'assistant'
              and conversation.owner_id = (select auth.uid())
              and (
                  (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.read'
                  ))
                  or (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.manage'
                  ))
              )
        )
    );

create policy "conversation owners can update their message feedback"
    on public.message_feedback for update to authenticated
    using (
        user_id = (select auth.uid())
        and exists (
            select 1
            from public.messages as message
            join public.conversations as conversation
              on conversation.organization_id = message.organization_id
             and conversation.id = message.conversation_id
            where message.organization_id = message_feedback.organization_id
              and message.id = message_feedback.message_id
              and message.role = 'assistant'
              and conversation.owner_id = (select auth.uid())
              and (
                  (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.read'
                  ))
                  or (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.manage'
                  ))
              )
        )
    )
    with check (
        user_id = (select auth.uid())
        and exists (
            select 1
            from public.messages as message
            join public.conversations as conversation
              on conversation.organization_id = message.organization_id
             and conversation.id = message.conversation_id
            where message.organization_id = message_feedback.organization_id
              and message.id = message_feedback.message_id
              and message.role = 'assistant'
              and conversation.owner_id = (select auth.uid())
              and (
                  (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.read'
                  ))
                  or (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.manage'
                  ))
              )
        )
    );

create policy "conversation owners can delete their message feedback"
    on public.message_feedback for delete to authenticated
    using (
        user_id = (select auth.uid())
        and exists (
            select 1
            from public.messages as message
            join public.conversations as conversation
              on conversation.organization_id = message.organization_id
             and conversation.id = message.conversation_id
            where message.organization_id = message_feedback.organization_id
              and message.id = message_feedback.message_id
              and message.role = 'assistant'
              and conversation.owner_id = (select auth.uid())
              and (
                  (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.read'
                  ))
                  or (select private.has_org_permission(
                      message_feedback.organization_id, 'documents.manage'
                  ))
              )
        )
    );

revoke all on public.message_feedback from public, anon, authenticated;
grant select, insert, update, delete on public.message_feedback to authenticated;

create or replace function public.regenerate_conversation_answer(
    p_organization_id uuid,
    p_conversation_id uuid,
    p_user_message_id uuid,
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
    v_user_position integer;
    v_assistant_message_id uuid;
    v_expected_citations integer;
    v_inserted_citations integer;
begin
    if v_user_id is null
       or not (
           private.has_org_permission(p_organization_id, 'documents.read')
           or private.has_org_permission(p_organization_id, 'documents.manage')
       ) then
        raise exception 'Document access is required'
            using errcode = '42501';
    end if;
    if p_answer is null
       or length(trim(p_answer)) not between 1 and 8000
       or p_citations is null
       or jsonb_typeof(p_citations) <> 'array'
       or jsonb_array_length(p_citations) > 8 then
        raise exception 'Invalid regenerated answer'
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
        raise exception 'Invalid regenerated answer citations'
            using errcode = '22023';
    end if;

    perform 1
      from public.conversations as conversation
     where conversation.organization_id = p_organization_id
       and conversation.id = p_conversation_id
       and conversation.owner_id = v_user_id
     for update;
    if not found then
        raise exception 'Conversation was not found'
            using errcode = '42501';
    end if;

    select message.position
      into v_user_position
      from public.messages as message
     where message.organization_id = p_organization_id
       and message.conversation_id = p_conversation_id
       and message.id = p_user_message_id
       and message.role = 'user'
     for update;
    if not found then
        raise exception 'Question was not found'
            using errcode = 'P0002';
    end if;

    select message.id
      into v_assistant_message_id
      from public.messages as message
     where message.organization_id = p_organization_id
       and message.conversation_id = p_conversation_id
       and message.position = v_user_position + 1
       and message.role = 'assistant'
     for update;
    if not found then
        raise exception 'The answer is not available to regenerate'
            using errcode = '55000';
    end if;

    update public.messages
       set content = trim(p_answer),
           created_at = now()
     where organization_id = p_organization_id
       and id = v_assistant_message_id;
    delete from public.message_citations
     where organization_id = p_organization_id
       and message_id = v_assistant_message_id;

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
     and document.id = chunk.document_id
     and document.deletion_started_at is null;

    get diagnostics v_inserted_citations = row_count;
    if v_inserted_citations <> v_expected_citations then
        raise exception 'Regenerated citations no longer reference ready evidence'
            using errcode = '22023';
    end if;

    update public.conversations
       set updated_at = now(),
           last_message_at = now()
     where organization_id = p_organization_id
       and id = p_conversation_id;

    return v_assistant_message_id;
end;
$$;

revoke all on function public.regenerate_conversation_answer(uuid, uuid, uuid, text, jsonb)
    from public, anon, authenticated, service_role;
grant execute on function public.regenerate_conversation_answer(uuid, uuid, uuid, text, jsonb)
    to authenticated;

-- Verification:
-- select to_regclass('public.message_feedback') as message_feedback,
--        to_regprocedure('public.append_conversation_exchange_idempotent(uuid,uuid,text,text,text,jsonb,uuid)') as append_idempotent,
--        to_regprocedure('public.regenerate_conversation_answer(uuid,uuid,uuid,text,jsonb)') as regenerate;
