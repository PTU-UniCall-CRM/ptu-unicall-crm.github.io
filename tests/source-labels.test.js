// Every intake path writes a label that analytics maps to a real source, never to Unknown.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const bad = await page.evaluate(() => {
    const paths = { 'Admission list': 'Admission list', 'Phone Inquiry': 'Phone call', 'Telegram': 'Telegram', 'Instagram': 'Instagram', 'Instagram Ads': 'Instagram Ads', 'Website': 'Website', 'OneDrive Excel': 'Excel import', 'Excel import': 'Excel import', 'Telegram Channel': 'Telegram' };
    const out = Object.entries(paths).filter(([k, v]) => sourceOf({ know_us: k }) !== v).map(([k]) => k);
    if (sourceOf({ know_us: 'garbage' }) !== 'Unknown') out.push('garbage');
    return out;
  });
  // Call Center changes the source of a view-only admission-list lead through the dossier dialog; the history keeps who, why and the old value
  const hist = await page.evaluate(async () => {
    currentStaffRole = 'call_center';
    const l = await upsertApplicantRecord({ name: 'Lst', phone_number: '+998901119911', know_us: 'Admission list', workflow_owner: 'admissions', admission_status: 'In review', custom_fields: { admission_list_id: 'L-1' } });
    openDossier(l.id); openSourceModal(l.id);
    document.getElementById('srcNew').value = 'Telegram'; document.getElementById('srcWhy').value = 'She wrote on the channel';
    document.querySelector('[data-act="saveSource"]').click();
    await new Promise(r => setTimeout(r, 400));
    const a = getApplicantById(l.id);
    return [a.know_us, a.custom_fields.source_changes.map(c => c.from + '>' + c.to + ':' + c.reason), a.name];
  });
  if (JSON.stringify(hist) !== JSON.stringify(['Telegram', ['Admission list>Telegram:She wrote on the channel'], 'Lst'])) bad.push('history ' + JSON.stringify(hist));
  console.log('wrong:', bad, errors.join('\n'));
  await browser.close();
  process.exit(bad.length || errors.length ? 1 : 0);
})();
