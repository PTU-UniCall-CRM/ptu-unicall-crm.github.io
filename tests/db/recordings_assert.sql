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
create or replace function pg_temp.rec(hash text, path text) returns jsonb language sql as $$
  select jsonb_build_object('source_hash', repeat(hash, 64), 'recording_id', gen_random_uuid(), 'audio_path', path, 'recorded_at', now(),
    'operator_name', 'Somebody Else', 'audio_bucket', 'other', 'matched_phone', '998901112233') $$;
grant execute on function pg_temp.ok(boolean, text), pg_temp.err(text, text), pg_temp.rec(text, text) to authenticated;

set role authenticated;
-- every active role may send, not only Call Center
set test.uid = '00000000-0000-0000-0000-00000000000a';
insert into storage.objects (bucket_id, name) values ('call-audio', 'staff/00000000-0000-0000-0000-00000000000a/a.mp3');
select public.register_my_recording(pg_temp.rec('a', 'staff/00000000-0000-0000-0000-00000000000a/a.mp3'));
select pg_temp.ok((select operator_name not in ('', 'Somebody Else') and audio_bucket = 'call-audio' and pipeline_status = 'queued'
  from public.call_recordings where source_hash = repeat('a', 64)), 'queued under the real account name');
select pg_temp.ok((select count(*) = 1 from public.processing_jobs j join public.call_recordings r on r.id = j.recording_row_id
  where r.source_hash = repeat('a', 64)), 'one analysis job');

set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.err($q$insert into storage.objects (bucket_id, name) values ('call-audio', 'staff/00000000-0000-0000-0000-00000000000a/b.mp3')$q$, 'row-level security');
select pg_temp.err($q$insert into storage.objects (bucket_id, name) values ('call-audio', '2026/12/b.mp3')$q$, 'row-level security');
select pg_temp.err($q$insert into storage.objects (bucket_id, name) values ('other', 'staff/00000000-0000-0000-0000-00000000000c/b.mp3')$q$, 'row-level security');
select pg_temp.err($q$select public.register_my_recording(pg_temp.rec('b', 'staff/00000000-0000-0000-0000-00000000000a/a.mp3'))$q$, 'own folder');
select pg_temp.err($q$select public.register_my_recording(pg_temp.rec('b', 'staff/00000000-0000-0000-0000-00000000000c/missing.mp3'))$q$, 'own folder');
select pg_temp.err($q$select public.register_my_recording('{}')$q$, 'invalid recording');
select pg_temp.err($q$select public.register_recording('{}')$q$, 'permission denied');
insert into storage.objects (bucket_id, name) values ('call-audio', 'staff/00000000-0000-0000-0000-00000000000c/c.mp3');
select public.register_my_recording(pg_temp.rec('a', 'staff/00000000-0000-0000-0000-00000000000c/c.mp3'));
select pg_temp.ok((select audio_path like '%0a/a.mp3' from public.call_recordings where source_hash = repeat('a', 64)), 'a known recording is not changed');
update storage.objects set name = 'x';
delete from storage.objects;
select pg_temp.ok((select count(*) = 2 from storage.objects where name like 'staff/%'), 'audio cannot be replaced or deleted');

set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.err($q$insert into storage.objects (bucket_id, name) values ('call-audio', 'staff/00000000-0000-0000-0000-0000000000ee/p.mp3')$q$, 'row-level security');
select pg_temp.err($q$select public.register_my_recording(pg_temp.rec('e', 'staff/00000000-0000-0000-0000-0000000000ee/p.mp3'))$q$, 'staff sign-in');
set role anon;
select pg_temp.err($q$select public.register_my_recording('{}')$q$, 'permission denied');
reset role;
delete from public.call_recordings where source_hash = repeat('a', 64);
delete from storage.objects;
do $$ begin raise notice 'STAFF RECORDINGS ASSERTIONS PASSED'; end $$;
