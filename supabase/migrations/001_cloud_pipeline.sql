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
