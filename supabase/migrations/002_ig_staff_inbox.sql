-- Instagram chats handed to staff by the Worker (ptu-instagram-agent). Run after supabase_setup.sql; safe to run again.
-- The Worker writes with the service-role key. Browsers read only open hand-offs of their own queue.
create table if not exists public.ig_conversations (
  igsid text primary key,
  username text not null default '',
  full_name text not null default '',
  phone text not null default '',
  program text not null default '',
  queue text not null default 'call_center' check (queue in ('call_center', 'admissions')),
  handoff_status text not null default 'staff_requested' check (handoff_status in ('staff_requested', 'ai_active', 'closed')),
  last_user_at timestamptz,
  last_message_at timestamptz not null default now(),
  applicant_row_id uuid references public.applicants(id) on delete set null
);

create table if not exists public.ig_messages (
  id bigint generated always as identity primary key,
  igsid text not null references public.ig_conversations(igsid) on delete cascade,
  source_id bigint not null,           -- messages.id in the Worker's D1, so a retried sync never duplicates
  sender text not null check (sender in ('student', 'ai', 'staff')),
  staff_id uuid,
  body text not null,
  created_at timestamptz not null default now(),
  unique (igsid, source_id)
);

create index if not exists ig_conversations_open_idx on public.ig_conversations (queue, last_message_at desc)
  where handoff_status = 'staff_requested';

alter table public.ig_conversations enable row level security;
alter table public.ig_messages enable row level security;

revoke all on public.ig_conversations, public.ig_messages from anon, authenticated;
grant select on public.ig_conversations, public.ig_messages to authenticated;
grant update (applicant_row_id) on public.ig_conversations to authenticated;
grant all on public.ig_conversations, public.ig_messages to service_role;

drop policy if exists "queue staff read ig conversations" on public.ig_conversations;
create policy "queue staff read ig conversations" on public.ig_conversations
  for select to authenticated using (
    handoff_status = 'staff_requested' and public.current_staff_role() in (queue, 'admin'));

drop policy if exists "queue staff link applicant" on public.ig_conversations;
create policy "queue staff link applicant" on public.ig_conversations
  for update to authenticated
  using (handoff_status = 'staff_requested' and public.current_staff_role() in (queue, 'admin'))
  with check (handoff_status = 'staff_requested' and public.current_staff_role() in (queue, 'admin'));

-- the subquery runs under the conversation policy above, so messages follow their thread
drop policy if exists "queue staff read ig messages" on public.ig_messages;
create policy "queue staff read ig messages" on public.ig_messages
  for select to authenticated using (
    exists (select 1 from public.ig_conversations c where c.igsid = ig_messages.igsid));

do $$
declare t text;
begin
  foreach t in array array['ig_conversations', 'ig_messages'] loop
    if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
       and not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = t) then
      execute format('alter publication supabase_realtime add table public.%I', t);
    end if;
  end loop;
end $$;
