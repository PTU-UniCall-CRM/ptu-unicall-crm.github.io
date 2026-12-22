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
    await upsertApplicantRecord({ ...get(), contract: 'Signed' });
    await admitApplicantToPTU();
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
  assert.deepStrictEqual(r, { shortReason: 'Docs Submitted', contract: ['Contract Sent', 1, true], badge: true, admitted: ['Admitted', ['Contract Sent', 'Admitted']], source: 'Telegram', heard: true });
  assert.deepStrictEqual(errors, []);
  console.log('OK rules'); await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
