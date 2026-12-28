-- Run against a project with at least two members. Test records are rolled back.
begin;
do $$
declare
    ids uuid[];
begin
    select array_agg(user_id order by user_id) into ids from public.music_rating_members;
    assert cardinality(ids) >= 2;
    perform set_config('test.author',ids[1]::text,true);
    perform set_config('test.member',ids[2]::text,true);
    perform set_config('test.note',gen_random_uuid()::text,true);
end $$;
set local role authenticated;
do $$
declare
    target uuid := current_setting('test.note')::uuid;
begin
    perform set_config('request.jwt.claim.sub',current_setting('test.author'),true);
    insert into public.music_rating_track_notes(id,album_id,track_key,position_s,body)
        values (target, repeat('a',64),repeat('b',64),25,'Reaction integration test');
    insert into public.music_rating_note_reactions(note_id, kind) values(target,'heart');
    begin
        insert into public.music_rating_note_reactions(note_id, kind) values(target,'heart');
        raise exception 'Duplicate reaction allowed';
    exception when unique_violation then null; end;
    begin
        insert into public.music_rating_note_reactions(note_id, kind) values(target,'bad');
        raise exception 'Invalid reaction allowed';
    exception when check_violation then null; end;
    perform set_config('request.jwt.claim.sub',current_setting('test.member'),true);
    delete from public.music_rating_note_reactions where note_id=target;
    assert not found, 'Cross-user delete';
    insert into public.music_rating_note_reactions(note_id, kind)
        values(target,'heart'),(target,'fire'),(target,'skull'),(target,'laugh');
    assert (select count(*)=5 from public.music_rating_note_reactions where note_id=target);
    delete from public.music_rating_note_reactions where note_id=target and kind='heart';
    assert (select count(*)=4 from public.music_rating_note_reactions where note_id=target);
    perform set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
    assert not exists(select 1 from public.music_rating_note_reactions where note_id=target);
    begin
        insert into public.music_rating_note_reactions(note_id, kind) values(target,'fire');
        raise exception 'Non-member write';
    exception when insufficient_privilege then null; end;
    perform set_config('request.jwt.claim.sub',current_setting('test.author'),true);
    delete from public.music_rating_track_notes where id=target;
    assert not exists(select 1 from public.music_rating_note_reactions where note_id=target);
end $$;
reset role;
select not has_table_privilege('anon','public.music_rating_note_reactions','SELECT') as anon_blocked,
       not has_column_privilege('authenticated','public.music_rating_note_reactions','user_id','INSERT') as identity_protected,
       not exists(select 1 from public.music_rating_track_notes where id=current_setting('test.note')::uuid) as cleaned;
rollback;
