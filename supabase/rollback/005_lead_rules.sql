-- Removes the view-only guard, the lead rules and the import log (its rows are lost). The admission_list_id marks stay.
drop trigger if exists trg_unicall_u_rules on public.applicants;
drop function if exists public.unicall_apply_rules();
drop trigger if exists trg_unicall_list_lead_guard on public.applicants;
drop function if exists public.unicall_list_lead_guard();
drop table if exists public.import_log;
