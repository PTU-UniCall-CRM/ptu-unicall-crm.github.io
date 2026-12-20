const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(4000);
  await page.evaluate(() => { currentStaffRole = 'call_center'; renderWorkspaceNavigation(); switchWorkspace('dialer'); });
  await page.waitForTimeout(200);
  const id = await page.evaluate(() => uc2.dialer.id);
  const before = await page.evaluate(i => ({ h: getApplicantById(i).call_history.length, cb: getApplicantById(i).callback_date, st: getApplicantById(i).stage }), id);
  await page.click('[data-act=dialerStart]'); await page.waitForTimeout(2200);
  const timer = await page.evaluate(() => document.getElementById('dialerTimer')?.textContent || document.body.innerText.match(/\d\d:\d\d/)?.[0]);
  await page.keyboard.press('3'); await page.waitForTimeout(400);
  const after = await page.evaluate(i => { const a = getApplicantById(i); const h = a.call_history[0]; return { h: a.call_history.length, cb: a.callback_date, st: a.stage, last: { outcome: h.outcome, dur: h.duration_sec, op: h.operator }, score: a.lead_score }; }, id);
  console.log({ id, timer, before, after });
  // wrong number
  const id2 = await page.evaluate(() => uc2.dialer.id);
  await page.click('[data-act=dialerStart]'); await page.waitForTimeout(600); await page.keyboard.press('6'); await page.waitForTimeout(300);
  console.log(await page.evaluate(i => ({ phone_status: getApplicantById(i).phone_status, stage: getApplicantById(i).stage }), id2));
  // not interested must not use guarded stage for call center
  const id3 = await page.evaluate(() => uc2.dialer.id);
  await page.click('[data-act=dialerStart]'); await page.waitForTimeout(600); await page.keyboard.press('5'); await page.waitForTimeout(300);
  console.log(await page.evaluate(i => ({ stage: getApplicantById(i).stage, prio: getApplicantById(i).priority, cb: getApplicantById(i).callback_date }), id3));
  // call center cannot drag into a guarded stage
  await page.evaluate(() => { switchWorkspace('pipeline'); moveToColumn('demo-3', 'signed'); });
  await page.waitForTimeout(200);
  console.log(await page.evaluate(() => ({ st: getApplicantById('demo-3').stage, toast: document.getElementById('toast').textContent })));
  // 1.3: a double press or a held key dispositions one lead only
  await page.evaluate(() => { switchWorkspace('dialer'); });
  await page.waitForTimeout(700);
  const calls = () => page.evaluate(() => applicants.reduce((n, a) => n + (a.call_history || []).length, 0));
  const n0 = await calls();
  await page.keyboard.press('1'); await page.keyboard.press('1'); await page.waitForTimeout(700);
  await page.keyboard.down('1'); await page.waitForTimeout(700); await page.keyboard.down('1'); await page.keyboard.up('1'); await page.waitForTimeout(300);
  const added = (await calls()) - n0;
  if (added !== 2) errors.push('FAIL 1.3 expected 2 dispositions, got ' + added);
  console.log(errors);
  process.exit(errors.length ? 1 : 0);
})();
