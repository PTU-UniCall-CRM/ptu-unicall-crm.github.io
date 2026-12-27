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
grant execute on function pg_temp.ok(boolean, text), pg_temp.err(text, text) to authenticated, service_role;

-- a plain lead owned by Call Center, and an admission-list lead owned by Admissions
insert into public.applicants (id, applicant_id, name, know_us, workflow_owner) values ('aaaaaaaa-0000-0000-0000-000000000001', 'S-1', 'Plain', 'Website', 'call_center');
insert into public.applicants (id, applicant_id, name, know_us, workflow_owner, stage, custom_fields) values ('aaaaaaaa-0000-0000-0000-000000000002', 'S-2', 'Listed', 'Admission list', 'admissions', 'Docs Submitted', '{"admission_list_id":"S-2"}');
set role authenticated;

-- Call Center changes a plain lead: allowed with history; the server writes who and when
set test.uid = '00000000-0000-0000-0000-00000000000c';
update public.applicants set know_us = 'Telegram', custom_fields = custom_fields || '{"source_changes":[{"from":"Website","to":"Telegram","reason":"  Caller said she saw the channel  ","by":"forged","at":"2000-01-01"}]}' where applicant_id = 'S-1';
select pg_temp.ok((select know_us = 'Telegram' and custom_fields #>> '{source_changes,0,reason}' = 'Caller said she saw the channel' and custom_fields #>> '{source_changes,0,by}' <> 'forged' and (custom_fields #>> '{source_changes,0,at}')::timestamptz > '2020-01-01' and custom_fields ->> 'verified_source' = 'Telegram' from public.applicants where applicant_id = 'S-1'), 'change recorded and stamped');
-- history cannot be rewritten or dropped
update public.applicants set custom_fields = custom_fields - 'source_changes' where applicant_id = 'S-1';
select pg_temp.ok((select jsonb_array_length(custom_fields -> 'source_changes') = 1 from public.applicants where applicant_id = 'S-1'), 'history survives a drop');
-- a forged entry that rewrites the older history is replaced, the old entry stays
update public.applicants set know_us = 'Instagram', custom_fields = custom_fields || '{"source_changes":[{"from":"x","to":"Instagram","reason":"rewrite"}]}' where applicant_id = 'S-1';
select pg_temp.ok((select jsonb_array_length(custom_fields -> 'source_changes') = 2 and custom_fields #>> '{source_changes,0,to}' = 'Telegram' and custom_fields #>> '{source_changes,1,from}' = 'Telegram' from public.applicants where applicant_id = 'S-1'), 'history kept, entry rebuilt');
update public.applicants set know_us = 'Telegram' where applicant_id = 'S-1';
update public.applicants set know_us = 'Instagram' where applicant_id = 'S-1';
select pg_temp.ok((select jsonb_array_length(custom_fields -> 'source_changes') = 4 from public.applicants where applicant_id = 'S-1'), 'every change appended');
select pg_temp.err($q$update public.applicants set know_us = '  ' where applicant_id = 'S-1'$q$, 'cannot be empty');

-- Call Center on an admission-list lead: only the source, nothing else
select pg_temp.err($q$update public.applicants set name = 'Hacked' where applicant_id = 'S-2'$q$, 'view');
select pg_temp.err($q$update public.applicants set know_us = 'Website', name = 'Hacked', custom_fields = custom_fields || '{"source_changes":[{"from":"Admission list","to":"Website"}]}' where applicant_id = 'S-2'$q$, 'view');
select pg_temp.err($q$update public.applicants set know_us = 'Website', custom_fields = custom_fields || '{"source_changes":[{"from":"Admission list","to":"Website"}],"_lost":"fee"}' where applicant_id = 'S-2'$q$, 'view');
update public.applicants set know_us = 'Website', custom_fields = custom_fields || '{"source_changes":[{"from":"Admission list","to":"Website","reason":"Told us at the fair"}]}' where applicant_id = 'S-2';
select pg_temp.ok((select know_us = 'Website' and custom_fields ->> 'admission_list_id' = 'S-2' and name = 'Listed' from public.applicants where applicant_id = 'S-2'), 'source changed on list lead, rest intact');
select pg_temp.err($q$update public.applicants set stage = 'Admitted' where applicant_id = 'S-2'$q$, 'view');

-- Admissions and admin can change it too
set test.uid = '00000000-0000-0000-0000-00000000000a';
update public.applicants set know_us = 'Campus visit', custom_fields = custom_fields || (jsonb_build_object('source_changes', (custom_fields -> 'source_changes') || '[{"from":"Website","to":"Campus visit","reason":"x"}]'::jsonb)) where applicant_id = 'S-2';
select pg_temp.ok((select know_us = 'Campus visit' and jsonb_array_length(custom_fields -> 'source_changes') = 2 from public.applicants where applicant_id = 'S-2'), 'admissions changes source');
set test.uid = '00000000-0000-0000-0000-00000000000f';
update public.applicants set know_us = 'Phone call', custom_fields = custom_fields || (jsonb_build_object('source_changes', (custom_fields -> 'source_changes') || '[{"from":"Instagram","to":"Phone call"}]'::jsonb)) where applicant_id = 'S-1';
select pg_temp.ok((select know_us = 'Phone call' and jsonb_array_length(custom_fields -> 'source_changes') = 5 from public.applicants where applicant_id = 'S-1'), 'admin changes source');
reset role;
-- service-role style jobs (no signed-in user) are untouched
update public.applicants set know_us = 'Admission list' where applicant_id = 'S-2';
do $$ begin raise notice 'SOURCE CHANGE ASSERTIONS PASSED'; end $$;
