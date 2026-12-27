-- Operators' PCs can no longer send recordings. Recordings already sent stay.
drop policy if exists "staff upload own call audio" on storage.objects;
drop function if exists public.register_my_recording(jsonb);
