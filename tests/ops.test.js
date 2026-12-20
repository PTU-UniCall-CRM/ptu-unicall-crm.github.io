// Admissions upgrades: trust alerts, battlecards, parent/visit fields, document checklist, queues, 390px.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const result = {};
  // the source file is kept out of git, so CI has nothing to compare with
  if (require('fs').existsSync(require('path').join(__dirname, '..', 'PTU_KNOWLEDGE_BASE.txt'))) result['built-in knowledge base matches PTU_KNOWLEDGE_BASE.txt'] = (await page.evaluate(() => DEFAULT_KB)) === require('fs').readFileSync(require('path').join(__dirname, '..', 'PTU_KNOWLEDGE_BASE.txt'), 'utf8').replace(/\r/g, '').trimEnd();
  Object.assign(result, await page.evaluate(async () => {
    const a = activeApplicants().find(x => !isClosed(x) && x.workflow_owner === 'call_center');
    const evil = '<img src=x onerror="window.__xss=1">';
    callRecordings.unshift({ id: 'r-ops', source_hash: 'ops', applicant_row_id: a.id, processed_at: new Date().toISOString(), qa_breakdown: { at_risk: true, total: 40,
      trust_events: [{ type: 'trust_drop', quote: evil, timestamp_sec: 3 }, { type: 'competitor', competitor: 'WIUT' }], recovery_messages: { uz: 'salom', ru: 'привет', en: 'hello' } } });
    callRecordings.unshift({ id: 'r-free', source_hash: 'free', processed_at: new Date().toISOString(), qa_breakdown: {} });
    rebuildRecIndex();
    selectCandidateForCall(a.id);
    await saveOpsField(a.id, 'parent_status', 'Hesitant');
    await saveOpsField(a.id, 'visit_at', '2026-05-01T10:00');
    const saved = getApplicantById(a.id);
    await saveOpsField(a.id, 'visit_status', 'No-Show');
    uc2.dialer.filter = 'noshow'; const noshow = dialerQueue().map(x => x.id);
    uc2.dialer.filter = 'atrisk'; const atrisk = dialerQueue().map(x => x.id);
    uc2.dialer.filter = 'all';
    const card = recordingCardHtml(findRec('r-ops'), 0);
    const list = document.getElementById('recordingReportsList').textContent;
    const fresh = await upsertApplicantRecord({ name: 'Hot', phone_number: '+998901239999', priority: 'High', stage: 'New Application', created_at: new Date(Date.now() - 20 * 60000).toISOString() });
    localStorage.setItem('unicall_operators', 'Ali,Vali');
    const assigned = await upsertApplicantRecord({ name: 'RR', phone_number: '+998901238888' });
    const langs = {};
    for (const lang of ['uz', 'ru', 'en']) {
      setLanguage(lang);
      uc2.battle = 'tuition_fee'; renderBattle();
      langs[lang] = document.querySelector('[data-battle]').textContent.includes('30%') && !document.querySelector('[data-battle]').textContent.includes('$');
      sendMissingDocs(a.id); closeUc2Modal('outreachModal');
      switchWorkspace('analytics'); renderAnalytics();
      langs[lang] = langs[lang] && document.getElementById('anTrust').textContent.includes('WIUT');
      switchWorkspace('call');
    }
    return {
      'parent and visit saved': saved.parent_status === 'Hesitant' && saved.visit_status === 'Scheduled' && !!saved.visit_at,
      'no-show queue': noshow.includes(a.id), 'at-risk queue': atrisk.includes(a.id),
      'trust alert in card': card.includes('WIUT') && card.includes('привет') && card.includes('&lt;img'),
      'unlinked call visible with applicant open': list.includes(t('unlinkedCall')),
      '15 minute SLA': slaState(fresh).key === 'sla_hot_15m',
      'round robin': ['Ali', 'Vali'].includes(assigned.operator_name),
      'battlecards and dashboard in 3 languages': Object.values(langs).every(Boolean)
    };
  }));
  await page.setViewportSize({ width: 390, height: 800 });
  await page.waitForTimeout(300);
  result['no horizontal scroll at 390px'] = await page.evaluate(() => document.documentElement.scrollWidth <= 390);
  result['hostile text inert'] = await page.evaluate(() => !window.__xss);
  result['no missing translations'] = await page.evaluate(() => __missing.size === 0);
  result['no errors'] = !errors.length;
  for (const [name, ok] of Object.entries(result)) console.log(ok ? 'ok  ' : 'FAIL', name);
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(result).every(Boolean) ? 0 : 1);
})();
