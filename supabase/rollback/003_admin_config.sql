-- Removes the admin config and custom field values. Their data is lost.
drop table if exists public.config_versions, public.custom_values;
drop function if exists public.unicall_config_append_only();
alter table public.applicants drop column if exists custom_fields;
