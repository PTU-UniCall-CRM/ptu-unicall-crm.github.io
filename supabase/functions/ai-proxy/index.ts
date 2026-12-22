// Copilot and follow-up drafts in cloud mode, answered by the RTX PC (rtx_server/). The token never reaches the browser.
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
  const res = await fetch(`${Deno.env.get('REMOTE_AI_URL')}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-API-Token': Deno.env.get('REMOTE_AI_TOKEN') ?? '' },
    body: JSON.stringify({ message: prompt }),
  }).catch(() => null);
  if (!res?.ok) return reply(502, { error: `AI service returned ${res?.status ?? 'no answer'}` });
  return reply(200, { text: (await res.json()).reply });
});
