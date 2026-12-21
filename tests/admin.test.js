// Lead sources, source analytics, admin portal, 3 languages, 390px, hostile text.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const result = await page.evaluate(async () => {
    const evil = '<img src=x onerror="window.__xss=1">';
    switchWorkspace('admin');
    document.querySelector('[data-act="admAddSource"]').click();
    const rows = document.querySelectorAll('[data-src-row]');
    rows[rows.length - 1].querySelector('[data-k="name"]').value = evil;
    document.querySelector('[data-src-row] [data-k="spend"]').value = '500';
    document.getElementById('admTpl').value = 'Custom {{program}}';
    document.querySelector('[data-act="admSave"]').click();
    await new Promise(r => setTimeout(r, 200));
    const cfg = getCfg();
    const message = renderOutreachTemplate('intro', 'uz', { name: 'A', faculty_type: 'MSci Pharmacy' });
    switchWorkspace('call'); resetCallForm();
    const options = [...document.getElementById('formSource').options].map(o => o.value);
    const before = sourceStats(activeApplicants()).find(r => r.name === 'Campus visit')?.leads || 0;
    await upsertApplicantRecord({ name: 'Src', phone_number: '+998901112200', know_us: 'Campus visit', stage: 'Admitted', created_at: new Date().toISOString() });
    const campus = sourceStats(activeApplicants()).find(r => r.name === 'Campus visit');
    const langs = ['uz', 'ru', 'en'].map(l => {
      setLanguage(l); switchWorkspace('analytics'); renderAnalytics();
      const a = document.getElementById('anSources').textContent.includes(t('srcTitle'));
      switchWorkspace('admin');
      return a && document.getElementById('adminWorkspace').textContent.includes(t('admSave'));
    });
    return {
      'source saved with spend': cfg.sources[0].spend === 500 && cfg.sources.some(s => s.name === evil),
      'edited template used': message === 'Custom MSci Pharmacy',
      'new source offered on the intake form': options.includes(evil),
      'old values map to sources': sourceOf({ know_us: 'Instagram Ads' }) === 'Instagram' && sourceOf({ know_us: 'School Fair' }) === 'School visit' && sourceOf({ know_us: '' }) === 'Other',
      'admitted lead counted for its source': campus.leads === before + 1 && campus.admitted >= 1,
      'analytics and admin in 3 languages': langs.every(Boolean),
      'hostile name is inert': !window.__xss,
      'history: save, undo, restore, export/import': await (async () => {
        const n0 = cfgHist.list.length;
        await saveCfg({ ...getCfg(), compact: false }, 'x');
        await saveCfg({ ...getCfg(), compact: true });
        const grew = cfgHist.list.length === n0 + 2 && cfgHist.list[0].changes.some(c => c.path === 'compact');
        switchWorkspace('admin');
        document.querySelector('[data-act="admUndo"]').click();
        await new Promise(r => setTimeout(r, 200));
        const undone = getCfg().compact === false && cfgHist.list.length === n0 + 3;
        const v = cfgHist.list.find(r => r.note === 'x');
        document.querySelector('[data-act="admRestore"][data-id="' + v.id + '"]').click();
        await new Promise(r => setTimeout(r, 200));
        const restored = getCfg().compact === false && cfgHist.list[0].note.startsWith('Restore');
        const orig = window.confirm; window.confirm = () => true;
        cfgImport(JSON.stringify({ ...getCfg(), programmes: ['Imported'] }));
        window.confirm = orig;
        await new Promise(r => setTimeout(r, 200));
        return grew && undone && restored && getCfg().programmes[0] === 'Imported' && cfgHist.list[0].note === 'Import';
      })(),
      'trash: remove, restore, purge, 31-day prune': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 200));
        const orig = window.confirm; window.confirm = () => true;
        const base = getCfg();
        await saveCfg({ ...base, sources: [...base.sources, { name: 'Tmp', spend: 0 }] });
        switchWorkspace('admin');
        const i = [...document.querySelectorAll('[data-src-row] [data-k="name"]')].findIndex(e => e.value === 'Tmp');
        document.querySelector('[data-act="admRemoveSource"][data-i="' + i + '"]').click();
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const trashed = getCfg().trash.length === 1 && !getCfg().sources.some(s => s.name === 'Tmp');
        document.querySelector('[data-act="admTrashRestore"]').click(); await wait();
        const back = getCfg().sources.some(s => s.name === 'Tmp') && !getCfg().trash.length;
        const c = getCfg(), day = 86400000;
        await saveCfg({ ...c, trash: [{ kind: 'source', item: { name: 'Old' }, deleted_at: new Date(Date.now() - 31 * day).toISOString() }, { kind: 'source', item: { name: 'New' }, deleted_at: new Date().toISOString() }] });
        const pruned = getCfg().trash.length === 1 && getCfg().trash[0].item.name === 'New';
        switchWorkspace('admin');
        document.querySelector('[data-act="admTrashPurge"]').click(); await wait();
        window.confirm = orig;
        return trashed && back && pruned && !getCfg().trash.length;
      })(),
      'workflow: SLA, stages, sub-status, templates, routing': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 200));
        const orig = window.confirm; window.confirm = () => true;
        setLanguage('en'); switchWorkspace('admin');
        document.querySelector('[data-sla="firstContactHours"]').value = '1';
        const sel = document.querySelector('[data-act="admStageKey"]'); sel.value = 'Contacted'; sel.dispatchEvent(new Event('change', { bubbles: true }));
        const q = k => document.querySelector('#admStage [data-k="' + k + '"]');
        q('l_en').value = evil; q('order').value = '-1'; q('sub').value = 'Birinchi | Первый | First';
        document.querySelector('#admStage [data-k="color"][value="rose"]').checked = true;
        document.querySelector('[data-act="admTplAdd"]').click();
        document.querySelector('[data-tpl-name="en"]').value = 'Reminder';
        document.getElementById('admTpl').value = 'Hi {{full_name}}';
        const tplKey = adm.key;
        document.querySelector('[data-act="admRuleAdd"]').click();
        const rule = document.querySelector('[data-rule]');
        rule.querySelector('[data-k="w_source"]').value = 'Instagram'; rule.querySelector('[data-k="s_operator"]').value = 'Rita';
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const lead = await upsertApplicantRecord({ name: 'Slaw', phone_number: '+998901112233', know_us: 'Instagram', stage: 'New Application' });
        lead.created_at = lead.application_date = new Date(Date.now() - 2 * 3600000).toISOString(); // saving stamps both dates, so age the lead afterwards
        const hand = await upsertApplicantRecord({ name: 'Hand', phone_number: '+998901112244', know_us: 'Instagram', operator_name: 'Zed' });
        const c = getCfg();
        const sla = slaState(lead).key === 'sla_first_contact';
        const stages = stageLabel('Contacted') === evil && getStageBadgeClass('Contacted').includes('rose') && stagesOrdered()[0] === 'Contacted';
        const sub = await patchApplicant(lead.id, { stage: 'Contacted' });
        renderApplicants(); openDossier(sub.id);
        const ds = document.querySelector('[data-act="subStatus"]'); ds.value = 'first'; ds.dispatchEvent(new Event('change', { bubbles: true })); await wait();
        const subOk = getApplicantById(sub.id).custom_fields._sub === 'first' && subStatusOf(getApplicantById(sub.id)).label.en === 'First';
        const inert = !window.__xss;
        openOutreach(sub.id);
        const tpl = [...document.getElementById('outreachTemplate').options].some(o => o.value === tplKey && o.textContent === 'Reminder') && renderOutreachTemplate(tplKey, 'ru', sub) === 'Hi ' + fullName(sub);
        const route = lead.operator_name === 'Rita' && hand.operator_name === 'Zed' && c.routing.length === 1;
        switchWorkspace('admin'); adm.key = tplKey; renderAdmin();
        document.querySelector('[data-act="admTplDelete"]').click();
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const trashed = !getCfg().templates[tplKey] && getCfg().trash.some(x => x.kind === 'template' && x.key === tplKey);
        switchWorkspace('admin');
        document.querySelector('[data-act="admTrashRestore"]').click(); await wait();
        const back = !!getCfg().templates[tplKey];
        window.confirm = orig;
        return sla && stages && subOk && inert && tpl && route && trashed && back;
      })(),
      'custom fields: admin defines, staff fills (applicant, call, chat)': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 200));
        const orig = window.confirm; window.confirm = () => true;
        setLanguage('en');
        const addField = async (entity, name, type, req) => {
          switchWorkspace('admin');
          const s = document.querySelector('[data-act="admFieldEntity"]'); s.value = entity; s.dispatchEvent(new Event('change', { bubbles: true }));
          document.querySelector('[data-act="admFieldAdd"]').click();
          const r = [...document.querySelectorAll('#admFieldList [data-field]')].pop();
          r.querySelector('[data-k="l_en"]').value = name; r.querySelector('[data-k="type"]').value = type; r.querySelector('[data-k="required"]').checked = req;
          r.querySelector('[data-k="options"]').value = 'Bir | Один | One';
          document.querySelector('[data-act="admSave"]').click(); await wait();
        };
        await addField('applicant', evil, 'text', true);
        await addField('applicant', 'Grade', 'number', false);
        await addField('call', 'Reason', 'select', false);
        await addField('chat', 'Note', 'text', false);
        const f = getCfg().fields, [k0, k1] = f.applicant.map(x => x.key), q = (b, k) => b.querySelector('[data-cf-key="' + k + '"]');
        const a = await upsertApplicantRecord({ name: 'Cf', phone_number: '+998901112266', custom_fields: { _sub: 'keep' } });
        openDossier(a.id);
        const box = document.querySelector('#dossierBody [data-cf="applicant"]');
        const shown = box.textContent.includes(evil) && !window.__xss;
        box.querySelector('[data-act="cfSave"]').click(); await wait();
        const blocked = !getApplicantById(a.id).custom_fields[k0];
        q(box, k0).value = 'x'; q(box, k1).value = '7';
        box.querySelector('[data-act="cfSave"]').click(); await wait();
        const cf = getApplicantById(a.id).custom_fields;
        const applicantOk = cf[k0] === 'x' && cf[k1] === 7 && cf._sub === 'keep';
        const host = document.createElement('div'); host.innerHTML = recordingCardHtml(callRecordings[0]); document.body.append(host);
        const ck = f.call[0].key, cbox = host.querySelector('[data-cf="call"]');
        q(cbox, ck).value = 'one'; cbox.querySelector('[data-act="cfSave"]').click(); await wait();
        const callOk = cv['call:' + recKey(callRecordings[0])]?.[ck] === 'one'; host.remove();
        igDemo(); ig.open = 'demo-ig-1'; renderInbox();
        const gbox = document.querySelector('#igWorkspace [data-cf="chat"]'), gk = f.chat[0].key;
        q(gbox, gk).value = 'hello'; gbox.querySelector('[data-act="cfSave"]').click(); await wait();
        const chatOk = cv['chat:demo-ig-1']?.[gk] === 'hello' && JSON.parse(localStorage.getItem('unicall_custom_values'))['chat:demo-ig-1'][gk] === 'hello';
        switchWorkspace('admin');
        document.querySelector('[data-act="admFieldRemove"][data-i="0"]').click();
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const gone = !getCfg().fields.chat.length && getCfg().trash.some(x => x.kind === 'field' && x.entity === 'chat');
        switchWorkspace('admin');
        document.querySelector('[data-act="admTrashRestore"]').click(); await wait();
        const back = getCfg().fields.chat.length === 1 && !getCfg().trash.length && cv['chat:demo-ig-1'][gk] === 'hello';
        window.confirm = orig;
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); switchWorkspace('admin'); renderAdmin(); openDossier(a.id); return !!document.querySelector('#dossierBody [data-cf="applicant"]') && document.getElementById('adminWorkspace').textContent.includes(t('admFields')); });
        return shown && blocked && applicantOk && callOk && chatOk && gone && back && langs;
      })(),
      'queue counts down to the callback': await (async () => {
        await upsertApplicantRecord({ name: 'Timer', phone_number: '+998901112211', priority: 'Urgent', callback_date: new Date(Date.now() - 90000).toISOString(), created_at: new Date().toISOString() });
        setLanguage('en'); switchWorkspace('dialer'); uc2.dialer.search = 'timer'; renderDialer();
        const el = document.querySelector('#dialerQueue [data-due]');
        return !!el && el.textContent.includes('late 01:3') && el.classList.contains('text-rose-600');
      })()
    };
  });
  await page.setViewportSize({ width: 390, height: 800 });
  for (const ws of ['admin', 'analytics']) {
    result[ws + ' fits 390px'] = await page.evaluate(k => { switchWorkspace(k); return document.documentElement.scrollWidth <= 392; }, ws);
  }
  result['no errors'] = errors.length === 0;
  const missing = await page.evaluate(() => [...__missing]);
  for (const [name, ok] of Object.entries(result)) console.log((ok ? 'ok   ' : 'FAIL ') + name);
  console.log('MISSING', JSON.stringify(missing));
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(result).every(Boolean) && !missing.length ? 0 : 1);
})();
