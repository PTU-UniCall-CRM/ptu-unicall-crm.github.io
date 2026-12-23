# PTU UniCall CRM 2026: Install, Use and Develop

Audience: the person who deploys it (Part A to C), the staff who use it (Part D), and the developer who extends it (Part E).

---

## All links in one place

| Need | Link |
|---|---|
| Supabase sign-up / dashboard | https://supabase.com/dashboard |
| Supabase SQL Editor | https://supabase.com/dashboard/project/_/sql/new |
| Supabase users | https://supabase.com/dashboard/project/_/auth/users |
| Supabase API keys and URL | https://supabase.com/dashboard/project/_/settings/api |
| Supabase Storage (check bucket `call-audio`) | https://supabase.com/dashboard/project/_/storage/buckets |
| Python for Windows (3.10+) | https://www.python.org/downloads/windows/ |
| GitHub (new repository) | https://github.com/new |
| GitHub Pages help | https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site |
| Google Chrome | https://www.google.com/chrome/ |

(In Supabase links `_` stands for your project: open the link while logged in and pick your project, or use the same-named item in the left menu.)

---

## Part A. What you have

| File | Purpose |
|---|---|
| `index.html` | The whole web app (one file). Runs alone in **Local Demo Mode** or connects to Supabase. |
| `supabase_setup.sql` | Database, security rules, indexes, audio bucket. Safe to run many times. |
| `recording_agent.py` | Windows watcher: recording → local AI analysis (RTX PC) → local database or Supabase. |
| `test_recording_agent.py` | 6 unit tests for the agent. |
| `.env.example`, `requirements.txt` | Agent settings and Python packages. |
| `install_agent.bat`, `start_watcher.bat`, `scan_once.bat` | One-click helpers on Windows. |
| `PTU_KNOWLEDGE_BASE.txt` | Fallback facts the AI may quote (fees, deadlines). |

How the parts fit: recordings land in a folder → the agent analyses them on the RTX 5070 PC → results go into Supabase tables → the web app reads those tables (and plays the audio).

---

## Part B. Install (in this order)

### B0. Try it first with no setup (2 minutes)
1. Open `index.html` in Chrome. You need internet (Chart.js, Lucide, SheetJS and supabase-js load from CDNs; the styles are built in).
2. The badge says **Local Demo Mode**. You get 14 demo applicants, a duplicate pair, hot leads, overdue callbacks and 3 analysed calls (UZ, RU, EN).
3. Data is stored in your browser only. **Settings & KB → Reset demo data** restores the original.

### B1. Database (Supabase)
1. Open https://supabase.com/dashboard, sign up, click **New project**: pick an organisation, a name (e.g. `ptu-unicall`), a strong database password (save it) and the region nearest Uzbekistan (e.g. Frankfurt), then **Create new project** and wait about 2 minutes. If the project already has data, back it up first (Database → Backups).
2. Left menu **SQL Editor → New query**: open `supabase_setup.sql` in Notepad, Select all, Copy, paste into the editor, click **Run** (bottom right). Wait for "Success". It prints no errors. You can run it again any time (idempotent).
3. Left menu **Authentication → Users → Add user → Create new user**: enter email and password for each staff member and tick **Auto confirm user**. There is no public sign-up.
4. Activate staff (replace the emails). Run in the SQL Editor:
```sql
update public.profiles set role='admin', is_active=true, full_name='System Administrator' where email='admin@your-domain.uz';
update public.profiles set role='call_center', is_active=true, full_name='Operator Name' where email='operator@your-domain.uz';
update public.profiles set role='admissions', is_active=true, full_name='Admissions Officer' where email='admissions@your-domain.uz';
```
   Roles: `call_center` (calls, dialer, pipeline), `admissions` (document checks, contracts, decisions), `admin` (everything + analytics).
5. Left menu **Project Settings (gear) → API** (may be named **Data API / API Keys**): copy the **Project URL** and the **anon / publishable key**. Never use the service-role key in the browser.
6. Check the audio bucket: **Storage** should show a private bucket `call-audio`.

### B2. Web app
1. Host `index.html` over HTTPS. Click by click with GitHub Pages (free):
   1. Sign in at https://github.com, open https://github.com/new, name it e.g. `ptu-unicall`. Choose **Public** (the app holds no secrets; keys are typed into the browser) or **Private** (Pages on private repos needs a paid plan). Click **Create repository**.
   2. Click **uploading an existing file**, drag `index.html` in, click **Commit changes**.
   3. Repo **Settings → Pages**. Under **Build and deployment** set Source = **Deploy from a branch**, Branch = **main**, folder = **/ (root)**, click **Save**.
   4. Wait 1 to 2 minutes. The page shows your address, like `https://YOUR-NAME.github.io/ptu-unicall/`. Open it.
   Alternative: any company web server with HTTPS (copy the single file).
2. Open it → **Settings & KB** → paste Project URL and anon key → Save. The page reloads and shows a sign-in screen.
3. Sign in with an activated staff account. The badge turns green: **PTU Staff · Live**.
4. The AI copilot needs a server: the `ai-proxy` function in cloud mode (see `CLOUD.md`) or `local_server.py` with `REMOTE_AI_URL` in `.env`. The browser holds no API key.
5. Admin: paste the official facts into the **Knowledge Base** box and publish. The Copilot answers only from this text.

Local mode (no Supabase): run `python local_server.py` and open http://127.0.0.1:8000, not the file.

If sign-in says "account pending", step B1.4 was not run for that email.

### B3. Windows recording agent (on the call-center PC)
1. Download Python 3.10+ from https://www.python.org/downloads/windows/ , run the installer, tick **Add Python to PATH**, click **Install Now**.
2. Copy the agent files to e.g. `C:\PTU_UniCall_Agent`.
3. Double-click `install_agent.bat`. It builds `.venv`, installs packages and creates `.env`.
4. Open `.env` and set:
   - `REMOTE_AI_URL` and `REMOTE_AI_TOKEN` (required, see `INTEGRATION_SETUP.md` section 0)
   - `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` (Project Settings → API → service_role). This key bypasses security: keep `.env` readable only by the operator account and never copy it to the web app.
   - Folders: `INCOMING_DIR` must be where your phone system saves recordings. Others can stay default.
5. Optional settings (defaults are fine): `UPLOAD_AUDIO=true` (needed for the in-app player), `OPERATOR_FILENAME_REGEX` (read operator name from file name, e.g. `^(?P<operator>[A-Za-z]+)_`), `LOCAL_UTC_OFFSET_HOURS=5` (Tashkent).
6. **Test:** drop one test recording into `Incoming`, double-click `scan_once.bat`. Check `Processed` for `.summary.json`/`.summary.md`, then open the applicant in the app: the call appears with summary, QA score and transcript.
7. During shifts: `start_shift.bat`, then `stop_shift.bat`. Do not add recording to Windows startup.
8. Important: the agent does **not** download calls from your phone system. Configure the PBX/recorder to export files into `Incoming`.

Agent commands (from the agent folder):
```
.venv\Scripts\python.exe recording_agent.py            # watch forever
.venv\Scripts\python.exe recording_agent.py --once     # one scan then exit
.venv\Scripts\python.exe recording_agent.py --resync   # re-push analyses whose upload failed
```
Files: `processed_calls.db` (ledger: what was processed/uploaded), `recording_agent.jsonl` in the log folder (rotating logs), `Failed\` (files that failed 3 times + `.error.txt`).

How the agent matches a call to an applicant: spoken/filename applicant ID first, then phone number. Unsure matches stay unlinked (never guessed).

---

## Part C. Updating later
- **App:** replace `index.html` (settings live in the browser, so nothing is lost).
- **Database:** re-run `supabase_setup.sql`. If you skip it, the app detects missing columns and runs in legacy mode (new fields such as priority are not saved).
- **Agent:** replace `recording_agent.py`, restart the watcher.
- **Backups:** Supabase → Database → Backups; keep `.env` safe.

---

## Part D. Daily use

### Navigation
Main menu (left side; a top bar on small screens): **Call Desk · Admission Office · Applicants · Instagram Inbox · Call review**. Under **More tools**: Power Dialer · Analytics · Admin (you only see those your role may use). A red number means something is waiting. On the Call Desk, source, operator, parent and visit fields are under **Additional details**. Language switch UZ/RU/EN top right. **Ctrl/Cmd+K** opens the command palette from anywhere.

### Command palette
- Type a name, phone, ID or passport. Results rank exact phone/ID first.
- `Enter` opens the dossier. `Tab` on a person opens their actions (move stage, schedule callback, message, call, merge); press `1`–`9` to run one. `Esc` goes back.
- Type a command (e.g. "kanban", "import", "language").
- Shortcuts (when not typing): `/` search, `N` new inquiry, `G` then `C`/`D`/`A`/`P`/`S` jumps to a tab.

### Call Center tab
Screen-pop search by phone/ID, qualify a caller, log the call, set callback, hand to Admissions. Lists of due callbacks and Admissions requests are on the same page.

### Power Dialer (the main operator tool)
1. Pick your name in the field (remembered).
2. The left queue is ranked automatically: overdue callbacks → hot leads → new uncontacted → rest. Filter: all / callbacks / hot / new / requests.
3. Select a lead. The right pane shows: **Next Best Action**, document checklist, call history timeline, recorded calls with transcript, AI Copilot.
4. **Start call** (or `C`): a live timer runs. Dial from your phone/softphone (the green number button uses `tel:`).
5. End the call with a disposition key:
   `1` No answer · `2` Busy · `3` Callback (pick when: 30 min, 1 h, 3 h, tomorrow 10:00, 3 days or custom) · `4` Interested · `5` Not interested · `6` Wrong number.
   The call (with duration) is written to the timeline; the lead score and queue update.
6. **Auto-advance** (checkbox) jumps to the next lead after each disposition. `J`/`K` move next/previous.
7. Message buttons (Telegram / WhatsApp / SMS / Email) open the outreach window.

Rules built in: call center cannot set Offer/Contract/Lost; "Not interested" lowers priority and clears the callback. Wrong number flags the phone and stops it appearing in the queue.

### Outreach window
Pick channel, template (intro, missing documents, deadline, offer, callback) and language. Variables are filled automatically (name, programme, deadline, missing docs, your name). Edit the text, then **Open WhatsApp/SMS/Email**. Telegram cannot prefill text, so the message is copied and Telegram opens: paste it. Every send is logged in the timeline.

### Applicants tab
- **Table:** click headers to sort, **Columns** to show/hide/reorder, change Stage or Priority inline, page size selector at the bottom. Filters: search, faculty, stage, queue (hot, SLA overdue, no contact 7+ days, wrong phone…), operator; source, fee and IELTS are under **More filters**.
- **Kanban:** drag a card to another column. Each column shows conversion % from the previous stage and overdue count. On a phone use the dropdown on the card. Offer sent, Contract signed and Lost cannot be dragged: they open the Admissions desk.
- **Lead score (0–100):** readiness to enrol (documents, IELTS, replies, engagement, recency). 70+ is "hot".
- **SLA badges (red/amber):** overdue callback, no first contact in time, stale lead, contract unanswered.

### Applicant dossier
Click any row/card. You see: score, next action, quick contact buttons, callback presets, document checklist, unified timeline, and every analysed call.
- **Call card:** summary, sentiment, language, programme, objection chips (red = unresolved), QA breakdown (greeting, needs discovery, knowledge accuracy, objection handling, next step), coaching tip.
- **Player:** play/pause, speed, seek. Click any transcript line to jump the audio; the current line highlights. If the file is not in the cloud, **Attach audio** plays a local file for that session.
- **Generate Follow-Up Message:** writes a message in the caller's language using the objections and the knowledge base. **Apply suggestion** sets the AI-extracted callback and stage.

### Admissions tab
Queue of applicants handed over. Verify each document (Verified / Problem / N/A), write notes, request actions from the call center, then issue contract → admit, or reject with a reason. Database rules enforce the order (verified docs and confirmed reply before contract; signed contract before admission).

### Data quality
- **Duplicates** button (Applicants tab): groups records with the same phone or similar name. Choose the primary record, pick which value to keep per field, **Merge**. Duplicates are archived (not deleted); call history and recordings move to the primary.
- **Import Excel / CSV:** drop a file → check column mapping (auto-detected, UZ/RU/EN header names understood) → choose what to do with existing phone/ID (fill empty fields, overwrite, skip) and invalid phones → preview → Import. Download rejected rows afterwards. Your mapping is remembered for files with the same headers.
- **Export .xlsx:** the filtered list. Admin Analytics has **Export workbook** (Applicants, Pipeline, Operators, Call QA, Follow-ups, Duplicates).
- Phones are normalised to +998 (handles `0`/`8` prefixes, spaces, Excel scientific notation).

### Analytics (admin)
Choose Today / 7 days / 30 days / This intake (1 Sep – 31 Aug) / Custom. Funnel with the **bottleneck** (largest drop-off) highlighted, operator leaderboard (sortable: calls, connect rate, average duration, QA, SLA breaches, enrolled), QA dashboard (criteria averages, sentiment mix, top objections, calls needing coaching).

### Admin panel (admin)

**Edit screen (owner):** the button in the header turns the real pages into the editor. Click a box: drag its blue dots to make it wider, narrower, taller or shorter, drag **Move** to put it elsewhere among its neighbours, and use the buttons on it for the name, text size, colour, original look and **Remove** (bring back under **Removed items**; boxes a page needs have no Remove). Drag the dot on a table heading for the column width. Sizes apply from 1024 px up, phones keep the normal layout. Click any word or button to rename it; click a stage, source, programme, question, message or reminder time to edit that list where it is used. Pages and menus keep working, applicant data cannot change. Undo steps back, Cancel throws the work away, **Save for everyone** publishes one version. Unfinished work is kept as the draft. Changed words are in `config.texts`, the look of boxes in `config.ui` as `box.<i18n key>` (`hidden`, `order`, `w` % of the row or px for `col.*`, `h` px, `fs` %, `tint`). Sentences with variables and applicant data cannot be renamed.

Admin tabs: screen layout (a picture of UniCall: drag to move, click a name to rename, eye to hide; other languages, roles, arrows and reset are under ⋯), stages and rules (drag the stage chips, click one to edit; routing; SLA), sources and programmes, custom fields (applicant, call, chat), custom buttons (open, stage, template, https webhook, export), message templates, users (role, active, invite), connections and tools (non-secret URLs + Test buttons), history and trash. Dragging needs a mouse; on a phone use the arrows under ⋯ and the stage Order number under More.

- **Versions:** every save inserts a row in `config_versions` (the audit log, append-only). History: Undo, Restore vN, Export/Import JSON. Two admins: last write wins, a changed version asks to reload. Other open tabs update live (realtime in cloud mode, 3 s poll on the local server, localStorage in Demo Mode).
- **Trash:** removed items stay 30 days, then Restore or Delete forever.
- **Hiding is UI only.** A hidden button or field is still reachable through the API; the trigger `enforce_unicall_team_boundaries` is the real guard. The Admin tab cannot be hidden from admins. Locked out? Restore an older version, or open `index.html?safe=1` (ignores overrides).
- **Invite users:** deploy `supabase/functions/admin-invite` (`supabase functions deploy admin-invite`); it needs the service role in the function env only.
- **Secrets** (Telegram token, service key, OneDrive) stay in `.env` / function secrets, never in the config.
- Migration: run `supabase/migrations/003_admin_config.sql` in the SQL Editor after `supabase_setup.sql` (idempotent; rollback in `supabase/rollback/`). `supabase_setup.sql` itself only adds the `custom_fields` column.
- Then run `004_owner_lock.sql` and `005_lead_rules.sql` the same way (both idempotent, both with a rollback). Run 005 **before** publishing the matching `index.html`, and restart `sharepoint_sync.py` afterwards.
- The admin page is its own address, `/admin.html`, and opens only for the owner account. Changes are saved as a draft, checked with Preview, and reach staff only after Publish.

### Telegram bot modes and Instagram ad leads (admin)
**Admin → Integrations → Telegram bot modes** (runs in the `ptu-instagram-agent` Worker, see its README): *student handoff* sends Telegram chats that need a person to the Inbox; *staff commands* give linked staff `/find`, `/today`, `/inbox` and alerts (list staff as `Telegram ID | name`, one per line). Changes apply within a minute.
Instagram video-ad leads arrive live as applicants with source **Instagram Ads** (Worker secret `PAGE_ACCESS_TOKEN`, Meta webhook field `leadgen`). To load older leads once: Meta Leads Center → Download CSV → UniCall **Import**, source "Instagram Ads".

### Troubleshooting
| Symptom | Fix |
|---|---|
| Sign-in loop / "account pending" | Run the activation SQL (B1.4); `is_active` must be true. |
| New fields (priority, score) don't persist | Re-run `supabase_setup.sql`. |
| Charts/styles missing | Browser is offline or blocks CDNs. |
| Call not linked to applicant | Say/record the applicant ID or ensure the phone matches; relink by editing the ID. |
| No audio player for a call | `UPLOAD_AUDIO=true` and run `--resync`; check the file is below `MAX_AUDIO_UPLOAD_MB`. |
| Agent keeps retrying | Read `recording_agent.jsonl`; common causes: RTX PC off or unreachable, wrong `REMOTE_AI_TOKEN`, file locked by the recorder. |
| AI says it is not connected | Sign in to Supabase (with `ai-proxy` deployed) or connect the local server. |

---

## Part E. Development

### Architecture
- `index.html` is one file: HTML shell, then one `<script>`. Sections: (1) config/state, (2) i18n dictionary, (3) data layer (`initDataLayer`, `upsertApplicantRecord`), (4) original views, (12) the 2026 modules, (13) bootstrap.
- State: global `applicants`, `callRecordings`, `currentStaffRole`, `currentLang`; 2026 UI state in the `uc2` object (table prefs, dialer, palette, import, merge, charts).
- **Single write path:** every change goes through `upsertApplicantRecord(record)`. It normalises the phone, computes `lead_score`, writes to Supabase (or localStorage in demo mode), retries without the new columns on an un-migrated DB, and syncs the in-memory list. Use `patchApplicant(id, patch, {action, note})` to also append a timeline event.
- **Demo vs live:** `supabaseClient` null = demo (localStorage keys `unicall_demo_applicants`, `unicall_demo_call_recordings`).
- **Rendering:** `refreshAllViews()` re-renders everything; realtime events are debounced through `scheduleRefresh()`.
- **Events:** new UI uses delegation: elements carry `data-act="name"`; handlers are in the `CLICK`, `CHANGE`, `INPUT` maps in the shell module. Never build `onclick="fn('${value}')"`: use `jsArg(value)` and always `escapeHtml()` text.
- **Security model:** the browser only has the anon key; Row Level Security plus the trigger `enforce_unicall_team_boundaries` decide what each role may change. The UI hides things, the database enforces them.

### Module map (inside the script)
core (stages, scoring, SLA, next-best-action, phone parsing, duplicate detection) · actions (patching, outreach templates, merge) · views (table, Kanban) · intel (audio, call cards, follow-up, dossier) · dialer · analytics (+ export) · import · shell (modals, palette, shortcuts, events) · nav (workspaces, write path).

### Common changes
- **Use a new Tailwind class:** run `npm run css`; it rebuilds the styles inside `index.html`.
- **Add a stage:** add to `STAGES`, `PIPELINE_COLUMNS` (core) and `getStageBadgeClass`; add `stage_<slug>` and `col_<key>` strings; update the `stage` check constraint and the role rules in `enforce_unicall_team_boundaries` in the SQL.
- **Add a table column:** add an entry to `TABLE_COLUMNS` (label key, sort function, cell renderer) and a `col…` string.
- **Add a language string:** every key needs UZ, RU and EN. Add it to the I18N V2 dictionary; `t('key', {var})` replaces `{var}`. A missing key shows the key name: grep your page in all three languages.
- **Add an outreach template:** `OUTREACH_TEMPLATES` (en/ru/uz, variables `{{full_name}} {{program}} {{deadline}} {{operator_name}} {{docs}}`) plus a `tpl_<name>` label.
- **Add a disposition:** `DISPOSITIONS` (key, connected?), its `disp_<code>` label, and the outcome rules in `dispositionOutcome`.
- **Tune scoring/SLA:** `computeLeadScore` and `SLA_RULES` (hours) in core.
- **Add a new DB column:** add to `supabase_setup.sql` with `add column if not exists`; add to `NEW_APPLICANT_COLUMNS` so legacy fallback strips it; if admissions must write it, add it to `allowed_admissions_fields` in the trigger.

### Keeping the three files in sync
The call-recording record is the contract: `recording_agent.py` (`normalize_analysis`, `build_recording_record`) ⇄ `call_recordings` columns in SQL ⇄ `recView()` in the app. Key fields: `call_summary`, `key_objections`, `transcript_segments`, `qa_score`, `qa_breakdown`, `sentiment`, `coaching_tip`, `extracted_next_followup`, `audio_path`. QA weights: greeting 15%, needs 25%, knowledge accuracy 25%, objections 20%, next step 15%. Change a field in all three places, then re-run SQL.

### Testing
- Agent: `python -m unittest test_recording_agent -v`.
- SQL: run it twice on a scratch Postgres/Supabase project; both runs must finish with no error.
- App: open `index.html` in Demo Mode; check each tab in UZ, RU, EN; resize to a phone width; test with hostile text (`<img src=x onerror=alert(1)>` as a name) to confirm nothing runs; for a script check use `node --check` on the extracted script block. Browser console should stay free of errors.

### Known limits
- Existing screens (dossier field labels, Admissions desk, funnel board) keep original English text; all new UI is trilingual.
- A user with the anon key and a valid login can read shared applicant rows by API (RLS is role-gated, not column-gated). Add role-based views before storing sensitive notes.
- Tailwind runs from the CDN: for a production-grade build, compile Tailwind and self-host the libraries.
- Telegram cannot prefill text; WhatsApp/SMS/Email open the user's own app and log "prepared", not "delivered".
- Not tested against a live Supabase project, the updated RTX server or real recordings.

## Instagram staff inbox and GitHub Pages

The Instagram bot (`ptu-instagram-agent`) keeps routine chats to itself. A chat appears in **IG Staff Inbox** only when the student asks for a person, is upset, or has a payment or document problem. The bot then stays silent there until staff press **Return to AI Agent** or **Close chat**. Documents, contract, payment, grant and exam questions go to Admissions; everything else to Call Center. Admin sees both.

Publish in this order:

1. Back up Supabase. In the SQL editor run `supabase_setup.sql`, `supabase/migrations/001_cloud_pipeline.sql`, then `002_ig_staff_inbox.sql`.
2. In the Worker folder set `npx wrangler secret put SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` (with `--env=""`), then `npx wrangler deploy --env=""`.
3. Once: `gh api -X PUT repos/PTU-UniCall-CRM/ptu-unicall-crm.github.io/pages -f build_type=workflow`.
4. Merge to `main`. `.github/workflows/pages.yml` tests and publishes `index.html`.

The service-role key belongs only in the Worker. In the browser, staff enter the Supabase URL and anon key in Settings.
