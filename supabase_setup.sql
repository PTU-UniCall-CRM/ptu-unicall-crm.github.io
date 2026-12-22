-- PTU UniCall CRM 2026: secure, collaborative Supabase setup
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
alter table public.applicants add column if not exists custom_fields jsonb not null default '{}'::jsonb;
-- Written reasons for passing a document gate without full documentation (append-only).
alter table public.applicants add column if not exists stage_exceptions jsonb not null default '[]'::jsonb;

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
    'updated_at', 'lead_score', 'custom_fields',
    'parent_name', 'parent_phone', 'parent_status', 'visit_at', 'visit_status', 'stage_exceptions'
  ];
  has_completed_admission_task boolean := false;
  has_open_call_task boolean := false;
  has_open_admission_task boolean := false;
  unmet text[];
  old_waivers integer;
  actor text;
begin
  -- Service-role jobs and the SQL editor (no signed-in user) are trusted backend automation.
  if staff_role is null then
    return new;
  end if;

  -- Document waivers and the contract gate bind Admissions and Admin alike: an admin skips the checklist only with a recorded reason.
  if tg_op = 'UPDATE' and staff_role in ('admissions', 'admin') then
    old_waivers := jsonb_array_length(old.stage_exceptions);
    if (select coalesce(jsonb_agg(v order by i), '[]'::jsonb)
        from jsonb_array_elements(new.stage_exceptions) with ordinality e(v, i)
        where i <= old_waivers) is distinct from old.stage_exceptions then
      raise exception 'Recorded document waivers cannot be changed or removed.';
    end if;

    -- The server writes who and when; whatever the browser sent for those keys is replaced.
    if jsonb_array_length(new.stage_exceptions) > old_waivers then
      select coalesce(nullif(full_name, ''), email) into actor from public.profiles where user_id = auth.uid();
      new.stage_exceptions := (select coalesce(jsonb_agg(
          case when i > old_waivers
               then v || jsonb_build_object('by', coalesce(actor, ''), 'by_id', auth.uid(), 'at', now())
               else v end order by i), '[]'::jsonb)
        from jsonb_array_elements(new.stage_exceptions) with ordinality e(v, i));
    end if;

    if new.stage in ('Contract Sent', 'Admitted') and old.stage is distinct from new.stage then
      select coalesce(array_agg(k), '{}') into unmet
      from unnest(array['passport', 'photo', 'english', 'academic']) k
      where lower(coalesce(new.admission_checklist ->> k, 'pending')) not in ('verified', 'not_required');
      if new.stage = 'Contract Sent' and lower(coalesce(new.reply, '')) <> 'confirmed' then
        if lower(coalesce(new.reply, '')) = 'declined' then
          raise exception 'The applicant declined: a contract cannot be issued.';
        end if;
        unmet := array_append(unmet, 'reply');
      end if;
      -- Anything unmet needs a waiver with a written reason. One waiver stays valid for later stages while nothing new goes missing.
      if cardinality(unmet) > 0 and not exists (
        select 1 from jsonb_array_elements(new.stage_exceptions) v
        where length(btrim(coalesce(v ->> 'reason', ''))) >= 20
          and coalesce(v -> 'missing', '[]'::jsonb) @> to_jsonb(unmet)
      ) then
        raise exception 'Contract issuance requires confirmed student intent and accepted document checklist items, or a written reason (at least 20 characters) for going ahead without them.';
      end if;
    end if;

    if new.stage = 'Admitted' and old.stage is distinct from new.stage
       and lower(coalesce(new.contract, '')) <> 'signed' then
      raise exception 'A student can be marked Admitted only after the contract is recorded as Signed.';
    end if;
  end if;

  if staff_role = 'admin' then
    return new;
  end if;

  if tg_op = 'INSERT' and staff_role = 'admissions' then
    raise exception 'Admissions cannot create lead records. Create the lead in Call Center first.';
  end if;

  if tg_op = 'INSERT' and staff_role = 'call_center' then
    if new.contract <> '' or new.reply <> ''
       or new.admission_notes <> ''
       or new.stage_exceptions <> '[]'::jsonb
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
       or new.reply is distinct from old.reply
       or new.stage_exceptions is distinct from old.stage_exceptions then
      raise exception 'Call Center cannot edit Admissions review notes, document verification, student reply or contract state.';
    end if;
    if new.admission_status is distinct from old.admission_status
       and not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions' and new.admission_status = 'In review') then
      raise exception 'Only a Call Center hand-off may initialise the Admissions review status.';
    end if;

    if old.know_us <> '' and new.know_us is distinct from old.know_us then
      raise exception 'The lead source is set once. Ask an administrator to correct it.';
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
-- 001: cloud processing pipeline, staff review, audit. Run AFTER supabase_setup.sql. Idempotent.
-- Rollback: supabase/rollback/001_cloud_pipeline.sql

alter table public.call_recordings add column if not exists recording_id uuid;
alter table public.call_recordings add column if not exists call_type text not null default '';
alter table public.call_recordings add column if not exists capture_source text not null default '';
alter table public.call_recordings add column if not exists audio_mime text not null default '';
alter table public.call_recordings add column if not exists telegram jsonb;
alter table public.call_recordings add column if not exists pipeline_status text not null default 'awaiting_review';
alter table public.call_recordings add column if not exists review_status text not null default 'unreviewed';
alter table public.call_recordings add column if not exists ai_original jsonb;
alter table public.call_recordings add column if not exists human_transcript text;
alter table public.call_recordings add column if not exists final_fields jsonb;
alter table public.call_recordings add column if not exists edited_fields text[] not null default '{}';
alter table public.call_recordings add column if not exists reviewed_by uuid;
alter table public.call_recordings add column if not exists reviewed_at timestamptz;
alter table public.call_recordings add column if not exists review_version integer not null default 0;

create unique index if not exists call_recordings_recording_id_key on public.call_recordings (recording_id);
create index if not exists call_recordings_review_idx on public.call_recordings (review_status, processed_at desc);
create index if not exists call_recordings_pipeline_idx on public.call_recordings (pipeline_status);

alter table public.call_recordings drop constraint if exists call_recordings_pipeline_values;
alter table public.call_recordings add constraint call_recordings_pipeline_values check (pipeline_status in (
  'detected', 'capturing', 'local_spooled', 'upload_pending', 'uploaded', 'queued', 'transcribing', 'extracting',
  'awaiting_review', 'failed_retryable', 'failed_terminal', 'completed'));
alter table public.call_recordings drop constraint if exists call_recordings_review_values;
alter table public.call_recordings add constraint call_recordings_review_values
  check (review_status in ('unreviewed', 'edited', 'approved', 'rejected'));

create table if not exists public.processing_jobs (
  id uuid primary key default gen_random_uuid(),
  recording_row_id uuid not null references public.call_recordings(id) on delete cascade,
  idempotency_key text not null unique,
  status text not null default 'queued' check (status in ('queued', 'leased', 'done', 'dead')),
  attempts integer not null default 0,
  max_attempts integer not null default 5,
  run_after timestamptz not null default now(),
  lease_until timestamptz,
  leased_by text,
  last_error text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists processing_jobs_claim_idx on public.processing_jobs (status, run_after);

create table if not exists public.processing_attempts (
  id bigserial primary key,
  job_id uuid not null references public.processing_jobs(id) on delete cascade,
  attempt integer not null,
  worker text not null,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  outcome text not null default 'running',
  error text not null default '',
  details jsonb not null default '{}'::jsonb
);

-- No foreign key on purpose: the audit trail outlives a deleted recording.
create table if not exists public.review_audit_log (
  id bigserial primary key,
  recording_row_id uuid not null,
  action text not null,
  reviewer uuid not null,
  created_at timestamptz not null default now(),
  edited_fields text[] not null default '{}',
  before jsonb not null default '{}'::jsonb,
  after jsonb not null default '{}'::jsonb
);
create index if not exists review_audit_recording_idx on public.review_audit_log (recording_row_id, created_at desc);

create table if not exists public.telegram_ring_events (
  call_id text primary key,
  telegram_user_id bigint,
  first_name text not null default '',
  last_name text not null default '',
  username text not null default '',
  phone text not null default '',
  rang_at timestamptz not null,
  recording_id uuid,
  confidence numeric(3,2),
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Guards
-- ---------------------------------------------------------------------------
-- The CRM fields the AI produced, for rows that did not come from the cloud worker. Mirrors reviewAiOriginal() in index.html.
create or replace function public.unicall_ai_fields(r public.call_recordings)
returns jsonb language sql immutable as $$
  select jsonb_strip_nulls(jsonb_build_object(
    'applicant_name', nullif(r.analysis #>> '{applicant_reference,applicant_name}', ''),
    'phone_number', nullif(r.analysis #>> '{applicant_reference,phone_number}', ''),
    'program', nullif(r.detected_program, ''),
    'summary', nullif(coalesce(r.call_summary ->> 'text', r.summary), ''),
    'callback_at', r.extracted_next_followup ->> 'callback_at',
    'follow_up', nullif(r.extracted_next_followup ->> 'action', '')))
$$;

create or replace function public.unicall_guard_recording()
returns trigger language plpgsql security invoker set search_path = public as $$
begin
  if tg_op = 'UPDATE' then
    if old.ai_original is not null and new.ai_original is distinct from old.ai_original then
      raise exception 'ai_original is immutable';
    end if;
    -- Browser clients may only relink a recording; everything else goes through save_review().
    if current_user = 'authenticated'
       and (to_jsonb(new) - array['applicant_row_id', 'applicant_code']) is distinct from
           (to_jsonb(old) - array['applicant_row_id', 'applicant_code']) then
      raise exception 'Call recordings can only be changed through the review workflow';
    end if;
    return new;
  end if;
  if current_user = 'authenticated' then
    new.recording_id := null;
    new.pipeline_status := 'awaiting_review';
    new.review_status := 'unreviewed';
    new.human_transcript := null;
    new.final_fields := null;
    new.edited_fields := '{}';
    new.reviewed_by := null;
    new.reviewed_at := null;
    new.review_version := 0;
    new.ai_original := null;
  end if;
  if new.ai_original is null and new.analysis <> '{}'::jsonb then
    new.ai_original := jsonb_build_object('transcript', new.transcript, 'analysis', new.analysis, 'fields', public.unicall_ai_fields(new));
  end if;
  return new;
end $$;
drop trigger if exists trg_unicall_guard_recording on public.call_recordings;
create trigger trg_unicall_guard_recording before insert or update on public.call_recordings
for each row execute function public.unicall_guard_recording();

update public.call_recordings c
set ai_original = jsonb_build_object('transcript', c.transcript, 'analysis', c.analysis, 'fields', public.unicall_ai_fields(c))
where c.ai_original is null and c.analysis <> '{}'::jsonb;

create or replace function public.unicall_append_only()
returns trigger language plpgsql as $$
begin
  raise exception 'The review audit log is append-only';
end $$;
drop trigger if exists trg_review_audit_append_only on public.review_audit_log;
create trigger trg_review_audit_append_only before update or delete on public.review_audit_log
for each row execute function public.unicall_append_only();

-- ---------------------------------------------------------------------------
-- Queue (service role only)
-- ---------------------------------------------------------------------------
create or replace function public.register_recording(p jsonb)
returns uuid language plpgsql security definer set search_path = public as $$
declare
  rec public.call_recordings;
begin
  insert into public.call_recordings as c (source_hash, recording_id, file_name, source_machine, call_type, capture_source,
    recorded_at, audio_bucket, audio_path, audio_size_bytes, audio_mime, duration_seconds, operator_name, matched_phone,
    telegram, pipeline_status)
  values (p ->> 'source_hash', (p ->> 'recording_id')::uuid, coalesce(p ->> 'file_name', ''), coalesce(p ->> 'source_machine', ''),
    coalesce(p ->> 'call_type', ''), coalesce(p ->> 'capture_source', ''), (p ->> 'recorded_at')::timestamptz,
    coalesce(p ->> 'audio_bucket', 'call-audio'), p ->> 'audio_path', (p ->> 'audio_size_bytes')::bigint,
    coalesce(p ->> 'audio_mime', ''), (p ->> 'duration_seconds')::numeric, coalesce(p ->> 'operator_name', ''),
    nullif(p ->> 'matched_phone', ''), nullif(p -> 'telegram', 'null'::jsonb), 'uploaded')
  on conflict (source_hash) do update set
    recording_id = coalesce(c.recording_id, excluded.recording_id),
    audio_path = coalesce(c.audio_path, excluded.audio_path),
    audio_size_bytes = coalesce(c.audio_size_bytes, excluded.audio_size_bytes),
    telegram = coalesce(c.telegram, excluded.telegram)
  returning * into rec;

  if rec.ai_original is null then
    insert into public.processing_jobs (recording_row_id, idempotency_key)
    values (rec.id, rec.source_hash || ':analyse')
    on conflict (idempotency_key) do nothing;
    if found then
      update public.call_recordings set pipeline_status = 'queued' where id = rec.id;
    end if;
  end if;
  return rec.id;
end $$;

create or replace function public.claim_job(p_worker text, p_lease_seconds integer default 900)
returns setof public.processing_jobs language plpgsql security definer set search_path = public as $$
declare
  job public.processing_jobs;
begin
  -- A worker that died on the last allowed attempt leaves an expired lease: dead-letter it.
  with dead as (
    update public.processing_jobs set status = 'dead', last_error = 'lease expired', updated_at = now()
    where status = 'leased' and lease_until < now() and attempts >= max_attempts
    returning recording_row_id
  )
  update public.call_recordings set pipeline_status = 'failed_terminal' where id in (select recording_row_id from dead);

  update public.processing_jobs j set status = 'leased', attempts = j.attempts + 1, leased_by = p_worker,
    lease_until = now() + make_interval(secs => p_lease_seconds), updated_at = now()
  where j.id = (
    select id from public.processing_jobs
    where (status = 'queued' and run_after <= now()) or (status = 'leased' and lease_until < now())
    order by run_after for update skip locked limit 1)
  returning j.* into job;
  if job.id is null then
    return;
  end if;
  update public.processing_attempts set outcome = 'abandoned', finished_at = now() where job_id = job.id and outcome = 'running';
  insert into public.processing_attempts (job_id, attempt, worker) values (job.id, job.attempts, p_worker);
  return next job;
end $$;

-- p_result holds call_recordings columns. Returns false when this worker no longer owns the job.
create or replace function public.complete_job(p_job uuid, p_worker text, p_result jsonb, p_details jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = public as $$
declare
  job public.processing_jobs;
  cur public.call_recordings;
  r public.call_recordings;
begin
  select * into job from public.processing_jobs where id = p_job and status = 'leased' and leased_by = p_worker for update;
  if not found then
    return false;
  end if;
  select * into cur from public.call_recordings where id = job.recording_row_id for update;
  r := jsonb_populate_record(cur, p_result);
  update public.call_recordings set
    applicant_row_id = coalesce(cur.applicant_row_id, r.applicant_row_id),
    applicant_code = coalesce(cur.applicant_code, r.applicant_code), matched_phone = r.matched_phone,
    transcript = r.transcript, summary = r.summary, analysis = r.analysis, overall_quality_score = r.overall_quality_score,
    duration_seconds = r.duration_seconds, operator_name = r.operator_name, detected_language = r.detected_language,
    detected_program = r.detected_program, sentiment = r.sentiment, qa_score = r.qa_score, coaching_tip = r.coaching_tip,
    call_summary = r.call_summary, key_objections = r.key_objections, transcript_segments = r.transcript_segments,
    qa_breakdown = r.qa_breakdown, extracted_next_followup = r.extracted_next_followup,
    ai_original = coalesce(cur.ai_original, r.ai_original), processed_at = now(), processing_status = 'completed',
    pipeline_status = 'awaiting_review'
  where id = cur.id;
  update public.processing_jobs set status = 'done', lease_until = null, last_error = '', updated_at = now() where id = job.id;
  update public.processing_attempts set outcome = 'ok', finished_at = now(), details = p_details
  where job_id = job.id and attempt = job.attempts;
  return true;
end $$;

create or replace function public.fail_job(p_job uuid, p_worker text, p_error text, p_retryable boolean)
returns text language plpgsql security definer set search_path = public as $$
declare
  job public.processing_jobs;
  outcome text;
  infra boolean := p_retryable and coalesce(p_error like 'infrastructure:%', false);
begin
  select * into job from public.processing_jobs where id = p_job and status = 'leased' and leased_by = p_worker for update;
  if not found then
    return 'stale';
  end if;
  outcome := case when p_retryable and (infra or job.attempts < job.max_attempts) then 'queued' else 'dead' end;
  update public.processing_jobs set status = outcome, lease_until = null, last_error = left(p_error, 500), updated_at = now(),
    run_after = now() + make_interval(secs => least(3600, 30 * power(2, least(job.attempts, 12))) * (1 + random() * 0.25)),
    max_attempts = max_attempts + infra::int  -- an outage does not use up an attempt
  where id = job.id;
  update public.processing_attempts set outcome = 'error', error = left(p_error, 500), finished_at = now()
  where job_id = job.id and attempt = job.attempts;
  update public.call_recordings
  set pipeline_status = case when outcome = 'queued' then 'failed_retryable' else 'failed_terminal' end
  where id = job.recording_row_id;
  return outcome;
end $$;

create or replace function public.requeue_job(p_recording uuid)
returns boolean language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is not null and public.current_staff_role() is distinct from 'admin' then
    raise exception 'Only an administrator can retry a failed job' using errcode = '42501';
  end if;
  update public.processing_jobs set status = 'queued', attempts = 0, run_after = now(), updated_at = now()
  where recording_row_id = p_recording and status = 'dead';
  if not found then
    return false;
  end if;
  update public.call_recordings set pipeline_status = 'queued' where id = p_recording;
  return true;
end $$;

-- ---------------------------------------------------------------------------
-- Staff review: draft / approve / reject in one transaction
-- ---------------------------------------------------------------------------
create or replace function public.save_review(p_recording uuid, p_version integer, p_transcript text, p_fields jsonb, p_action text)
returns public.call_recordings language plpgsql security definer set search_path = public as $$
declare
  staff_role text := public.current_staff_role();
  rec public.call_recordings;
  saved public.call_recordings;
  person public.applicants;
  allowed text[] := array['applicant_name', 'phone_number', 'program', 'education_background', 'admission_status',
    'intent', 'questions', 'follow_up', 'callback_at', 'interaction_quality', 'summary'];
  changed text[] := '{}';
  k text;
  callback timestamptz;
  full_name text;
begin
  if staff_role is null or staff_role not in ('call_center', 'admissions', 'admin') then
    raise exception 'Not allowed to review recordings' using errcode = '42501';
  end if;
  if p_action not in ('draft', 'approve', 'reject') then
    raise exception 'Unknown review action';
  end if;
  if p_action <> 'draft' and staff_role = 'admissions' then
    raise exception 'Only Call Center or an administrator can approve or reject' using errcode = '42501';
  end if;
  if p_fields is null or jsonb_typeof(p_fields) <> 'object' or p_fields - allowed <> '{}'::jsonb then
    raise exception 'Unknown review field';
  end if;
  if length(coalesce(p_transcript, '')) > 200000 or length(p_fields::text) > 20000 then
    raise exception 'Review is too large';
  end if;

  select * into rec from public.call_recordings where id = p_recording for update;
  if not found then
    raise exception 'Recording not found';
  end if;
  if rec.review_version <> p_version then
    raise exception 'CONFLICT: another person saved this review first' using errcode = 'PT409';
  end if;
  if p_action <> 'draft' and rec.pipeline_status not in ('awaiting_review', 'completed') then
    raise exception 'This call is still being processed; approve or reject it when the result arrives';
  end if;
  if rec.review_status in ('approved', 'rejected') and staff_role <> 'admin' then
    raise exception 'This review is closed; only an administrator can reopen it' using errcode = '42501';
  end if;

  foreach k in array allowed loop
    if p_fields ? k and coalesce(p_fields ->> k, '') <> coalesce(rec.ai_original -> 'fields' ->> k, '') then
      changed := changed || k;
    end if;
  end loop;
  if coalesce(p_transcript, '') <> coalesce(rec.ai_original ->> 'transcript', '') then
    changed := changed || 'transcript'::text;
  end if;

  update public.call_recordings set
    human_transcript = p_transcript, final_fields = p_fields, edited_fields = changed,
    reviewed_by = auth.uid(), reviewed_at = now(), review_version = review_version + 1,
    review_status = case p_action when 'approve' then 'approved' when 'reject' then 'rejected' else 'edited' end
  where id = rec.id returning * into saved;

  insert into public.review_audit_log (recording_row_id, action, reviewer, edited_fields, before, after)
  values (rec.id, p_action, auth.uid(), changed,
    jsonb_build_object('transcript', rec.human_transcript, 'fields', rec.final_fields, 'status', rec.review_status),
    jsonb_build_object('transcript', p_transcript, 'fields', p_fields, 'status', saved.review_status));

  -- Any failure below (role trigger included) rolls the whole approval back.
  if p_action = 'approve' and rec.applicant_row_id is not null then
    select * into person from public.applicants where id = rec.applicant_row_id for update;
    if not found or person.archived then
      raise exception 'The linked applicant is archived or missing; relink the recording first';
    end if;
    callback := nullif(p_fields ->> 'callback_at', '')::timestamptz;
    full_name := nullif(trim(p_fields ->> 'applicant_name'), '');
    update public.applicants set
      name = coalesce(split_part(full_name, ' ', 1), name),
      last_name = coalesce(nullif(trim(substr(full_name, length(split_part(full_name, ' ', 1)) + 1)), ''), last_name),
      faculty_type = coalesce(nullif(p_fields ->> 'program', ''), faculty_type),
      callback_date = coalesce(callback, callback_date),
      where_study = coalesce(nullif(p_fields ->> 'education_background', ''), where_study),
      ai_summary = coalesce(nullif(p_fields ->> 'summary', ''), ai_summary),
      last_contact_at = greatest(last_contact_at, rec.recorded_at),
      workflow_events = jsonb_build_array(jsonb_build_object(
        'id', 'review-' || rec.id || '-' || saved.review_version, 'timestamp', now(), 'kind', 'ai_call',
        'team', staff_role, 'actor', (select coalesce(nullif(p.full_name, ''), p.email) from public.profiles p where p.user_id = auth.uid()),
        'action', 'Call review approved', 'note', left(coalesce(p_fields ->> 'summary', ''), 500))) || workflow_events
    where id = person.id;
  end if;
  return saved;
end $$;

-- ---------------------------------------------------------------------------
-- Access
-- ---------------------------------------------------------------------------
alter table public.processing_jobs enable row level security;
alter table public.processing_attempts enable row level security;
alter table public.review_audit_log enable row level security;
alter table public.telegram_ring_events enable row level security;

drop policy if exists "staff read jobs" on public.processing_jobs;
create policy "staff read jobs" on public.processing_jobs for select to authenticated using (public.is_active_staff());
drop policy if exists "staff read attempts" on public.processing_attempts;
create policy "staff read attempts" on public.processing_attempts for select to authenticated using (public.is_active_staff());
drop policy if exists "staff read audit" on public.review_audit_log;
create policy "staff read audit" on public.review_audit_log for select to authenticated using (public.is_active_staff());
drop policy if exists "call team read rings" on public.telegram_ring_events;
create policy "call team read rings" on public.telegram_ring_events for select to authenticated
  using (public.current_staff_role() in ('call_center', 'admin'));

revoke all on public.processing_jobs, public.processing_attempts, public.review_audit_log, public.telegram_ring_events
  from public, anon, authenticated;
grant select on public.processing_jobs, public.processing_attempts, public.review_audit_log, public.telegram_ring_events
  to authenticated;
grant all on public.processing_jobs, public.processing_attempts, public.review_audit_log, public.telegram_ring_events
  to service_role;
grant usage, select on all sequences in schema public to service_role;

revoke all on function public.register_recording(jsonb), public.claim_job(text, integer),
  public.complete_job(uuid, text, jsonb, jsonb), public.fail_job(uuid, text, text, boolean),
  public.requeue_job(uuid), public.save_review(uuid, integer, text, jsonb, text) from public, anon, authenticated;
grant execute on function public.register_recording(jsonb), public.claim_job(text, integer),
  public.complete_job(uuid, text, jsonb, jsonb), public.fail_job(uuid, text, text, boolean),
  public.requeue_job(uuid) to service_role;
grant execute on function public.save_review(uuid, integer, text, jsonb, text), public.requeue_job(uuid) to authenticated;

-- Counts and latency for monitoring; honours the caller's row security.
create or replace view public.pipeline_metrics with (security_invoker = true) as
select
  count(*) as recordings,
  count(*) filter (where pipeline_status in ('uploaded', 'queued')) as queued,
  count(*) filter (where pipeline_status in ('transcribing', 'extracting')) as processing,
  count(*) filter (where pipeline_status in ('failed_retryable', 'failed_terminal')) as failed,
  count(*) filter (where pipeline_status = 'awaiting_review' and review_status in ('unreviewed', 'edited')) as awaiting_review,
  count(*) filter (where review_status = 'approved') as approved,
  count(*) filter (where review_status = 'rejected') as rejected,
  avg(extract(epoch from processed_at - created_at)) filter (where recording_id is not null and ai_original is not null)
    as avg_processing_seconds,
  (select coalesce(sum(greatest(attempts - 1, 0)), 0) from public.processing_jobs) as retries
from public.call_recordings;
revoke all on public.pipeline_metrics from public, anon;
grant select on public.pipeline_metrics to authenticated, service_role;
