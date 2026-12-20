-- Removes the Instagram staff inbox. The chats themselves stay in the Worker's D1.
drop table if exists public.ig_messages, public.ig_conversations;
