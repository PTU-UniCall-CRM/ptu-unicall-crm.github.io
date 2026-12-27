// Admissions desk: one-click tabs, filter buttons, inner exam invite, reminders and the suggested next step (Demo Mode).
const { open } = require('./lib');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(5000);
  page.on('dialog', d => d.accept('Failed the written part'));
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };
  const ev = fn => page.evaluate(fn);
  const soon = h => new Date(Date.now() + h * 3600e3);
  const local = d => new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);

  await ev(() => switchWorkspace('admission'));
  await ev(() => { document.getElementById('admissionQueueFilter').value = 'all'; renderAdmissionWorkspace(); });
  const id = await ev(() => { const a = getAdmissionQueue().find(x => STAGE_RANK[x.stage] < 3 && x.workflow_owner === 'admissions') || getAdmissionQueue().find(x => STAGE_RANK[x.stage] < 3); selectAdmissionApplicant(a.id); return a.id; });

  await T('one tab at a time, no vertical scroll needed for the tab bar', async () => {
    for (const k of ['docs', 'contract', 'notes', 'history', 'ask']) {
      await page.click(`#admTabBar [data-tab=${k}]`);
      const shown = await ev(() => [...document.querySelectorAll('#admissionDeskContent [data-dtab]')].filter(e => !e.classList.contains('hidden')).map(e => e.dataset.dtab));
      if (shown.join() !== k) throw new Error(k + ' shows ' + shown);
    }
    await page.click('#admTabBar [data-tab=contract]');
    if (await ev(() => uc2.admTab) !== 'contract') throw new Error('tab not remembered');
  });
  await T('decision buttons stay in the pinned header on every tab', async () => {
    for (const k of ['notes', 'history']) {
      await page.click(`#admTabBar [data-tab=${k}]`);
      if (!await page.isVisible('#admissionDeskContent button[data-i18n=admIssue]')) throw new Error('issue button hidden on ' + k);
    }
    await page.click('#admTabBar [data-tab=contract]');
  });
  await T('invite needs a future date, then sets stage, exam and event', async () => {
    await page.click('[data-act=examInvite]');
    if (await ev(() => getApplicantById(selectedAdmissionId).custom_fields?.exam)) throw new Error('invited without a date');
    await page.fill('#admExamAt', local(soon(-2)));
    await page.click('[data-act=examInvite]');
    if (await ev(() => getApplicantById(selectedAdmissionId).custom_fields?.exam)) throw new Error('invited with a past date');
    const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1); tomorrow.setHours(12, 0, 0, 0); // a calendar day ahead at any hour of the run, not 30 h ahead
    await page.fill('#admExamAt', local(tomorrow));
    await page.click('[data-act=examInvite]');
    await page.waitForTimeout(300);
    const a = await ev(() => { const x = getApplicantById(selectedAdmissionId); return { stage: x.stage, exam: x.custom_fields.exam, ev: x.workflow_events[0].action, owner: x.workflow_owner }; });
    if (a.stage !== 'Exam/Interview' || a.exam.status !== 'Invited' || !/Invited to inner exam/.test(a.ev)) throw new Error(JSON.stringify(a));
  });
  await T('exam tomorrow and unconfirmed shows "call to confirm", floats to the top and has its filter', async () => {
    await ev(() => { document.getElementById('admissionQueueFilter').value = 'exams'; renderAdmissionWorkspace(); });
    const due = await ev(() => examDue(getApplicantById(selectedAdmissionId)));
    const chip = await page.locator('#admissionQueueList').innerText();
    const nba = await ev(() => t(nextBestAction(getApplicantById(selectedAdmissionId)).key, nextBestAction(getApplicantById(selectedAdmissionId)).vars));
    if (!['confirm', 'tomorrow'].includes(due) || !/confirm|Exam tomorrow/i.test(chip) || !/tomorrow|confirm/i.test(nba)) throw new Error([due, chip, nba].join(' | '));
  });
  await T('reminder moves with the clock: today, then result due', async () => {
    const r = await ev(() => { const a = getApplicantById(selectedAdmissionId); const mk = ms => ({ ...a, custom_fields: { exam: { at: new Date(Date.now() + ms).toISOString(), status: 'Confirmed' } } });
      return [examDue(mk(3 * 36e5)), examDue(mk(-36e5)), examDue(mk(5 * 864e5)), examDue({ ...mk(3 * 36e5), stage: 'Rejected' })]; });
    // 3 h ahead is today unless it is after 21:00, then it is tomorrow
    if (!['today', 'tomorrow'].includes(r[0]) || r[1] !== 'result' || r[2] !== '' || r[3] !== '') throw new Error(JSON.stringify(r));
  });
  await T('result buttons: Passed suggests the contract, Not passed suggests rejection, No-show a new date', async () => {
    await page.click('[data-act=examResult][data-r=Passed]'); await page.waitForTimeout(250);
    if (!/contract/i.test(await page.locator('#admExamNext').innerText())) throw new Error('no contract suggestion');
    await page.click('[data-act=examResult][data-r="No-show"]'); await page.waitForTimeout(250);
    if (!/date/i.test(await page.locator('#admExamNext').innerText())) throw new Error('no date suggestion');
    await page.click('[data-act=examResult][data-r="Not passed"]'); await page.waitForTimeout(250);
    await page.click('[data-act=examNext]'); await page.waitForTimeout(400);
    const a = await ev(() => { const x = getApplicantById(selectedAdmissionId); return { stage: x.stage, lost: x.custom_fields._lost, notes: x.admission_notes }; });
    if (a.stage !== 'Rejected' || a.lost !== 'not_eligible' || !/\[Rejection\] Failed the written part/.test(a.notes)) throw new Error(JSON.stringify(a));
  });
  await T('filter buttons switch the queue and show the active one', async () => {
    await page.click('#admFilterBar [data-v=rejected]');
    if (await ev(() => document.getElementById('admissionQueueFilter').value) !== 'rejected') throw new Error('filter value');
    if (await page.getAttribute('#admFilterBar [data-v=rejected]', 'aria-pressed') !== 'true') throw new Error('not pressed');
    await page.click('#admFilterBar [data-v=docs]');
  });
  await T('invitation text is built for every language', async () => {
    const r = await ev(() => ['uz', 'ru', 'en'].map(l => I18N_V2[l].examInviteText.includes('{name}') && I18N_V2[l].exs_NotPassed.length > 0));
    if (r.includes(false)) throw new Error(JSON.stringify(r));
  });
  const miss = await ev(() => [...window.__missing]);
  log('MISSING', JSON.stringify(miss));
  const real = errors.filter(e => !/sheetjs|integrity/i.test(e));
  log('ERRORS', JSON.stringify(real));
  await browser.close();
  process.exit(real.length || miss.length ? 1 : 0);
})();
