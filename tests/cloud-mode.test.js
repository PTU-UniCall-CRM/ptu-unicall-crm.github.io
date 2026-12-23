// Cloud-mode simulation with a fake supabase client: 2500 rows (paging), legacy-schema fallback, archived filtering
const { chromium } = require('playwright');
const fs = require('fs');
const N = require('path').join(__dirname,'..','node_modules')+'/';
(async () => {
  const browser = await chromium.launch(); const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const errors = []; page.on('pageerror', e => errors.push(e.message)); page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  const fake = `
  window.__calls = []; window.__legacyFails = 0;
  const rows = Array.from({length: 2500}, (_, i) => ({ id: 'u' + String(i).padStart(5,'0'), name: 'N' + i, last_name: 'L' + i, phone_number: '+99890' + String(1000000 + i), normalized_phone: '99890' + (1000000 + i), applicant_id: 'ID ' + (300000 + i), stage: 'New Application', created_at: new Date(Date.now() - i * 60000).toISOString(), archived: i % 500 === 7, call_history: [] }));
  function qb(table) {
    const q = { table, range: null, op: null, body: null, filters: {} };
    const api = {
      select() { return api; }, order() { return api; }, limit() { return api; }, eq(k, v) { q.filters[k] = v; return api; },
      range(a, b) { q.range = [a, b]; return api; }, insert(b) { q.op = 'insert'; q.body = b; return api; }, update(b) { q.op = 'update'; q.body = b; return api; },
      upsert(b) { q.op = 'upsert'; q.body = b; return api; }, single() { q.single = true; return api; }, maybeSingle() { q.single = true; return api; },
      then(res) {
        window.__calls.push({ table, op: q.op, range: q.range, keys: q.body && Object.keys(q.body) });
        if (table === 'applicants' && q.op === 'update') {
          if ('lead_score' in q.body) { window.__legacyFails++; return res({ data: null, error: { message: 'column "lead_score" of relation "applicants" does not exist' } }); }
          const r = rows.find(x => x.id === q.filters.id); Object.assign(r, q.body); return res({ data: { ...r }, error: null });
        }
        if (table === 'applicants') { const [a, b] = q.range || [0, 999]; return res({ data: rows.slice(a, b + 1), error: null }); }
        if (table === 'profiles') { const me = { user_id: 'u1', email: 'a@b.c', full_name: 'Test Admin', role: 'admin', is_active: true }; return res({ data: q.single ? me : [me], error: null }); }
        return res({ data: q.single ? null : [], error: null });
      }
    };
    return api;
  }
  window.supabase = { createClient: () => ({
    auth: { getSession: async () => ({ data: { session: { user: { id: 'u1', email: 'a@b.c' } } }, error: null }), onAuthStateChange: () => ({ data: { subscription: { unsubscribe() {} } } }), signOut: async () => ({}) },
    from: qb, rpc: async () => ({ data: localStorage.getItem('test_not_owner') !== '1', error: null }), channel: () => ({ on(a, b) { (window.__chan = window.__chan || []).push(b.table); return this; }, subscribe() { return this; } }), removeChannel: async () => {}, storage: { from: () => ({ createSignedUrl: async () => ({ data: { signedUrl: 'x' }, error: null }) }) }
  }) };`;
  // read-only, so the real library loaded afterwards cannot replace the fake
  await page.addInitScript(fake.replace('window.supabase =', 'window.__fake =') + "; Object.defineProperty(window, 'supabase', { value: window.__fake });");
  await page.route('**/*', route => {
    const u = route.request().url(); if (u.startsWith('file:')) return route.continue();
    if (u.includes('lucide')) return route.fulfill({ contentType: 'application/javascript', headers: { 'access-control-allow-origin': '*' }, body: fs.readFileSync(N + 'lucide/dist/umd/lucide.min.js', 'utf8') });
    if (u.includes('sheetjs')) return route.fulfill({ contentType: 'application/javascript', headers: { 'access-control-allow-origin': '*' }, body: fs.readFileSync(N + 'xlsx/dist/xlsx.full.min.js', 'utf8') });
    if (u.includes('chart.js')) return route.fulfill({ contentType: 'application/javascript', headers: { 'access-control-allow-origin': '*' }, body: fs.readFileSync(N + 'chart.js/dist/chart.umd.js', 'utf8') });
    if (u.includes('supabase-js')) return route.fulfill({ contentType: 'application/javascript', headers: { 'access-control-allow-origin': '*' }, body: fs.readFileSync(N + '@supabase/supabase-js/dist/umd/supabase.js', 'utf8') }); // real bytes pass SRI
    return route.abort();
  });
  await page.addInitScript(() => { localStorage.setItem('unicall_supabase_url', 'https://x.supabase.co'); localStorage.setItem('unicall_supabase_key', 'anon'); });
  await page.goto('file://'+require('path').join(__dirname,'..','index.html')+'?admin=1');
  await page.waitForFunction(() => typeof applicants !== 'undefined' && applicants.length > 1000, null, { timeout: 8000 });
  const landed = await page.waitForFunction(() => currentWorkspace === 'admin' && document.querySelector('#adminWorkspace [data-act="admSave"]'), null, { timeout: 5000 }).then(() => true, () => false);
  const r = await page.evaluate(async () => {
    const out = { loaded: applicants.length, expected: 2500 - 5, pageCalls: __calls.filter(c => c.range).map(c => c.range.join('-')) };
    await patchApplicant('u00001', { priority: 'High' }, { action: 'test' });
    out.legacyFallback = { fails: __legacyFails, flag: uc2.legacySchema, prio: applicants.find(a => a.id === 'u00001').priority };
    out.updateKeys = __calls.filter(c => c.op === 'update').map(c => (c.keys || []).includes('lead_score'));
    setViewMode('table'); switchWorkspace('pipeline');
    out.rows = document.querySelectorAll('#applicantsTableBody tr').length;
    out.pager = document.getElementById('tablePagination').textContent.replace(/\s+/g, ' ').trim().slice(0, 80);
    await saveCfg({ ...getCfg(), compact: true }, 'cloud test');
    out.cfgVersions = { insert: __calls.some(c => c.table === 'config_versions' && c.op === 'insert'), realtime: (window.__chan || []).includes('config_versions') };
    handleRealtimeApplicantChange({ eventType: 'UPDATE', new: { ...applicants[0], archived: true } });
    out.afterArchiveRealtime = applicants.length;
    return out;
  });
  const adminTab = () => page.evaluate(() => { switchWorkspace('admin'); return { denied: document.body.classList.contains('admin-denied'), open: currentWorkspace === 'admin', tab: !document.getElementById('workspaceTabAdmin').classList.contains('hidden') }; });
  r.owner = await adminTab();
  await page.evaluate(() => localStorage.setItem('test_not_owner', '1'));
  await page.reload(); await page.waitForFunction(() => typeof applicants !== 'undefined' && applicants.length > 1000, null, { timeout: 8000 });
  r.otherAdmin = await adminTab();
  // Edit screen on cloud data: draft, then one version; no applicant is written; a second admin does not get the button
  const edit = async () => { await page.goto('file://' + require('path').join(__dirname, '..', 'index.html')); await page.waitForFunction(() => typeof applicants !== 'undefined' && applicants.length > 1000, null, { timeout: 8000 }); return page.locator('#edOpenBtn').isVisible(); };
  const otherEdit = await edit();
  await page.evaluate(() => localStorage.removeItem('test_not_owner'));
  r.edit = { otherEdit, ownerEdit: await edit(), ...await page.evaluate(async () => {
    const ops = (table, op) => __calls.filter(c => c.table === table && c.op === op).length;
    await edStart();
    const t0 = performance.now();
    edChange(c => { c.texts.fieldNotes = { en: 'Notes', ru: '', uz: '' }; });
    const ms = Math.round(performance.now() - t0);
    await new Promise(res => setTimeout(res, 800));
    const draft = ops('app_settings', 'upsert'), early = ops('config_versions', 'insert');
    await ED_DO.publish();
    return { ms, draft, early, published: ops('config_versions', 'insert'), closed: !ed, applicantWrites: ops('applicants', 'update') + ops('applicants', 'upsert') + ops('applicants', 'insert') };
  }) };
  await page.goto('file://' + require('path').join(__dirname, '..', 'index.html') + '?admin=1');
  await page.locator('#edOpenBtn').click({ timeout: 8000 }); // the admin page leads to the real pages, ready to edit
  r.fromAdmin = await page.waitForSelector('#edBar', { timeout: 8000 }).then(() => page.evaluate(() => !!ed && !location.search && applicants.length > 1000 && currentWorkspace !== 'admin'), () => false);
  console.log(JSON.stringify(r, null, 1)); console.log('errors', errors);
  process.exit(!landed || !r.fromAdmin || r.edit.otherEdit || !r.edit.ownerEdit || r.edit.draft !== 1 || r.edit.early || r.edit.published !== 1 || !r.edit.closed || r.edit.applicantWrites || errors.length || !r.cfgVersions.insert || !r.cfgVersions.realtime || !r.owner.open || !r.owner.tab || r.owner.denied || !r.otherAdmin.denied || r.otherAdmin.open || r.otherAdmin.tab ? 1 : 0);
})();
