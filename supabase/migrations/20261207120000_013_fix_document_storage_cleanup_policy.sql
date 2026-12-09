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
