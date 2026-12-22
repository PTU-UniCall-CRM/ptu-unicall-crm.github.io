-- 005: Call Center view-only on admission-list leads, import log, owner-defined lead rules. Additive; safe to run again.
-- Run after supabase_setup.sql and 003. Rollback: supabase/rollback/005_lead_rules.sql

-- 1. A lead found in the main admission list carries custom_fields.admission_list_id (set by sharepoint_sync.py).
update public.applicants a
set custom_fields = coalesce(a.custom_fields, '{}'::jsonb) || jsonb_build_object('admission_list_id', a.applicant_id)
where not (coalesce(a.custom_fields, '{}'::jsonb) ? 'admission_list_id')
  and exists (select 1 from jsonb_array_elements(coalesce(a.workflow_events, '[]'::jsonb)) e where e ->> 'id' like 'xl-%');

create or replace function public.unicall_list_lead_guard()
returns trigger language plpgsql set search_path = public as $$
begin
  if old.custom_fields ? 'admission_list_id' and public.current_staff_role() is not null then
    if public.current_staff_role() = 'call_center' and old.workflow_owner <> 'call_center' then
      raise exception 'This applicant came from the admission list and belongs to Admissions. Call Center can only view it.';
    end if;
    -- No signed-in user can drop or change the mark.
    new.custom_fields := coalesce(new.custom_fields, '{}'::jsonb) || jsonb_build_object('admission_list_id', old.custom_fields -> 'admission_list_id');
  end if;
  return new;
end $$;
drop trigger if exists trg_unicall_list_lead_guard on public.applicants;
create trigger trg_unicall_list_lead_guard before update on public.applicants
for each row execute function public.unicall_list_lead_guard();

-- 2. One row per sync run whose result changed. rows = created + moved + existing + invalid is checked by the database.
create table if not exists public.import_log (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  channel text not null default 'admission_sync',
  file_name text not null default '',
  total integer not null,
  created integer not null,
  moved integer not null,
  existing integer not null,
  invalid integer not null,
  problems jsonb not null default '[]'::jsonb,
  constraint import_log_adds_up check (total = created + moved + existing + invalid)
);
alter table public.import_log enable row level security;
revoke all on public.import_log from public, anon, authenticated;
grant select on public.import_log to authenticated;
grant all on public.import_log to service_role;
drop policy if exists "admin read import log" on public.import_log;
create policy "admin read import log" on public.import_log
  for select to authenticated using (public.current_staff_role() = 'admin');

-- 3. Owner rules (config_versions.doc.routing) for every writer: page, list sync, Lead Ads Worker, recording agent.
-- The first enabled match runs. It fills only defaults, never sets a stage, and never takes a lead away from Admissions.
-- Runs after trg_unicall_team_boundaries (triggers fire in name order), so a rule may route a new Call Center lead to Admissions.
create or replace function public.unicall_apply_rules()
returns trigger language plpgsql set search_path = public as $$
declare
  rule jsonb;
  event text := case when tg_op = 'INSERT' then 'new' else 'stage' end;
begin
  if tg_op = 'UPDATE' and new.stage is not distinct from old.stage then
    return new;
  end if;
  begin
    select r into rule
    from (select doc from public.config_versions order by id desc limit 1) c,
         jsonb_array_elements(case when jsonb_typeof(c.doc -> 'routing') = 'array' then c.doc -> 'routing' else '[]'::jsonb end) with ordinality x(r, i)
    where coalesce(r ->> 'enabled', 'true') <> 'false'
      and coalesce(r ->> 'on', 'new') = event
      and (coalesce(r #>> '{when,source}', '') = '' or lower(r #>> '{when,source}') = lower(btrim(new.know_us)))
      and (coalesce(r #>> '{when,programme}', '') = '' or r #>> '{when,programme}' = new.faculty_type)
      and (coalesce(r #>> '{when,priority}', '') = '' or r #>> '{when,priority}' = new.priority)
      and (event = 'new' or r #>> '{when,stage}' = new.stage)
    order by i limit 1;
    if rule is null then
      return new;
    end if;
    if coalesce(rule #>> '{set,priority}', '') in ('Low', 'Normal', 'High', 'Urgent') and (event = 'stage' or new.priority = 'Normal') then
      new.priority := rule #>> '{set,priority}';
    end if;
    if coalesce(rule #>> '{set,operator_name}', '') <> '' and coalesce(new.operator_name, '') = '' then
      new.operator_name := rule #>> '{set,operator_name}';
    end if;
    if rule #>> '{set,workflow_owner}' = 'admissions' and new.workflow_owner = 'call_center' and new.admission_status = 'Not started' then
      new.workflow_owner := 'admissions';
      new.admission_status := 'In review';
    end if;
    if coalesce(rule #>> '{set,task}', '') <> '' then
      new.workflow_tasks := jsonb_build_array(jsonb_build_object(
        'id', 'task-rule-' || gen_random_uuid(), 'title', rule #>> '{set,task}', 'message', '',
        -- same team on both sides: finishing a rule task must not count as an Admissions hand-back
        'from_team', case when new.workflow_owner = 'admissions' then 'admissions' else 'call_center' end,
        'to_team', case when new.workflow_owner = 'admissions' then 'admissions' else 'call_center' end,
        'priority', 'Normal', 'status', 'open', 'created_at', now(), 'created_by', 'Rule')) || coalesce(new.workflow_tasks, '[]'::jsonb);
    end if;
  exception when others then
    raise warning 'lead rule skipped: %', sqlerrm; -- a bad rule must never block saving a lead
  end;
  return new;
end $$;
drop trigger if exists trg_unicall_u_rules on public.applicants;
create trigger trg_unicall_u_rules before insert or update on public.applicants
for each row execute function public.unicall_apply_rules();
