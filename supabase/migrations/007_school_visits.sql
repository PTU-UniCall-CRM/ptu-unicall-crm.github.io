-- 007: school visits (date, school, visitors, forms filled) that Call Center used to keep on the "Visitor form" sheet.
-- Additive; safe to run again. Run after supabase_setup.sql. Rollback: supabase/rollback/007_school_visits.sql
-- The school of one applicant and the inner exam live in applicants.custom_fields (school, exam), so they need no column.
create table if not exists public.school_visits (
  id uuid primary key default gen_random_uuid(),
  visit_date date not null,
  school text not null check (length(btrim(school)) between 1 and 200),
  visitors integer not null check (visitors between 0 and 100000),
  forms_filled integer not null default 0 check (forms_filled >= 0),
  created_by text not null default '',
  created_at timestamptz not null default now(),
  check (forms_filled <= visitors)
);
create index if not exists school_visits_date_idx on public.school_visits (visit_date desc);
alter table public.school_visits enable row level security;
revoke all on public.school_visits from public, anon, authenticated;
grant select, insert, update, delete on public.school_visits to authenticated;
grant all on public.school_visits to service_role;
drop policy if exists "staff read school visits" on public.school_visits;
create policy "staff read school visits" on public.school_visits for select to authenticated using (public.is_active_staff());
drop policy if exists "call center writes school visits" on public.school_visits;
create policy "call center writes school visits" on public.school_visits for insert to authenticated
  with check (public.current_staff_role() in ('call_center', 'admin'));
drop policy if exists "call center edits school visits" on public.school_visits;
create policy "call center edits school visits" on public.school_visits for update to authenticated
  using (public.current_staff_role() in ('call_center', 'admin')) with check (public.current_staff_role() in ('call_center', 'admin'));
drop policy if exists "admin deletes school visits" on public.school_visits;
create policy "admin deletes school visits" on public.school_visits for delete to authenticated using (public.current_staff_role() = 'admin');
