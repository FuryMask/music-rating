-- Run after the Music Rating migrations in a disposable Supabase-compatible database.
begin;

insert into auth.users (id) values
    ('dddddddd-0000-0000-0000-000000000001'),
    ('dddddddd-0000-0000-0000-000000000002');
insert into public.music_rating_members (user_id, display_name) values
    ('dddddddd-0000-0000-0000-000000000001', 'Recap member');
insert into public.music_rating_annual_recaps (year, albums) values
    (2025, '[{"title":"Historical album"}]'),
    (extract(year from current_date)::integer + 1, '[{"title":"Future album"}]');

set local role authenticated;
select set_config('request.jwt.claim.sub', 'dddddddd-0000-0000-0000-000000000001', true);
do $$ begin
    if (select array_agg(year order by year) from public.music_rating_annual_recaps)
        is distinct from array[2025] then
        raise exception 'Members must see only published years';
    end if;
    begin
        update public.music_rating_annual_recaps set albums = '[]';
        raise exception 'A member can write the historical snapshot';
    exception when insufficient_privilege then null;
    end;
end $$;

select set_config('request.jwt.claim.sub', 'dddddddd-0000-0000-0000-000000000002', true);
do $$ begin
    if exists (select 1 from public.music_rating_annual_recaps) then
        raise exception 'A non-member can view the historical snapshot';
    end if;
end $$;

set local role anon;
do $$ begin
    begin
        perform 1 from public.music_rating_annual_recaps;
        raise exception 'An anonymous caller can view the historical snapshot';
    exception when insufficient_privilege then null;
    end;
end $$;

rollback;
