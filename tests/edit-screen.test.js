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
  result['the first time, the screen says what to do and where to press'] = said.includes('Press the word or button you want to change') && await ev(() => document.querySelector('.ed-coach')?.id === 'workspaceTabCall' && document.getElementById('edPop').innerText.includes('Press “Call Desk” to try') && document.getElementById('edHint').textContent === t('edBarHint'));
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
  await ev(() => saveCfg({ ...getCfg(), texts: { fieldNotes: { en: 'X notes' }, nope: { en: 'x' }, slaDueIn: { en: 'no {time}' } } }));
  result['only known words, never sentences with variables'] = await ev(() => Object.keys(getCfg().texts).join() === 'fieldNotes');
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
