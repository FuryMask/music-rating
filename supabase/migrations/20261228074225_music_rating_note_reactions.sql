-- One reaction of each kind per member and note. Removing a note removes its reactions.
create table public.music_rating_note_reactions (
    note_id uuid not null references public.music_rating_track_notes(id) on delete cascade,
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    kind text not null check (kind in ('heart', 'laugh', 'fire', 'skull')),
    primary key (note_id, user_id, kind)
);

create index music_rating_note_reactions_by_user on public.music_rating_note_reactions(user_id);
alter table public.music_rating_note_reactions enable row level security;
revoke all on public.music_rating_note_reactions from public, anon, authenticated;
grant select, delete on public.music_rating_note_reactions to authenticated;
grant insert (note_id, kind) on public.music_rating_note_reactions to authenticated;

create policy reactions_read on public.music_rating_note_reactions for select to authenticated
    using (exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
create policy reactions_add on public.music_rating_note_reactions for insert to authenticated
    with check (user_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
create policy reactions_remove on public.music_rating_note_reactions for delete to authenticated
    using (user_id = (select auth.uid()) and
        exists (select 1 from public.music_rating_members where user_id = (select auth.uid())));
