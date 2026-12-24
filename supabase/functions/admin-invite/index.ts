// Owner-only (needs migration 004): invite a staff member by email and pre-assign role. The service-role key stays in the function env.
import { createClient } from 'https://esm.sh/@supabase/supabase-js@2';

const cors = {
  'Access-Control-Allow-Origin': Deno.env.get('APP_ORIGIN') ?? 'https://ptu-unicall-crm.github.io',
  'Access-Control-Allow-Headers': 'authorization, apikey, content-type, x-client-info',
};
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, 'Content-Type': 'application/json' } });

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: cors });
  const caller = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_ANON_KEY')!, {
    global: { headers: { Authorization: req.headers.get('Authorization') ?? '' } },
  });
  // The anon key is also a valid JWT, so require the signed-in owner.
  const { data: owner } = await caller.rpc('is_owner');
  if (owner !== true) return reply(403, { error: 'Owner sign-in required' });
  const { email, role: newRole } = await req.json().catch(() => ({}));
  if (typeof email !== 'string' || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email) || email.length > 254) return reply(400, { error: 'Invalid email' });
  if (!['call_center', 'admissions', 'admin'].includes(newRole)) return reply(400, { error: 'Invalid role' });
  const admin = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!);
  const { data, error } = await admin.auth.admin.inviteUserByEmail(email, { redirectTo: Deno.env.get('APP_ORIGIN') ?? 'https://ptu-unicall-crm.github.io' });
  if (error || !data.user) return reply(400, { error: error?.message ?? 'Invite failed' });
  // The signup trigger created a pending profile; activate it with the chosen role.
  const { error: upErr } = await admin.from('profiles').update({ role: newRole, is_active: true }).eq('user_id', data.user.id);
  if (upErr) return reply(500, { error: upErr.message });
  return reply(200, { ok: true });
});
