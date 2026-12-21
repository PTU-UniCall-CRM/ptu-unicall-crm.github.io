// IG Staff Inbox: demo threads, reply, 24 h window, link/create, roles, 3 languages, hostile text, 390px
const { open } = require('./lib');
const assert = require('assert');
(async () => {
  const { browser, page, errors } = await open({ viewport: { width: 390, height: 844 } });
  await page.waitForFunction(() => ig.threads.length === 2);
  await page.evaluate(() => switchWorkspace('inbox'));
  assert.strictEqual(await page.evaluate(() => igUnread()), 2);

  await page.click('#igWorkspace [data-id="demo-ig-1"]');
  assert.strictEqual(await page.evaluate(() => igUnread()), 1);
  await page.fill('#igReply', 'Salom <img src=x onerror="window.__xss=1">');
  await page.click('[data-act=igSend]');
  await page.waitForFunction(() => document.getElementById('igFeed').textContent.includes('<img src=x'));
  assert.strictEqual(await page.evaluate(() => window.__xss), undefined);
  assert.strictEqual(await page.inputValue('#igReply'), '');

  await page.click('[data-act=igQuick][data-n="1"]');
  assert.match(await page.inputValue('#igReply'), /Assalomu alaykum/);
  // a background refresh keeps what staff typed
  await page.fill('#igReply', 'draft');
  await page.evaluate(() => renderInbox());
  assert.strictEqual(await page.inputValue('#igReply'), 'draft');

  const before = await page.evaluate(() => applicants.length);
  await page.click('[data-act=igLink], [data-act=igCreate]');
  await page.waitForSelector('[data-act=igOpenApp]');
  assert.ok(await page.evaluate(n => applicants.length >= n, before));

  // a Telegram chat has no 24 h window and creates a Telegram applicant
  await page.evaluate(() => { ig.threads.push({ igsid: 'tg:77', username: 'dil', full_name: '', phone: '+998901234500', program: '', queue: 'call_center', last_user_at: '2020-01-01T00:00:00Z', last_message_at: new Date().toISOString() }); renderInbox(); });
  await page.click('#igWorkspace [data-id="tg:77"]');
  assert.ok(await page.isEnabled('[data-act=igSend]'), 'Telegram has no reply window');
  assert.ok(await page.evaluate(() => document.getElementById('igWorkspace').textContent.includes('Telegram')));
  await page.click('[data-act=igCreate]');
  await page.waitForSelector('[data-act=igOpenApp]');
  assert.strictEqual(await page.evaluate(() => applicants.find(a => a.comment === 'Telegram @dil')?.know_us), 'Telegram');
  await page.evaluate(() => { ig.threads = ig.threads.filter(c => c.igsid !== 'tg:77'); renderInbox(); });

  await page.click('#igWorkspace [data-id="demo-ig-2"]');
  assert.ok(await page.isDisabled('[data-act=igSend]'), '24 h window closed');
  await page.click('[data-act=igCreate]');
  await page.waitForSelector('[data-act=igOpenApp]');
  assert.strictEqual(await page.evaluate(() => applicants.find(a => a.comment === 'Instagram @timur_u')?.know_us), 'Instagram');

  for (const lang of ['ru', 'uz', 'en']) {
    await page.evaluate(l => { setLanguage(l); switchWorkspace('inbox'); renderInbox(); }, lang);
    assert.ok(await page.evaluate(() => document.getElementById('igWorkspace').textContent.includes(t('igReturn'))), lang);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= 390), 'no horizontal scroll ' + lang);
  }

  await page.click('[data-act=igResolve][data-status="ai_active"]');
  await page.waitForFunction(() => ig.threads.length === 1);
  assert.deepStrictEqual(await page.evaluate(() => ['call_center', 'admissions'].map(r => WS_DEFS.find(w => w.key === 'inbox').roles.includes(r))), [true, true]);

  const missing = await page.evaluate(() => [...__missing]);
  console.log('MISSING', JSON.stringify(missing), 'ERRORS', JSON.stringify(errors));
  await browser.close();
  assert.deepStrictEqual([missing, errors], [[], []]);
  console.log('ig-inbox.test.js OK');
})().catch(e => { console.error(e); process.exit(1); });
