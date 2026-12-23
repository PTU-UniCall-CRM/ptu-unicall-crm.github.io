// The owner may remove, move, resize, colour or rename anything in Edit screen: the work itself must give exactly the same records.
// One student goes from the first call to Admitted with real clicks, once on the normal pages and once per extreme layout.
const { open } = require('./lib.js');
(async () => {
  const { browser, page, errors } = await open();
  const result = {}, ev = (f, a) => page.evaluate(f, a), idle = () => page.waitForTimeout(80);
  page.setDefaultTimeout(4000);
  page.on('dialog', d => d.accept('Original documents were checked at the desk.'));
  await ev(() => { window.__start = JSON.stringify(applicants); });

  // every box and button of every page, with the names of the dictionary words on them
  const keys = await ev(async () => {
    const out = new Set(), wait = () => new Promise(r => setTimeout(r, 150));
    setLanguage('en');
    await edStart();
    const grab = () => { applyUiOverrides(); document.querySelectorAll('[data-ui^="box."]').forEach(e => out.add(e.dataset.ui)); };
    for (const w of ['call', 'admission', 'pipeline', 'dialer', 'analytics']) { switchWorkspace(w); await wait(); grab(); }
    for (const a of applicants.slice(0, 13)) { openDossier(a.id); grab(); }
    closeModal('dossierModal');
    edEnd();
    return [...out];
  });
  result['found the boxes'] = keys.length > 60;

  const day = async phone => {
    const click = async q => { await page.locator(q).filter({ visible: true }).first().click(); await idle(); };
    await ev(() => { applicants = JSON.parse(window.__start); selectedAdmissionId = null; currentCallCandidateId = null; refreshAllViews(); switchWorkspace('call'); });
    await idle();
    await click('[data-i18n=newInquiryBtn]');
    await page.fill('#formName', 'Layout'); await page.fill('#formPhone', phone);
    await page.selectOption('#formStage', 'Callback Scheduled');
    await click('[data-i18n=saveCallBtn]');
    const id = await ev(p => applicants.find(a => a.normalized_phone === normalizePhoneDigits(p))?.id, phone);
    await ev(x => selectCandidateForCall(x), id);
    await click('button[onclick^="handoffCurrentCandidateToAdmissions"]');
    await ev(() => switchWorkspace('admission')); await idle();
    for (const d of ['passport', 'photo', 'english', 'academic']) await click(`button[onclick*="'${d}','verified'"]`);
    await page.selectOption('#admissionReply', 'Confirmed'); await idle();
    await click('button[onclick^="issueAdmissionContract"]');
    const offered = await ev(x => getApplicantById(x).stage, id);
    await click('button[onclick^="admitApplicantToPTU"]');
    return ev(([x, offered]) => {
      const a = getApplicantById(x);
      return JSON.stringify({ offered, count: applicants.length, stage: a.stage, contract: a.contract, reply: a.reply, owner: a.workflow_owner, status: a.admission_status, docs: a.admission_checklist, name: a.name, phone: a.normalized_phone, source: a.know_us, calls: a.call_history.map(c => [c.stage, c.note]), events: a.workflow_events.map(e => e.type || e.title || e.action || e.event), tasks: a.workflow_tasks.map(k => [k.title, k.status]) });
    }, [id, offered]);
  };
  const set = (ui, texts = {}) => ev(async ([ui, texts]) => { await saveCfg({ ...cleanCfg({}), ui, texts }, 'test'); }, [ui, texts]);
  const all = f => Object.fromEntries(keys.map((k, i) => [k, f(k, i)]));

  const normal = await day('+998901110000');
  result['the normal day ends in Admitted'] = JSON.parse(normal).stage === 'Admitted' && JSON.parse(normal).offered === 'Contract Sent';
  const layouts = {
    'everything that can be removed is removed': [all(() => ({ hidden: true }))],
    'every box narrow and low': [all(() => ({ w: 10, h: 40, fs: 85 }))],
    'every box wide, high, big text, coloured': [all(() => ({ w: 100, h: 900, fs: 150, tint: 'rose' }))],
    'every row in the opposite order': [all((k, i) => ({ order: 200 - i }))],
    'every word renamed': [{}, Object.fromEntries(keys.map(k => [k.slice(4), { en: 'Zz', ru: 'Zz', uz: 'Zz' }]))]
  };
  for (const [name, [ui, texts]] of Object.entries(layouts)) {
    await set(ui, texts);
    let got;
    try { got = await day('+998901110000'); } catch (e) { got = e.message.split('\n').slice(0, 4).join(' '); }
    result[name + ': same records'] = got === normal || got;
  }
  await set({});

  // ---- settings: nothing of anybody is lost ----
  const say = async (k, f, a) => { try { result[k] = await ev(f, a); } catch (e) { result[k] = e.message.split('\n')[0]; } };
  // another tab: a newer version arrives in the shared history behind this tab's back
  const other = `(change => { const list = JSON.parse(localStorage.getItem(CFG_DEMO_KEY)), doc = JSON.parse(JSON.stringify(list[0].doc)); change(doc); localStorage.setItem(CFG_DEMO_KEY, JSON.stringify([{ ...list[0], id: String(Number(list[0].id) + 1).padStart(8, '0'), doc }, ...list])); })`;
  await ev(src => { window.__other = eval(src); }, other);
  await say('saving keeps what another tab saved meanwhile, in the same part of the settings too', async () => {
    await edStart();
    edChange(c => { c.texts.fieldNotes = { en: 'Mine', ru: '', uz: '' }; edUi(c, 'box.aiTitle').tint = 'sky'; });
    __other(d => { d.texts.fieldFaculty = { en: 'Theirs', ru: '', uz: '' }; d.ui['box.ccqTitle'] = { hidden: true }; d.sla.new_hours = 9; d.programmes = [...cleanCfg(d).programmes, 'Theirs too']; });
    await ED_DO.publish();
    const c = getCfg();
    return !ed && c.texts.fieldNotes?.en === 'Mine' && c.texts.fieldFaculty?.en === 'Theirs' && c.ui['box.aiTitle']?.tint === 'sky' && c.ui['box.ccqTitle']?.hidden === true && c.programmes.includes('Theirs too') && !document.getElementById('edBar');
  });
  await say('the admin page is refused every time until it has the newer settings', async () => {
    __other(d => { d.texts.fieldSource = { en: 'Newer', ru: '', uz: '' }; d.texts.leadSource = { en: 'Newer', ru: '', uz: '' }; });
    const old = getCfg(), a = await saveCfg({ ...old, compact: !old.compact }, 'x'), b = await saveCfg({ ...old, compact: !old.compact }, 'x');
    await cfgLive();
    return !a && !b && getCfg().texts.leadSource?.en === 'Newer';
  });
  await say('a refused save keeps the work and the editor working', async () => {
    await edStart();
    edChange(c => { c.texts.fieldNotes = { en: 'Again', ru: '', uz: '' }; });
    const real = cfgInsert; let n = 0;
    cfgInsert = async () => { n++; throw new Error('offline'); };
    await ED_DO.publish();
    cfgInsert = real;
    const kept = ed && ed.cfg.texts.fieldNotes.en === 'Again' && !edWait;
    const box = document.querySelector('[data-ui="box.aiTitle"]'); switchWorkspace('call'); edSelect1('box.aiTitle', box);
    const f = document.getElementById('edFrame'); f.style.top = '-999px';
    await new Promise(r => setTimeout(r, 120));
    const alive = f.style.top !== '-999px';
    await ED_DO.publish();
    return (n === 1 && kept && alive && !ed && getCfg().texts.fieldNotes.en === 'Again') || [n, kept, alive, !ed].join();
  });
  await say('an old draft brings back only its own changes', async () => {
    await edStart();
    edChange(c => { c.texts.fieldNotes = { en: 'Draft', ru: '', uz: '' }; });
    await new Promise(r => setTimeout(r, 700)); await ed.saving;
    const draft = localStorage.getItem(CFG_DRAFT_KEY);
    await ED_DO.cancel();
    localStorage.setItem(CFG_DRAFT_KEY, draft);
    __other(d => { d.texts.fieldFaculty = { en: 'After the draft', ru: '', uz: '' }; });
    await cfgLive(); await edStart();
    const c = ed.cfg, n = edChanges().length;
    await ED_DO.cancel();
    return (c.texts.fieldNotes.en === 'Draft' && c.texts.fieldFaculty.en === 'After the draft' && n === 1) || JSON.stringify([c.texts, n]);
  });
  await say('without the internet, the unfinished work is not overwritten', async () => {
    const real = cfgDraftLoad; cfgDraftLoad = async () => { throw new Error('offline'); };
    await edStart(); cfgDraftLoad = real;
    return !ed && !document.getElementById('edBar');
  });
  await set({});
  // work in progress on the page survives editing
  await say('half-typed work is still there after editing', async () => {
    switchWorkspace('admission'); await new Promise(r => setTimeout(r, 100));
    const note = document.getElementById('admissionNotesInput'), ask = document.getElementById('admissionCallRequest');
    note.value = 'half a note'; ask.value = 'half a request';
    switchWorkspace('call'); selectCandidateForCall(applicants[2].id);
    const typed = { formLastName: 'Typed', formNotes: 'half a call note', formFaculty: 'BSc Industrial Pharmacy' };
    for (const [k, v] of Object.entries(typed)) document.getElementById(k).value = v;
    const src = document.getElementById('formSource'); src.selectedIndex = 2; const srcv = src.value;
    await edStart(); edChange(c => { edUi(c, 'box.fieldNotes').w = 60; edUi(c, 'box.fieldLastName').order = 0; });
    switchWorkspace('admission'); switchWorkspace('call');
    await ED_DO.publish();
    const bad = Object.entries(typed).filter(([k, v]) => document.getElementById(k).value !== v).map(x => x[0]);
    if (src.value !== srcv) bad.push('source'); if (note.value !== 'half a note') bad.push('note'); if (ask.value !== 'half a request') bad.push('request');
    if (document.getElementById('formCandidateId').value !== applicants[2].id) bad.push('person');
    return !bad.length || bad.join();
  });
  await ev(() => resetCallForm());
  // a staff member who opens the site on another page gets the same layout
  await set({ 'box.screenPopTitle': { w: 40 }, 'box.aiTitle': { w: 59.9 }, 'box.funnelTitle2': { w: 50 }, 'box.leaderboardTitle': { w: 49.9 }, 'box.docsTitle': { order: 0 } });
  await ev(() => switchWorkspace('analytics'));
  await page.reload();
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0);
  await say('sizes are there whatever page is opened first', async () => {
    const wait = () => new Promise(r => setTimeout(r, 200)), box = k => document.querySelector(`[data-ui="box.${k}"]`).getBoundingClientRect();
    switchWorkspace('call'); await wait();
    const a = box('screenPopTitle'), b = box('aiTitle');
    switchWorkspace('analytics'); await wait();
    const c = box('funnelTitle2'), d = box('leaderboardTitle');
    return (Math.abs(a.width / (a.width + b.width) - 0.4) < 0.02 && a.top === b.top && Math.abs(c.width - d.width) < 6 && c.top === d.top) || JSON.stringify([a, b, c, d]);
  });
  await say('a box brought back into a resized row fills its place', async () => {
    switchWorkspace('call');
    const c = getCfg(); delete c.ui['box.aiTitle'];
    await saveCfg(c, 'x'); applyUiOverrides();
    const a = document.querySelector('[data-ui="box.screenPopTitle"]').getBoundingClientRect(), b = document.querySelector('[data-ui="box.aiTitle"]').getBoundingClientRect();
    return (b.width > 272 && b.right <= innerWidth) || JSON.stringify([a, b]);
  });
  await say('a removed box stays away when boxes inside it were resized', async () => {
    const c = getCfg(); c.ui['box.quickDisposition'] = { hidden: true }; for (const k of ['dispInterested', 'dispCallback', 'dispDocs']) c.ui['box.' + k] = { w: 30, order: 1 };
    await saveCfg(c, 'x'); applyUiOverrides();
    return !edSeen(document.querySelector('#callLogForm [data-ui="box.quickDisposition"]'));
  });
  await say('charts stay inside their box with bigger and smaller text', async () => {
    const bad = [];
    for (const fs of [85, 150]) {
      const c = getCfg(); for (const k of ['funnelTitle2', 'leaderboardTitle', 'qaDashboard', 'srcTitle']) c.ui['box.' + k] = { fs };
      await saveCfg(c, 'x'); switchWorkspace('analytics'); renderAnalytics(); await new Promise(r => setTimeout(r, 300)); window.dispatchEvent(new Event('resize')); await new Promise(r => setTimeout(r, 300));
      for (const e of document.querySelectorAll('#analyticsWorkspace canvas')) if (e.getBoundingClientRect().right > e.parentElement.getBoundingClientRect().right + 2) bad.push(fs + e.id);
    }
    return !bad.length || bad.join();
  });
  await say('Move works on a box that was not chosen before, without errors', async () => {
    switchWorkspace('call'); await edStart(); edSelect1(null);
    const b = document.querySelector('[data-ui="box.ccqTitle"]'), r = b.getBoundingClientRect(), at = (type, x, y) => b.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerType: 'mouse', button: 0, buttons: 1, clientX: x, clientY: y }));
    at('pointerdown', r.left + 5, r.top + 5); at('pointermove', r.left + 40, r.top + 5); at('pointerup', r.left + 40, r.top + 5);
    await new Promise(q => setTimeout(q, 60));
    const ok = ed.sel?.key === 'box.ccqTitle' && !!document.getElementById('edTools') && !ed.drag;
    await ED_DO.cancel(); return ok;
  });
  // the settings that other programs read: the Instagram/Telegram Worker, Lead Ads, the list sync, the database rules
  await say('lead sources, Telegram modes and rules survive editing', async () => {
    // same shape as the live settings: a source list saved before "Instagram Ads" existed
    await saveCfg({ ...cleanCfg({}), sources: ['Instagram', 'Telegram', 'Website', 'Fair'].map(name => ({ name, spend: 0 })), programmes: ['MSci Pharmacy', 'BSc Biochemistry'],
      routing: [{ on: 'new', when: { source: 'Instagram Ads', programme: 'MSci Pharmacy' }, set: { priority: 'High' } }, { on: 'new', when: { source: 'Website' }, set: { workflow_owner: 'admissions' } }],
      integrations: { ig: 'https://worker.example', tg: 'ptubot', tgModes: { handoff: true, staff: true }, tgStaff: [{ tg_id: '123', name: 'A' }] } }, 'x');
    const before = getCfg(), names = c => c.sources.map(s => s.name);
    await edStart();
    ed.pop = { type: 'sources' }; const html = ED_POP.sources(ed.pop), dels = (html.match(/data-ed-do="del"/g) || []).length;
    const type = (p, v) => { const i = document.createElement('input'); i.dataset.p = p; i.value = v; edCommit(i); };
    type('sources|0|label|' + currentLang, 'Insta chat'); type('programmes|0', 'Pharmacy Master');
    edChange(c => { c.sources = c.sources.filter(s => s.name === 'Instagram'); });
    ed.pop = null;
    await ED_DO.publish();
    const c = getCfg(), doc = cfgHist.list[0].doc, bad = [];
    if (!names(before).includes('Instagram Ads')) bad.push('ads missing');
    if (dels !== 1) bad.push('delete buttons ' + dels);
    for (const n of ['Instagram', 'Telegram', 'Website', 'Instagram Ads']) if (!names(doc).includes(n) || sourceOf({ know_us: n }) !== n) bad.push(n);
    if (names(doc).includes('Fair')) bad.push('Fair kept');
    if (sourceLabel('Instagram') !== 'Insta chat') bad.push('label');
    if (JSON.stringify(doc.integrations) !== JSON.stringify(before.integrations) || !doc.integrations.tgModes.handoff || doc.integrations.tgStaff[0].tg_id !== '123') bad.push('integrations');
    if (doc.routing[0].when.programme !== 'Pharmacy Master' || doc.routing[0].when.source !== 'Instagram Ads' || doc.routing[1].set.workflow_owner !== 'admissions') bad.push('routing');
    return !bad.length || bad.join();
  });
  await say('an old tab offers the new version in 3 languages', async () => {
    const lang = currentLang, seen = new Set();
    verShow(); verShow();
    for (const l of LANGS3) { setLanguage(l); seen.add(document.getElementById('verBar').innerText); }
    setLanguage(lang);
    const n = document.querySelectorAll('#verBar').length; document.getElementById('verBar').remove();
    return (n === 1 && seen.size === 3) || [n, ...seen].join('|');
  });
  // cancel leaves no trace on any page
  await set({});
  await ev(() => { for (const k of ['call', 'admission', 'pipeline', 'analytics']) switchWorkspace(k); });
  await say('cancel leaves every page as it was', async () => {
    const wait = () => new Promise(r => setTimeout(r, 150)), snap = async () => { const o = []; for (const w of ['call', 'admission', 'pipeline', 'dialer', 'analytics']) { switchWorkspace(w); await wait(); o.push([...document.querySelectorAll('main *, nav *')].filter(e => edSeen(e) && !e.closest('canvas')).map(e => { const r = e.getBoundingClientRect(); return [e.tagName, Math.round(r.left), Math.round(r.width), Math.round(r.height)].join(); }).join(';')); } return o; };
    const a = await snap();
    await edStart();
    edChange(c => { for (const k of Object.keys(UI_BOX)) Object.assign(edUi(c, 'box.' + k), { w: 40, h: 300, fs: 130, tint: 'sky', order: k.length, hidden: k.length % 3 === 0 }); c.texts.fieldNotes = { en: 'Zz', ru: '', uz: '' }; });
    await snap();
    await ED_DO.cancel(); await new Promise(r => setTimeout(r, 100));
    const b = await snap(), bad = a.map((x, i) => x === b[i] ? '' : i + ':' + x.split(';').findIndex((v, n) => v !== b[i].split(';')[n]) + ' ' + x.split(';').find((v, n) => v !== b[i].split(';')[n])).filter(Boolean);
    return !bad.length || bad.join(' | ');
  });

  for (const [k, v] of Object.entries(result)) { console.log(v === true ? 'ok  ' : 'FAIL', k, v === true ? '' : v); if (v !== true) process.exitCode = 1; }
  console.log(errors.length ? 'FAIL errors ' + JSON.stringify(errors) : 'ok   no errors');
  if (errors.length) process.exitCode = 1;
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
