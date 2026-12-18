// Call review: paging past 10, filters, draft / approve / reject, applicant sync, XSS, 3 languages, 390px.
const assert = require('assert');
const { open } = require('./lib');

(async () => {
  const { browser, page, errors } = await open();
  page.on('dialog', d => d.accept());
  const id = await page.evaluate(() => {
    const a = applicants.find(x => !x.archived);
    for (let i = 0; i < 45; i++) callRecordings.push({ id: 'rv-' + i, source_hash: 'h' + i, file_name: `call-${i}.wav`, applicant_row_id: a.id,
      recorded_at: new Date(Date.now() - i * 60000).toISOString(), detected_language: i % 2 ? 'RU' : 'UZ', transcript: 'Operator: salom',
      detected_program: 'MSci Pharmacy', call_summary: { text: 'asked about fees' } });
    callRecordings.push({ id: 'evil', source_hash: 'evil', recorded_at: new Date(Date.now() + 1000).toISOString(), transcript: '<img src=x onerror="window.__xss=1">',
      telegram: { first_name: '<img src=x onerror="window.__xss=2">', username: '"><svg onload=window.__xss=3>' }, detected_program: '"><img src=x onerror="window.__xss=4">' });
    return a.id;
  });
  const listed = () => page.locator('#reviewList [data-act="rvOpen"]').count();
  await page.click('[data-act="openReview"]');
  await page.waitForSelector('#reviewList [data-act="rvOpen"]');
  assert.strictEqual(await listed(), 20);
  await page.click('[data-act="rvMore"]');
  await page.waitForFunction(() => document.querySelectorAll('#reviewList [data-act="rvOpen"]').length === 40);

  await page.click('#reviewList [data-rec="evil"]');
  await page.waitForTimeout(300);
  assert.strictEqual(await page.evaluate(() => window.__xss), undefined, 'hostile text stayed inert');

  await page.fill('[data-act="rvSearch"]', 'call-3.wav');
  await page.waitForFunction(() => document.querySelectorAll('#reviewList [data-act="rvOpen"]').length === 1);
  await page.click('#reviewList [data-rec="rv-3"]');
  assert.ok(await page.locator('#reviewDetail [data-audio="play"]').count(), 'player present');
  await page.fill('#reviewDetail [data-field="program"]', 'BSc Industrial Pharmacy');
  await page.fill('#reviewDetail [data-field="applicant_name"]', 'Ali Valiyev');
  await page.fill('#rvTranscript', 'Operator: Assalomu alaykum');
  await page.click('[data-action="draft"]');
  await page.waitForFunction(() => findRec('rv-3').review_status === 'edited');
  let rec = await page.evaluate(() => findRec('rv-3'));
  assert.deepStrictEqual(rec.edited_fields.sort(), ['applicant_name', 'program', 'transcript']);
  assert.strictEqual(rec.ai_original.transcript, 'Operator: salom', 'AI original kept');

  await page.click('[data-action="approve"]');
  await page.waitForFunction(() => findRec('rv-3').review_status === 'approved');
  const a = await page.evaluate(x => getApplicantById(x), id);
  assert.deepStrictEqual([a.name, a.last_name, a.faculty_type], ['Ali', 'Valiyev', 'BSc Industrial Pharmacy']);
  assert.strictEqual(await page.evaluate(() => findRec('rv-3').ai_original.fields.program), 'MSci Pharmacy');
  assert.ok((await page.textContent('#reviewHistory')).length > 10, 'history shown');

  await page.fill('[data-act="rvSearch"]', 'call-5.wav');
  await page.waitForFunction(() => document.querySelectorAll('#reviewList [data-act="rvOpen"]').length === 1);
  await page.click('#reviewList [data-rec="rv-5"]');
  await page.click('[data-action="reject"]');
  await page.waitForFunction(() => findRec('rv-5').review_status === 'rejected');
  await page.fill('[data-act="rvSearch"]', '');
  await page.selectOption('[data-act="rvStatus"]', 'approved');
  await page.waitForFunction(() => document.querySelectorAll('#reviewList [data-act="rvOpen"]').length === 1);
  await page.keyboard.press('Escape');

  for (const lang of ['uz', 'ru', 'en']) {
    await page.click('#lang-' + lang);
    await page.click('[data-act="openReview"]');
    await page.selectOption('[data-act="rvStatus"]', '');
    await page.waitForSelector('#reviewList [data-act="rvOpen"]');
    await page.locator('#reviewList [data-act="rvOpen"]').nth(1).click();
    await page.click('[data-act="rvClose"]');
  }
  await page.setViewportSize({ width: 390, height: 800 });
  await page.evaluate(() => openReview());
  await page.waitForSelector('#reviewList [data-act="rvOpen"]');
  await page.locator('#reviewList [data-act="rvOpen"]').nth(2).click();
  const wide = await page.evaluate(() => { const d = document.getElementById('reviewDetail'); return d.scrollWidth - d.clientWidth; });
  assert.ok(wide <= 1, 'no sideways scroll at 390px: ' + wide);

  const missing = await page.evaluate(() => [...__missing]);
  console.log('MISSING', missing);
  console.log('ERRORS', errors);
  assert.deepStrictEqual([missing, errors], [[], []]);
  await browser.close();
  console.log('review.test.js OK');
})().catch(e => { console.error(e); process.exit(1); });
