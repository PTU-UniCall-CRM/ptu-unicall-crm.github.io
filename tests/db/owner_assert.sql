\set ON_ERROR_STOP on
create or replace function pg_temp.ok(cond boolean, label text) returns void language plpgsql as $$
begin if cond is not true then raise exception 'FAILED: %', label; end if; end $$;
create or replace function pg_temp.denied(q text) returns void language plpgsql as $$
begin
  execute q;
  raise exception 'NO ERROR for: %', q;
exception when others then
  if sqlerrm not ilike '%row-level security%' and sqlerrm not ilike '%permission denied%' then raise exception 'unexpected for %: %', q, sqlerrm; end if;
end $$;
grant execute on function pg_temp.ok(boolean, text), pg_temp.denied(text) to authenticated;
insert into public.app_settings (key, value) values ('owner_test', 'before') on conflict (key) do update set value = 'before';

-- an admin who is not the owner
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000f';
select pg_temp.ok(public.current_staff_role() = 'admin', 'still an operational admin');
select pg_temp.ok(public.is_owner() = false, 'other admin is not owner');
select pg_temp.denied($q$insert into public.config_versions (doc) values ('{}')$q$);
select pg_temp.denied($q$insert into public.app_settings (key, value) values ('x', 'y')$q$);
update public.app_settings set value = 'hacked' where key = 'owner_test';
update public.profiles set role = 'admin' where email = 'cc@t';
update public.profiles set is_active = false where email = 'h.khojiev@pharmatechuni.uz';
select pg_temp.denied($q$select * from public.app_owners$q$);
select pg_temp.denied($q$insert into public.app_owners values ('00000000-0000-0000-0000-00000000000f')$q$);
reset role;
select pg_temp.ok((select value from public.app_settings where key = 'owner_test') = 'before', 'settings unchanged');
select pg_temp.ok((select role from public.profiles where email = 'cc@t') = 'call_center', 'roles unchanged');
select pg_temp.ok((select is_active from public.profiles where email = 'h.khojiev@pharmatechuni.uz'), 'owner still active');

-- the owner
set role authenticated;
set test.uid = '00000000-0000-0000-0000-000000000001';
select pg_temp.ok(public.is_owner(), 'owner');
insert into public.config_versions (doc) values ('{}');
insert into public.app_settings (key, value) values ('owner_test', 'after') on conflict (key) do update set value = 'after';
update public.profiles set full_name = 'Changed by owner' where email = 'cc@t';
reset role;
select pg_temp.ok((select value from public.app_settings where key = 'owner_test') = 'after', 'owner can change settings');
select pg_temp.ok((select full_name from public.profiles where email = 'cc@t') = 'Changed by owner', 'owner can change profiles');
do $$ begin raise notice 'OWNER LOCK ASSERTIONS PASSED'; end $$;
