-- 003: admin config (versioned, append-only) and custom field values. Run after supabase_setup.sql; safe to run again.
-- Rollback: supabase/rollback/003_admin_config.sql
-- Non-secret settings only: every active staff member can read these rows.
-- Writes are admin-only. Hiding things in the config is UI-only; the applicants trigger stays the security guard.
alter table public.applicants add column if not exists custom_fields jsonb not null default '{}'::jsonb;

create table if not exists public.config_versions (
  id bigint generated always as identity primary key,
  doc jsonb not null,
  changes jsonb not null default '[]'::jsonb,
  note text not null default '',
  author uuid not null default auth.uid(),
  author_name text not null default '',
  created_at timestamptz not null default now()
);
create index if not exists config_versions_latest_idx on public.config_versions (id desc);

create or replace function public.unicall_config_append_only()
returns trigger language plpgsql as $$
begin
  raise exception 'Config versions are append-only';
end $$;
drop trigger if exists trg_config_versions_append_only on public.config_versions;
create trigger trg_config_versions_append_only before update or delete on public.config_versions
for each row execute function public.unicall_config_append_only();

-- Custom field values for calls and chats (their own tables are guarded or owned by the worker).
create table if not exists public.custom_values (
  entity text not null check (entity in ('call', 'chat')),
  record_id text not null,
  data jsonb not null default '{}'::jsonb,
  updated_by uuid default auth.uid(),
  updated_at timestamptz not null default now(),
  primary key (entity, record_id)
);
drop trigger if exists trg_custom_values_touch on public.custom_values;
create trigger trg_custom_values_touch before update on public.custom_values
for each row execute function public.unicall_touch_updated_at();

alter table public.config_versions enable row level security;
alter table public.custom_values enable row level security;

revoke all on public.config_versions, public.custom_values from anon, authenticated;
grant select, insert on public.config_versions to authenticated;
grant select, insert, update, delete on public.custom_values to authenticated;
grant all on public.config_versions, public.custom_values to service_role;

drop policy if exists "staff read config versions" on public.config_versions;
drop policy if exists "admin add config version" on public.config_versions;
create policy "staff read config versions" on public.config_versions
  for select to authenticated using (public.is_active_staff());
create policy "admin add config version" on public.config_versions
  for insert to authenticated with check (public.current_staff_role() = 'admin' and author = auth.uid());

drop policy if exists "staff read custom values" on public.custom_values;
drop policy if exists "staff add custom values" on public.custom_values;
drop policy if exists "staff update custom values" on public.custom_values;
drop policy if exists "admin delete custom values" on public.custom_values;
create policy "staff read custom values" on public.custom_values
  for select to authenticated using (public.is_active_staff());
create policy "staff add custom values" on public.custom_values
  for insert to authenticated with check (public.is_active_staff());
create policy "staff update custom values" on public.custom_values
  for update to authenticated using (public.is_active_staff()) with check (public.is_active_staff());
create policy "admin delete custom values" on public.custom_values
  for delete to authenticated using (public.current_staff_role() = 'admin');

do $$
declare t text;
begin
  foreach t in array array['config_versions', 'custom_values'] loop
    if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
       and not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = t) then
      execute format('alter publication supabase_realtime add table public.%I', t);
    end if;
  end loop;
end $$;
