-- 011: status line and "Sync now" button for the list sync that runs on the office PC (admission Excel + Call Center Google Sheet).
-- Additive; safe to run again. Run after supabase_setup.sql. Rollback: supabase/rollback/011_sync_status.sql
-- One row: the PC writes last_run and result after every run; staff only ask for a run through request_sync() (they cannot write the row).
create table if not exists public.sync_status (
  id integer primary key check (id = 1),
  last_run timestamptz,
  result jsonb not null default '{}'::jsonb,
  requested_at timestamptz,
  requested_by text not null default ''
);
insert into public.sync_status (id) values (1) on conflict (id) do nothing;
alter table public.sync_status enable row level security;
revoke all on public.sync_status from public, anon, authenticated;
grant select on public.sync_status to authenticated;
grant all on public.sync_status to service_role;
drop policy if exists "staff read sync status" on public.sync_status;
create policy "staff read sync status" on public.sync_status for select to authenticated using (public.is_active_staff());

create or replace function public.request_sync()
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if not public.is_active_staff() then
    raise exception 'Only active staff can ask for a sync.';
  end if;
  update public.sync_status set requested_at = now(), requested_by = coalesce(auth.uid()::text, '')
   where id = 1 and (requested_at is null or requested_at < now() - interval '10 seconds');
end;
$$;
revoke all on function public.request_sync() from public, anon;
grant execute on function public.request_sync() to authenticated, service_role;
