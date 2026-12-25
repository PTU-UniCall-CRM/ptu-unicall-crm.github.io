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

-- Call Center records a visit; Admissions can read it but not write it; only an admin deletes
set role authenticated;
set test.uid = '00000000-0000-0000-0000-00000000000c';
insert into public.school_visits (visit_date, school, visitors, forms_filled) values ('2026-12-11', 'School 6', 120, 61);
select pg_temp.ok((select count(*) = 1 from public.school_visits), 'call center reads its visit');
select pg_temp.err($q$insert into public.school_visits (visit_date, school, visitors, forms_filled) values ('2026-12-12', 'X', 10, 11)$q$, 'check');
select pg_temp.err($q$insert into public.school_visits (visit_date, school, visitors) values ('2026-12-12', '   ', 10)$q$, 'check');
update public.school_visits set visitors = 130 where school = 'School 6';
select pg_temp.ok((select visitors = 130 from public.school_visits), 'call center edits');
delete from public.school_visits where school = 'School 6';
select pg_temp.ok((select count(*) = 1 from public.school_visits), 'call center cannot delete (row stays)');
set test.uid = '00000000-0000-0000-0000-00000000000a';
select pg_temp.ok((select count(*) = 1 from public.school_visits), 'admissions reads');
select pg_temp.err($q$insert into public.school_visits (visit_date, school, visitors) values ('2026-12-12', 'Y', 5)$q$, 'row-level security');
update public.school_visits set visitors = 1;
select pg_temp.ok((select visitors = 130 from public.school_visits), 'admissions cannot edit (row unchanged)');
set test.uid = '00000000-0000-0000-0000-0000000000ee';
select pg_temp.ok((select count(*) = 0 from public.school_visits), 'a pending account sees nothing');
set test.uid = '00000000-0000-0000-0000-00000000000f';
delete from public.school_visits;
select pg_temp.ok((select count(*) = 0 from public.school_visits), 'admin deletes');
reset role;
do $$ begin raise notice 'SCHOOL VISITS ASSERTIONS PASSED'; end $$;
