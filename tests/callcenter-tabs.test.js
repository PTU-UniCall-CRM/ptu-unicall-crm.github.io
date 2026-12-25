// Call Center desk (Power Dialer): one tab at a time, remembered tab, school field saved in custom_fields (Demo Mode).
const { open } = require('./lib');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(5000);
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };
  await page.evaluate(() => switchWorkspace('dialer'));
  await page.waitForSelector('#dialerPane [data-act=callTabGo]');
  await T('one tab at a time; the call button and outcome buttons are outside the tabs', async () => {
    for (const k of ['call', 'profile', 'history', 'ai']) {
      await page.click(`#dialerPane [data-act=callTabGo][data-tab=${k}]`);
      const shown = await page.evaluate(() => [...new Set([...document.querySelectorAll('#dialerPane [data-ctab]')].filter(e => !e.classList.contains('hidden')).map(e => e.dataset.ctab))]);
      if (shown.join() !== k) throw new Error(k + ' shows ' + shown);
      if (!await page.isVisible('#dialerStart') || !await page.isVisible('#dialerPane h3')) throw new Error('call controls or header hidden on ' + k);
    }
    if (await page.evaluate(() => localStorage.getItem('unicall_call_tab')) !== 'ai') throw new Error('tab not remembered');
  });
  await T('the chosen tab survives choosing another applicant', async () => {
    await page.evaluate(() => { const q = dialerQueue(); dialerSelect(q[1] ? q[1].id : q[0].id); });
    const on = await page.evaluate(() => document.querySelector('#dialerPane [data-act=callTabGo][aria-selected=true]').dataset.tab);
    if (on !== 'ai') throw new Error('tab ' + on);
  });
  await T('school is saved in custom_fields and offered to the next applicant', async () => {
    await page.click('#dialerPane [data-act=callTabGo][data-tab=profile]');
    const id = await page.evaluate(() => uc2.dialer.id);
    await page.fill('#dialerPane input[data-field=school]', 'Test school 7');
    await page.dispatchEvent('#dialerPane input[data-field=school]', 'change');
    await page.waitForTimeout(400);
    const r = await page.evaluate(id => ({ s: getApplicantById(id).custom_fields.school, opt: [...document.querySelectorAll('#schoolList option')].map(o => o.value) }), id);
    if (r.s !== 'Test school 7' || !r.opt.includes('Test school 7')) throw new Error(JSON.stringify(r));
  });
  await T('school visits: bad rows are refused, a good one is listed with totals and offered as a school name', async () => {
    await page.evaluate(() => switchWorkspace('visits'));
    await page.waitForSelector('#visBody');
    await page.fill('#visSchool', 'Bukhara school'); await page.fill('#visVisitors', '10'); await page.fill('#visForms', '11');
    await page.click('[data-act=visitAdd]'); await page.waitForTimeout(200);
    if (await page.evaluate(() => schoolVisits.length) !== 0) throw new Error('forms above visitors accepted');
    await page.fill('#visForms', '4');
    await page.click('[data-act=visitAdd]'); await page.waitForTimeout(300);
    const r = await page.evaluate(() => ({ rows: document.querySelectorAll('#visBody tr').length, total: document.getElementById('visTotal').textContent, opt: [...document.querySelectorAll('#schoolList option')].map(o => o.value) }));
    if (r.rows !== 1 || !/1 visits? · 10 visitors · 4 forms \(40%\)/.test(r.total) || !r.opt.includes('Bukhara school')) throw new Error(JSON.stringify(r));
  });
  await T('admissions cannot open school visits', async () => {
    const roles = await page.evaluate(() => WS_DEFS.find(w => w.key === 'visits').roles);
    if (roles.includes('admissions')) throw new Error(roles.join());
  });
  const miss = await page.evaluate(() => [...window.__missing]);
  log('MISSING', JSON.stringify(miss));
  const real = errors.filter(e => !/sheetjs|integrity/i.test(e));
  log('ERRORS', JSON.stringify(real));
  await browser.close();
  process.exit(real.length || miss.length ? 1 : 0);
})();
