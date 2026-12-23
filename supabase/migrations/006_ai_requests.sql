-- 006: Copilot questions wait here until cloud_worker.py answers them on the RTX PC, so that PC never has to be reachable
-- from the internet. Rows are deleted when read, or after 10 minutes. Additive; safe to run again.
-- Run after supabase_setup.sql. Rollback: supabase/rollback/006_ai_requests.sql
create table if not exists public.ai_requests (
  id uuid primary key default gen_random_uuid(),
  asked_by uuid not null,
  prompt text not null,
  status text not null default 'waiting' check (status in ('waiting', 'working', 'done', 'failed')),
  reply text not null default '',
  created_at timestamptz not null default now()
);
create index if not exists ai_requests_waiting_idx on public.ai_requests (created_at) where status = 'waiting';
alter table public.ai_requests enable row level security; -- no policies: only the functions below touch it
revoke all on public.ai_requests from public, anon, authenticated;

create or replace function public.ask_ai(p_prompt text)
returns uuid language plpgsql security definer set search_path = public as $$
declare
  new_id uuid;
begin
  if not public.is_active_staff() then
    raise exception 'Staff sign-in required' using errcode = '42501';
  end if;
  if coalesce(p_prompt, '') = '' or length(p_prompt) > 40000 then
    raise exception 'Invalid prompt' using errcode = '22023';
  end if;
  delete from public.ai_requests where created_at < now() - interval '10 minutes';
  if (select count(*) >= 5 from public.ai_requests where asked_by = auth.uid() and status in ('waiting', 'working')) then
    raise exception 'Too many questions at once' using errcode = '54000';
  end if;
  insert into public.ai_requests (asked_by, prompt) values (auth.uid(), p_prompt) returning id into new_id;
  return new_id;
end $$;

-- The asker reads the answer once; it is deleted as it is read.
create or replace function public.ai_answer(p_id uuid)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  r public.ai_requests;
begin
  select * into r from public.ai_requests where id = p_id and asked_by = auth.uid();
  if not found then
    return jsonb_build_object('status', 'gone', 'reply', '');
  end if;
  if r.status in ('done', 'failed') then
    delete from public.ai_requests where id = p_id;
  end if;
  return jsonb_build_object('status', r.status, 'reply', r.reply);
end $$;

-- Worker side. A question older than 2 minutes has nobody waiting for it any more.
create or replace function public.claim_ai_request()
returns setof public.ai_requests language sql security definer set search_path = public as $$
  update public.ai_requests set status = 'working'
  where id = (select id from public.ai_requests where status = 'waiting' and created_at > now() - interval '2 minutes'
              order by created_at limit 1 for update skip locked)
  returning *;
$$;

create or replace function public.finish_ai_request(p_id uuid, p_ok boolean, p_reply text)
returns void language sql security definer set search_path = public as $$
  update public.ai_requests set status = case when p_ok then 'done' else 'failed' end, reply = coalesce(p_reply, '')
  where id = p_id and status = 'working';
$$;

revoke all on function public.ask_ai(text), public.ai_answer(uuid), public.claim_ai_request(),
  public.finish_ai_request(uuid, boolean, text) from public, anon, authenticated;
grant execute on function public.ask_ai(text), public.ai_answer(uuid) to authenticated;
grant execute on function public.claim_ai_request(), public.finish_ai_request(uuid, boolean, text) to service_role;
