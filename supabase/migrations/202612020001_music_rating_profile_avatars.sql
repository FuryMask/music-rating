begin;

create table public.music_rating_profile_avatars (
    user_id uuid primary key references auth.users(id) on delete cascade,
    avatar text not null check (char_length(avatar) between 4 and 16384
        and avatar ~ '^[A-Za-z0-9+/]+={0,2}$' and char_length(avatar) % 4 = 0)
);

alter table public.music_rating_profile_avatars enable row level security;
revoke all on public.music_rating_profile_avatars from public, anon, authenticated;
grant select, insert, update on public.music_rating_profile_avatars to authenticated;
create policy music_rating_own_avatar on public.music_rating_profile_avatars
    for all to authenticated
    using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));

create function public.music_rating_set_profile_avatar(p_avatar text) returns void
    language sql set search_path = '' as $$
    insert into public.music_rating_profile_avatars (user_id, avatar)
    values ((select auth.uid()), p_avatar)
    on conflict (user_id) do update set avatar = excluded.avatar;
$$;
revoke all on function public.music_rating_set_profile_avatar(text) from public, anon, authenticated;
grant execute on function public.music_rating_set_profile_avatar(text) to authenticated;

-- The shared directory exposes member avatars only to library members.
create or replace function public.music_rating_shared_status(p_download boolean default false) returns jsonb
    language plpgsql stable security definer set search_path = '' as $$
declare
    caller uuid := auth.uid();
    result jsonb;
begin
    if not exists (select 1 from public.music_rating_members where user_id = caller) then
        raise exception using errcode = 'PT403', message = 'MUSIC_RATING_MEMBERSHIP_REQUIRED';
    end if;

    select jsonb_build_object(
        'revision', revision::text || ':' || coalesce((
            select max(updated_at)::text from public.music_rating_library where owner_id = caller
        ), ''),
        'members', (
            select coalesce(jsonb_agg(jsonb_build_object(
                'id', user_id, 'name', display_name, 'avatar', avatar) order by lower(display_name), user_id), '[]'::jsonb)
            from (
                select member.user_id,
                    case when jsonb_typeof(account.raw_user_meta_data->'display_name') = 'string'
                        and char_length(btrim(account.raw_user_meta_data->>'display_name')) between 1 and 80
                        and (account.raw_user_meta_data->>'display_name') !~ '[[:cntrl:]]'
                    then btrim(account.raw_user_meta_data->>'display_name')
                    else btrim(member.display_name)
                    end as display_name, photo.avatar
                from public.music_rating_members member
                join auth.users account on account.id = member.user_id
                left join public.music_rating_profile_avatars photo on photo.user_id = member.user_id
            ) directory
        ),
        'has_data', exists (select 1 from public.music_rating_shared)
            or exists (select 1 from public.music_rating_library where owner_id = caller)
    ) into result from public.music_rating_shared_revision;

    if p_download then
        result := result || jsonb_build_object(
            'shared', (select coalesce(jsonb_agg(to_jsonb(row) order by kind, item_id), '[]'::jsonb)
                from public.music_rating_shared row),
            'personal', (select coalesce(jsonb_agg(jsonb_build_object(
                'kind', kind, 'item_id', item_id, 'payload', payload) order by kind, item_id), '[]'::jsonb)
                from public.music_rating_library where owner_id = caller)
        );
    end if;
    return result;
end;
$$;

commit;
