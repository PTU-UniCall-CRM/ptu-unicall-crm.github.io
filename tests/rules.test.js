// Contract / admission without full documents needs a written reason; the lead source is set once.
const assert = require('assert');
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const r = await page.evaluate(async () => {
    const id = applicants[0].id, get = () => getApplicantById(id), out = {};
    await upsertApplicantRecord({ ...get(), stage: 'Docs Submitted', reply: 'Confirmed', contract: '', admission_checklist: {}, stage_exceptions: [], know_us: 'Telegram' });
    selectedAdmissionId = id;
    window.confirm = () => true;
    window.prompt = () => 'short';
    await issueAdmissionContract();
    out.shortReason = get().stage;
    window.prompt = () => 'Passport arrives next week by courier';
    await issueAdmissionContract();
    out.contract = [get().stage, get().stage_exceptions.length, get().workflow_tasks.some(x => x.to_team === 'admissions' && x.status === 'open' && x.due_at)];
    switchWorkspace('admission');
    out.badge = document.getElementById('admissionStageBadge').textContent.includes(t('waiverBadge'));
    await upsertApplicantRecord({ ...get(), contract: '' });
    await admitApplicantToPTU();
    out.noContract = get().stage;
    await upsertApplicantRecord({ ...get(), contract: 'Issued' });
    window.confirm = () => false;
    await admitApplicantToPTU();
    out.notConfirmed = [get().stage, get().contract];
    window.confirm = () => true;
    await admitApplicantToPTU();
    out.signed = [get().contract, get().workflow_events[0].note.includes('incomplete')];
    out.admitted = [get().stage, get().stage_exceptions.map(x => x.to_stage)];
    currentStaffRole = 'call_center';
    await upsertApplicantRecord({ ...get(), know_us: 'Website' });
    out.source = get().know_us;
    currentStaffRole = 'admin';
    await upsertApplicantRecord({ ...get(), comment: 'Heard about us: Instagram' });
    uc2.range = { key: 'custom', from: '2000-01-01', to: '2100-01-01' };
    switchWorkspace('analytics');
    out.heard = document.getElementById('anSources').textContent.includes(t('srcHeard'));
    return out;
  });
  assert.deepStrictEqual(r, { shortReason: 'Docs Submitted', contract: ['Contract Sent', 1, true], badge: true, noContract: 'Contract Sent', notConfirmed: ['Contract Sent', 'Issued'], signed: ['Signed', true], admitted: ['Admitted', ['Contract Sent']], source: 'Telegram', heard: true });
  const r2 = await page.evaluate(async () => {
    const out = {}, get = id => getApplicantById(id), wait = () => new Promise(r => setTimeout(r, 100));
    // admission-list lead: Call Center views only, until Admissions sends it back
    const l = await upsertApplicantRecord({ name: 'List', phone_number: '+998901112299', know_us: 'Website', workflow_owner: 'admissions', admission_status: 'In review', custom_fields: { admission_list_id: 'L1' } });
    currentStaffRole = 'call_center';
    out.viewOnly = [await patchApplicant(l.id, { comment: 'x' }), leadBadges(get(l.id)).includes(t('listBadgeView'))];
    currentStaffRole = 'admin';
    await patchApplicant(l.id, { workflow_owner: 'call_center' });
    currentStaffRole = 'call_center';
    out.returned = !!(await patchApplicant(l.id, { comment: 'x' }));
    currentStaffRole = 'admin';
    // rules: new lead and stage change
    await saveCfg({ ...getCfg(), sources: [{ name: 'Website', months: { '2026-04': 300, bad: 5 } }], routing: [
      { on: 'new', when: { source: 'Website' }, set: { workflow_owner: 'admissions', task: 'Call parents' } },
      { on: 'stage', when: { stage: 'Docs Submitted' }, set: { priority: 'Urgent' } }, { on: 'stage', when: {}, set: { priority: 'Low' } }] });
    const n = await upsertApplicantRecord({ name: 'New', phone_number: '+998901112288', know_us: 'Website' });
    out.newRule = [n.workflow_owner, n.admission_status, n.workflow_tasks[0].title, n.workflow_tasks[0].to_team];
    out.stageRule = [(await patchApplicant(n.id, { comment: 'y' })).priority, (await patchApplicant(n.id, { stage: 'Docs Submitted' })).priority, getCfg().routing.length];
    // spend is per month, spread over its days
    out.spend = [spendIn(getCfg().sources[0].months, { from: new Date(2026, 3, 1), to: new Date(2026, 3, 10, 23, 59, 59, 999) }), spendIn(getCfg().sources[0].months, { from: new Date(2026, 4, 1), to: new Date(2026, 4, 30) })];
    // rejection needs a coded reason
    selectedAdmissionId = n.id; switchWorkspace('admission');
    window.prompt = () => 'Too expensive';
    await rejectApplicantFromAdmission();
    out.noReason = get(n.id).stage;
    document.getElementById('admLost').value = 'fee';
    await rejectApplicantFromAdmission();
    out.reject = [get(n.id).stage, get(n.id).custom_fields._lost];
    uc2.range = { key: 'custom', from: '2000-01-01', to: '2100-01-01' };
    out.langs = ['uz', 'ru', 'en'].every(l2 => { setLanguage(l2); switchWorkspace('analytics'); renderAnalytics(); return document.getElementById('anSources').textContent.includes(t('lost_fee')); });
    // import log card: numbers, reasons, hostile text
    supabaseClient = {}; importLog.rows = [{ created_at: new Date().toISOString(), total: 5, created: 1, moved: 0, existing: 3, invalid: 1, problems: [{ row: 5, reason: 'no_phone' }, { row: '<img src=x onerror="window.__xss=1">', reason: '<b>x</b>' }] }];
    const box = document.createElement('div'); box.innerHTML = importLogHtml((h, b) => b.join());
    out.log = [box.textContent.includes(t('il_no_phone')), !!box.querySelector('img, b'), !!window.__xss]; supabaseClient = null;
    // draft: staff keep the published settings, the preview shows the draft
    await cfgDraftSave({ ...getCfg(), programmes: ['Draft programme'] });
    out.draft = [getCfg().programmes.includes('Draft programme'), JSON.parse(localStorage.getItem('unicall_config')).programmes.includes('Draft programme')];
    await wait();
    return out;
  });
  assert.deepStrictEqual(r2, { viewOnly: [null, true], returned: true, newRule: ['admissions', 'In review', 'Call parents', 'admissions'], stageRule: ['Normal', 'Urgent', 2], spend: [100, 0],
    noReason: 'Docs Submitted', reject: ['Rejected', 'fee'], langs: true, log: [true, false, false], draft: [false, false] });
  const go = async q => { await page.goto(page.url().split('?')[0] + q); await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0); };
  await go('?preview=1');
  assert.deepStrictEqual(await page.evaluate(() => [getCfg().programmes, JSON.parse(localStorage.getItem('unicall_config')).programmes.includes('Draft programme'), document.getElementById('pageBar').textContent.includes(t('pvBar'))]), [['Draft programme'], false, true]);
  await page.click('#workspaceTabAdmin'); await page.waitForURL(/admin=1/); await page.waitForFunction(() => typeof adm !== 'undefined' && adm.draft && cfgDraft);
  await page.setViewportSize({ width: 390, height: 844 });
  assert.deepStrictEqual(await page.evaluate(() => [currentWorkspace, adm.draft.programmes, getComputedStyle(document.getElementById('workspaceNavigation')).display, document.documentElement.scrollWidth <= 390]), ['admin', ['Draft programme'], 'none', true]);
  await page.click('[data-act="admSave"]'); await page.waitForFunction(() => cfgDraft === null);
  assert.deepStrictEqual(await page.evaluate(() => [getCfg().programmes, [...window.__m || []]]), [['Draft programme'], []]);
  assert.deepStrictEqual(errors.filter(e => !e.includes('Call Center can only view it')), []); // the refusal above is logged on purpose
  console.log('OK rules'); await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
