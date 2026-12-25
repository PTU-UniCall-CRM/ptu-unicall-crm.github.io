-- Removes the school visits table (the visit figures are lost; export them first). Applicant schools and exams stay in custom_fields.
drop table if exists public.school_visits;
