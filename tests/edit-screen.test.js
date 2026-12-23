// Edit screen: a real mouse on the real pages. Rename, hide, move, lists where they are used, undo, cancel, save, safe mode.
const { open } = require('./lib.js');
(async () => {
  const { browser, page, errors } = await open();
  const result = {};
  const ev = (f, a) => page.evaluate(f, a);
  const pop = page.locator('#edPop'), name = () => page.locator('#edPop input[data-p]').first();
  const act = k => page.locator(`[data-ed-do="${k}"]`).first();
  const go = ws => ev(k => { switchWorkspace(k); window.scrollTo(0, 0); }, ws);
  const edit = async () => { await page.locator('#edOpenBtn').click(); await page.waitForSelector('#edBar'); };
  const idle = () => page.waitForTimeout(60);
  page.on('dialog', d => d.accept());
  await ev(() => { setLanguage('en'); switchWorkspace('call'); });

  const looks = () => ev(() => ['nav', 'main'].map(s => document.querySelector(s).innerText).join('\n'));
  const before = await looks();
  const saved = await ev(() => JSON.stringify(applicants));
  await edit();
  const said = await pop.innerText();
  await act('begin').click();
  result['the first time, the screen says what to do and shows the handles'] = said.includes('Drag its blue dots') && await ev(() => ed.sel?.key === 'box.aiTitle' && document.querySelectorAll('#edFrame .ed-knob').length >= 3 && document.getElementById('edPop').innerText.includes('Try it now') && document.getElementById('edHint').textContent === t('edBarHint'));
  await act('done').click();
  result['the page looks the same in edit mode'] = (await looks()) === before;

  // a menu item: click opens its page and its name can be typed over; the page shows it while typing
  await page.locator('#workspaceTabAdmission').click(); await idle();
  await name().fill('Student office');
  result['typing shows on the page at once'] = await ev(() => currentWorkspace === 'admission' && document.getElementById('workspaceTabAdmission').innerText.includes('Student office'));
  await act('done').click();
  result['Done keeps the name and the bar says what is next'] = await ev(() => !ed.pop && !document.querySelector('.ed-coach') && ed.cfg.ui['nav.admission'].label.en === 'Student office' && document.getElementById('edHint').textContent === t('edBarNext') && edSeen(document.querySelector('[data-ed-do=save]')));
  // drag a menu item
  await page.locator('#workspaceTabPipeline').hover(); await page.mouse.down();
  const to = await page.locator('#workspaceTabCall').boundingBox();
  await page.mouse.move(to.x + 20, to.y + to.height * 0.8, { steps: 5 }); await page.mouse.move(to.x + 10, to.y + 2, { steps: 5 }); await page.mouse.up(); await idle();
  result['drag moves a menu item'] = await ev(() => document.getElementById('workspaceTabPipeline').getBoundingClientRect().top <= document.getElementById('workspaceTabCall').getBoundingClientRect().top && document.getElementById('workspaceTabPipeline').getBoundingClientRect().left <= document.getElementById('workspaceTabCall').getBoundingClientRect().left);
  result['a drag is not a click'] = await ev(() => currentWorkspace === 'admission' && !ed.pop);

  // any word on a page
  await go('call');
  await page.locator('#callLogForm [data-i18n=fieldNotes]').click(); await idle();
  await name().fill('What the student <b>said</b>'); await page.keyboard.press('Enter');
  result['any label can be renamed, hostile text is inert'] = await ev(() => document.querySelector('#callLogForm [data-i18n=fieldNotes]').textContent === 'What the student bsaid/b' && t('fieldNotes') === 'What the student bsaid/b');
  // a box: hide, list of hidden, show, undo
  await page.locator('[data-i18n=aiTitle]').click(); await idle();
  await act('hide').click();
  const seen = s => ev(q => document.querySelector(q).getClientRects().length > 0, s);
  result['a box can be hidden'] = !(await seen('[data-i18n=aiTitle]'));
  await act('hiddenList').click(); await act('show').click();
  result['and shown again from the hidden list'] = await seen('[data-i18n=aiTitle]');
  await act('undo').click();
  result['undo takes one step back'] = !(await seen('[data-i18n=aiTitle]'));
  await act('undo').click();

  // boxes with a real mouse: the dots, Move, text size, colour, remove
  const size = k => ev(q => { const r = document.querySelector(q).closest('[data-ui]').getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; }, `[data-i18n=${k}]`);
  const pull = async (h, dx, dy) => { const b = await page.locator(`#edFrame [data-ed-h=${h}]`).boundingBox(), x = b.x + b.width / 2, y = b.y + b.height / 2; await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x + dx / 2, y + dy / 2, { steps: 4 }); await page.mouse.move(x + dx, y + dy, { steps: 4 }); await page.mouse.up(); await idle(); };
  const pick = async k => { await page.locator(`[data-i18n=${k}]`).first().click(); await idle(); await act('close').click(); };
  const undoFrom = await ev(() => ed.undo.length);
  await go('pipeline'); await pick('kpiNew');
  const k0 = await size('kpiNew'), n0 = await size('kpiCallbacks');
  await pull('r', 90, 0);
  const k1 = await size('kpiNew'), n1 = await size('kpiCallbacks');
  result['a box gets wider, its neighbour gives the space, the row stays a row'] = Math.abs(k1.w - k0.w - 90) < 16 && Math.abs((k1.w + n1.w) - (k0.w + n0.w)) < 3 && n1.y === k1.y && Math.abs((await size('kpiContract')).w - (await size('kpiTotal')).w) < 2;
  await pull('l', 40, 0);
  result['the left dot squeezes it from the left'] = (await size('kpiNew')).w < k1.w - 25 && (await size('kpiTotal')).w > k0.w + 25;
  await pull('b', 0, 60);
  result['a box gets taller'] = (await size('kpiNew')).h >= k0.h + 55;
  await act('textMore').click();
  await act('look').click(); await page.locator('#edPop [data-v=amber]').click(); await act('done').click();
  result['bigger text and a colour'] = await ev(() => { const b = document.querySelector('[data-ui="box.kpiNew"]'); return getComputedStyle(b).backgroundColor === 'rgb(254, 243, 199)' && getComputedStyle(b.firstElementChild).zoom === '1.15'; });
  await page.setViewportSize({ width: 390, height: 800 }); await idle();
  result['a phone keeps its normal sizes'] = await ev(() => { const b = document.querySelector('[data-ui="box.kpiNew"]'), r = b.getBoundingClientRect(); return document.documentElement.scrollWidth <= 392 && r.height < 100 && getComputedStyle(b.firstElementChild).zoom === '1' && getComputedStyle(b.parentElement).display === 'grid'; });
  await page.setViewportSize({ width: 1440, height: 900 }); await idle();
  await pick('kpiNew');
  await act('reset').click();
  result['original look'] = Math.abs((await size('kpiNew')).w - k0.w) < 2 && Math.abs((await size('kpiNew')).h - k0.h) < 2;
  const mv = await page.locator('#edFrame [data-ed-h=move]').boundingBox(), last = await size('kpiContract');
  await page.mouse.move(mv.x + 9, mv.y + 9); await page.mouse.down(); await page.mouse.move(last.x + 20, last.y + 30, { steps: 8 }); await page.mouse.move(last.x + last.w - 10, last.y + 30, { steps: 6 }); await page.mouse.up(); await idle();
  result['Move carries a box to another place'] = (await size('kpiNew')).x > (await size('kpiContract')).x;
  await act('rm').click();
  result['Remove on the box, and it is in the removed list'] = !(await seen('[data-i18n=kpiNew]')) && (await page.locator('[data-ed-do=hiddenList]').innerText()).includes('(1)');
  await go('call'); await pick('screenPopTitle');
  result['a box the page needs cannot be removed'] = await ev(() => !document.querySelector('#edFrame [data-ed-do=rm]') && !!document.querySelector('#edFrame [data-ed-h=r]'));
  const c0 = await size('screenPopTitle');
  await pull('r', -200, 0);
  result['the big columns can be resized too'] = (await size('screenPopTitle')).w < c0.w - 150 && (await size('aiTitle')).y === (await size('screenPopTitle')).y;
  await pull('r', -400, 0);
  await page.setViewportSize({ width: 1024, height: 768 }); await idle();
  result['a squeezed panel stays usable on a small laptop'] = (await size('screenPopTitle')).w >= 270 && await ev(() => document.documentElement.scrollWidth <= innerWidth + 2);
  await page.setViewportSize({ width: 1440, height: 900 }); await idle();
  await page.locator('#edFrame [data-ed-h=r]').focus(); const c1 = await size('screenPopTitle'); await page.keyboard.press('ArrowRight'); await idle();
  result['the same with the keyboard'] = (await size('screenPopTitle')).w > c1.w + 20;
  await ev(n => { while (ed.undo.length > n) ED_DO.undo(); }, undoFrom);
  result['undo brings every size back'] = Math.abs((await size('screenPopTitle')).w - c0.w) < 2 && await ev(() => !Object.values(ed.cfg.ui).some(u => u.w || u.h || u.fs || u.tint));

  // lists where they are used
  await page.locator('#callMore summary').click(); await idle();
  await page.locator('#formSource').click(); await idle();
  await act('addSource').click();
  await page.keyboard.type('Billboard'); await page.keyboard.press('Enter'); await idle();
  await page.locator('#formFaculty').click(); await idle();
  await act('addProgramme').click();
  await page.keyboard.type('BSc Nursing'); await page.keyboard.press('Enter'); await idle();
  await page.locator('#formStage').click(); await idle();
  await page.locator('#edPop [data-p="stages|Contacted|label|en"]').fill('Talked to');
  await page.locator('#edPop [data-p="stages|New Application|label|en"]').click();
  result['source, programme and stage lists edited where they are used'] = await ev(() => document.getElementById('formSource').innerText.includes('Billboard') && [...document.querySelectorAll('#facultySuggestions option')].some(o => o.value === 'BSc Nursing') && document.getElementById('formStage').innerText.includes('Talked to') && getCfg().sources.at(-1).name === 'New choice');
  await page.locator('#edPop [data-p="stages|Contacted|label|en"]').fill(''); await page.keyboard.press('Tab');
  result['an empty stage name goes back to the normal one'] = await ev(() => stageLabel('Contacted') === I18N.en.stage_contacted);
  await act('undo').click();
  await act('undo').click();
  result['undo of a list change'] = await ev(() => stageLabel('Contacted') === I18N.en.stage_contacted);

  // table: columns; applicant card: a question with choices, a button
  await go('pipeline'); await ev(() => setViewMode('table'));
  await page.locator('[data-ed-col=phone]').click(); await idle();
  await name().fill('Mobile'); await page.keyboard.press('Enter');
  await page.locator('[data-ed-col=phone]').click(); await idle(); await act('close').click();
  const col = () => ev(() => document.querySelector('[data-ed-col=phone]').getBoundingClientRect().width), w0 = await col();
  await pull('r', 80, 0);
  result['a table column gets wider'] = (await col()) > w0 + 50;
  await page.locator('[data-ed-col=phone]').click(); await idle();
  await act('move').click();
  result['a column is renamed and moved'] = await ev(() => { const c = [...document.querySelectorAll('[data-ed-col]')]; return c[0].dataset.edCol === 'phone' && c[0].innerText.includes('Mobile'); });
  await act('close').click();
  await ev(() => openDossier(applicants[0].id));
  await page.locator('#dossierBody [data-ed-add="field.applicant"]').click(); await idle();
  await name().fill('Needs a dormitory?'); await page.keyboard.press('Tab');
  await page.locator('#edPop select[data-p$="|type"]').selectOption('select');
  await act('addOption').click(); await page.keyboard.type('Yes'); await page.keyboard.press('Tab');
  await act('addOption').click(); await page.keyboard.type('No'); await page.keyboard.press('Tab');
  await act('close').click();
  result['a question with choices is added on the applicant card'] = await ev(() => { const s = document.querySelector('#dossierBody [data-cf-key]'); return s.tagName === 'SELECT' && [...s.options].map(o => o.textContent).join() === '—,Yes,No' && s.closest('label').innerText.includes('Needs a dormitory?'); });
  await page.locator('#dossierBody [data-ed-add="button.dossier"]').click(); await idle();
  await name().fill('Send welcome'); await page.keyboard.press('Tab');
  await page.locator('#edPop select[data-p$="action|type"]').selectOption('template');
  await act('close').click();
  result['a button is added on the applicant card'] = await ev(() => document.querySelector('#dossierBody [data-act=cfgBtn]').innerText.includes('Send welcome') && getCfg().buttons[0].action.type === 'template');
  // typing or choosing in applicant data does nothing
  await page.locator('#dossierBody select[data-act=rowStage]').first().click(); await idle();
  result['applicant data cannot change while editing'] = await ev(s => ed.pop.type === 'stages' && JSON.stringify(applicants) === s, saved);
  await act('close').click();
  await ev(() => closeModal('dossierModal'));

  // nobody else sees it yet; a reload keeps the unfinished work; save makes it live
  result['nothing is live before saving'] = await ev(() => { const v = JSON.parse(localStorage.getItem('unicall_config') || 'null'); return !v || !v.fields?.applicant?.length; });
  await page.waitForTimeout(800);
  await page.reload();
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0);
  result['after a reload staff still see the old screen'] = await ev(() => { setLanguage('en'); return !document.getElementById('workspaceTabAdmission').innerText.includes('Student office'); });
  await edit();
  result['and the unfinished work is still there'] = await ev(() => document.getElementById('workspaceTabAdmission').innerText.includes('Student office'));
  await act('save').click();
  result['the save window lists the changes'] = await pop.innerText().then(x => x.includes('→ Student office') && x.includes('Programmes: BSc Nursing') && x.includes('Question: Needs a dormitory?'));
  await act('publish').click(); await page.waitForFunction(() => !ed && !document.getElementById('edBar'));
  result['saved for everyone, one version, no leftovers'] = await ev(() => document.getElementById('workspaceTabAdmission').innerText.includes('Student office') && cfgHist.list.length === 1 && !cfgDraft && !document.querySelector('[data-ed-add],.ed-on') && t('fieldNotes').startsWith('What the student'));
  result['the question works in normal use'] = await ev(async () => { openDossier(applicants[0].id); const s = document.querySelector('#dossierBody [data-cf-key]'); s.value = s.options[1].value; document.querySelector('#dossierBody [data-act=cfSave]').click(); await new Promise(r => setTimeout(r, 100)); closeModal('dossierModal'); return Object.values(applicants[0].custom_fields).includes(s.options[1].value); });
  result['the admin page keeps what was edited here'] = await ev(async () => { const c = getCfg(); await saveCfg({ ...c, ui: { ...c.ui, 'box.aiTitle': { hidden: true } }, sources: c.sources.map((x, i) => i ? x : { ...x, label: { en: 'Insta' } }) }); adm.draft = null; adm.tab = 'layout'; renderAdmin(); admRead(); const d = cleanCfg(adm.draft); adm.draft = null; document.getElementById('adminWorkspace').innerHTML = ''; await saveCfg(c); return d.ui['box.aiTitle']?.hidden && Object.keys(d.texts).length === 1 && d.sources[0].label.en === 'Insta' && d.sources.at(-1).label.en === 'Billboard'; });

  // cancel
  await edit(); await go('call');
  await page.locator('[data-i18n=aiTitle]').click(); await idle();
  await act('hide').click(); await act('cancel').click(); await idle();
  result['cancel throws the changes away'] = (await seen('[data-i18n=aiTitle]')) && await ev(() => !ed && !cfgDraft);

  // a hidden box stays hidden when its pane is drawn again
  result['a hidden box survives a redraw'] = await ev(async () => { await saveCfg({ ...getCfg(), ui: { 'box.docChecklist': { hidden: true }, 'box.activityTimeline': { order: 0 }, 'box.parentTitle': { order: 1 } } }); openDossier(applicants[1].id); await new Promise(r => setTimeout(r, 50)); const vis = k => document.querySelector(`#dossierBody [data-i18n=${k}]`).getClientRects().length > 0; const at = k => document.querySelector(`#dossierBody [data-i18n=${k}]`).getBoundingClientRect().top; const ok = !vis('docChecklist') && at('activityTimeline') < at('parentTitle'); decorateDossier(applicants[1]); await new Promise(r => setTimeout(r, 50)); const again = !vis('docChecklist') && at('activityTimeline') < at('parentTitle'); closeModal('dossierModal'); return ok && again; });

  // only the owner has the button
  result['only the owner has the button'] = await ev(() => { const on = () => !document.getElementById('edOpenBtn').classList.contains('hidden'), a = on(); currentStaffRole = 'call_center'; renderWorkspaceNavigation(); const b = on(); currentStaffRole = 'admin'; staffIsOwner = false; renderWorkspaceNavigation(); const c = on(); staffIsOwner = true; renderWorkspaceNavigation(); return a && !b && !c; });

  // every page, three languages: every visible word resolves without an error and the window fits, also on a phone
  for (const size of [[1440, 900], [390, 800]]) {
    await page.setViewportSize({ width: size[0], height: size[1] });
    result[`every page and language at ${size[0]}px`] = await ev(async () => {
      const bad = [];
      await edStart();
      for (const l of ['uz', 'ru', 'en']) for (const w of ['call', 'dialer', 'admission', 'pipeline', 'inbox', 'analytics']) {
        setLanguage(l); switchWorkspace(w); edBar();
        const els = [...document.querySelectorAll('nav [data-ui], main [data-i18n], main select')].filter(edSeen);
        if (els.length < (w === 'inbox' ? 2 : 10)) bad.push(l + w + ' few');
        for (const el of els) {
          const h = edFind(el);
          if (!h) { if (el.dataset.i18n && textKeyOk(el.dataset.i18n)) bad.push(l + w + el.dataset.i18n); continue; }
          if (h.add) continue;
          edOpenPop({ type: h.name || !h.panel ? 'item' : h.panel.type, ...h.panel, panel: h.panel, name: h.name, node: h.node, block: h.block }, el.getBoundingClientRect());
          const r = document.getElementById('edPop').getBoundingClientRect();
          if (r.left < 0 || r.right > innerWidth + 1 || r.top < 0 || /undefined|\[object/.test(document.getElementById('edPop').innerHTML)) bad.push(l + w + (el.dataset.i18n || el.id));
        }
        edClosePop();
        if (document.documentElement.scrollWidth > innerWidth + 2) bad.push(l + w + ' wide');
      }
      const clean = !edChanges().length;
      edEnd();
      if (bad.length) console.log(bad.join(' | '));
      return clean && !bad.length;
    });
  }
  await ev(() => saveCfg({ ...getCfg(), ui: { 'box.aiTitle': { w: 999, h: -5, fs: 7, tint: '}*{display:none', evil: 1 } }, texts: { fieldNotes: { en: 'X notes' }, nope: { en: 'x' }, slaDueIn: { en: 'no {time}' } } }));
  result['only known words, never sentences with variables'] = await ev(() => Object.keys(getCfg().texts).join() === 'fieldNotes' && JSON.stringify(cleanLook('box.x', getCfg().ui['box.aiTitle'])) === '{"w":100}');
  result['no errors'] = errors.length === 0;
  const missing = await ev(() => [...__missing]).catch(() => []);
  await page.goto(page.url().split('?')[0] + '?safe=1');
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0);
  result['?safe=1 shows the original words'] = await ev(() => { setLanguage('en'); return t('fieldNotes') === I18N.en.fieldNotes && document.getElementById('edOpenBtn').classList.contains('hidden'); });
  for (const [k, ok] of Object.entries(result)) console.log((ok ? 'ok   ' : 'FAIL ') + k);
  console.log('MISSING', JSON.stringify(missing));
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(result).every(Boolean) && !missing.length ? 0 : 1);
})().catch(e => { console.error(e); process.exit(1); });
