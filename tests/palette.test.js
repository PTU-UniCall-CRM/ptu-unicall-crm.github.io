const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(4000);
  for (const lang of ['uz', 'en']) {
    await page.evaluate(l => setLanguage(l), lang);
    await page.keyboard.press('Control+k'); await page.waitForTimeout(80);
    await page.keyboard.type('+99893555'); await page.waitForTimeout(150);
    const r = await page.evaluate(() => ({ kinds: uc2.palette.items.map(i => i.kind + ':' + (i.label || '')).slice(0, 4) }));
    console.log(lang, JSON.stringify(r));
    await page.screenshot({ path: require('os').tmpdir()+'/s_pal_'+lang+'.png' });
    await page.keyboard.press('Tab'); await page.waitForTimeout(100);
    console.log(' mode', await page.evaluate(() => uc2.palette.mode + ' ' + uc2.palette.items.length));
    await page.keyboard.press('Escape'); await page.waitForTimeout(80);
    console.log(' after esc1', await page.evaluate(() => uc2.palette.mode + ' open=' + uc2.palette.open));
    await page.keyboard.press('Escape'); await page.waitForTimeout(80);
    console.log(' after esc2 open=', await page.evaluate(() => uc2.palette.open));
  }
  // action: set callback 1h via palette number key
  await page.keyboard.press('Control+k'); await page.keyboard.type('madina'); await page.waitForTimeout(100);
  await page.keyboard.press('Tab'); await page.waitForTimeout(100);
  const labels = await page.evaluate(() => uc2.palette.items.map(i => i.label));
  console.log(labels);
  const idx = labels.findIndex(l => /Docs Submitted/.test(l));
  await page.keyboard.press(String(idx + 1)); await page.waitForTimeout(400);
  console.log(await page.evaluate(() => applicants.filter(a => /Madina/.test(a.name)).map(a => a.applicant_id + ' ' + a.stage)));
  console.log(errors);
  process.exit(errors.length ? 1 : 0);
})();
