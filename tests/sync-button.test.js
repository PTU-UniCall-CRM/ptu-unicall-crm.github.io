// "Sync now": status line from sync_status, one press asks the office PC (request_sync) and reports what it did. Fake Supabase client.
const { open } = require('./lib');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(8000);
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };
  await page.evaluate(() => {
    window.__row = null; window.__asked = 0;
    supabaseClient = {
      from: () => ({ select: () => ({ eq: () => ({ maybeSingle: async () => ({ data: window.__row }) }) }) }),
      rpc: async name => { if (name !== 'request_sync') throw new Error(name); window.__asked++; setTimeout(() => { window.__row = { last_run: new Date().toISOString(), result: { admission: { created: 2, moved: 1 }, callsheet: { created: 1, updated: 1 } } }; }, 1000); return { error: null }; },
    };
  });
  await T('no sync_status table (migration 011 missing): no button', async () => {
    await page.evaluate(() => loadSyncStatus());
    if (await page.isVisible('#syncBtn')) throw new Error('visible');
  });
  await T('fresh status shows the time in green, an old one in red with a hint', async () => {
    await page.evaluate(() => { window.__row = { last_run: new Date().toISOString(), result: {} }; return loadSyncStatus(); });
    if (!await page.isVisible('#syncBtn') || !(await page.textContent('#syncState')).trim() || !/emerald/.test(await page.getAttribute('#syncState', 'class'))) throw new Error('fresh');
    await page.evaluate(() => { window.__row = { last_run: new Date(Date.now() - 600000).toISOString(), result: {} }; return loadSyncStatus(); });
    if (!/rose/.test(await page.getAttribute('#syncState', 'class')) || !await page.getAttribute('#syncBtn', 'title')) throw new Error('stale');
  });
  await T('one press asks once and reports the number of new or changed leads', async () => {
    await page.click('#syncBtn');
    await page.waitForFunction(() => /Synced: 5/.test(document.getElementById('toast').textContent), null, { timeout: 12000 });
    if (await page.evaluate(() => window.__asked) !== 1) throw new Error('asked ' + await page.evaluate(() => window.__asked));
    if (await page.isDisabled('#syncBtn')) throw new Error('button stays locked');
  });
  const miss = await page.evaluate(() => [...window.__missing]);
  log('MISSING', JSON.stringify(miss));
  const real = errors.filter(e => !/sheetjs|integrity/i.test(e));
  log('ERRORS', JSON.stringify(real));
  await browser.close();
  process.exit(real.length || miss.length ? 1 : 0);
})();
