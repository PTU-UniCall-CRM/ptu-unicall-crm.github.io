-- 004: owner lock. Only the owner can change shared settings and staff roles.
-- Run after supabase_setup.sql and 003, in the Supabase SQL editor; safe to run again.
-- Then deploy the invite function: npx supabase functions deploy admin-invite
-- The policies are RESTRICTIVE (ANDed with the older admin policies), so re-running setup or 003 does not reopen them.
-- Lockout recovery (SQL editor only):
--   insert into public.app_owners select id from auth.users where email = 'new-owner@pharmatechuni.uz';
--   update public.profiles set role = 'admin', is_active = true where user_id in (select user_id from public.app_owners);
-- Rollback: supabase/rollback/004_owner_lock.sql
begin;

-- Pinned by user id: changing or re-registering an email never moves ownership. No browser access at all.
create table if not exists public.app_owners (
  user_id uuid primary key references auth.users(id) on delete restrict
);
alter table public.app_owners enable row level security;
revoke all on public.app_owners from public, anon, authenticated;
grant all on public.app_owners to service_role;

do $$
begin
  if not exists (select 1 from public.app_owners) then
    insert into public.app_owners (user_id)
    select id from auth.users where lower(email) = 'h.khojiev@pharmatechuni.uz' and email_confirmed_at is not null;
    if not found then
      raise exception 'Owner account h.khojiev@pharmatechuni.uz is missing or not confirmed. Create it in Authentication > Users, then run this again.';
    end if;
  end if;
end $$;

insert into public.profiles (user_id, email, role, is_active)
select u.id, u.email, 'admin', true from auth.users u join public.app_owners o on o.user_id = u.id
on conflict (user_id) do update set role = 'admin', is_active = true;

create or replace function public.is_owner()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select coalesce(public.current_staff_role() = 'admin', false)
    and exists (select 1 from public.app_owners o where o.user_id = auth.uid());
$$;
revoke all on function public.is_owner() from public, anon;
grant execute on function public.is_owner() to authenticated;

drop policy if exists "owner only add config version" on public.config_versions;
create policy "owner only add config version" on public.config_versions
  as restrictive for insert to authenticated with check (public.is_owner());

drop policy if exists "owner only add settings" on public.app_settings;
drop policy if exists "owner only change settings" on public.app_settings;
drop policy if exists "owner only delete settings" on public.app_settings;
create policy "owner only add settings" on public.app_settings
  as restrictive for insert to authenticated with check (public.is_owner());
create policy "owner only change settings" on public.app_settings
  as restrictive for update to authenticated using (public.is_owner()) with check (public.is_owner());
create policy "owner only delete settings" on public.app_settings
  as restrictive for delete to authenticated using (public.is_owner());

drop policy if exists "owner only change profiles" on public.profiles;
create policy "owner only change profiles" on public.profiles
  as restrictive for update to authenticated using (public.is_owner()) with check (public.is_owner());

commit;
