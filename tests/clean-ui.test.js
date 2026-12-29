// Clean workspace: the four main views, badges, Call Desk drawer, docked Call Review, filters. Uses real clicks.
const { open } = require('./lib');
const assert = require('assert');
(async () => {
  const { browser, page, errors } = await open({ viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(5000);
  let dialogs = [], accept = true;
  page.on('dialog', d => { dialogs.push(d.message()); return accept ? d.accept() : d.dismiss(); });
  const shown = sel => page.locator(sel).isVisible();
  const lookup = async q => { await page.fill('#screenPopInput', q); await page.click('#screenPopResults button'); };

  // four views, one at a time, all nodes mounted
  const views = { workspaceTabCall: 'callCenterWorkspace', workspaceTabPipeline: 'pipelineWorkspace', workspaceTabInbox: 'igWorkspace', navReview: 'reviewModal' };
  for (const [tab, view] of Object.entries(views)) {
    await page.click('#' + tab);
    for (const other of Object.values(views)) assert.strictEqual(await shown('#' + other), other === view, `${tab}: ${other}`);
    assert.strictEqual(await page.getAttribute('#' + tab, 'aria-selected'), 'true');
    assert.strictEqual(await page.locator('#workspaceNavigation [aria-selected=true]').count(), 1, 'one active tab');
    assert.strictEqual(await shown('#kpiStrip'), tab === 'workspaceTabPipeline');
  }

  // badges
  assert.strictEqual(await page.textContent('#igWorkspaceBadge'), String(await page.evaluate(() => igUnread())));
  assert.strictEqual(await page.textContent('#reviewBadge'), String(await page.evaluate(() => callRecordings.filter(r => reviewStatusOf(r) === 'unreviewed').length)));
  assert.notStrictEqual(await page.textContent('#reviewBadge'), '0');

  // leaving Call Review with unsaved edits asks first
  await page.locator('#reviewList [data-act=rvOpen]').first().click();
  await page.fill('#rvTranscript', 'changed');
  accept = false; dialogs = [];
  await page.click('#workspaceTabCall');
  assert.strictEqual(dialogs.length, 1);
  assert.ok(await shown('#reviewModal'), 'declined: the review stays open');
  accept = true;
  await page.click('#workspaceTabCall');
  assert.ok(await shown('#callCenterWorkspace') && !(await shown('#reviewModal')));

  // the drawer starts closed and the Save button is on screen
  assert.ok(!(await shown('#formOperator')) && !(await shown('#formSource')));
  const save = page.locator('button[type=submit][form=callLogForm]');
  const inView = async () => { const b = await save.boundingBox(); return b.y + b.height <= 768; };
  await page.evaluate(() => window.scrollTo(0, 0));
  assert.ok(await inView(), 'Save visible without scrolling');

  // a trust alert shows while the drawer is closed
  await page.evaluate(() => { window.__risk = window.riskBannerHtml; window.riskBannerHtml = () => '<div role="alert">risk</div>'; });
  await lookup('madina');
  assert.ok(await shown('#popRisk [role=alert]'), 'alert outside the drawer');
  assert.ok(!(await shown('#popOps')));
  assert.ok(await inView(), 'Save visible with a candidate open');
  await page.evaluate(() => { window.riskBannerHtml = window.__risk; });

  // drawer fields belong to the form: saved, and cleared by New Inquiry
  const id = await page.inputValue('#formCandidateId');
  await page.click('#callMore > summary');
  await page.fill('#formOperator', 'Drawer Op');
  await page.selectOption('#formReply', 'Confirmed');
  await page.fill('#formNotes', 'from the drawer test');
  await save.click();
  await page.waitForFunction(x => getApplicantById(x).operator_name === 'Drawer Op', id);
  assert.deepStrictEqual(await page.evaluate(x => { const a = getApplicantById(x); return [a.reply, a.call_history[0].note]; }, id), ['Confirmed', 'from the drawer test']);

  // Enter in a parent field saves that field and does not log a call
  const calls = () => page.evaluate(x => getApplicantById(x).call_history.length, id);
  const before = await calls();
  await page.fill('#popOps [data-field=parent_name]', 'Ona');
  await page.press('#popOps [data-field=parent_name]', 'Enter');
  await page.locator('#popOps [data-field=parent_name]').blur().catch(() => {});
  await page.waitForFunction(x => getApplicantById(x).parent_name === 'Ona', id);
  assert.strictEqual(await calls(), before);

  // result buttons log one call each and never submit the form
  for (const [key, label] of [['dispInterested', 'Answered - Interested'], ['dispCallback', 'Callback Scheduled'], ['dispDocs', 'Documents Missing'], ['dispNoAnswer', 'No Answer (Retry)']]) {
    const n = await calls();
    await page.click(`#callDispositions [data-i18n=${key}]`);
    await page.waitForFunction(([x, c]) => getApplicantById(x).call_history.length > c, [id, n]);
    assert.strictEqual(await calls(), n + 1);
    assert.strictEqual(await page.evaluate(x => getApplicantById(x).call_history[0].disposition, id), label);
  }

  // new inquiry
  await page.click('[data-i18n=newInquiryBtn]');
  assert.deepStrictEqual([await page.inputValue('#formReply'), await page.inputValue('#formCandidateId'), await page.innerHTML('#popOps')], ['', '', '']);
  const count = await page.evaluate(() => applicants.length);
  await page.fill('#formName', '<img src=x onerror="window.__xss=1">');
  await page.fill('#formPhone', '+998901110099');
  await save.click();
  await page.waitForFunction(n => applicants.length === n + 1, count);
  await page.fill('#screenPopInput', '901110099');
  assert.strictEqual(await page.evaluate(() => window.__xss), undefined);

  // a filter inside the closed drawer is still announced
  await page.click('#workspaceTabPipeline');
  assert.ok(!(await shown('#moreFiltersCount')));
  await page.click('#moreFilters > summary');
  await page.selectOption('#filterIelts', 'has_ielts');
  await page.waitForFunction(() => document.getElementById('moreFiltersCount').textContent === '1');
  await page.click('#moreFilters > summary');
  assert.ok(await shown('#moreFiltersCount'));
  await page.evaluate(() => { document.getElementById('filterIelts').value = ''; onFilterChange(); });

  // roles
  const tabs = role => page.evaluate(r => { currentStaffRole = r; renderWorkspaceNavigation(); return [...document.querySelectorAll('#workspaceNavigation [role=tab]:not(.hidden)')].map(b => b.id.replace('workspaceTab', '')); }, role);
  assert.deepStrictEqual(await tabs('call_center'), ['Call', 'Dialer', 'Pipeline', 'Inbox', 'navReview', 'Intake', 'Report']);
  assert.deepStrictEqual(await tabs('admissions'), ['Admission', 'Pipeline', 'Inbox', 'navReview', 'Intake', 'Report']);
  assert.strictEqual((await tabs('admin')).length, 10);

  // languages: labels change, nothing is cut off in the sidebar
  const seen = new Set();
  for (const lang of ['uz', 'ru', 'en']) {
    await page.click('#lang-' + lang);
    for (const sel of ['#workspaceTabCallText', '#workspaceTabPipelineText', '#navMore', '#callMore > summary', '#moreFilters summary span', '#ccRequestsTitleTxt']) {
      const text = await page.textContent(sel);
      assert.ok(text.trim() && !seen.has(sel + text), `${lang} ${sel}: ${text}`);
      seen.add(sel + text);
    }
    assert.ok(await page.evaluate(() => { const n = document.getElementById('workspaceNavigation'); return n.scrollWidth <= n.clientWidth; }), lang + ' sidebar fits');
  }

  // phone and small laptop widths
  for (const width of [390, 1024]) {
    await page.setViewportSize({ width, height: 800 });
    for (const tab of Object.keys(views)) {
      await page.click('#' + tab);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${tab} fits ${width}px`);
      if (tab === 'navReview') await page.click('[data-act=rvClose]');
    }
  }

  const missing = await page.evaluate(() => [...__missing]);
  console.log('MISSING', JSON.stringify(missing), 'ERRORS', JSON.stringify(errors));
  assert.deepStrictEqual([missing, errors], [[], []]);
  await browser.close();
  console.log('clean-ui.test.js OK');
})().catch(e => { console.error(e); process.exit(1); });
