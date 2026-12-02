begin;

create or replace function public.music_rating_shared_upload(p_items jsonb) returns void
    language plpgsql security definer set search_path = '' as $$
declare
    changed integer;
begin
    if not exists (select 1 from public.music_rating_members where user_id = auth.uid()) then
        raise exception using errcode = 'PT403', message = 'MUSIC_RATING_MEMBERSHIP_REQUIRED';
    end if;
    if exists (
        select 1 from jsonb_to_recordset(p_items) as item(kind text, item_id text, payload jsonb)
        where kind = 'rating' and (
            (payload->>'album_id' is null or payload->>'rater_key' is null
             or item_id <> (payload->>'album_id') || ':' || (payload->>'rater_key'))
            or jsonb_typeof(payload->'scores') is distinct from 'object'
            or not ((payload->>'rater_key') ~ '^local-[0-9a-f]{64}$' or exists (
                select 1 from public.music_rating_members where user_id::text = payload->>'rater_key'
            ) or (payload->'scores' = '{}'::jsonb and exists (
                select 1 from public.music_rating_shared existing
                where existing.kind = 'rating' and existing.item_id = item.item_id
            )))
            or exists (select 1 from jsonb_each(payload->'scores') as score
                where case when jsonb_typeof(value) = 'number'
                    then (value::text)::numeric not between 0 and 11 else true end)
        )
    ) then
        raise exception using errcode = '22023', message = 'Invalid rating column';
    end if;

    -- Serialize uploads so a later revision always includes all preceding writes.
    perform 1 from public.music_rating_shared_revision where singleton = true for update;
    insert into public.music_rating_shared as previous (kind, item_id, payload)
    -- PostgreSQL cannot update the same key twice in one INSERT. Keep the last
    -- occurrence in the request, matching the client's handling of one logical record.
    select distinct on (item.kind, item.item_id) item.kind, item.item_id, item.payload
    from rows from (jsonb_to_recordset(p_items) as (kind text, item_id text, payload jsonb))
        with ordinality as item(kind, item_id, payload, position)
    order by item.kind, item.item_id, item.position desc
    on conflict (kind, item_id) do update set payload = excluded.payload, updated_at = now()
        where previous.payload is distinct from excluded.payload;
    get diagnostics changed = row_count;
    if changed > 0 then
        update public.music_rating_shared_revision
        set revision = revision + 1
        where singleton = true;
    end if;
end;
$$;

commit;
