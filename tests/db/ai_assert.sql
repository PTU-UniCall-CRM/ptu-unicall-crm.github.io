-- Copilot queue: staff ask, only the worker answers, only the asker reads, nothing is kept.
create or replace function pg_temp.ok(c boolean, what text) returns void language plpgsql as $$ begin if c is not true then raise exception 'FAILED: %', what; end if; end $$;
create or replace function pg_temp.denied(q text, what text) returns void language plpgsql as $$
begin
  begin execute q; exception when others then return; end;
  raise exception 'NOT REFUSED: %', what;
end $$;
create temp table t_ai (id uuid);
grant all on t_ai to public;
set role authenticated;
set test.uid = '00000000-0000-0000-0000-0000000000ff';
select pg_temp.denied($q$select public.ask_ai('hi')$q$, 'a stranger asks');
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.denied($q$select public.ask_ai('')$q$, 'empty question');
insert into t_ai select public.ask_ai('hi');
select pg_temp.denied('select * from public.ai_requests', 'staff read the table');
select pg_temp.denied('select * from public.claim_ai_request()', 'staff act as the worker');
select pg_temp.ok((select public.ai_answer(id) ->> 'status' = 'waiting' from t_ai), 'waiting');
set role service_role;
select pg_temp.ok((select prompt = 'hi' from public.claim_ai_request()), 'worker gets the question');
select pg_temp.ok((select count(*) = 0 from public.claim_ai_request()), 'only once');
select public.finish_ai_request(id, true, 'hello') from t_ai;
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.ok((select public.ai_answer(id) ->> 'status' = 'gone' from t_ai), 'a colleague cannot read it');
set test.uid = '00000000-0000-0000-0000-00000000000c';
select pg_temp.ok((select public.ai_answer(id) = '{"status":"done","reply":"hello"}' from t_ai), 'the asker reads it');
select pg_temp.ok((select public.ai_answer(id) ->> 'status' = 'gone' from t_ai), 'and it is deleted');
select public.ask_ai('q') from generate_series(1, 5);
select pg_temp.denied($q$select public.ask_ai('q')$q$, 'a sixth question at once');
reset role;
update public.ai_requests set created_at = now() - interval '3 minutes', status = 'working';
set role authenticated;
select public.ask_ai('back online');
select public.merge_custom_values('call', 'audit-test', '{"hidden":"keep"}');
select pg_temp.ok(public.merge_custom_values('call','audit-test','{"visible":1}') = '{"hidden":"keep","visible":1}'::jsonb, 'custom field merge');
reset role;
truncate public.ai_requests;
do $$ begin raise warning 'AI QUEUE ASSERTIONS PASSED'; end $$;
