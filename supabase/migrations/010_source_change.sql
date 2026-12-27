-- 010: every active staff account may change a lead's source; each change is kept (old, new, who, when, why). Idempotent.
-- Run after supabase_setup.sql and 005. Rollback: supabase/rollback/010_source_change.sql
-- Changes: (1) Call Center is no longer blocked from changing know_us and Admissions may write it;
-- (2) Call Center may change ONLY the source on an admission-list lead; (3) a new trigger records the history in custom_fields.source_changes
-- (it writes the entry itself if the browser sent none). No table, column or row is changed or deleted.

create or replace function public.enforce_unicall_team_boundaries()
returns trigger
language plpgsql
security invoker
set search_path = public
as $$
declare
  staff_role text := public.current_staff_role();
  allowed_admissions_fields text[] := array[
    'reply', 'contract', 'stage', 'admission_status', 'admission_notes',
    'admission_checklist', 'workflow_owner', 'workflow_tasks', 'workflow_events',
    'updated_at', 'lead_score', 'custom_fields',
    'parent_name', 'parent_phone', 'parent_status', 'visit_at', 'visit_status', 'stage_exceptions', 'know_us'
  ];
  has_completed_admission_task boolean := false;
  has_open_call_task boolean := false;
  has_open_admission_task boolean := false;
  unmet text[];
  old_waivers integer;
  actor text;
begin
  -- Service-role jobs and the SQL editor (no signed-in user) are trusted backend automation.
  if staff_role is null then
    return new;
  end if;

  -- Document waivers and the contract gate bind Admissions and Admin alike: an admin skips the checklist only with a recorded reason.
  if tg_op = 'UPDATE' and staff_role in ('admissions', 'admin') then
    old_waivers := jsonb_array_length(old.stage_exceptions);
    if (select coalesce(jsonb_agg(v order by i), '[]'::jsonb)
        from jsonb_array_elements(new.stage_exceptions) with ordinality e(v, i)
        where i <= old_waivers) is distinct from old.stage_exceptions then
      raise exception 'Recorded document waivers cannot be changed or removed.';
    end if;

    -- The server writes who and when; whatever the browser sent for those keys is replaced.
    if jsonb_array_length(new.stage_exceptions) > old_waivers then
      select coalesce(nullif(full_name, ''), email) into actor from public.profiles where user_id = auth.uid();
      new.stage_exceptions := (select coalesce(jsonb_agg(
          case when i > old_waivers
               then v || jsonb_build_object('by', coalesce(actor, ''), 'by_id', auth.uid(), 'at', now())
               else v end order by i), '[]'::jsonb)
        from jsonb_array_elements(new.stage_exceptions) with ordinality e(v, i));
    end if;

    if new.stage in ('Contract Sent', 'Admitted') and old.stage is distinct from new.stage then
      select coalesce(array_agg(k), '{}') into unmet
      from unnest(array['passport', 'photo', 'english', 'academic']) k
      where lower(coalesce(new.admission_checklist ->> k, 'pending')) not in ('verified', 'not_required');
      if new.stage = 'Contract Sent' and lower(coalesce(new.reply, '')) <> 'confirmed' then
        if lower(coalesce(new.reply, '')) = 'declined' then
          raise exception 'The applicant declined: a contract cannot be issued.';
        end if;
        unmet := array_append(unmet, 'reply');
      end if;
      -- Anything unmet needs a waiver with a written reason. One waiver stays valid for later stages while nothing new goes missing.
      if cardinality(unmet) > 0 and not exists (
        select 1 from jsonb_array_elements(new.stage_exceptions) v
        where length(btrim(coalesce(v ->> 'reason', ''))) >= 20
          and coalesce(v -> 'missing', '[]'::jsonb) @> to_jsonb(unmet)
      ) then
        raise exception 'Contract issuance requires confirmed student intent and accepted document checklist items, or a written reason (at least 20 characters) for going ahead without them.';
      end if;
    end if;

    if new.stage = 'Admitted' and old.stage is distinct from new.stage
       and lower(coalesce(new.contract, '')) <> 'signed' then
      raise exception 'A student can be marked Admitted only after the contract is recorded as Signed.';
    end if;
  end if;

  if staff_role = 'admin' then
    return new;
  end if;

  if tg_op = 'INSERT' and staff_role = 'admissions' then
    raise exception 'Admissions cannot create lead records. Create the lead in Call Center first.';
  end if;

  if tg_op = 'INSERT' and staff_role = 'call_center' then
    if new.contract <> '' or new.reply <> ''
       or new.admission_notes <> ''
       or new.stage_exceptions <> '[]'::jsonb
       or new.admission_status <> 'Not started'
       or new.workflow_owner <> 'call_center'
       or new.stage not in ('New Application', 'Contacted', 'Callback Scheduled', 'Documents Missing', 'Docs Submitted') then
      raise exception 'New Call Center leads must start in the lead-qualification stage. Admissions controls review and contract decisions.';
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' and staff_role = 'call_center' then
    if new.admission_notes is distinct from old.admission_notes
       or new.admission_checklist is distinct from old.admission_checklist
       or new.contract is distinct from old.contract
       or new.reply is distinct from old.reply
       or new.stage_exceptions is distinct from old.stage_exceptions then
      raise exception 'Call Center cannot edit Admissions review notes, document verification, student reply or contract state.';
    end if;
    if new.admission_status is distinct from old.admission_status
       and not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions' and new.admission_status = 'In review') then
      raise exception 'Only a Call Center hand-off may initialise the Admissions review status.';
    end if;

    if old.stage in ('Contract Sent', 'Admitted', 'Rejected') and new.stage is distinct from old.stage then
      raise exception 'Call Center cannot amend a protected Admissions decision.';
    end if;
    if new.stage is distinct from old.stage
       and new.stage not in ('New Application', 'Contacted', 'Callback Scheduled', 'Documents Missing', 'Docs Submitted') then
      raise exception 'Call Center cannot issue contracts, admit or reject applicants.';
    end if;

    if new.workflow_owner is distinct from old.workflow_owner then
      if not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions' and new.admission_status = 'In review') then
        -- The only other permitted return is completion of an existing Admissions task.
        select exists (
          select 1
          from jsonb_array_elements(coalesce(old.workflow_tasks, '[]'::jsonb)) old_task
          join jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) new_task
            on old_task ->> 'id' = new_task ->> 'id'
          where old_task ->> 'from_team' = 'admissions'
            and old_task ->> 'to_team' = 'call_center'
            and old_task ->> 'status' = 'open'
            and new_task ->> 'status' = 'done'
        ) into has_completed_admission_task;
        select exists (
          select 1 from jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) task
          where task ->> 'to_team' = 'call_center' and task ->> 'status' = 'open'
        ) into has_open_call_task;
        if not (old.workflow_owner = 'call_center' and new.workflow_owner = 'admissions'
                and has_completed_admission_task and not has_open_call_task) then
          raise exception 'Call Center may transfer ownership only through a hand-off or by completing an Admissions task.';
        end if;
      end if;
    end if;

  elsif tg_op = 'UPDATE' and staff_role = 'admissions' then
    -- Admissions can update only its own workflow fields. It cannot silently rewrite
    -- the source application, applicant identity, contact details or call history.
    if (to_jsonb(new) - allowed_admissions_fields)
       is distinct from (to_jsonb(old) - allowed_admissions_fields) then
      raise exception 'Admissions may update only review, verification, reply, contract and workflow fields. Source applicant and call data belong to Call Center.';
    end if;

    if old.stage in ('Admitted', 'Rejected') and new.stage is distinct from old.stage then
      raise exception 'A final Admissions decision cannot be changed through this workflow. Use the approved correction procedure.';
    end if;
    if new.stage is distinct from old.stage
       and new.stage not in ('Docs Submitted', 'Exam/Interview', 'Contract Sent', 'Admitted', 'Rejected') then
      raise exception 'Admissions can only verify documents, schedule the exam/interview, issue a contract, admit or reject an applicant.';
    end if;

    if new.stage = 'Rejected' and old.stage is distinct from new.stage
       and position('[Rejection]' in coalesce(new.admission_notes, '')) = 0 then
      raise exception 'A documented rejection reason is required.';
    end if;

    if new.workflow_owner is distinct from old.workflow_owner
       and new.workflow_owner not in ('call_center', 'admissions', 'completed') then
      raise exception 'Admissions may only retain, return or complete an applicant workflow.';
    end if;
    if new.workflow_owner = 'call_center' and old.workflow_owner is distinct from 'call_center' then
      select exists (
        select 1 from jsonb_array_elements(coalesce(new.workflow_tasks, '[]'::jsonb)) task
        where task ->> 'from_team' = 'admissions'
          and task ->> 'to_team' = 'call_center'
          and task ->> 'status' = 'open'
      ) into has_open_admission_task;
      if not has_open_admission_task then
        raise exception 'Return to Call Center requires an open, specific Admissions follow-up task.';
      end if;
    end if;
  end if;

  return new;
end;
$$;

create or replace function public.unicall_list_lead_guard()
returns trigger language plpgsql set search_path = public as $$
begin
  if old.custom_fields ? 'admission_list_id' and public.current_staff_role() is not null then
    -- The one thing Call Center may do on such a lead: change the source (the history is kept by unicall_source_history).
    if public.current_staff_role() = 'call_center' and old.workflow_owner <> 'call_center'
       and not (new.know_us is distinct from old.know_us
                and (to_jsonb(new) - array['know_us', 'custom_fields', 'updated_at', 'lead_score']) = (to_jsonb(old) - array['know_us', 'custom_fields', 'updated_at', 'lead_score'])
                and (coalesce(new.custom_fields, '{}'::jsonb) - 'source_changes' - 'verified_source') = (coalesce(old.custom_fields, '{}'::jsonb) - 'source_changes' - 'verified_source')) then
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

create or replace function public.unicall_source_history()
returns trigger language plpgsql set search_path = public as $$
declare
  n_old integer := case when jsonb_typeof(old.custom_fields -> 'source_changes') = 'array' then jsonb_array_length(old.custom_fields -> 'source_changes') else 0 end;
  log_new jsonb := case when jsonb_typeof(new.custom_fields -> 'source_changes') = 'array' then new.custom_fields -> 'source_changes' else '[]'::jsonb end;
  entry jsonb;
  actor text;
begin
  if public.current_staff_role() is null then
    return new; -- service-role jobs and the SQL editor
  end if;
  if new.know_us is distinct from old.know_us then
    if btrim(coalesce(new.know_us, '')) = '' or length(new.know_us) > 100 then
      raise exception 'The lead source cannot be empty or longer than 100 characters.';
    end if;
    -- The browser sends one new entry with the reason; if it is missing or does not fit, the database writes the entry itself (no reason).
    entry := case when jsonb_array_length(log_new) = n_old + 1 and (log_new -> n_old) ->> 'to' = new.know_us then log_new -> n_old else '{}'::jsonb end;
    select coalesce(nullif(full_name, ''), email) into actor from public.profiles where user_id = auth.uid();
    entry := jsonb_build_object('from', coalesce(old.know_us, ''), 'to', new.know_us,
      'reason', left(btrim(coalesce(entry ->> 'reason', '')), 500),
      'by', coalesce(actor, ''), 'by_id', auth.uid(), 'at', now());
    new.custom_fields := coalesce(new.custom_fields, '{}'::jsonb)
      || jsonb_build_object('source_changes', coalesce(old.custom_fields -> 'source_changes', '[]'::jsonb) || jsonb_build_array(entry),
                            'verified_source', new.know_us);
  elsif n_old = 0 then
    new.custom_fields := coalesce(new.custom_fields, '{}'::jsonb) - 'source_changes';
  else
    new.custom_fields := coalesce(new.custom_fields, '{}'::jsonb) || jsonb_build_object('source_changes', old.custom_fields -> 'source_changes');
  end if;
  return new;
end $$;
drop trigger if exists trg_unicall_source_history on public.applicants;
create trigger trg_unicall_source_history before update on public.applicants
for each row execute function public.unicall_source_history();
