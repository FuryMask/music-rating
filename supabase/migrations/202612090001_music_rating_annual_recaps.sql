begin;

create table if not exists public.music_rating_annual_recaps (
    year integer primary key check (year between 1000 and 9999),
    albums jsonb not null check (jsonb_typeof(albums) = 'array')
);

alter table public.music_rating_annual_recaps enable row level security;
revoke all on public.music_rating_annual_recaps from public, anon, authenticated;
grant select on public.music_rating_annual_recaps to authenticated;

drop policy if exists music_rating_recaps_for_members on public.music_rating_annual_recaps;
create policy music_rating_recaps_for_members on public.music_rating_annual_recaps
    for select to authenticated using (
        current_date >= make_date(year, 12, 31)
        and exists (
            select 1 from public.music_rating_members
            where user_id = (select auth.uid())
        )
    );

commit;
