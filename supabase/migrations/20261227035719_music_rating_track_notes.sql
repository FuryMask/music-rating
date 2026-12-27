-- Shared, timestamped comments. Album and track keys use the rating identifiers.
-- An album can still be local when its first comment is posted.
create table public.music_rating_track_notes (
    id uuid primary key default gen_random_uuid(),
    album_id text not null check (album_id ~ '^[0-9a-f]{64}$'),
    track_key text not null check (track_key ~ '^[0-9a-f]{64}$'),
    author_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    author_name text not null,
    position_s integer not null check (position_s between 0 and 86399),
    body text not null check (char_length(body) between 1 and 2000 and body ~ '[^[:space:]]'),
    revision bigint not null default 1,
    created_at timestamptz not null default now()
);
create index music_rating_track_notes_by_track
    on public.music_rating_track_notes(album_id, track_key, position_s, created_at, id);
create index music_rating_track_notes_by_author on public.music_rating_track_notes(author_id);

alter table public.music_rating_track_notes enable row level security;
revoke all on public.music_rating_track_notes from public, anon, authenticated;
grant select, delete on public.music_rating_track_notes to authenticated;
grant insert (id, album_id, track_key, position_s, body),
      update (position_s, body) on public.music_rating_track_notes to authenticated;

-- The existing members policy lets the caller see only their own membership.
create policy notes_read on public.music_rating_track_notes for select to authenticated
    using (exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
create policy notes_add on public.music_rating_track_notes for insert to authenticated
    with check (author_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
create policy notes_edit on public.music_rating_track_notes for update to authenticated
    using (author_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())))
    with check (author_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
create policy notes_remove on public.music_rating_track_notes for delete to authenticated
    using (author_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));

create function public.music_rating_note_stamp() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    new.author_name := (select display_name from public.music_rating_members
                        where user_id = auth.uid());
    if new.author_name is null then
        raise sqlstate 'PT403' using message = 'Shared library membership required';
    end if;
    if tg_op = 'UPDATE' then
        new.revision := old.revision + 1;
    end if;
    return new;
end;
$$;
revoke execute on function public.music_rating_note_stamp() from public, anon, authenticated;
create trigger music_rating_note_stamp before insert or update on public.music_rating_track_notes
    for each row execute function public.music_rating_note_stamp();
