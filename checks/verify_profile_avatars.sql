-- Run after all Music Rating migrations in a disposable database.
begin;
insert into auth.users (id) values
    ('aaaaaaaa-0000-0000-0000-000000000001'),
    ('bbbbbbbb-0000-0000-0000-000000000002'),
    ('cccccccc-0000-0000-0000-000000000003');
insert into public.music_rating_members values
    ('aaaaaaaa-0000-0000-0000-000000000001', 'Anna'),
    ('bbbbbbbb-0000-0000-0000-000000000002', 'Boris');

set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-0000-0000-0000-000000000001', true);
select public.music_rating_set_profile_avatar('YWFh');
select public.music_rating_set_profile_avatar('YmJi');
select public.music_rating_shared_upload('[{"kind":"rating","item_id":"a:bbbbbbbb-0000-0000-0000-000000000002","payload":{"album_id":"a","rater_key":"bbbbbbbb-0000-0000-0000-000000000002","name":"Boris","scores":{"track":7}}}]');

select set_config('request.jwt.claim.sub', 'bbbbbbbb-0000-0000-0000-000000000002', true);
do $$ begin
    if exists (select 1 from public.music_rating_profile_avatars)
        or not (public.music_rating_shared_status(false)->'members' @> '[{"name":"Anna","avatar":"YmJi"}]') then
        raise exception 'Profile avatar isolation or directory metadata is incorrect';
    end if;
    begin
        insert into public.music_rating_profile_avatars values ('aaaaaaaa-0000-0000-0000-000000000001', 'YWFh');
        raise exception 'It was possible to write to another account';
    exception when insufficient_privilege then null;
    end;
end $$;

reset role;
delete from public.music_rating_members where user_id = 'bbbbbbbb-0000-0000-0000-000000000002';
set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-0000-0000-0000-000000000001', true);
select public.music_rating_shared_upload('[{"kind":"rating","item_id":"a:bbbbbbbb-0000-0000-0000-000000000002","payload":{"album_id":"a","rater_key":"bbbbbbbb-0000-0000-0000-000000000002","name":"Boris","scores":{}}}]');
do $$ begin
    if not (public.music_rating_shared_status(true)->'shared' @> '[{"kind":"rating","payload":{"name":"Boris","scores":{}}}]')
        or public.music_rating_shared_status(true)->'shared' @> '[{"kind":"rating","payload":{"name":"Boris","scores":{"track":7}}}]' then
        raise exception 'A shared column could not be removed';
    end if;
    begin
        perform public.music_rating_shared_upload('[{"kind":"rating","item_id":"a:bbbbbbbb-0000-0000-0000-000000000002","payload":{"album_id":"a","rater_key":"bbbbbbbb-0000-0000-0000-000000000002","name":"Boris","scores":{"track":7}}}]');
        raise exception 'Scores could be restored for an account outside the library';
    exception when invalid_parameter_value then null;
    end;
end $$;

select set_config('request.jwt.claim.sub', 'cccccccc-0000-0000-0000-000000000003', true);
select public.music_rating_set_profile_avatar('Y2Nj');
do $$ begin
    if (select count(*) from public.music_rating_profile_avatars) <> 1 then
        raise exception 'Non-member account cannot read its own avatar in isolation';
    end if;
    begin
        perform public.music_rating_shared_status(false);
        raise exception 'Non-member can read the shared directory';
    exception when sqlstate 'PT403' then null;
    end;
end $$;

set local role anon;
select set_config('request.jwt.claim.sub', '', true);
do $$ begin
    begin
        perform public.music_rating_set_profile_avatar('YWFh');
        raise exception 'Anonymous profile writes are allowed';
    exception when insufficient_privilege then null;
    end;
end $$;
rollback;
