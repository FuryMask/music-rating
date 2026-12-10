begin;

-- Keep the source columns so overlapping old scores can still be recovered.
create table if not exists public.music_rating_rater_merge_backup (
    item_id text primary key,
    record jsonb not null
);
alter table public.music_rating_rater_merge_backup enable row level security;
revoke all on public.music_rating_rater_merge_backup from public, anon, authenticated;

do $$
declare
    target text;
    target_count integer;
    current_column record;
    entry record;
    registered_scores jsonb;
    merged_scores jsonb;
begin
    select count(*), min(member.user_id::text)
    into target_count, target
    from public.music_rating_members member
    join auth.users account on account.id = member.user_id
    where translate(lower(btrim(coalesce(nullif(account.raw_user_meta_data->>'display_name', ''),
                                         member.display_name))), 'ВОЛДЯ', 'волдя') = 'володя';
    if target_count <> 1 then
        raise notice 'Choose a unique registered member named Володя before merging cloud ratings.';
        return;
    end if;

    perform 1 from public.music_rating_shared_revision for update;
    for entry in
        select distinct payload->>'album_id' as album_id
        from public.music_rating_shared
        where kind = 'rating' and payload->>'rater_key' like 'local-%'
          and translate(lower(btrim(payload->>'name')), 'ВОЛДЯ', 'волдя') in ('chikoma', 'володя')
          and payload->>'album_id' is not null and payload->'scores' <> '{}'::jsonb
    loop
        select payload->'scores' as scores into current_column
        from public.music_rating_shared
        where kind = 'rating' and item_id = entry.album_id || ':' || target;
        registered_scores := current_column.scores;

        insert into public.music_rating_rater_merge_backup (item_id, record)
        select item_id, to_jsonb(rating)
        from public.music_rating_shared rating
        where kind = 'rating' and payload->>'album_id' = entry.album_id
          and (payload->>'rater_key' = target or (
              payload->>'rater_key' like 'local-%'
              and translate(lower(btrim(payload->>'name')), 'ВОЛДЯ', 'волдя') in ('chikoma', 'володя')
          ))
        on conflict (item_id) do nothing;

        select coalesce(jsonb_object_agg(score.key, score.value
                                        order by rating.updated_at, rating.item_id), '{}'::jsonb)
        into merged_scores
        from public.music_rating_shared rating
        cross join lateral jsonb_each(rating.payload->'scores') score
        where rating.kind = 'rating' and rating.payload->>'album_id' = entry.album_id
          and rating.payload->>'rater_key' like 'local-%'
          and translate(lower(btrim(rating.payload->>'name')), 'ВОЛДЯ', 'волдя') in ('chikoma', 'володя');

        merged_scores := case when registered_scores = '{}'::jsonb then registered_scores
                              else merged_scores || coalesce(registered_scores, '{}'::jsonb) end;
        if merged_scores <> '{}'::jsonb then
            insert into public.music_rating_shared (kind, item_id, payload)
            values ('rating', entry.album_id || ':' || target,
                jsonb_build_object('album_id', entry.album_id, 'rater_key', target,
                                   'name', 'Володя', 'scores', merged_scores))
            on conflict (kind, item_id) do update set payload = excluded.payload;
        end if;

        -- Keep tombstones so existing clients drop the old local columns on sync.
        update public.music_rating_shared
        set payload = jsonb_set(payload, '{scores}', '{}'::jsonb)
        where kind = 'rating' and payload->>'album_id' = entry.album_id
          and payload->>'rater_key' like 'local-%'
          and translate(lower(btrim(payload->>'name')), 'ВОЛДЯ', 'волдя') in ('chikoma', 'володя')
          and payload->'scores' <> '{}'::jsonb;
        if found then
            update public.music_rating_shared_revision set revision = revision + 1;
        end if;
    end loop;
end
$$;

commit;
