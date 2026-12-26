// Lead sources, source analytics, admin portal, 3 languages, 390px, hostile text.
const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open({ query: '?admin=1' });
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
      'source saved with spend': cfg.sources[0].months[thisMonth()] === 500 && cfg.sources.some(s => s.name === evil),
      'edited template used': message === 'Custom MSci Pharmacy',
      'new source offered on the intake form': options.includes(evil),
      'old values map to sources': sourceOf({ know_us: 'Instagram Ads' }) === 'Instagram Ads' && sourceOf({ know_us: 'Instagram' }) === 'Instagram' && sourceOf({ know_us: 'School Fair' }) === 'School visit' && sourceOf({ know_us: '' }) === 'Unknown',
      'do not assume ad platform': sourceOf({know_us:'Facebook'})==='Facebook' && sourceOf({know_us:'Meta Ads'})==='Meta Ads' && sourceOf({know_us:'Lead Ads'})==='Unknown',
      'split acquisition and import': sourceOf({know_us:'Website',custom_fields:{admission_list_id:'1'}})==='Admission list' && sourceOf({know_us:'Telegram',custom_fields:{admission_list_id:'1'}})==='Telegram',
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
        await saveCfg({ ...base, sources: [...base.sources, { name: 'Tmp' }] });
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
        document.querySelector('[data-act="admStagePick"][data-stage="Contacted"]').click();
        const q = k => document.querySelector('#admStage [data-k="' + k + '"]');
        q('l_en').value = evil; q('order').value = '-1'; q('sub').value = 'Birinchi | Первый | First';
        document.querySelector('#admStage [data-k="color"][value="rose"]').checked = true;
        document.querySelector('[data-act="admTplAdd"]').click();
        document.querySelector('[data-tpl-name="en"]').value = 'Reminder';
        document.getElementById('admTpl').value = 'Hi {{full_name}}';
        const tplKey = adm.key;
        const clickRb = sel => document.querySelector(sel).click();
        clickRb('[data-act="admRuleMenu"]'); clickRb('[data-act="admRuleAdd"]');
        const ri = adm.draft.routing.length - 1;
        clickRb(`[data-act="admRulePick"][data-i="${ri}"][data-g="when"][data-k="source"][data-v="Instagram"]`);
        clickRb(`[data-act="admRuleTile"][data-i="${ri}"][data-k="operator_name"]`);
        adm.users = [{ user_id: 'u1', email: 'rita@ptu.uz', full_name: 'Rita', role: 'call_center', is_active: true }]; // Local Demo Mode keeps the typed list
        adm.draft.operators = 'Rita'; renderAdmin();
        clickRb(`[data-act="admRulePick"][data-i="${ri}"][data-g="set"][data-k="operator_name"][data-v="Rita"]`);
        clickRb(`[data-act="admRuleTile"][data-i="${ri}"][data-k="task"]`);
        document.querySelector(`[data-rk="task"][data-i="${ri}"]`).value = 'Call within 1 hour';
        document.querySelector(`[data-rk="name"][data-i="${ri}"]`).value = 'Instagram to Rita';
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
        const route = lead.operator_name === 'Rita' && hand.operator_name === 'Zed' && c.routing.length === 1 && c.routing[0].name === 'Instagram to Rita' && c.routing[0].set.task === 'Call within 1 hour';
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
      'layout: every registry key has an element': UI_STATIC().filter(x => x[1] !== 'col').every(x => document.querySelector('[data-ui="' + x[0] + '"]')),
      'layout: reorder (arrow + drag), hide, rename, roles, fields, trash': await (async () => {
        const w = () => new Promise(r => setTimeout(r, 200));
        const row = k => document.querySelector('[data-ui-row="' + k + '"]');
        const order = g => [...document.querySelectorAll('[data-ui-group="' + g + '"] > li')].map(l => l.dataset.uiRow);
        const visual = () => [...document.querySelectorAll('[data-ui^="nav."]')].sort((a, b) => Number(a.style.order) - Number(b.style.order)).map(e => e.dataset.ui);
        uc2.table.cols = Object.keys(TABLE_COLUMNS);
        setLanguage('en'); switchWorkspace('admin'); adm.draft = null; renderAdmin();
        const n0 = order('nav'), i = n0.indexOf('nav.pipeline'), want = [...n0]; [want[i - 1], want[i]] = [want[i], want[i - 1]];
        row('nav.pipeline').querySelector('[data-act="admUiMove"][data-d="-1"]').click();
        const dt = new DataTransfer(), fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
        fire(row('col.score'), 'dragstart'); fire(row('col.phone'), 'dragover'); fire(row('col.phone'), 'drop');
        const dragged = order('col').indexOf('col.score') < order('col').indexOf('col.phone');
        row('btn.merge').querySelector('[data-k="visible"]').checked = false;
        for (const l of ['uz', 'ru', 'en']) row('btn.import').querySelector('[data-k="l_' + l + '"]').value = evil;
        row('nav.call').querySelector('[data-k="l_en"]').value = 'My calls';
        row('col.phone').querySelector('[data-k="visible"]').checked = false;
        row('card.funnel').querySelector('[data-role="call_center"]').checked = false;
        document.querySelector('[data-ui-group="field.chat"] [data-role="call_center"]').checked = false;
        document.querySelector('[data-act="admSave"]').click(); await w();
        const imp = document.querySelector('[data-ui="btn.import"]'), cols = uiCols();
        const base = {
          order: visual().join() === want.join(),
          dragged: dragged && cols.indexOf('score') >= 0 && !cols.includes('phone'),
          hidden: getComputedStyle(document.querySelector('[data-ui="btn.merge"]')).display === 'none',
          inert: imp.textContent.includes('onerror') && !imp.querySelector('img') && !window.__xss,
          head: !document.getElementById('applicantsTableHead').textContent.includes(t('colPhone'))
        };
        const rename = document.getElementById('workspaceTabCallText').textContent === 'My calls' && (setLanguage('ru'), document.getElementById('workspaceTabCallText').textContent === t('navCall')) && (setLanguage('en'), document.getElementById('workspaceTabCallText').textContent === 'My calls');
        const role0 = currentStaffRole, funnel = document.querySelector('[data-ui="card.funnel"]'), chat = () => fieldsHtml('chat', 'demo-ig-1').includes('data-cf-key');
        const adminSees = !funnel.hasAttribute('data-ui-hidden') && chat();
        currentStaffRole = 'call_center'; applyUiOverrides();
        const ccBlind = funnel.hasAttribute('data-ui-hidden') && !chat();
        currentStaffRole = role0; applyUiOverrides();
        const keep = cfgUi; cfgUi = { ...cfgUi, 'nav.admin': { hidden: true, order: null, label: { uz: '', ru: '', en: '' }, roles: null } };
        const locked = uiState('nav.admin').hidden === false; cfgUi = keep;
        switchWorkspace('admin'); adm.draft = null; renderAdmin();
        row('btn.merge').querySelector('[data-act="admUiReset"]').click();
        document.querySelector('[data-act="admSave"]').click(); await w();
        const trashed = getCfg().trash.some(x => x.kind === 'ui' && x.key === 'btn.merge') && !getCfg().ui['btn.merge'] && !document.querySelector('[data-ui="btn.merge"]').hasAttribute('data-ui-hidden');
        switchWorkspace('admin');
        [...document.querySelectorAll('[data-act="admTrashRestore"]')].find(b => b.closest('li').textContent.includes('btn.merge')).click(); await w();
        const restored = getCfg().ui['btn.merge']?.hidden === true && document.querySelector('[data-ui="btn.merge"]').hasAttribute('data-ui-hidden');
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); switchWorkspace('admin'); renderAdmin(); return document.getElementById('adminWorkspace').textContent.includes(t('admLayoutNote')); });
        await saveCfg({ ...getCfg(), ui: {} }); uc2.table.cols = [...TABLE_DEFAULT_COLS];
        return Object.values(base).every(Boolean) && rename && adminSees && ccBlind && locked && trashed && restored && langs && !document.querySelector('[data-ui-hidden]');
      })(),
      'custom buttons: create, place, roles, 5 actions, trash': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 200)), calls = [], origFetch = window.fetch, origConfirm = window.confirm, origExport = window.exportWorkbook, role0 = currentStaffRole;
        window.confirm = () => true; window.fetch = async (u, o) => { calls.push([u, o.body]); return { ok: true }; };
        let exp = 0; window.exportWorkbook = () => { exp++; };
        setLanguage('en'); switchWorkspace('admin'); adm.draft = null; renderAdmin();
        const last = () => [...document.querySelectorAll('#admButtonList [data-btn]')].pop();
        document.querySelector('[data-act="admBtnAdd"]').click();
        last().querySelector('[data-k="l_en"]').value = '<img src=x onerror="window.__xss=1">Hook';
        const ty = last().querySelector('[data-k="type"]'); ty.value = 'webhook'; ty.dispatchEvent(new Event('change', { bubbles: true }));
        last().querySelector('[data-k="arg"]').value = 'http://bad.example/x';
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const blocked = getCfg().buttons.length === 0;
        last().querySelector('[data-k="arg"]').value = 'https://hook.example/x';
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const mk = (id, place, en, type, arg, roles) => ({ id, place, icon: 'star', roles: roles || null, label: { uz: '', ru: '', en }, action: { type, arg } });
        await saveCfg({ ...getCfg(), buttons: [...getCfg().buttons, mk('b_open', 'toolbar', 'Go inbox', 'open', 'inbox'), mk('b_stage', 'dossier', 'To contacted', 'stage', 'Contacted'), mk('b_tpl', 'dossier', 'Say hi', 'template', 'intro'),
          mk('b_exp', 'toolbar', 'Dump', 'export', '', ['admin']), mk('b_bad', 'toolbar', 'Bad', 'webhook', 'javascript:alert(1)')] });
        const stored = getCfg().buttons, shape = stored.length === 5 && stored[0].action.arg === 'https://hook.example/x' && !stored.some(b => b.id === 'b_bad');
        const a = applicants.find(x => x.stage !== 'Contacted'), btn = (slot, id) => document.querySelector('[data-ui-slot="' + slot + '"] [data-id="' + id + '"]');
        switchWorkspace('pipeline'); openDossier(a.id); await wait();
        const hook = document.querySelector('[data-ui-slot="dossier"] [data-act="cfgBtn"]');
        const where = !!hook && !!btn('dossier', 'b_stage') && !!btn('dossier', 'b_tpl') && !!btn('toolbar', 'b_open') && !btn('toolbar', 'b_stage');
        const inert = !window.__xss && hook.textContent.includes('<img');
        hook.click(); await wait();
        const hooked = calls.length === 1 && calls[0][0] === 'https://hook.example/x' && JSON.parse(calls[0][1]).phone === a.phone_number;
        btn('dossier', 'b_stage').click(); await wait();
        const staged = getApplicantById(a.id).stage === 'Contacted';
        btn('dossier', 'b_tpl').click(); await wait();
        const tpl = uc2.outreach.id === a.id && uc2.outreach.template === 'intro';
        btn('toolbar', 'b_exp').click(); const adminExp = exp === 1;
        btn('toolbar', 'b_open').click(); const opened = currentWorkspace === 'inbox';
        currentStaffRole = 'call_center'; applyUiOverrides();
        const roleHidden = !btn('toolbar', 'b_exp') && !!btn('toolbar', 'b_open'); currentStaffRole = role0; applyUiOverrides();
        switchWorkspace('admin'); adm.draft = null; renderAdmin();
        document.querySelector('[data-btn="b_open"] [data-act="admBtnRemove"]').click();
        document.querySelector('[data-act="admSave"]').click(); await wait();
        const ti = getCfg().trash.findIndex(x => x.kind === 'button' && x.item.id === 'b_open');
        const trashed = ti >= 0 && !getCfg().buttons.some(b => b.id === 'b_open');
        switchWorkspace('admin'); document.querySelector('[data-act="admTrashRestore"][data-i="' + ti + '"]').click(); await wait();
        const back = getCfg().buttons.some(b => b.id === 'b_open');
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); switchWorkspace('admin'); renderAdmin(); return document.getElementById('adminWorkspace').textContent.includes(t('admButtons')) && !!document.querySelector('[data-btn] [data-k="type"] option[value="webhook"]'); });
        await saveCfg({ ...getCfg(), buttons: [] });
        window.fetch = origFetch; window.confirm = origConfirm; window.exportWorkbook = origExport;
        return blocked && shape && where && inert && hooked && staged && tpl && adminExp && opened && roleHidden && trashed && back && langs;
      })(),
      'users: list, role, active, invite': await (async () => {
        const rows = [{ user_id: 'u1', email: 'a@ptu.uz', full_name: '<img src=x onerror="window.__xss=1">', role: 'call_center', is_active: true }, { user_id: 'u2', email: 'b@ptu.uz', full_name: '', role: 'pending', is_active: false }];
        const calls = [], q = { select: () => q, order: () => Promise.resolve({ data: rows }), update: p => ({ eq: (k, v) => { calls.push(['upd', v, p]); return Promise.resolve({ error: null }); } }) };
        const stub = { from: () => q, functions: { invoke: (n, o) => { calls.push(['inv', n, o.body]); return Promise.resolve({ data: { ok: true }, error: null }); } } };
        const demoNote = (switchWorkspace('admin'), renderAdmin(), !document.getElementById('admUserList'));
        const sb0 = supabaseClient, wait = () => new Promise(r => setTimeout(r, 50));
        supabaseClient = stub; adm.users = null; adm.draft = null; switchWorkspace('admin'); renderAdmin(); await wait();
        const listed = document.querySelectorAll('#admUserList [data-uid]').length === 2;
        const sel = document.querySelector('[data-uid="u1"] [data-act="admUserRole"]'); sel.value = 'admissions'; sel.dispatchEvent(new Event('change', { bubbles: true })); await wait();
        const chk = document.querySelector('[data-uid="u2"] [data-act="admUserActive"]'); chk.checked = true; chk.dispatchEvent(new Event('change', { bubbles: true })); await wait();
        document.getElementById('admInviteEmail').value = 'bad'; document.querySelector('[data-act="admUserInvite"]').click(); await wait();
        document.getElementById('admInviteEmail').value = 'new@ptu.uz'; document.getElementById('admInviteRole').value = 'admissions'; document.querySelector('[data-act="admUserInvite"]').click(); await wait();
        const ok = calls.some(c => c[0] === 'upd' && c[1] === 'u1' && c[2].role === 'admissions') && calls.some(c => c[0] === 'upd' && c[1] === 'u2' && c[2].is_active === true)
          && calls.filter(c => c[0] === 'inv').length === 1 && calls.find(c => c[0] === 'inv')[2].email === 'new@ptu.uz';
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); renderAdmin(); return document.getElementById('adminWorkspace').textContent.includes(t('admUsers')); });
        supabaseClient = sb0; adm.users = null; adm.draft = null;
        return demoNote && listed && ok && langs && !window.__xss;
      })(),
      'integrations: save non-secret settings and test buttons': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 50)), sb0 = supabaseClient, fetch0 = window.fetch, srvOn = srv.on;
        const urls = []; window.fetch = u => { urls.push(String(u)); return Promise.resolve({ ok: !/bad/.test(u), status: 503 }); };
        const out = k => document.querySelector(`[data-int-out="${k}"]`).textContent;
        const run = async k => { document.querySelector(`[data-act="admTest"][data-k="${k}"]`).click(); await wait(); return out(k); };
        adm.draft = null; setLanguage('en'); switchWorkspace('admin'); renderAdmin();
        const set = (k, v) => { document.querySelector(`[data-int="${k}"]`).value = v; };
        set('ig', 'https://bridge.example.com/'); set('tg', '@ptu_bot'); set('od', 'OneDrive/PTU');
        const ig = await run('ig'); set('ig', 'https://bad.example.com'); const igBad = await run('ig');
        const sbDemo = await run('sb'), tgDemo = await run('tg');
        supabaseClient = { from: () => ({ select: () => ({ limit: () => Promise.resolve({ error: null }) }) }), rpc: () => Promise.resolve({ error: null }) };
        const sbOk = await run('sb'); supabaseClient = sb0;
        srv.on = true; const hits = []; srv.url = ''; window.fetch = (u, o) => { hits.push(String(u)); return Promise.resolve({ ok: true, json: () => Promise.resolve(/telegram/.test(u) ? { configured: true, session: true } : { configured: true, error: '' }) }); };
        const tg = await run('tg'), od = await run('od'); srv.on = srvOn;
        set('ig', 'https://bridge.example.com/'); document.querySelector('[data-act="admSave"]').click(); await wait(); window.fetch = fetch0;
        const saved = getCfg().integrations; adm.draft = null;
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); renderAdmin(); return document.getElementById('adminWorkspace').textContent.includes(t('admIntegrations')); });
        setLanguage('en'); adm.draft = null;
        return urls[0] === 'https://bridge.example.com/health' && ig === t('admIntOk') && igBad.startsWith('Failed: HTTP 503') && sbDemo.includes('Cloud mode') && tgDemo.includes('agent PC')
          && sbOk === t('admIntOk') && tg === t('admIntOk') && od === t('admIntOk') && hits.some(h => h.endsWith('/api/telegram/status')) && hits.some(h => h.endsWith('/api/excel/status'))
          && saved.ig === 'https://bridge.example.com' && saved.tg === 'ptu_bot' && saved.od === 'OneDrive/PTU' && cleanInt({ ig: 'javascript:alert(1)', tg: 'a b' }).ig === '' && cleanInt({ tg: 'a b' }).tg === '' && langs;
      })(),
      'telegram modes: save, reload, hostile name inert': await (async () => {
        const wait = () => new Promise(r => setTimeout(r, 50));
        adm.draft = null; setLanguage('en'); switchWorkspace('admin'); renderAdmin();
        const q = s => document.querySelector(s);
        q('[data-tg-mode="handoff"]').checked = true; q('[data-tg-mode="staff"]').checked = true;
        q('#admTgStaff').value = '123456789 | <img src=x onerror=alert(1)>\nabc\n987 | Aziza';
        q('[data-act="admSave"]').click(); await wait();
        const s = getCfg().integrations; adm.draft = null; renderAdmin();
        const html = q('#admTgStaff').value, inert = !document.querySelector('#adminWorkspace img');
        const langs = ['uz', 'ru', 'en'].every(l => { setLanguage(l); renderAdmin(); return document.getElementById('adminWorkspace').textContent.includes(t('admTgModes')); });
        setLanguage('en'); adm.draft = null;
        return s.tgModes.handoff && s.tgModes.staff && s.tgStaff.length === 2 && s.tgStaff[1].tg_id === '987' && html.includes('<img') && inert && langs;
      })(),
      'queue counts down to the callback': await (async () => {
        await upsertApplicantRecord({ name: 'Timer', phone_number: '+998901112211', priority: 'Urgent', callback_date: new Date(Date.now() - 90000).toISOString(), created_at: new Date().toISOString() });
        setLanguage('en'); switchWorkspace('dialer'); uc2.dialer.search = 'timer'; renderDialer();
        const el = document.querySelector('#dialerQueue [data-due]');
        return !!el && el.textContent.includes('late 01:3') && el.classList.contains('text-rose-600');
      })()
    };
  });
  // a real mouse: drag, rename in place, hide, and drag a stage, then publish
  await page.evaluate(() => { closeModal('dossierModal'); setLanguage('en'); switchWorkspace('admin'); adm.draft = null; adm.tab = 'layout'; renderAdmin(); });
  await page.locator('#admLayoutList > summary').click();
  await page.locator('[data-ui-row="nav.pipeline"]').dragTo(page.locator('[data-ui-row="nav.call"]'), { targetPosition: { x: 60, y: 3 } });
  await page.locator('[data-ui-row="nav.admission"] [data-ui-name]').click();
  await page.keyboard.type('Student office');
  await page.keyboard.press('Enter');
  await page.locator('[data-ui-row="nav.inbox"] .ui-eye').click();
  await page.locator('[data-act="admTab"][data-tab="stages"]').click();
  await page.locator('[data-stage-chip="Contacted"]').dragTo(page.locator('[data-stage-chip="New Application"]'), { targetPosition: { x: 3, y: 10 } });
  await page.locator('[data-act="admSave"]').click();
  await page.waitForTimeout(300);
  result['layout: works with the mouse'] = await page.evaluate(() => {
    const ui = getCfg().ui, order = k => Number(document.querySelector('[data-ui="' + k + '"]').style.order);
    return order('nav.pipeline') < order('nav.call') && ui['nav.admission'].label.en === 'Student office' && !ui['nav.admission'].label.uz && ui['nav.inbox'].hidden && stagesOrdered()[0] === 'Contacted';
  });
  await page.evaluate(() => saveCfg({ ...getCfg(), ui: {}, stages: {} }));
  await page.setViewportSize({ width: 390, height: 800 });
  await page.addStyleTag({ content: '*{font-family:"Courier New",monospace!important}' }); // a wide font, so phone overflow shows on every OS
  for (const ws of ['admin', 'analytics']) {
    result[ws + ' fits 390px'] = await page.evaluate(k => { switchWorkspace(k); return document.documentElement.scrollWidth <= 392; }, ws);
  }
  result['every admin tab fits 390px'] = await page.evaluate(() => { switchWorkspace('admin'); return [...document.querySelectorAll('[data-act="admTab"]')].every(b => { b.click(); return document.documentElement.scrollWidth <= 392; }); });
  const missing = await page.evaluate(() => [...__missing]);
  // from the admin page straight to editing the real pages, with what was typed but not saved
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.evaluate(async () => { await cfgDraftSave(null); });
  await page.goto(page.url().split('?')[0] + '?admin=1');
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && adm.draft && applicants.length > 0, null, { timeout: 8000 });
  await page.locator('#edOpenBtn').click();
  await page.waitForSelector('#edBar', { timeout: 8000 });
  result['admin page: nothing typed, no changes and the first steps are shown'] = await page.evaluate(() => !edChanges().length && !cfgDraft && ed.pop?.type === 'start');
  for (const [from, sel] of [['header button', '#edOpenBtn'], ['layout tab button', '#admLayout [data-act="edStart"]']]) {
    await page.goto(page.url().split('?')[0] + '?admin=1');
    await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && adm.draft && applicants.length > 0, null, { timeout: 8000 });
    await page.locator('[data-act="admTab"][data-tab="lists"]').click();
    await page.locator('#admProgrammes').fill('Typed ' + from);
    await page.locator('[data-act="admTab"][data-tab="layout"]').click();
    await page.locator(sel).click();
    await page.waitForSelector('#edBar', { timeout: 8000 });
    result['admin page: ' + from + ' opens Edit screen'] = await page.evaluate(x => !location.search && currentWorkspace !== 'admin' && ed.cfg.programmes[0] === 'Typed ' + x, from);
    await page.evaluate(async () => { edEnd(); await cfgDraftSave(null); });
  }
  result['no errors'] = errors.length === 0;
  await page.evaluate(() => saveCfg({ ...getCfg(), ui: { 'btn.merge': { hidden: true, order: null, label: { uz: '', ru: '', en: '' }, roles: null } } }));
  await page.goto(page.url().split('?')[0] + '?safe=1');
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0, null, { timeout: 8000 });
  result['?safe=1 ignores overrides'] = await page.evaluate(() => getCfg().ui['btn.merge'].hidden === true && !document.querySelector('[data-ui-hidden]'));
  for (const [name, ok] of Object.entries(result)) console.log((ok ? 'ok   ' : 'FAIL ') + name);
  console.log('MISSING', JSON.stringify(missing));
  if (errors.length) console.log(errors.join('\n'));
  await browser.close();
  process.exit(Object.values(result).every(Boolean) && !missing.length ? 0 : 1);
})();
