// Lead sources, source analytics, admin portal, 3 languages, 390px, hostile text.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const result = await page.evaluate(async () => {
    const evil = '<img src=x onerror="window.__xss=1">';
    switchWorkspace('admin');
    document.querySelector('[data-act="admAddSource"]').click();
    const rows = document.querySelectorAll('[data-src-row]');
    rows[rows.length - 1].querySelector('[data-k="name"]').value = evil;
    document.querySelector('[data-src-row] [data-k="spend"]').value = '500';
    document.getElementById('admTpl').value = 'Custom {{program}}';
    document.querySelector('[data-act="admSave"]').click();
    await new Promise(r => setTimeout(r, 200));
    const cfg = getCfg();
    const message = renderOutreachTemplate('intro', 'uz', { name: 'A', faculty_type: 'MSci Pharmacy' });
    switchWorkspace('call'); resetCallForm();
    const options = [...document.getElementById('formSource').options].map(o => o.value);
    const before = sourceStats(activeApplicants()).find(r => r.name === 'Campus visit')?.leads || 0;
    await upsertApplicantRecord({ name: 'Src', phone_number: '+998901112200', know_us: 'Campus visit', stage: 'Admitted', created_at: new Date().toISOString() });
    const campus = sourceStats(activeApplicants()).find(r => r.name === 'Campus visit');
    const langs = ['uz', 'ru', 'en'].map(l => {
      setLanguage(l); switchWorkspace('analytics'); renderAnalytics();
      const a = document.getElementById('anSources').textContent.includes(t('srcTitle'));
      switchWorkspace('admin');
      return a && document.getElementById('adminWorkspace').textContent.includes(t('admSave'));
    });
    return {
      'source saved with spend': cfg.sources[0].spend === 500 && cfg.sources.some(s => s.name === evil),
      'edited template used': message === 'Custom MSci Pharmacy',
      'new source offered on the intake form': options.includes(evil),
      'old values map to sources': sourceOf({ know_us: 'Instagram Ads' }) === 'Instagram' && sourceOf({ know_us: 'School Fair' }) === 'School visit' && sourceOf({ know_us: '' }) === 'Other',
      'admitted lead counted for its source': campus.leads === before + 1 && campus.admitted >= 1,
      'analytics and admin in 3 languages': langs.every(Boolean),
      'hostile name is inert': !window.__xss,
      'queue counts down to the callback': await (async () => {
        await upsertApplicantRecord({ name: 'Timer', phone_number: '+998901112211', priority: 'Urgent', callback_date: new Date(Date.now() - 90000).toISOString(), created_at: new Date().toISOString() });
        setLanguage('en'); switchWorkspace('dialer'); uc2.dialer.search = 'timer'; renderDialer();
        const el = document.querySelector('#dialerQueue [data-due]');
        return !!el && el.textContent.includes('late 01:3') && el.classList.contains('text-rose-600');
      })()
    };
  });
  await page.setViewportSize({ width: 390, height: 800 });
  for (const ws of ['admin', 'analytics']) {
    result[ws + ' fits 390px'] = await page.evaluate(k => { switchWorkspace(k); return document.documentElement.scrollWidth <= 392; }, ws);
  }
  result['no errors'] = errors.length === 0;
  const missing = await page.evaluate(() => [...__missing]);
  for (const [name, ok] of Object.entries(result)) console.log((ok ? 'ok   ' : 'FAIL ') + name);
  console.log('MISSING', JSON.stringify(missing));
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(result).every(Boolean) && !missing.length ? 0 : 1);
})();
