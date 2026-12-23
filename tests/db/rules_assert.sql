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

-- the owner's rules
insert into public.config_versions (doc, author) values ('{"routing":[
  {"on":"new","when":{"source":"School visit"},"set":{"workflow_owner":"admissions","priority":"High","operator_name":"Aziza","task":"Call the parents"}},
  {"enabled":false,"on":"new","when":{"source":"Telegram"},"set":{"priority":"Urgent"}},
  {"on":"stage","when":{"stage":"Docs Submitted"},"set":{"priority":"Urgent","task":"Check documents"}}]}', '00000000-0000-0000-0000-00000000000f');

-- a rule may send a new Call Center lead to Admissions; Call Center itself may not
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
insert into public.applicants (applicant_id, name, normalized_phone, know_us) values ('R1', 'A', '998900000101', 'school visit'), ('R2', 'B', '998900000102', 'Telegram');
select pg_temp.ok((select workflow_owner = 'admissions' and admission_status = 'In review' and priority = 'High' and operator_name = 'Aziza'
  and workflow_tasks -> 0 ->> 'title' = 'Call the parents' and workflow_tasks -> 0 ->> 'to_team' = 'admissions' from public.applicants where applicant_id = 'R1'), 'new-lead rule');
select pg_temp.ok((select workflow_owner = 'call_center' and priority = 'Normal' from public.applicants where applicant_id = 'R2'), 'disabled rule does nothing');
update public.applicants set comment = 'x' where applicant_id = 'R2';
select pg_temp.ok((select workflow_tasks = '[]'::jsonb from public.applicants where applicant_id = 'R2'), 'no stage change, no rule');
update public.applicants set stage = 'Docs Submitted' where applicant_id = 'R2';
select pg_temp.ok((select priority = 'Urgent' and workflow_owner = 'call_center' and jsonb_array_length(workflow_tasks) = 1 from public.applicants where applicant_id = 'R2'), 'stage rule');
reset role;

-- admission-list leads: Call Center views only, until Admissions sends the lead back
set role service_role;
set test.uid = '';
insert into public.applicants (applicant_id, name, normalized_phone, know_us, workflow_owner, admission_status, custom_fields)
values ('L1', 'List', '998900000103', 'Website', 'admissions', 'In review', '{"admission_list_id":"L1"}');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.ok((select count(*) = 1 from public.applicants where applicant_id = 'L1'), 'call center can view');
select pg_temp.err($q$update public.applicants set comment = 'x' where applicant_id = 'L1'$q$, 'only view it');
set test.uid = '00000000-0000-0000-0000-00000000000a';
update public.applicants set custom_fields = '{"_sub":"a"}', workflow_owner = 'call_center',
  workflow_tasks = '[{"id":"t1","from_team":"admissions","to_team":"call_center","status":"open"}]' where applicant_id = 'L1';
select pg_temp.ok((select custom_fields = '{"_sub":"a","admission_list_id":"L1"}'::jsonb from public.applicants where applicant_id = 'L1'), 'mark cannot be dropped');
set test.uid = '00000000-0000-0000-0000-00000000000c';
update public.applicants set comment = 'called back' where applicant_id = 'L1';
select pg_temp.ok((select comment = 'called back' from public.applicants where applicant_id = 'L1'), 'returned lead is workable');

-- import log: must add up, admin reads, nobody in a browser writes
select pg_temp.ok((select count(*) = 0 from public.import_log), 'call center sees no log');
select pg_temp.err($q$insert into public.import_log (total, created, moved, existing, invalid) values (1, 1, 0, 0, 0)$q$, 'permission denied');
set role service_role;
insert into public.import_log (total, created, moved, existing, invalid) values (4, 1, 1, 1, 1);
select pg_temp.err($q$insert into public.import_log (total, created, moved, existing, invalid) values (5, 1, 1, 1, 1)$q$, 'adds_up');
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000f';
select pg_temp.ok((select count(*) = 1 from public.import_log), 'admin reads log');
-- an admin can take a final decision back; the recorded waiver still covers the open items
insert into public.applicants (applicant_id, name, normalized_phone, stage, contract, admission_status, workflow_owner, reply, stage_exceptions)
values ('B1', 'Back', '998900000105', 'Admitted', 'Signed', 'Admitted', 'completed', 'Confirmed', '[{"reason":"Documents follow by courier next week","missing":["passport","photo","english","academic"]}]');
update public.applicants set stage = 'Contract Sent', contract = 'Issued', admission_status = 'Contract issued', workflow_owner = 'admissions' where applicant_id = 'B1';
select pg_temp.ok((select stage = 'Contract Sent' from public.applicants where applicant_id = 'B1'), 'admin takes a decision back');
reset role;
set test.uid = '';

-- a broken config never blocks a save
insert into public.config_versions (doc, author) values ('{"routing":[{"on":"new","when":"x","set":5}]}', '00000000-0000-0000-0000-00000000000f'), ('{"routing":"bad"}', '00000000-0000-0000-0000-00000000000f');
insert into public.applicants (applicant_id, name, normalized_phone) values ('R3', 'C', '998900000104');
do $$ begin raise notice 'LEAD RULES ASSERTIONS PASSED'; end $$;
