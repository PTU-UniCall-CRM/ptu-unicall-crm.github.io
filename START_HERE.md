# Continue in your terminal (Windows, macOS or Linux)

1. Install: Node.js 20+ (https://nodejs.org), Python 3.10+ (https://www.python.org/downloads/), Git (https://git-scm.com/downloads), Claude Code (https://docs.claude.com/en/docs/claude-code/overview; install with `npm install -g @anthropic-ai/claude-code`).
2. Unzip `PTU_UniCall_DevKit.zip`, then in a terminal:
```
cd PTU_UniCall_DevKit
git init && git add -A && git commit -m "Start from 2026 upgrade"
npm install
npx playwright install chromium
npm test          # should end with no FAIL and MISSING []
claude            # starts Claude Code; it reads CLAUDE.md automatically
```
3. First prompts to give Claude Code (in this order):
   - "Read CLAUDE.md and docs/GUIDE.md, then run npm test and tell me the state."
   - "Help me set up Supabase and test against it: walk me through the steps in docs/GUIDE.md part B, then verify the live connection."
   - "Translate the remaining English screens (dossier labels, Admissions desk, funnel board) to UZ/RU/EN using the I18N dictionaries."
4. Put the repo on GitHub: create a repo at https://github.com/new, then `git remote add origin <url>` and `git push -u origin main`. Enable Pages (Settings → Pages) to publish `index.html`.
5. Secrets: never commit `.env` (add it to `.gitignore`).

Workflow for every change: ask Claude Code for the change, run `npm test`, open `index.html` in Chrome to look at it, commit.
