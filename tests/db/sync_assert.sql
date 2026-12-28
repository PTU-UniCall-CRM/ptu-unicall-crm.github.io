\set ON_ERROR_STOP on
create or replace function pg_temp.ok(cond boolean, label text) returns void language plpgsql as $$
begin if cond is not true then raise exception 'FAILED: %', label; end if; end $$;
create or replace function pg_temp.err(q text, fragment text) returns void language plpgsql as $$
begin
  execute q;
  raise exception 'NO ERROR for: %', q;
exception when others then
  if sqlerrm like 'NO ERROR%' or sqlerrm not ilike '%' || fragment || '%' then raise exception 'unexpected for %: %', q, sqlerrm; end if;
end $$;
grant execute on function pg_temp.ok(boolean, text), pg_temp.err(text, text) to authenticated, service_role;

-- staff read the status and ask for a run, but cannot write the row; a pending account cannot even ask
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.ok((select count(*) = 1 from public.sync_status where requested_at is null), 'staff read the single status row');
select public.request_sync();
select pg_temp.ok((select requested_at is not null from public.sync_status), 'request_sync records the request');
select pg_temp.err($q$update public.sync_status set last_run = now()$q$, 'permission denied');
set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.err($q$select public.request_sync()$q$, 'active staff');
select pg_temp.ok((select count(*) = 0 from public.sync_status), 'a pending account sees nothing');
