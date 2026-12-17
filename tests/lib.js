const { chromium } = require('playwright');
const fs = require('fs');
const N = require('path').join(__dirname,'..','node_modules')+'/';
const css = fs.readFileSync(require('path').join(__dirname,'tw.out.css'), 'utf8');
const files = {
  'cdn.tailwindcss.com': `(function(){var s=document.createElement('style');s.textContent=${JSON.stringify(css)};document.head.appendChild(s);})();`,
  'unpkg.com/lucide': fs.readFileSync(N + 'lucide/dist/umd/lucide.min.js', 'utf8'),
  'cdn.sheetjs.com': fs.readFileSync(N + 'xlsx/dist/xlsx.full.min.js', 'utf8'),
  'supabase-js': fs.readFileSync(N + '@supabase/supabase-js/dist/umd/supabase.js', 'utf8'),
  'chart.js@4': fs.readFileSync(N + 'chart.js/dist/chart.umd.js', 'utf8'),
};
async function open(opts = {}) {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: opts.viewport || { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push('CONSOLE ' + m.text()); });
  await page.route('**/*', route => {
    const u = route.request().url();
    if (u.startsWith('file:')) return route.continue();
    for (const [k, body] of Object.entries(files)) if (u.includes(k)) return route.fulfill({ contentType: 'application/javascript', body });
    return route.abort();
  });
  await page.goto('file://'+require('path').join(__dirname,'..','index.html')+'');
  await page.waitForFunction(() => typeof uc2 !== 'undefined' && uc2.shellReady && applicants.length > 0, null, { timeout: 8000 }).catch(e => errors.push('NOT READY ' + e.message));
  await page.evaluate(() => {
    window.__missing = new Set();
    const orig = window.t;
    window.t = function (k, v) { if (!(I18N[currentLang] && I18N[currentLang][k]) && !I18N.en[k]) __missing.add(currentLang + ':' + k); return orig(k, v); };
  });
  return { browser, ctx, page, errors };
}
module.exports = { open };
