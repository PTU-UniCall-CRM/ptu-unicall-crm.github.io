-- 009: any active staff account may send its own call recordings (recorder.py on an operator's PC, no service-role key there).
-- Additive; safe to run again. Run after 001_cloud_pipeline.sql; does not depend on 008. Rollback: supabase/rollback/009_staff_recordings.sql
-- Insert only, into the person's own folder: nobody can replace or delete audio, their own included.
drop policy if exists "staff upload own call audio" on storage.objects;
create policy "staff upload own call audio" on storage.objects for insert to authenticated
  with check (bucket_id = 'call-audio' and public.is_active_staff() and name like 'staff/' || auth.uid()::text || '/%');

-- The caller's identity comes from the session, never from the PC. register_recording() itself stays service-role only.
create or replace function public.register_my_recording(p jsonb)
returns uuid language plpgsql security definer set search_path = public as $$
declare
  known uuid;
  who text;
begin
  if not public.is_active_staff() then
    raise exception 'Staff sign-in required' using errcode = '42501';
  end if;
  if coalesce(p ->> 'source_hash', '') !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid recording' using errcode = '22023';
  end if;
  if coalesce(p ->> 'audio_path', '') not like 'staff/' || auth.uid()::text || '/%'
     or not exists (select 1 from storage.objects where bucket_id = 'call-audio' and name = p ->> 'audio_path') then
    raise exception 'The audio is not in your own folder' using errcode = '42501';
  end if;
  select id into known from public.call_recordings where source_hash = p ->> 'source_hash';
  if known is not null then
    return known; -- already registered: never changed from an operator's PC
  end if;
  select coalesce(nullif(btrim(full_name), ''), email) into who from public.profiles where user_id = auth.uid();
  return public.register_recording(p || jsonb_build_object('operator_name', who, 'audio_bucket', 'call-audio', 'telegram', null));
end $$;
revoke all on function public.register_my_recording(jsonb) from public, anon;
grant execute on function public.register_my_recording(jsonb) to authenticated;
