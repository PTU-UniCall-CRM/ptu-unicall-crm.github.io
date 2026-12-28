-- Removes the sync status row and the "Sync now" request function. The list sync keeps working without them.
drop function if exists public.request_sync();
drop table if exists public.sync_status;
