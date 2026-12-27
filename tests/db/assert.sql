\set ON_ERROR_STOP on
insert into auth.users values ('00000000-0000-0000-0000-00000000000c', 'cc@t', '{}'), ('00000000-0000-0000-0000-00000000000a', 'adm@t', '{}'),
  ('00000000-0000-0000-0000-00000000000f', 'admin@t', '{}'), ('00000000-0000-0000-0000-0000000000ee', 'pending@t', '{}');
update public.profiles set is_active = true, role = 'call_center' where email = 'cc@t';
update public.profiles set is_active = true, role = 'admissions' where email = 'adm@t';
update public.profiles set is_active = true, role = 'admin' where email = 'admin@t';
insert into public.applicants (id, applicant_id, name, normalized_phone) values ('11111111-1111-1111-1111-111111111111', 'ID 1', 'Old', '998901234567');

create or replace function pg_temp.expect_error(q text, fragment text) returns void language plpgsql as $$
begin
  execute q;
  raise exception 'NO ERROR for: %', q;
exception when others then
  if sqlerrm like 'NO ERROR%' or sqlerrm not ilike '%' || fragment || '%' then
    raise exception 'unexpected for %: %', q, sqlerrm;
  end if;
end $$;
create or replace function pg_temp.ok(cond boolean, label text) returns void language plpgsql as $$
begin if cond is not true then raise exception 'FAILED: %', label; end if; end $$;
grant execute on function pg_temp.expect_error(text, text), pg_temp.ok(boolean, text) to authenticated, service_role;

-- queue: duplicate registration makes one job; lease, stale worker, retry, dead letter, requeue
set role service_role;
select public.register_recording('{"source_hash":"h1","recording_id":"22222222-2222-2222-2222-222222222222","audio_path":"a.wav","recorded_at":"2026-05-01T10:00:00Z","matched_phone":"998901234567"}');
select public.register_recording('{"source_hash":"h1","recording_id":"22222222-2222-2222-2222-222222222222","audio_path":"a.wav"}');
select pg_temp.ok((select count(*) from processing_jobs) = 1, 'one job per audio');
select pg_temp.ok((select count(*) from claim_job('w1')) = 1, 'claim');
select pg_temp.ok((select count(*) from claim_job('w2')) = 0, 'no double claim');
select pg_temp.ok(not complete_job((select id from processing_jobs), 'w2', '{}'), 'stale worker refused');
select pg_temp.ok(fail_job((select id from processing_jobs), 'w1', 'rate limit', true) = 'queued', 'retry');
select pg_temp.ok((select run_after > now() from processing_jobs), 'backoff scheduled');
update processing_jobs set run_after = now(), max_attempts = 2;
select pg_temp.ok((select count(*) from claim_job('w1')) = 1, 'claim before outage');
select pg_temp.ok(fail_job((select id from processing_jobs), 'w1', 'infrastructure: RTX PC off', true) = 'queued', 'outage keeps the job');
select pg_temp.ok((select max_attempts from processing_jobs) = 3, 'outage does not use up an attempt');
update processing_jobs set run_after = now();
select pg_temp.ok((select count(*) from claim_job('w1')) = 1, 'second claim');
select pg_temp.ok(fail_job((select id from processing_jobs), 'w1', 'still bad', true) = 'dead', 'dead letter');
select pg_temp.ok((select pipeline_status from call_recordings) = 'failed_terminal', 'terminal status');
select pg_temp.ok(requeue_job((select id from call_recordings)), 'requeue');
-- a crashed worker: expired lease is taken over
select pg_temp.ok((select count(*) from claim_job('w1', -1)) = 1, 'lease');
select pg_temp.ok((select count(*) from claim_job('w3')) = 1, 'takeover of expired lease');
select pg_temp.ok(complete_job((select id from processing_jobs), 'w3', jsonb_build_object('transcript', 'ai text', 'summary', 's',
  'applicant_row_id', '11111111-1111-1111-1111-111111111111', 'analysis', '{"a":1}'::jsonb,
  'ai_original', '{"transcript":"ai text","fields":{"program":"Pharmacy","summary":"s"}}'::jsonb)), 'complete');
select pg_temp.ok((select pipeline_status from call_recordings) = 'awaiting_review', 'awaiting review');
select pg_temp.expect_error($q$update call_recordings set ai_original = '{}'::jsonb$q$, 'immutable');
reset role;
select pg_temp.expect_error($q$update public.call_recordings set ai_original = null$q$, 'immutable');

-- a manual link survives completion, and an unfinished call cannot be approved
set role service_role;
select public.register_recording('{"source_hash":"h2","recording_id":"33333333-3333-3333-3333-333333333333","audio_path":"b.wav"}');
update call_recordings set applicant_row_id = '11111111-1111-1111-1111-111111111111', applicant_code = 'ID 1' where source_hash = 'h2';
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.expect_error($q$select save_review(id, 0, '', '{}', 'approve') from call_recordings where source_hash = 'h2'$q$, 'still being processed');
set role service_role;
select pg_temp.ok((select count(*) from claim_job('w9')) = 1, 'claim h2');
select pg_temp.ok(complete_job((select id from processing_jobs where status = 'leased'), 'w9', '{"applicant_row_id":null,"applicant_code":null}'), 'complete h2');
select pg_temp.ok((select applicant_row_id is not null and applicant_code = 'ID 1' from call_recordings where source_hash = 'h2'), 'link kept');
reset role;

-- browser roles
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.expect_error($q$update call_recordings set transcript = 'x'$q$, 'review workflow');
select pg_temp.expect_error($q$update call_recordings set review_status = 'approved'$q$, 'review workflow');
select pg_temp.expect_error($q$select claim_job('hacker')$q$, 'permission denied');
select pg_temp.expect_error($q$select register_recording('{}')$q$, 'permission denied');
select pg_temp.expect_error($q$insert into review_audit_log (recording_row_id, action, reviewer) values (gen_random_uuid(), 'x', gen_random_uuid())$q$, 'permission denied');
insert into call_recordings (source_hash, analysis, review_status, reviewed_by) values ('imported', '{"x":1}', 'approved', auth.uid());
select pg_temp.ok((select review_status = 'unreviewed' and reviewed_by is null and ai_original is not null from call_recordings where source_hash = 'imported'), 'forged review metadata ignored');

set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.expect_error($q$select save_review(gen_random_uuid(), 0, '', '{}', 'draft')$q$, 'not allowed');

set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.expect_error($q$insert into call_recordings (source_hash) values ('adm')$q$, 'row-level security');
select pg_temp.expect_error($q$select save_review(id, 0, 'ai text', '{}', 'approve') from call_recordings where source_hash = 'h1'$q$, 'Only Call Center');

set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.expect_error($q$select save_review(id, 0, 't', '{"stage":"Admitted"}', 'draft') from call_recordings where source_hash = 'h1'$q$, 'Unknown review field');
select save_review(id, 0, 'human text', '{"program":"Pharmacy","summary":"s","applicant_name":"Ali Valiyev"}', 'draft') from call_recordings where source_hash = 'h1';
select pg_temp.ok((select edited_fields = array['applicant_name', 'transcript'] and reviewed_by = auth.uid() and review_status = 'edited' from call_recordings where source_hash = 'h1'), 'server-computed edits');
select pg_temp.expect_error($q$select save_review(id, 0, 't', '{}', 'draft') from call_recordings where source_hash = 'h1'$q$, 'CONFLICT');
-- applicant sync failure rolls the approval back
select pg_temp.expect_error($q$select save_review(id, 1, 't', '{"callback_at":"not a date"}', 'approve') from call_recordings where source_hash = 'h1'$q$, 'invalid input');
select pg_temp.ok((select review_status = 'edited' and review_version = 1 from call_recordings where source_hash = 'h1'), 'rolled back');
select save_review(id, 1, 'human text', '{"program":"Pharmacy","summary":"s","applicant_name":"Ali Valiyev","education_background":"School 5","callback_at":"2027-01-01T10:00:00Z"}', 'approve') from call_recordings where source_hash = 'h1';
select pg_temp.ok((select name = 'Ali' and last_name = 'Valiyev' and faculty_type = 'Pharmacy' and where_study = 'School 5' and callback_date is not null and jsonb_array_length(workflow_events) = 1 from applicants), 'applicant synced');
select pg_temp.expect_error($q$select save_review(id, 2, 't', '{}', 'draft') from call_recordings where source_hash = 'h1'$q$, 'closed');
select pg_temp.ok((select count(*) from review_audit_log) = 2, 'two audit rows');
select pg_temp.ok((select approved = 1 from pipeline_metrics), 'metrics');
reset role;
select pg_temp.expect_error($q$delete from public.review_audit_log$q$, 'append-only');
set role anon;
select pg_temp.expect_error($q$select * from public.call_recordings$q$, 'permission denied');
reset role;
-- Instagram inbox: staff see only open hand-offs of their queue, and may only link an applicant
reset role;
insert into ig_conversations (igsid, queue, handoff_status) values ('g1', 'call_center', 'staff_requested'), ('g2', 'admissions', 'staff_requested'), ('g3', 'call_center', 'ai_active');
insert into ig_messages (igsid, source_id, sender, body) values ('g1', 1, 'student', 'a'), ('g2', 1, 'student', 'b'), ('g3', 1, 'student', 'c');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.ok((select array_agg(igsid) = '{g1}' from ig_conversations), 'call center queue only');
select pg_temp.ok((select array_agg(igsid) = '{g1}' from ig_messages), 'call center messages only');
update ig_conversations set applicant_row_id = '11111111-1111-1111-1111-111111111111' where igsid = 'g1';
select pg_temp.expect_error($q$update ig_conversations set handoff_status = 'closed' where igsid = 'g1'$q$, 'permission denied');
select pg_temp.expect_error($q$insert into ig_messages (igsid, source_id, sender, body) values ('g1', 2, 'staff', 'x')$q$, 'permission denied');
set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.ok((select array_agg(igsid) = '{g2}' from ig_conversations), 'admissions queue only');
set test.uid = '00000000-0000-0000-0000-00000000000f';
select pg_temp.ok((select count(*) = 2 from ig_conversations), 'admin sees open hand-offs only');
set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.ok((select count(*) = 0 from ig_messages), 'pending account sees nothing');
set role anon;
select pg_temp.expect_error($q$select * from ig_conversations$q$, 'permission denied');
reset role;
-- Admin config: any active staff read, only admin appends, nobody edits or deletes history
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000f';
insert into config_versions (doc, note) values ('{"v":1}', 'first');
select pg_temp.expect_error($q$insert into config_versions (doc, author) values ('{}', '00000000-0000-0000-0000-00000000000c')$q$, 'row-level security');
select pg_temp.expect_error($q$update config_versions set note = 'x'$q$, 'permission denied');
select pg_temp.expect_error($q$delete from config_versions$q$, 'permission denied');
select pg_temp.ok((select author = auth.uid() from config_versions where note = 'first'), 'author recorded');
reset role;
select pg_temp.expect_error($q$update config_versions set note = 'x'$q$, 'append-only');
select pg_temp.expect_error($q$delete from config_versions$q$, 'append-only');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.expect_error($q$insert into config_versions (doc) values ('{}')$q$, 'row-level security');
select pg_temp.ok((select count(*) = 1 from config_versions), 'call center reads config');
set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.expect_error($q$insert into config_versions (doc) values ('{}')$q$, 'row-level security');
set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.ok((select count(*) = 0 from config_versions), 'pending account sees no config');
set role anon;
select pg_temp.expect_error($q$select * from config_versions$q$, 'permission denied');
reset role;
-- custom values: staff write, only admin deletes
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
insert into custom_values (entity, record_id, data) values ('call', 'r1', '{"a":1}');
update custom_values set data = '{"a":2}' where record_id = 'r1';
select pg_temp.ok((select data = '{"a":2}' and updated_by = auth.uid() from custom_values where record_id = 'r1'), 'staff edit custom value');
select pg_temp.expect_error($q$insert into custom_values (entity, record_id) values ('applicant', 'x')$q$, 'check constraint');
delete from custom_values where record_id = 'r1';
select pg_temp.ok((select count(*) = 1 from custom_values), 'call center cannot delete');
set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.expect_error($q$insert into custom_values (entity, record_id) values ('chat', 'x')$q$, 'row-level security');
set test.uid = '00000000-0000-0000-0000-00000000000f';
delete from custom_values where record_id = 'r1';
select pg_temp.ok((select count(*) = 0 from custom_values), 'admin deletes custom value');
-- custom_fields on applicants: Admissions may write it (whitelist), anon never
set test.uid = '00000000-0000-0000-0000-00000000000a';
update applicants set custom_fields = '{"k":"v"}' where id = '11111111-1111-1111-1111-111111111111';
select pg_temp.ok((select custom_fields = '{"k":"v"}' from applicants), 'admissions writes custom_fields');
-- a source change needs its history entry; document gates need a written, append-only reason
reset role;
set test.uid = '00000000-0000-0000-0000-00000000000f';
insert into applicants (id, applicant_id, name, know_us) values ('22222222-2222-2222-2222-222222222222', 'W-1', 'W', 'Instagram');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
update applicants set know_us = 'Website' where applicant_id = 'W-1';
select pg_temp.ok((select know_us = 'Website' and custom_fields #>> '{source_changes,0,from}' = 'Instagram' and custom_fields #>> '{source_changes,0,reason}' = '' from applicants where applicant_id = 'W-1'), 'call center may change the source; the database writes the history');
update applicants set know_us = 'Instagram' where applicant_id = 'W-1';
select pg_temp.expect_error($q$update applicants set stage_exceptions = '[{}]' where applicant_id = 'W-1'$q$, 'Call Center cannot');
set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.expect_error($q$update applicants set stage = 'Contract Sent', reply = 'Confirmed' where applicant_id = 'W-1'$q$, 'written reason');
select pg_temp.expect_error($q$update applicants set stage = 'Contract Sent', stage_exceptions = '[{"to_stage":"Contract Sent","reason":"too short","missing":["passport","photo","english","academic","reply"]}]' where applicant_id = 'W-1'$q$, 'written reason');
select pg_temp.expect_error($q$update applicants set stage = 'Contract Sent', stage_exceptions = '[{"to_stage":"Contract Sent","reason":"Documents arrive next week by post","missing":["passport"]}]' where applicant_id = 'W-1'$q$, 'written reason');
select pg_temp.expect_error($q$update applicants set stage = 'Contract Sent', reply = 'Declined' where applicant_id = 'W-1'$q$, 'declined');
update applicants set stage = 'Contract Sent', stage_exceptions = '[{"to_stage":"Contract Sent","reason":"Documents arrive next week by post","missing":["passport","photo","english","academic","reply"]}]' where applicant_id = 'W-1';
select pg_temp.ok((select stage = 'Contract Sent' from applicants where applicant_id = 'W-1'), 'contract with waiver');
select pg_temp.expect_error($q$update applicants set stage_exceptions = '[]' where applicant_id = 'W-1'$q$, 'cannot be changed');
-- one waiver covers the later stage while nothing new goes missing
update applicants set stage = 'Admitted', contract = 'Signed' where applicant_id = 'W-1';
select pg_temp.ok((select stage = 'Admitted' and jsonb_array_length(stage_exceptions) = 1 from applicants where applicant_id = 'W-1'), 'one waiver covers Admitted');
-- the server stamps who and when, whatever the browser sent
select pg_temp.ok((select stage_exceptions -> 0 ->> 'by' = 'adm@t' and stage_exceptions -> 0 ->> 'by_id' = '00000000-0000-0000-0000-00000000000a' and (stage_exceptions -> 0 ->> 'at')::timestamptz > now() - interval '1 minute' from applicants where applicant_id = 'W-1'), 'waiver stamped by the server');
-- a document that goes missing later needs its own waiver
reset role;
set test.uid = '00000000-0000-0000-0000-00000000000f';
insert into applicants (id, applicant_id, name, know_us, stage, workflow_owner) values ('33333333-3333-3333-3333-333333333333', 'W-2', 'W2', 'Website', 'Docs Submitted', 'admissions');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000a';
update applicants set stage = 'Contract Sent', reply = 'Confirmed', admission_checklist = '{"passport":"verified","photo":"verified","english":"verified","academic":"pending"}',
  stage_exceptions = '[{"to_stage":"Contract Sent","reason":"Academic transcript promised by the school","missing":["academic"],"by":"fake","at":"2001-01-01"}]' where applicant_id = 'W-2';
select pg_temp.ok((select stage_exceptions -> 0 ->> 'by' = 'adm@t' and (stage_exceptions -> 0 ->> 'at')::timestamptz > now() - interval '1 minute' from applicants where applicant_id = 'W-2'), 'fake by/at replaced');
update applicants set admission_checklist = '{"passport":"pending","photo":"verified","english":"verified","academic":"pending"}' where applicant_id = 'W-2';
select pg_temp.expect_error($q$update applicants set stage = 'Admitted', contract = 'Signed' where applicant_id = 'W-2'$q$, 'written reason');
update applicants set stage = 'Admitted', contract = 'Signed', stage_exceptions = stage_exceptions || '[{"to_stage":"Admitted","reason":"Passport copy to follow after the visa visit","missing":["passport","academic"]}]'::jsonb where applicant_id = 'W-2';
select pg_temp.ok((select stage = 'Admitted' and jsonb_array_length(stage_exceptions) = 2 from applicants where applicant_id = 'W-2'), 'new missing document needs its own waiver');
-- admin is bound by the same gates and cannot erase waivers
reset role;
set test.uid = '00000000-0000-0000-0000-00000000000f';
insert into applicants (id, applicant_id, name, know_us, stage, workflow_owner) values ('44444444-4444-4444-4444-444444444444', 'W-3', 'W3', 'Website', 'Docs Submitted', 'admissions');
set role authenticated;
select pg_temp.expect_error($q$update applicants set stage = 'Contract Sent' where applicant_id = 'W-3'$q$, 'written reason');
update applicants set stage = 'Contract Sent', stage_exceptions = '[{"to_stage":"Contract Sent","reason":"Owner approved: documents arrive Monday","missing":["passport","photo","english","academic","reply"]}]' where applicant_id = 'W-3';
select pg_temp.ok((select stage_exceptions -> 0 ->> 'by' = 'admin@t' from applicants where applicant_id = 'W-3'), 'admin waiver stamped');
select pg_temp.expect_error($q$update applicants set stage = 'Admitted' where applicant_id = 'W-3'$q$, 'Signed');
select pg_temp.expect_error($q$update applicants set stage_exceptions = '[]' where applicant_id = 'W-3'$q$, 'cannot be changed');
select pg_temp.expect_error($q$update applicants set stage_exceptions = '[{"x":1}]' where applicant_id = 'W-3'$q$, 'cannot be changed');
update applicants set name = 'W3 renamed', know_us = 'Instagram' where applicant_id = 'W-3';
select pg_temp.ok((select name = 'W3 renamed' and know_us = 'Instagram' from applicants where applicant_id = 'W-3'), 'admin still edits other fields and corrects the source');
reset role;
\echo ALL DATABASE ASSERTIONS PASSED
