// "2026 intake" list: old-intake applicants stay out of the daily lists and counts, open in one click, and can be moved back.
const { open } = require('./lib');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(5000);
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };
  let id, before;
  await T('an intake applicant leaves the daily lists and counts', async () => {
    before = await page.evaluate(() => applicants.length);
    id = await page.evaluate(async () => {
      const a = applicants.find(x => !['Admitted', 'Rejected'].includes(x.stage));
      await upsertApplicantRecord({ ...a, custom_fields: { ...(a.custom_fields || {}), intake: '2026' } });
      return a.id;
    });
    const r = await page.evaluate(id => ({ n: applicants.length, inCur: applicants.some(a => a.id === id), inOld: intakeApplicants.some(a => a.id === id) }), id);
    if (r.n !== before - 1 || r.inCur || !r.inOld) throw new Error(JSON.stringify(r));
  });
  await T('the workspace opens in one click and lists it, with a working search', async () => {
    await page.evaluate(() => switchWorkspace('intake'));
    await page.waitForSelector('#intakeBody tr');
    if (await page.locator('#intakeBody [data-act=intakeMove]').count() < 1) throw new Error('no move button');
    await page.fill('#intakeSearch', 'zzzz-none'); await page.dispatchEvent('#intakeSearch', 'input'); await page.waitForTimeout(100);
    if (await page.locator('#intakeBody [data-act=intakeMove]').count() !== 0) throw new Error('search ignored');
    await page.fill('#intakeSearch', ''); await page.dispatchEvent('#intakeSearch', 'input');
  });
  await T('hostile text is inert', async () => {
    await page.evaluate(async id => { const a = intakeApplicants.find(x => x.id === id); await upsertApplicantRecord({ ...a, first_name: '<img src=x onerror=window.__pwn=1>' }); renderIntake(); }, id);
    if (await page.evaluate(() => window.__pwn)) throw new Error('executed');
  });
  await T('move to current work puts it back in the daily list', async () => {
    await page.click(`#intakeBody [data-act=intakeMove][data-id="${id}"]`); await page.waitForTimeout(400);
    const r = await page.evaluate(id => ({ cur: applicants.some(a => a.id === id), old: intakeApplicants.some(a => a.id === id), n: applicants.length }), id);
    if (!r.cur || r.old || r.n !== before) throw new Error(JSON.stringify(r));
  });
  const miss = await page.evaluate(() => [...window.__missing]);
  log('MISSING', JSON.stringify(miss));
  const real = errors.filter(e => !/sheetjs|integrity/i.test(e));
  log('ERRORS', JSON.stringify(real));
  await browser.close();
  process.exit(real.length || miss.length ? 1 : 0);
})();
