// Copilot and follow-up drafts in cloud mode, answered by the RTX PC. The question waits in ai_requests (migration 006)
// until cloud_worker.py, inside the private network, answers it: the RTX PC is never reachable from the internet.
import { createClient } from 'https://esm.sh/@supabase/supabase-js@2';

const cors = {
  'Access-Control-Allow-Origin': Deno.env.get('APP_ORIGIN') ?? 'https://ptu-unicall-crm.github.io',
  'Access-Control-Allow-Headers': 'authorization, apikey, content-type, x-client-info',
};
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, 'Content-Type': 'application/json' } });

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: cors });
  const db = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_ANON_KEY')!, {
    global: { headers: { Authorization: req.headers.get('Authorization') ?? '' } },
  });
  // The anon key is also a valid JWT, so require an active staff profile.
  const { data: staff } = await db.rpc('is_active_staff');
  if (staff !== true) return reply(403, { error: 'Staff sign-in required' });
  const { prompt } = await req.json().catch(() => ({}));
  if (typeof prompt !== 'string' || !prompt || prompt.length > 40000) return reply(400, { error: 'Invalid prompt' });
  const { data: id, error } = await db.rpc('ask_ai', { p_prompt: prompt });
  if (error) return reply(error.code === '54000' ? 429 : 502, { error: error.message });
  const start = Date.now();
  while (Date.now() - start < 110_000) {
    await new Promise((r) => setTimeout(r, 700));
    const { data } = await db.rpc('ai_answer', { p_id: id });
    if (data?.status === 'done') return reply(200, { text: data.reply });
    if (data?.status === 'failed' || data?.status === 'gone') return reply(502, { error: 'The AI PC could not answer' });
    // nobody picked it up: cloud_worker.py is not running, so let the browser use its built-in texts now
    if (data?.status === 'waiting' && Date.now() - start > 15_000) {
      await db.rpc('cancel_ai_request', { p_id: id });
      return reply(502, { error: 'The AI PC is not connected' });
    }
  }
  await db.rpc('cancel_ai_request', { p_id: id });
  return reply(504, { error: 'The AI PC took too long' });
});
