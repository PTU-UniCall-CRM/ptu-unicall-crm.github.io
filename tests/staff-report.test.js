// Staff report: staff see only their own day; admin picks any staff member and any period.
const { open } = require('./lib');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(8000);
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };
  const iso = d => new Date(Date.now() - d * 864e5).toISOString();
  await page.evaluate(iso0 => {
    const day = d => new Date(Date.now() - d * 864e5).toISOString();
    applicants.forEach(x => { x.call_history = []; x.workflow_events = []; });
    const a = applicants[0];
    a.call_history = [
      { id: 'r1', kind: 'call', timestamp: day(0), operator: 'Aziza', disposition: 'Interested', connected: true, note: 'ok', duration_sec: 120 },
      { id: 'r2', kind: 'call', timestamp: day(0), operator: 'Bobur', disposition: 'No answer', connected: false, note: '', duration_sec: 0 },
      { id: 'r3', kind: 'call', timestamp: day(5), operator: 'Aziza', disposition: 'Interested', connected: true, note: 'old', duration_sec: 60 }
    ];
    a.workflow_events = [
      { id: 'e1', timestamp: day(0), actor: 'Aziza', action: '<img src=x onerror=window.__xss=1>', note: '' },
      { id: 'e2', timestamp: day(0), actor: 'Aziza', kind: 'outreach', channel: 'whatsapp', action: 'Message', note: '' }
    ];
    switchWorkspace('report');
  });
  const text = () => page.evaluate(() => document.getElementById('reportWorkspace').innerText);
  await T('admin: all staff, today counts', async () => {
    const k = await page.evaluate(() => [...document.querySelectorAll('#repKpis .text-xl')].map(e => e.textContent));
    if (k.join() !== '2,1,2,1,1') throw new Error(k.join());
  });
  await T('admin: picks one staff member', async () => {
    await page.selectOption('#repStaff', 'aziza');
    const k = await page.evaluate(() => [...document.querySelectorAll('#repKpis .text-xl')].map(e => e.textContent));
    if (k.join() !== '1,1,2,1,1') throw new Error(k.join());
  });
  await T('admin: 7 days includes older call; hostile text inert', async () => {
    await page.click('[data-range="7d"]');
    const k = await page.evaluate(() => [...document.querySelectorAll('#repKpis .text-xl')].map(e => e.textContent));
    if (k[0] !== '2') throw new Error(k.join());
    if (await page.evaluate(() => window.__xss)) throw new Error('xss');
  });
  await T('staff sees only own activity, no staff picker', async () => {
    await page.evaluate(() => { currentStaffRole = 'call_center'; currentStaffProfile = { full_name: 'Bobur', email: 'b@x.uz' }; uc2.rep.key = 'today'; renderWorkspaceNavigation(); renderReport(); });
    const k = await page.evaluate(() => [...document.querySelectorAll('#repKpis .text-xl')].map(e => e.textContent));
    if (k.join() !== '1,0,0,0,0') throw new Error(k.join());
    if (await page.isVisible('#repStaff')) throw new Error('picker visible');
  });
  for (const l of ['uz', 'ru']) await T('language ' + l, async () => {
    await page.evaluate(x => { setLanguage(x); switchWorkspace('report'); }, l);
    if (/\brep[A-Z]/.test(await text())) throw new Error('raw key');
  });
  const miss = await page.evaluate(() => [...window.__missing]);
  log('MISSING', JSON.stringify(miss));
  const real = errors.filter(e => !/sheetjs|integrity/i.test(e));
  log('ERRORS', JSON.stringify(real));
  await browser.close();
  process.exit(real.length || miss.length ? 1 : 0);
})();
