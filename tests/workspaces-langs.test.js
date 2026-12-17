const { open } = require('./lib');
const step = async (name, fn, errors) => { process.stderr.write('> ' + name + '\n'); const n = errors.length; try { await fn(); } catch (e) { errors.push(`STEP ${name} FAILED: ${e.message.split('\n')[0]}`); } if (errors.length > n) console.log('  !! ' + name); };
(async () => {
  const { browser, page, errors } = await open(); page.setDefaultTimeout(5000);
  for (const lang of ['en', 'uz', 'ru']) {
    console.log('== lang', lang);
    await step('lang', () => page.evaluate(l => setLanguage(l), lang), errors);
    for (const ws of ['call', 'dialer', 'admission', 'pipeline', 'analytics']) {
      await step('ws ' + ws, async () => { await page.evaluate(w => switchWorkspace(w), ws); await page.waitForTimeout(150); }, errors);
    }
    await step('pipeline table', async () => {
      await page.evaluate(() => switchWorkspace('pipeline'));
      await page.click('#applicantsTableHead [data-act=sort][data-key=score]');
      await page.selectOption('[data-act=pageSize]', '25').catch(() => {});
      await page.click('[data-act=colToggle]');
      await page.click('[data-act=colToggle]');
    }, errors);
    await step('kanban', async () => {
      await page.evaluate(() => setViewMode('kanban'));
      const cols = await page.evaluate(() => document.querySelectorAll('[data-drop]').length);
      if (cols < 6) throw new Error('kanban cols ' + cols);
      await page.evaluate(() => setViewMode('table'));
    }, errors);
    await step('palette', async () => {
      await page.keyboard.press('Control+k');
      await page.fill('#paletteInput', 'madina');
      await page.waitForTimeout(100);
      const items = await page.evaluate(() => uc2.palette.items.length);
      if (!items) throw new Error('no palette results');
      await page.keyboard.press('Tab'); await page.waitForTimeout(80);
      await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
      await page.waitForTimeout(80);
    }, errors);
    await step('dossier+audio', async () => {
      await page.evaluate(() => openDossier('demo-1'));
      await page.waitForTimeout(150);
      const has = await page.evaluate(() => !!document.querySelector('#dossierIntel [data-act=audioToggle]'));
      if (!has) throw new Error('no audio controls in dossier');
      await page.evaluate(() => closeModal('dossierModal'));
    }, errors);
    await step('outreach', async () => {
      await page.evaluate(() => openOutreach('demo-1', { channel: 'whatsapp' }));
      await page.waitForTimeout(100);
      const txt = await page.inputValue('#outreachText');
      if (!txt || /{{/.test(txt)) throw new Error('outreach text bad: ' + txt.slice(0, 60));
      await page.evaluate(() => closeUc2Modal('outreachModal'));
    }, errors);
    await step('merge', async () => {
      await page.evaluate(() => openMergeModal());
      await page.waitForTimeout(100);
      const g = await page.evaluate(() => uc2.merge.groups.length);
      if (!g) throw new Error('no dup groups in demo');
      await page.evaluate(() => closeUc2Modal('mergeModal'));
    }, errors);
    await step('import modal', async () => {
      await page.evaluate(() => openImportModal());
      await page.waitForTimeout(100);
      await page.evaluate(() => closeUc2Modal('importModal'));
    }, errors);
    await step('dialer', async () => {
      await page.evaluate(() => switchWorkspace('dialer'));
      await page.waitForTimeout(100);
      await page.click('[data-act=dialerStart]').catch(() => {});
      await page.waitForTimeout(1200);
      await page.keyboard.press('1').catch(() => {});
      await page.waitForTimeout(150);
      await page.evaluate(() => { if (uc2.dialer.running) dialerEndCall(); });
    }, errors);
    await step('analytics', async () => {
      await page.evaluate(() => switchWorkspace('analytics'));
      await page.waitForTimeout(250);
      const ch = await page.evaluate(() => Object.keys(uc2.charts).length);
      if (!ch) throw new Error('no charts built');
      await page.click('[data-act=range][data-range="7d"]');
      await page.waitForTimeout(100);
      await page.evaluate(() => switchWorkspace('pipeline'));
      const left = await page.evaluate(() => Object.keys(uc2.charts).length);
      if (left) throw new Error('charts not destroyed: ' + left);
    }, errors);
  }
  const missing = await page.evaluate(() => [...__missing]);
  console.log('MISSING KEYS', JSON.stringify(missing));
  console.log('ERRORS\n' + errors.join('\n'));
  process.exit(errors.length ? 1 : 0);
})();
