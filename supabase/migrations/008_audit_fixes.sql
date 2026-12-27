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
  perform pg_advisory_xact_lock(hashtextextended(auth.uid()::text, 0));
  delete from public.ai_requests where asked_by = auth.uid() and status in ('waiting','working')
    and created_at <= now() - interval '2 minutes';
  delete from public.ai_requests where created_at < now() - interval '10 minutes';
  if (select count(*) >= 5 from public.ai_requests where asked_by = auth.uid() and status in ('waiting', 'working')) then
    raise exception 'Too many questions at once' using errcode = '54000';
  end if;
  insert into public.ai_requests (asked_by, prompt) values (auth.uid(), p_prompt) returning id into new_id;
  return new_id;
end $$;

create or replace function public.cancel_ai_request(p_id uuid)
returns void language sql security definer set search_path = public as $$
  delete from public.ai_requests where id = p_id and asked_by = auth.uid() and status in ('waiting','working');
$$;
revoke all on function public.cancel_ai_request(uuid) from public, anon;
grant execute on function public.cancel_ai_request(uuid) to authenticated;

create or replace function public.merge_custom_values(p_entity text, p_id text, p_changes jsonb)
returns jsonb language sql security invoker set search_path = public as $$
  insert into public.custom_values(entity, record_id, data) values (p_entity, p_id, p_changes)
  on conflict (entity, record_id) do update set data = custom_values.data || excluded.data
  returning data;
$$;
revoke all on function public.merge_custom_values(text,text,jsonb) from public, anon;
grant execute on function public.merge_custom_values(text,text,jsonb) to authenticated;
