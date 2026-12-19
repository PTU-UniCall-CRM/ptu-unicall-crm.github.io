// Local server mode against a mocked local_server.py: real rows replace demo data, edits are PUT back.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const db = {
    settings: [{ id: 'knowledge_base', value: 'SHARED KB' }],
    applicants: [{ id: 'a1', applicant_id: 'IG-1', name: '<img src=x onerror="window.__xss=1">', phone_number: '+998901112233', normalized_phone: '998901112233', stage: 'New Application', priority: 'High', know_us: 'Instagram Ads', created_at: new Date().toISOString() }],
    calls: [{ id: 'rec-1', source_hash: 'h1', applicant_row_id: 'a1', processed_at: new Date().toISOString(), qa_score: 40, qa_breakdown: { total: 40, at_risk: true, risk_reason: 'price', recovery_script: '<img src=x onerror="window.__xss=2">' } }]
  };
  const puts = [], tokens = new Set();
  await page.route('http://127.0.0.1:8000/**', route => {
    const req = route.request(), [, , table, id] = new URL(req.url()).pathname.split('/');
    const headers = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': 'GET,PUT' };
    if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    tokens.add(req.headers().authorization);
    if (req.method() === 'PUT') { puts.push({ table, id, row: req.postDataJSON() }); return route.fulfill({ json: {}, headers }); }
    return route.fulfill({ json: db[table], headers });
  });
  await page.evaluate(() => { localStorage.setItem('unicall_local_url', 'http://127.0.0.1:8000'); localStorage.setItem('unicall_local_token', 'test-token-123456'); });
  await page.reload();
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length === 1, null, { timeout: 8000 });
  const loaded = await page.evaluate(() => ({ apps: applicants.length, calls: callRecordings.length, card: recordingCardHtml(callRecordings[0], 0), xss: window.__xss || 0 }));
  await page.evaluate(() => patchApplicant('a1', { priority: 'Urgent' }));
  const kbLoaded = await page.evaluate(() => getConfig().kb);
  await page.evaluate(async () => { openSettingsModal(); document.getElementById('cfgKnowledgeBase').value = 'NEW KB'; await saveSettings(new Event('submit')); });
  db.calls = [];
  await page.waitForFunction(() => callRecordings.length === 0, null, { timeout: 8000 }).catch(() => {});
  const callsLeft = await page.evaluate(() => callRecordings.length);
  const checks = {
    'shared knowledge base is loaded and published': kbLoaded === 'SHARED KB' && puts.some(p => p.table === 'settings' && p.id === 'knowledge_base' && p.row.value === 'NEW KB'),
    'a call deleted on the server disappears': callsLeft === 0,
    'real records replace demo': loaded.apps === 1 && loaded.calls === 1,
    'at-risk tip shown and inert': loaded.card.includes('&lt;img') && !loaded.xss,
    'token sent': tokens.has('Bearer test-token-123456'),
    'edit saved to server': puts.some(p => p.table === 'applicants' && p.id === 'a1' && p.row.priority === 'Urgent'),
    'loading does not write back': !puts.some(p => p.table === 'calls'),
    'no errors': !errors.length
  };
  for (const [name, ok] of Object.entries(checks)) console.log(ok ? 'ok  ' : 'FAIL', name);
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(checks).every(Boolean) ? 0 : 1);
})();
