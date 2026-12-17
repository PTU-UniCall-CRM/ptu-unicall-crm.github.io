const { open } = require('./lib');
(async () => {
  const { browser, page, errors } = await open();
  const info = await page.evaluate(() => ({ n: applicants.length, recs: callRecordings.length, ws: currentWorkspace, role: currentStaffRole, rows: document.querySelectorAll('#applicantsTableBody tr').length }));
  console.log(info); console.log(errors.slice(0, 15).join('\n'));
  process.exit(errors.length ? 1 : 0);
})();
