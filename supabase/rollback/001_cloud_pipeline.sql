-- Rolls back 001. Drops review history and queue state: export those tables first.
drop view if exists public.pipeline_metrics;
drop function if exists public.save_review(uuid, integer, text, jsonb, text), public.requeue_job(uuid),
  public.fail_job(uuid, text, text, boolean), public.complete_job(uuid, text, jsonb, jsonb),
  public.claim_job(text, integer), public.register_recording(jsonb);
drop trigger if exists trg_unicall_guard_recording on public.call_recordings;
drop function if exists public.unicall_guard_recording();
drop function if exists public.unicall_ai_fields(public.call_recordings);
drop table if exists public.telegram_ring_events, public.review_audit_log, public.processing_attempts, public.processing_jobs;
drop function if exists public.unicall_append_only();
alter table public.call_recordings
  drop column if exists recording_id, drop column if exists call_type, drop column if exists capture_source,
  drop column if exists audio_mime, drop column if exists telegram, drop column if exists pipeline_status,
  drop column if exists review_status, drop column if exists ai_original, drop column if exists human_transcript,
  drop column if exists final_fields, drop column if exists edited_fields, drop column if exists reviewed_by,
  drop column if exists reviewed_at, drop column if exists review_version;
