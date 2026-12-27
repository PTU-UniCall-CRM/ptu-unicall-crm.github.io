drop function if exists public.merge_custom_values(text,text,jsonb), public.cancel_ai_request(uuid);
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
