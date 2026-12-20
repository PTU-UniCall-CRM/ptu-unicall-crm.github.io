-- PTU UniCall SRM 2026: secure, collaborative Supabase setup
-- 100% idempotent: safe to re-run any number of times on an existing project.
-- Existing applicants / app_settings / call_recordings data is preserved; new columns,
-- indexes, storage bucket and policies are added only when missing.
--
-- Column map used by the web app (index.html) and recording_agent.py:
--   phone             -> applicants.phone_number (display) / applicants.normalized_phone (digits, indexed)
--   status            -> applicants.stage
--   assigned_operator -> applicants.operator_name
--   next_follow_up    -> applicants.callback_date
--   lead_score        -> applicants.lead_score (0-100 Admission Readiness & Conversion Score)

create extension if not exists pgcrypto;
create extension if not exists pg_trgm;

-- Core applicant table (keeps the original 32-column OneDrive mapping).
create table if not exists public.applicants (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  applicant_id text not null,
  row_n text not null default '',
  application_date text not null default '',
  name text not null default '',
  last_name text not null default '',
  middle_name text not null default '',
  date_of_birth text not null default '',
  email_address text not null default '',
  phone_number text not null default '',
  passport_series_number text not null default '',
  fee_type text not null default '',
  faculty_type text not null default '',
  photo_url text not null default '',
  passport_url text not null default '',
  ielts text not null default '',
  ielts_link text not null default '',
  gcse text not null default '',
  transcript text not null default '',
  gcse_link text not null default '',
  reply text not null default '',
  contract text not null default '',
  disability text not null default '',
  country text not null default '',
  city text not null default '',
  district text not null default '',
  street text not null default '',
  home_number text not null default '',
  postal_code text not null default '',
  know_us text not null default '',
  extra_documents text not null default '',
  comment text not null default '',
  where_study text not null default '',
  normalized_phone text not null default '',
  stage text not null default 'New Application',
  callback_date timestamptz,
  operator_name text not null default '',
  ai_score text not null default '',
  ai_summary text not null default '',
  call_history jsonb not null default '[]'::jsonb
);

do $$
declare duplicates text;
begin
  select string_agg(applicant_id, ', ') into duplicates
  from (select applicant_id from public.applicants group by applicant_id having count(*) > 1 limit 20) d;
  if duplicates is not null then
    raise exception 'Duplicate applicant_id values, fix them and run this file again: %', duplicates;
  end if;
end $$;
create unique index if not exists applicants_applicant_id_key on public.applicants (applicant_id);
create index if not exists applicants_normalized_phone_idx on public.applicants (normalized_phone);

-- Shared work ownership and auditable hand-off data.
alter table public.applicants add column if not exists workflow_owner text not null default 'call_center';
alter table public.applicants add column if not exists admission_status text not null default 'Not started';
alter table public.applicants add column if not exists admission_notes text not null default '';
alter table public.applicants add column if not exists admission_checklist jsonb not null default '{"passport":"pending","photo":"pending","english":"pending","academic":"pending"}'::jsonb;
alter table public.applicants add column if not exists workflow_tasks jsonb not null default '[]'::jsonb;
alter table public.applicants add column if not exists workflow_events jsonb not null default '[]'::jsonb;

-- 2026 CRM columns (optional for old clients; defaults keep existing rows valid).
alter table public.applicants add column if not exists updated_at timestamptz not null default now();
alter table public.applicants add column if not exists lead_score integer not null default 0;
alter table public.applicants add column if not exists priority text not null default 'Normal';
alter table public.applicants add column if not exists last_contact_at timestamptz;
alter table public.applicants add column if not exists phone_status text not null default 'ok';
alter table public.applicants add column if not exists archived boolean not null default false;
alter table public.applicants add column if not exists merged_into uuid;
alter table public.applicants add column if not exists parent_name text not null default '';
alter table public.applicants add column if not exists parent_phone text not null default '';
alter table public.applicants add column if not exists parent_status text not null default '';
alter table public.applicants add column if not exists visit_at timestamptz;
alter table public.applicants add column if not exists visit_status text not null default '';

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'applicants_lead_score_range') then
    alter table public.applicants add constraint applicants_lead_score_range
      check (lead_score between 0 and 100);
  end if;
exception when others then
  raise notice 'Constraint applicants_lead_score_range skipped: %', sqlerrm;
end $$;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'applicants_priority_values') then
    alter table public.applicants add constraint applicants_priority_values
      check (priority in ('Urgent', 'High', 'Normal', 'Low'));
  end if;
exception when others then
  raise notice 'Constraint applicants_priority_values skipped: %', sqlerrm;
end $$;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'applicants_phone_status_values') then
    alter table public.applicants add constraint applicants_phone_status_values
      check (phone_status in ('ok', 'wrong', 'dnc'));
  end if;
exception when others then
  raise notice 'Constraint applicants_phone_status_values skipped: %', sqlerrm;
end $$;

-- Back-fill digits-only phone for rows imported before normalisation existed.
update public.applicants
set normalized_phone = regexp_replace(phone_number, '\D', '', 'g')
where normalized_phone = '' and phone_number ~ '[0-9]';

-- Search / filter performance for 50,000+ applicants.
create index if not exists applicants_phone_number_idx on public.applicants (phone_number);
create index if not exists applicants_passport_idx on public.applicants (passport_series_number) where passport_series_number <> '';
create index if not exists applicants_stage_followup_idx on public.applicants (stage, callback_date) where archived = false;
create index if not exists applicants_operator_stage_idx on public.applicants (operator_name, stage) where archived = false;
create index if not exists applicants_next_follow_up_idx on public.applicants (callback_date) where callback_date is not null and archived = false;
create index if not exists applicants_created_at_idx on public.applicants (created_at desc);
create index if not exists applicants_lead_score_idx on public.applicants (lead_score desc);
create index if not exists applicants_queue_composite_idx on public.applicants (archived, stage, operator_name, callback_date, lead_score desc);
create index if not exists applicants_updated_at_idx on public.applicants (updated_at desc);

-- Fuzzy / partial text search (ILIKE '%term%') for names and phone numbers.
do $$
begin
  create index if not exists applicants_name_trgm_idx
    on public.applicants using gin ((lower(coalesce(name, '') || ' ' || coalesce(last_name, ''))) gin_trgm_ops);
  create index if not exists applicants_phone_trgm_idx
    on public.applicants using gin (normalized_phone gin_trgm_ops);
exception when others then
  raise notice 'Trigram indexes skipped (pg_trgm unavailable): %', sqlerrm;
end $$;

-- Keep updated_at fresh. The trigger name sorts AFTER trg_unicall_team_boundaries on purpose,
-- so the team-boundary guard always sees the client-sent row first.
create or replace function public.unicall_touch_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists trg_unicall_z_touch_updated_at on public.applicants;
create trigger trg_unicall_z_touch_updated_at
before update on public.applicants
for each row execute function public.unicall_touch_updated_at();

update public.applicants
set workflow_owner = 'completed'
where stage in ('Admitted', 'Rejected') and workflow_owner = 'call_center';

create table if not exists public.app_settings (
  key text primary key,
  value text not null default ''
);

-- Every real user must sign in. Newly-created accounts start pending and inactive.
create table if not exists public.profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  email text not null default '',
  full_name text not null default '',
  role text not null default 'pending' check (role in ('pending', 'call_center', 'admissions', 'admin')),
  is_active boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create or replace function public.handle_new_staff_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (user_id, email, full_name, role, is_active)
  values (
    new.id,
    coalesce(new.email, ''),
    coalesce(new.raw_user_meta_data ->> 'full_name', ''),
    'pending',
    false
  )
  on conflict (user_id) do update
    set email = excluded.email;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created_profile on auth.users;
create trigger on_auth_user_created_profile
after insert on auth.users
for each row execute procedure public.handle_new_staff_user();

create or replace function public.is_active_staff()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.profiles p
    where p.user_id = auth.uid() and p.is_active = true
      and p.role in ('call_center', 'admissions', 'admin')
  );
$$;

create or replace function public.current_staff_role()
returns text
language sql
stable
security definer
set search_path = public
as $$
  select p.role from public.profiles p
  where p.user_id = auth.uid() and p.is_active = true
  limit 1;
$$;

revoke all on function public.is_active_staff() from public;
revoke all on function public.current_staff_role() from public;
grant execute on function public.is_active_staff() to authenticated;
grant execute on function public.current_staff_role() to authenticated;

-- Audio analysis is stored separately from call_history to keep call metadata searchable.
create table if not exists public.call_recordings (
  id uuid primary key default gen_random_uuid(),
  source_hash text not null unique,
  file_name text not null default '',
  source_machine text not null default '',
  applicant_row_id uuid references public.applicants(id) on delete set null,
  applicant_code text,
  matched_phone text,
  recorded_at timestamptz,
  processed_at timestamptz not null default now(),
  transcript text not null default '',
  summary text not null default '',
  analysis jsonb not null default '{}'::jsonb,
  overall_quality_score numeric(5,2),
  processing_status text not null default 'completed',
  cloud_sync_status text not null default 'synced',
  created_at timestamptz not null default now()
);
create index if not exists call_recordings_applicant_idx on public.call_recordings (applicant_row_id, processed_at desc);
create index if not exists call_recordings_processed_idx on public.call_recordings (processed_at desc);

-- Gong-style call intelligence (written by recording_agent.py, read by index.html).
alter table public.call_recordings add column if not exists audio_bucket text not null default 'call-audio';
alter table public.call_recordings add column if not exists telegram jsonb;
alter table public.call_recordings add column if not exists audio_path text;
alter table public.call_recordings add column if not exists audio_size_bytes bigint;
alter table public.call_recordings add column if not exists duration_seconds numeric(10,2);
alter table public.call_recordings add column if not exists operator_name text not null default '';
alter table public.call_recordings add column if not exists detected_language text;
alter table public.call_recordings add column if not exists detected_program text not null default '';
alter table public.call_recordings add column if not exists sentiment text;
alter table public.call_recordings add column if not exists qa_score numeric(5,2);
alter table public.call_recordings add column if not exists coaching_tip text not null default '';
alter table public.call_recordings add column if not exists call_summary jsonb not null default '{}'::jsonb;
alter table public.call_recordings add column if not exists key_objections jsonb not null default '[]'::jsonb;
alter table public.call_recordings add column if not exists transcript_segments jsonb not null default '[]'::jsonb;
alter table public.call_recordings add column if not exists qa_breakdown jsonb not null default '{}'::jsonb;
alter table public.call_recordings add column if not exists extracted_next_followup jsonb not null default '{}'::jsonb;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'call_recordings_sentiment_values') then
    alter table public.call_recordings add constraint call_recordings_sentiment_values
      check (sentiment is null or sentiment in ('Positive', 'Neutral', 'Hesitant', 'Frustrated'));
  end if;
exception when others then
  raise notice 'Constraint call_recordings_sentiment_values skipped: %', sqlerrm;
end $$;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'call_recordings_language_values') then
    alter table public.call_recordings add constraint call_recordings_language_values
      check (detected_language is null or detected_language in ('UZ', 'RU', 'EN'));
  end if;
exception when others then
  raise notice 'Constraint call_recordings_language_values skipped: %', sqlerrm;
end $$;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'call_recordings_qa_range') then
    alter table public.call_recordings add constraint call_recordings_qa_range
      check (qa_score is null or (qa_score >= 0 and qa_score <= 100));
  end if;
exception when others then
  raise notice 'Constraint call_recordings_qa_range skipped: %', sqlerrm;
end $$;

create index if not exists call_recordings_operator_idx on public.call_recordings (operator_name, processed_at desc);
create index if not exists call_recordings_qa_idx on public.call_recordings (qa_score);
create index if not exists call_recordings_sentiment_idx on public.call_recordings (sentiment);
create index if not exists call_recordings_phone_idx on public.call_recordings (matched_phone);

-- Remove the previous unsafe anonymous full-access policies.
alter table public.applicants enable row level security;
alter table public.app_settings enable row level security;
alter table public.profiles enable row level security;
alter table public.call_recordings enable row level security;

drop policy if exists "anon all applicants" on public.applicants;
drop policy if exists "anon all settings" on public.app_settings;
drop policy if exists "staff read applicants" on public.applicants;
drop policy if exists "staff insert applicants" on public.applicants;
drop policy if exists "staff update applicants" on public.applicants;
drop policy if exists "admin delete applicants" on public.applicants;
create policy "staff read applicants" on public.applicants
  for select to authenticated using (public.is_active_staff());
create policy "staff insert applicants" on public.applicants
  for insert to authenticated with check (public.is_active_staff());
create policy "staff update applicants" on public.applicants
  for update to authenticated using (public.is_active_staff()) with check (public.is_active_staff());
create policy "admin delete applicants" on public.applicants
  for delete to authenticated using (public.current_staff_role() = 'admin');

drop policy if exists "staff read settings" on public.app_settings;
drop policy if exists "admin manage settings" on public.app_settings;
create policy "staff read settings" on public.app_settings
  for select to authenticated using (public.is_active_staff());
create policy "admin manage settings" on public.app_settings
  for all to authenticated using (public.current_staff_role() = 'admin')
  with check (public.current_staff_role() = 'admin');

drop policy if exists "profile self or admin read" on public.profiles;
drop policy if exists "admin update profiles" on public.profiles;
create policy "profile self or admin read" on public.profiles
  for select to authenticated using (user_id = auth.uid() or public.current_staff_role() = 'admin');
create policy "admin update profiles" on public.profiles
  for update to authenticated using (public.current_staff_role() = 'admin')
  with check (public.current_staff_role() = 'admin');

drop policy if exists "staff read call recordings" on public.call_recordings;
drop policy if exists "staff insert call recordings" on public.call_recordings;
drop policy if exists "staff update call recordings" on public.call_recordings;
drop policy if exists "admin delete call recordings" on public.call_recordings;
create policy "staff read call recordings" on public.call_recordings
  for select to authenticated using (public.is_active_staff());
create policy "staff insert call recordings" on public.call_recordings
  for insert to authenticated with check (public.current_staff_role() in ('call_center', 'admin'));
create policy "staff update call recordings" on public.call_recordings
  for update to authenticated using (public.is_active_staff()) with check (public.is_active_staff());
create policy "admin delete call recordings" on public.call_recordings
  for delete to authenticated using (public.current_staff_role() = 'admin');

-- Explicit grants: no applicant or call recording access for anon.
revoke all on public.applicants, public.app_settings, public.profiles, public.call_recordings from public, anon;
grant select, insert, update on public.applicants to authenticated;
grant delete on public.applicants to authenticated;
grant select, insert, update on public.app_settings to authenticated;
grant select, update on public.profiles to authenticated;
grant select, insert, update, delete on public.call_recordings to authenticated;
grant all on public.applicants, public.app_settings, public.profiles, public.call_recordings to service_role;

-- Keep live changes available to signed-in operators.
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'applicants'
  ) then
    alter publication supabase_realtime add table public.applicants;
  end if;
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'call_recordings'
  ) then
    alter publication supabase_realtime add table public.call_recordings;
  end if;
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'app_settings'
  ) then
    alter publication supabase_realtime add table public.app_settings;
  end if;
end $$;

-- Private audio bucket for call recordings uploaded by recording_agent.py (service role).
-- Staff read access is limited to signed-in, active PTU staff.
do $$
begin
  insert into storage.buckets (id, name, public, file_size_limit)
  values ('call-audio', 'call-audio', false, 262144000)
  on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit;
exception when others then
  raise notice 'Storage bucket setup skipped (run as project owner): %', sqlerrm;
end $$;

do $$
begin
  drop policy if exists "staff read call audio" on storage.objects;
  create policy "staff read call audio" on storage.objects
    for select to authenticated
    using (bucket_id = 'call-audio' and public.is_active_staff());
exception when others then
  raise notice 'Storage policy setup skipped (run as project owner): %', sqlerrm;
end $$;

-- FIRST ADMIN: create the user in Supabase Auth, then replace the email below and run:
-- update public.profiles
-- set role = 'admin', is_active = true, full_name = 'PTU System Administrator'
-- where email = 'admin@your-ptu-domain.uz';
-- Add other users and assign role = 'call_center' or 'admissions', is_active = true.

-- Column/workflow guardrails. RLS determines who may access a row;
-- this trigger separately protects ownership transitions and team-owned fields.
create or replace function public.enforce_unicall_team_boundaries()
returns trigger
language plpgsql
security invoker
set search_path = public
as $$
declare
  staff_role text := public.current_staff_role();
  allowed_admissions_fields text[] := array[
    'reply', 'contract', 'stage', 'admission_status', 'admission_notes',
    'admission_checklist', 'workflow_owner', 'workflow_tasks', 'workflow_events',
    'updated_at', 'lead_score',
    'parent_name', 'parent_phone', 'parent_status', 'visit_at', 'visit_status'
  ];
  has_completed_admission_task boolean := false;
  has_open_call_task boolean := false;
  has_open_admission_task boolean := false;
begin
  -- Service-role jobs are trusted backend automation. Admin staff may manage all fields.
  if staff_role = 'admin' or staff_role is null then
    return new;
  end if;

  if tg_op = 'INSERT' and staff_role = 'admissions' then
    raise exception 'Admissions cannot create lead records. Create the lead in Call Center first.';
  end if;

  if tg_op = 'INSERT' and staff_role = 'call_center' then
    if new.contract <> '' or new.reply <> ''
       or new.admission_notes <> ''
       or new.admission_status <> 'Not started'
       or new.workflow_owner <> 'call_center'
       or new.stage not in ('New Application', 'Contacted', 'Callback Scheduled', 'Documents Missing', 'Docs Submitted') then
      raise exception 'New Call Center leads must start in the lead-qualification stage. Admissions controls review and contract decisions.';
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' and staff_role = 'call_center' then
    if new.admission_notes is distinct from old.admission_notes
       or new.admission_checklist is distinct from old.admission_checklist
       or new.contract is distinct from old.contract
       or new.reply is distinct from old.reply then
      raise exception 'Call Center cannot edit Admissions review notes, document verification, student reply or contract state.';
    end if;
    if new.admission_status is distinct from old.admission_status
       and not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions' and new.admission_status = 'In review') then
      raise exception 'Only a Call Center hand-off may initialise the Admissions review status.';
    end if;

    if old.stage in ('Contract Sent', 'Admitted', 'Rejected') and new.stage is distinct from old.stage then
      raise exception 'Call Center cannot amend a protected Admissions decision.';
    end if;
    if new.stage is distinct from old.stage
       and new.stage not in ('New Application', 'Contacted', 'Callback Scheduled', 'Documents Missing', 'Docs Submitted') then
      raise exception 'Call Center cannot issue contracts, admit or reject applicants.';
    end if;

    if new.workflow_owner is distinct from old.workflow_owner then
      if not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions' and new.admission_status = 'In review') then
        -- The only other permitted return is completion of an existing Admissions task.
        select exists (
          select 1
          from jsonb_array_elements(coalesce(old.workflow_tasks, '[]'::jsonb)) old_task
          join jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) new_task
            on old_task ->> 'id' = new_task ->> 'id'
          where old_task ->> 'from_team' = 'admissions'
            and old_task ->> 'to_team' = 'call_center'
            and old_task ->> 'status' = 'open'
            and new_task ->> 'status' = 'done'
        ) into has_completed_admission_task;
        select exists (
          select 1 from jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) task
          where task ->> 'to_team' = 'call_center' and task ->> 'status' = 'open'
        ) into has_open_call_task;
        if not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions'
                and has_completed_admission_task and not has_open_call_task) then
          raise exception 'Call Center may transfer ownership only through a hand-off or by completing an Admissions task.';
        end if;
      end if;
    end if;

  elsif tg_op = 'UPDATE' and staff_role = 'admissions' then
    -- Admissions can update only its own workflow fields. It cannot silently rewrite
    -- the source application, applicant identity, contact details or call history.
    if (to_jsonb(new) - allowed_admissions_fields)
       is distinct from (to_jsonb(old) - allowed_admissions_fields) then
      raise exception 'Admissions may update only review, verification, reply, contract and workflow fields. Source applicant and call data belong to Call Center.';
    end if;

    if old.stage in ('Admitted', 'Rejected') and new.stage is distinct from old.stage then
      raise exception 'A final Admissions decision cannot be changed through this workflow. Use the approved correction procedure.';
    end if;
    if new.stage is distinct from old.stage
       and new.stage not in ('Docs Submitted', 'Exam/Interview', 'Contract Sent', 'Admitted', 'Rejected') then
      raise exception 'Admissions can only verify documents, schedule the exam/interview, issue a contract, admit or reject an applicant.';
    end if;

    if new.stage = 'Contract Sent' and old.stage is distinct from new.stage then
      if lower(coalesce(new.reply, '')) <> 'confirmed'
         or lower(coalesce(new.admission_checklist ->> 'passport', 'pending')) not in ('verified', 'not_required')
         or lower(coalesce(new.admission_checklist ->> 'photo', 'pending')) not in ('verified', 'not_required')
         or lower(coalesce(new.admission_checklist ->> 'english', 'pending')) not in ('verified', 'not_required')
         or lower(coalesce(new.admission_checklist ->> 'academic', 'pending')) not in ('verified', 'not_required') then
        raise exception 'Contract issuance requires confirmed student intent and accepted document checklist items.';
      end if;
    end if;

    if new.stage = 'Admitted' and old.stage is distinct from new.stage
       and lower(coalesce(new.contract, '')) <> 'signed' then
      raise exception 'A student can be marked Admitted only after the contract is recorded as Signed.';
    end if;
    if new.stage = 'Rejected' and old.stage is distinct from new.stage
       and position('[Rejection]' in coalesce(new.admission_notes, '')) = 0 then
      raise exception 'A documented rejection reason is required.';
    end if;

    if new.workflow_owner is distinct from old.workflow_owner
       and new.workflow_owner not in ('call_center', 'admissions', 'completed') then
      raise exception 'Admissions may only retain, return or complete an applicant workflow.';
    end if;
    if new.workflow_owner = 'call_center' and old.workflow_owner is distinct from 'call_center' then
      select exists (
        select 1 from jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) task
        where task ->> 'from_team' = 'admissions'
          and task ->> 'to_team' = 'call_center'
          and task ->> 'status' = 'open'
      ) into has_open_admission_task;
      if not has_open_admission_task then
        raise exception 'Return to Call Center requires an open, specific Admissions follow-up task.';
      end if;
    end if;
  end if;

  return new;
end;
$$;

drop trigger if exists trg_unicall_team_boundaries on public.applicants;
create trigger trg_unicall_team_boundaries
before insert or update on public.applicants
for each row execute function public.enforce_unicall_team_boundaries();
