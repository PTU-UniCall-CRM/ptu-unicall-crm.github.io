// Server-side Gemini text calls for the copilot and follow-up drafts. The key never reaches the browser.
import { createClient } from 'https://esm.sh/@supabase/supabase-js@2';

const cors = {
  'Access-Control-Allow-Origin': Deno.env.get('APP_ORIGIN') ?? 'https://ptu-unicall-srm.github.io',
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
  const model = Deno.env.get('GEMINI_MODEL') ?? 'gemini-3.5-flash-lite';
  const res = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'x-goog-api-key': Deno.env.get('GEMINI_API_KEY') ?? '' },
    body: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }], generationConfig: { temperature: 0.2 } }),
  });
  if (!res.ok) return reply(502, { error: `AI service returned ${res.status}` });
  const data = await res.json();
  const text = (data?.candidates?.[0]?.content?.parts ?? []).map((p: { text?: string }) => p.text ?? '').join('').trim();
  return reply(200, { text });
});
