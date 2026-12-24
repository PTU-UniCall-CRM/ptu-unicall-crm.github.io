// Deep source analytics panel: shows first on Analytics, rows add up, 3 languages.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const r = await page.evaluate(() => {
    const out = {};
    for (const l of ['uz', 'ru', 'en']) {
      setLanguage(l); switchWorkspace('analytics'); renderAnalytics();
      const d = document.getElementById('anDeep');
      out[l] = !!d && d.nextElementSibling === document.getElementById('anKpis') && /✓/.test(d.innerText) && d.querySelectorAll('canvas').length === 4 && !/undefined|\{[a-z]+\}/.test(d.innerText);
    }
    const s = deepSourceStats(rangeBounds());
    out.sum = s.list.reduce((n, x) => n + x.raw, 0) === s.raw.length;
    return out;
  });
  console.log(r, errors.join('\n'));
  await browser.close();
  process.exit(Object.values(r).every(Boolean) && !errors.length ? 0 : 1);
})();
