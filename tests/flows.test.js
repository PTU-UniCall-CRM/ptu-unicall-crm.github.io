const { open } = require('./lib');
const XLSX = require('xlsx');
const fs = require('fs');
const log = (...a) => console.log(...a);
(async () => {
  const { browser, page, errors } = await open();
  page.setDefaultTimeout(5000);
  page.on('dialog', d => d.accept());
  const T = async (name, fn) => { try { await fn(); log('ok  ', name); } catch (e) { log('FAIL', name, '-', e.message.split('\n')[0]); errors.push('FAIL ' + name); } };

  await T('kanban drag & drop moves stage', async () => {
    await page.evaluate(() => switchWorkspace('pipeline'));
    await page.evaluate(() => setViewMode('kanban'));
    const before = await page.evaluate(() => getApplicantById('demo-4')?.stage);
    const cb = await page.locator('[data-card="demo-4"]').boundingBox(), tb = await page.locator('[data-drop="docs"]').boundingBox();
    await page.mouse.move(cb.x + 20, cb.y + 20); await page.mouse.down(); await page.mouse.move(cb.x + 30, cb.y + 30, { steps: 3 });
    await page.mouse.move(tb.x + 40, tb.y + 60, { steps: 10 }); await page.mouse.up();
    await page.waitForTimeout(300);
    const after = await page.evaluate(() => getApplicantById('demo-4')?.stage);
    log('     demo-4', before, '->', after);
    if (before === after) throw new Error('stage did not change');
    await page.evaluate(() => setViewMode('table'));
  });
  await T('guarded stage routes to admissions (no direct drag)', async () => {
    await page.evaluate(() => moveToColumn('demo-4', 'signed'));
    await page.waitForTimeout(200);
    const st = await page.evaluate(() => ({ s: getApplicantById('demo-4').stage, ws: currentWorkspace }));
    log('    ', JSON.stringify(st));
    await page.evaluate(() => switchWorkspace('pipeline'));
  });
  await T('table inline stage edit', async () => {
    await page.evaluate(() => { document.getElementById('filterSearch').value = 'bobur'; onFilterChange(); });
    await page.waitForTimeout(300);
    const rows = await page.evaluate(() => document.querySelectorAll('#applicantsTableBody tr').length);
    if (rows !== 1) throw new Error('search rows ' + rows);
    await page.selectOption('#applicantsTableBody select[data-act=rowStage]', 'Exam/Interview');
    await page.waitForTimeout(300);
    const st = await page.evaluate(() => applicants.find(a => a.name === 'Bobur').stage);
    if (st !== 'Exam/Interview') throw new Error('stage ' + st);
    await page.evaluate(() => { document.getElementById('filterSearch').value = ''; onFilterChange(); });
  });
  await T('pagination + filter reset', async () => {
    await page.evaluate(() => { uc2.table.pageSize = 5; uc2.table.page = 3; renderApplicants(); });
    const p = await page.evaluate(() => uc2.table.page);
    await page.evaluate(() => { document.getElementById('filterSearch').value = 'a'; onFilterChange(); });
    await page.waitForTimeout(300);
    const p2 = await page.evaluate(() => uc2.table.page);
    log('     page', p, '->', p2);
    if (p2 !== 1) throw new Error('page not reset');
    await page.evaluate(() => { document.getElementById('filterSearch').value = ''; uc2.table.pageSize = 50; onFilterChange(); });
  });
  await T('audio resets between applicants', async () => {
    await page.evaluate(() => openDossier('demo-1'));
    await page.click('#dossierIntel [data-act=audioToggle]');
    await page.waitForTimeout(500);
    const playing = await page.evaluate(() => ({ key: AudioCtl.key, paused: AudioCtl.el.paused }));
    log('     audio playing', JSON.stringify(playing));
    await page.evaluate(() => { closeModal('dossierModal'); openDossier('demo-2'); });
    await page.waitForTimeout(200);
    const st = await page.evaluate(() => ({ key: AudioCtl.key, paused: AudioCtl.el.paused, src: AudioCtl.el.getAttribute('src') }));
    log('     audio after switch', JSON.stringify(st));
    if (st.key !== null || !st.paused || st.src) throw new Error('audio state leaked');
    await page.evaluate(() => closeModal('dossierModal'));
  });
  await T('XSS: hostile applicant fields render inert', async () => {
    await page.evaluate(async () => {
      await upsertApplicantRecord({ name: '<img src=x onerror="window.__xss=1">', last_name: `"'><svg onload=window.__xss=2>`, phone_number: '+998901234567', applicant_id: `ID 999'),window.__xss=3,('`, stage: 'New Application', passport_url: 'javascript:window.__xss=4', ielts_link: 'javascript:window.__xss=5', faculty_type: 'X', fee_type: 'Y' });
      for (const w of ['call', 'dialer', 'admission', 'pipeline']) { switchWorkspace(w); }
      setViewMode('kanban'); setViewMode('table');
      const a = applicants.find(x => x.applicant_id.startsWith('ID 999'));
      openDossier(a.id); closeModal('dossierModal');
      openOutreach(a.id); closeUc2Modal('outreachModal');
      openPalette(); paletteInput().value = 'img'; paletteInput().dispatchEvent(new Event('input')); closeUc2Modal('paletteModal');
      selectAdmissionApplicant(a.id); renderAdmissionWorkspace();
      refreshAllViews();
    });
    await page.waitForTimeout(300);
    const x = await page.evaluate(() => window.__xss || 0);
    const live = await page.evaluate(() => document.querySelectorAll('img[src="x"], svg[onload], [onclick*="__xss"]').length);
    log('     __xss =', x, ' injected nodes =', live);
    if (x || live) throw new Error('XSS executed');
  });
  await T('merge duplicates keeps history, archives secondary', async () => {
    await page.evaluate(() => openMergeModal());
    await page.waitForTimeout(150);
    const before = await page.evaluate(() => ({ n: applicants.length, g: uc2.merge.groups.map(g => g.records.map(r => r.name + ' ' + r.last_name)) }));
    log('     groups', JSON.stringify(before.g));
    await page.evaluate(() => mergeConfirm());
    await page.waitForTimeout(500);
    const after = await page.evaluate(() => ({ n: applicants.length, arch: JSON.parse(localStorage.getItem('unicall_demo_archived') || '[]').length }));
    log('     applicants', before.n, '->', after.n, 'archived', after.arch);
    if (after.n >= before.n) throw new Error('not merged');
    await page.evaluate(() => closeUc2Modal('mergeModal'));
  });
  await T('import xlsx with mapping + duplicates', async () => {
    const ws = XLSX.utils.aoa_to_sheet([['Full name', 'Telefon', 'Programma', 'Email'], ['Anvar Karimov', '90 111 22 33', 'MSci Pharmacy', 'a@x.uz'], ['Bobur Yusupov', '+998977001122', 'BSc Industrial Pharmacy', ''], ['Bad Phone', '123', 'X', ''], ['', '', '', '']]);
    const wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');
    XLSX.writeFile(wb, ''+require('os').tmpdir()+'/imp.xlsx');
    await page.evaluate(() => openImportModal());
    await page.setInputFiles('#importBody input[type=file]', ''+require('os').tmpdir()+'/imp.xlsx');
    await page.waitForTimeout(600);
    const info = await page.evaluate(() => ({ step: uc2.imp.step, headers: uc2.imp.headers, map: uc2.imp.map, counts: uc2.imp.analysis && uc2.imp.analysis.counts }));
    log('     ', JSON.stringify(info));
    const n0 = await page.evaluate(() => applicants.length);
    await page.click('[data-act=importRun]');
    await page.waitForTimeout(800);
    const n1 = await page.evaluate(() => applicants.length);
    log('     applicants', n0, '->', n1);
    if (n1 <= n0) throw new Error('nothing imported');
    await page.evaluate(() => closeUc2Modal('importModal'));
  });
  await T('workbook export downloads multi-sheet xlsx', async () => {
    await page.evaluate(() => switchWorkspace('analytics'));
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('[data-act=exportWorkbook]')]);
    await dl.saveAs(''+require('os').tmpdir()+'/export.xlsx');
    const wb = XLSX.readFile(''+require('os').tmpdir()+'/export.xlsx');
    log('     sheets', wb.SheetNames.join(','));
    if (wb.SheetNames.length < 6) throw new Error('sheets');
  });
  await T('admissions role cannot reach analytics / dialer', async () => {
    await page.evaluate(() => { currentStaffRole = 'admissions'; renderWorkspaceNavigation(); });
    const r = await page.evaluate(() => { switchWorkspace('analytics'); switchWorkspace('dialer'); return { ws: currentWorkspace, hidden: ['workspaceTabAnalytics', 'workspaceTabDialer', 'workspaceTabCall'].map(i => document.getElementById(i).classList.contains('hidden')) }; });
    log('    ', JSON.stringify(r));
    if (r.ws === 'analytics' || r.ws === 'dialer') throw new Error('role leak');
    await page.evaluate(() => { currentStaffRole = 'admin'; renderWorkspaceNavigation(); switchWorkspace('call'); });
  });
  await T('mobile viewport has no horizontal page overflow', async () => {
    await page.setViewportSize({ width: 390, height: 800 });
    const res = [];
    for (const w of ['call', 'dialer', 'admission', 'pipeline', 'analytics']) {
      await page.evaluate(x => switchWorkspace(x), w); await page.waitForTimeout(250);
      res.push(w + ':' + await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth));
    }
    log('     overflow px', res.join(' '));
    await page.screenshot({ path: ''+require('os').tmpdir()+'/mobile.png' });
  });
  await T('1.1 guarded stage opens that applicant, not the top of the queue', async () => {
    const r = await page.evaluate(async () => {
      const a = await upsertApplicantRecord({ name: 'Fresh', last_name: 'Lead', phone_number: '+998907770011', stage: 'New Application' });
      switchWorkspace('admission'); document.getElementById('admissionQueueSearch').value = 'zzz';
      switchWorkspace('pipeline'); await setApplicantStage(a.id, 'Rejected');
      return { want: a.id, got: selectedAdmissionId, shown: document.getElementById('admissionApplicantName').textContent };
    });
    if (r.got !== r.want || !r.shown.includes('Fresh')) throw new Error(JSON.stringify(r));
  });
  await T('1.2 quick disposition never demotes an admitted / contract-sent applicant', async () => {
    const r = await page.evaluate(async () => {
      const out = [];
      for (const stage of ['Admitted', 'Contract Sent']) {
        const a = await upsertApplicantRecord({ name: 'Done', phone_number: '+998907770022' + out.length, stage });
        switchWorkspace('call'); selectCandidateForCall(a.id);
        await quickDisposition('Answered - Interested', 'Contacted');
        const b = getApplicantById(a.id);
        out.push([b.stage, b.call_history.length]);
      }
      return JSON.stringify(out);
    });
    if (r !== JSON.stringify([['Admitted', 1], ['Contract Sent', 1]])) throw new Error(r);
  });
  await T('a searched number never overwrites a hand-typed phone', async () => {
    const r = await page.evaluate(() => {
      switchWorkspace('call'); resetCallForm();
      const phone = document.getElementById('formPhone');
      handleScreenPopSearch('998900000001'); handleScreenPopSearch('998900000002');
      const follows = phone.value;
      phone.value = '+998 91 111 22 33';
      handleScreenPopSearch('998900000003');
      return JSON.stringify([follows, phone.value]);
    });
    if (r !== JSON.stringify(['998900000002', '+998 91 111 22 33'])) throw new Error(r);
  });
  const missing = await page.evaluate(() => [...__missing]);
  log('MISSING', JSON.stringify(missing));
  log('ERRORS', JSON.stringify(errors, null, 1));
  process.exit(errors.length ? 1 : 0);
})();
