-- Removes the owner lock: every admin can change settings and roles again.
drop policy if exists "owner only add config version" on public.config_versions;
drop policy if exists "owner only add settings" on public.app_settings;
drop policy if exists "owner only change settings" on public.app_settings;
drop policy if exists "owner only delete settings" on public.app_settings;
drop policy if exists "owner only change profiles" on public.profiles;
drop function if exists public.is_owner();
drop table if exists public.app_owners;
