-- Removes the Copilot queue. The Copilot then falls back to the knowledge base and built-in templates.
drop function if exists public.ask_ai(text), public.ai_answer(uuid), public.claim_ai_request(), public.finish_ai_request(uuid, boolean, text);
drop table if exists public.ai_requests;
