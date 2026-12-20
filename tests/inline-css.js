// Writes the compiled Tailwind CSS into index.html, which stays a single file.
const fs = require('fs'); const path = require('path');
const page = path.join(__dirname, '..', 'index.html');
const css = fs.readFileSync(path.join(__dirname, 'tw.out.css'), 'utf8').trim();
const html = fs.readFileSync(page, 'utf8');
const out = html.replace(/(<style id="tw">)[\s\S]*?(<\/style>)/, (_, open, close) => open + css + close);
if (!html.includes('<style id="tw">')) throw new Error('index.html has no <style id="tw">');
if (out !== html) fs.writeFileSync(page, out);
