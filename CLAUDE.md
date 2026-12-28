# PTU UniCall CRM: project rules for Claude Code

University admissions CRM + AI call center for PTU (Uzbekistan). Staff: `call_center`, `admissions`, `admin`.

## Files
- `index.html`: the whole web app (single file, GitHub Pages). **This is the source of truth.** One classic `<script>`; sections are marked with banner comments (`grep -n "UC2-" index.html` lists the 2026 modules: core, actions, views, intel, dialer, analytics, import, shell, nav).
- `supabase_setup.sql`: schema, RLS, triggers, indexes, `call-audio` bucket. **Must stay idempotent** (run it twice on a scratch Postgres before finishing).
- `recording_agent.py`: Windows watcher (analysis through `remote_ai_client.py`, SQLite ledger `processed_calls.db`, retries, rotating JSON logs).
- `recorder.py` + `install_recorder.cmd`: MicroSIP recorder for operators' own PCs. Signs in with the person's UniCall account (`009_staff_recordings.sql`); never put the service-role key there. Tests: `test_recorder.py`, `tests/db/recordings_assert.sql`.
- `excel_sync.py`: two-way OneDrive `.xlsx` sync with `local_srm.db` (run by `local_server.py`).
- `local_server.py`: local-only FastAPI + SQLite backend (`local_srm.db`, same field names as the SQL). `microsip_bridge.py` + `hooks/`: MicroSIP capture. Setup: `INTEGRATION_SETUP.md`.
- `remote_ai_client.py`: client for the RTX 5070 PC; `rtx_server/`: what runs there (Whisper + Ollama, `setup_rtx.ps1`). No cloud AI anywhere: never add Gemini or another hosted model.
- Admin Panel v2 (UC2-11 admin, UC2-13 config runtime): versioned config in `config_versions` (`getCfg()` / `saveCfg(cfg, note)`), `data-ui` overrides, custom fields/buttons, `supabase/functions/admin-invite`, `supabase/migrations/003_admin_config.sql`. `?safe=1` skips overrides.
- Admin page: `index.html?admin=1` (`admin.html` redirects there), owner only (`is_owner()`). Draft = `app_settings` key `config_draft`, preview = `?preview=1`, publish = `saveCfg`. `005_lead_rules.sql`: routing rules run in the database for every writer, leads from the admission list (`custom_fields.admission_list_id`) are view-only for the Call Center, `import_log` reconciles each list import. Test: `npm run test:db`.
- `cloud_worker.py` (autostart: `start_call_worker.cmd`) analyses calls and answers the website Copilot through `ai_requests` (`006_ai_requests.sql`); the RTX PC is never opened to the internet.
- Edit screen (UC2-14, owner only): edits the real pages in place. While `ed` is set `getCfg()` returns the working copy. New static text needs `data-i18n` so it can be renamed; a new box goes in `UI_BOX` (and in `UI_LOCK` if the page needs it). Sizes, text size and colour are cleaned by `cleanLook()` and drawn by `uiCss()`, never as inline styles. A button the work depends on goes in `UI_LOCK`. Publishing merges only the edited keys onto the newest settings (`cfgMerge`). Tests: `tests/edit-screen.test.js`, `tests/edit-flow.test.js` (the same student day on every extreme layout).
- Separate repo `ptu-instagram-agent` (Cloudflare Worker, Gemini only there): Telegram handoff/staff modes read `cfg.integrations.tgModes/tgStaff` from `config_versions`; Meta Lead Ads webhook creates applicants (source "Instagram Ads"). Gemini stays in the Worker; UniCall itself has no hosted AI.
- Excel integration (Dec 2026): applicant school = `custom_fields.school`, inner exam = `custom_fields.exam` `{at, status: Invited|Confirmed|Passed|Not passed|No-show}` (no new columns; reminders are derived by `examDue()`); school visits = table `school_visits` (`supabase/migrations/007_school_visits.sql`, Call Center writes, admin deletes; Demo/local mode keeps them in the browser). Admissions desk and Power Dialer pane use one-click tabs (`data-dtab` / `data-ctab`, remembered per browser). Tests: `tests/exam.test.js`, `tests/callcenter-tabs.test.js`, `tests/db/visits_assert.sql`.
- List sync (`sharepoint_sync.py --watch`, office PC): admission Excel + Call Center Google Sheet (`CALLSHEET_ID`, read-only gviz CSV) every minute, sheet -> UniCall only; `supabase/migrations/011_sync_status.sql` (`sync_status` row, `request_sync()`) drives the top-bar "Sync now" button. Tests: `test_sharepoint_sync.py`, `tests/sync-button.test.js`, `tests/db/sync_assert.sql`.
- `docs/GUIDE.md`: install, use and development guide. `README.md`: short overview. `tests/`: Playwright suites. `test_recording_agent.py`: agent unit tests.

## Hard rules
1. No TODOs, placeholders or truncated files. Deliver complete files.
2. Keep `index.html` a single file. Local Demo Mode (no Supabase, no RTX PC) must always work.
3. Trilingual UZ/RU/EN: every new label, toast, modal, template and AI prompt needs all three. Strings live in the `I18N_V2` dictionary (and older `I18N` / `I18N_EXTRA`); use `t('key', {var})`. Do not hard-code English in new UI.
4. Keep column names and JSON shapes identical across `supabase_setup.sql`, `recording_agent.py` and `index.html` (call_recordings contract: `call_summary`, `key_objections`, `transcript_segments`, `qa_score`, `qa_breakdown`, `sentiment`, `coaching_tip`, `extracted_next_followup`, `audio_path`; applicants: `lead_score`, `priority`, `phone_status`, `archived`, `merged_into`, `last_contact_at`, `updated_at`). A new applicant column also goes into `NEW_APPLICANT_COLUMNS` (legacy fallback) and, if admissions may write it, into `allowed_admissions_fields` in the trigger.
5. Security: the browser only has the anon key. Never put the service-role key in the browser. Escape all text with `escapeHtml()`; for values inside inline handlers use `jsArg()`. New UI uses `data-act` event delegation (`CLICK` / `CHANGE` / `INPUT` maps), not inline `onclick`.
6. Every applicant write goes through `upsertApplicantRecord()` (or `patchApplicant()` to also add a timeline event). Do not write to Supabase or localStorage directly.
7. DB trigger `enforce_unicall_team_boundaries` is the authority on roles: call center cannot set Contract Sent / Admitted / Rejected or edit admission fields; admissions edit only whitelisted fields; delete is admin-only, so duplicate merge **archives**. Guarded stages route to the Admissions desk. Outreach is logged in `workflow_events`, not `call_history`.
8. Stage map: DB values `New Application, Contacted, Callback Scheduled, Documents Missing, Docs Submitted, Exam/Interview, Contract Sent, Admitted, Rejected` map to Kanban columns in `PIPELINE_COLUMNS`.
9. Charts: always `upsertChart` / `destroyCharts` (no leaks). Audio: single `AudioCtl`; stop it when switching applicant or closing the dossier.

## Commands
```
npm install
npx playwright install chromium     # once
npm test                            # syntax check + browser suites (Demo Mode, 3 languages, cloud-mode simulation)
npm run test:agent                  # python -m unittest test_recording_agent -v
npm run serve                       # http://localhost:8080 (or just open index.html)
```
Agent: `pip install -r requirements.txt`; copy `.env.example` to `.env`.
Tests stub the CDNs, so they run offline. `tests/lib.js` records any `t()` key that has no translation: suites must report `MISSING []`.

## Definition of done
`npm test` green; `supabase_setup.sql` run twice with no error on scratch Postgres; agent unit tests pass; UZ/RU/EN parity; no console errors; check a 390px-wide viewport; hostile text (`<img onerror>`) renders inert.

## Known limits / backlog ideas
- Older screens (dossier field labels, Admissions desk text, funnel board) still show English.
- Not yet verified against a live Supabase project, live RTX PC or real recordings: do this first.
- Tailwind is compiled into `<style id="tw">` in index.html: run `npm run css` after using a new class (`npm test` does it). Other libraries still load from CDNs.
- RLS is role-gated, not column-gated (see GUIDE.md, known limits).
- Ideas: translate remaining English screens; role-based views for confidential notes; telephony/PBX download integration for the agent; SMS gateway for real delivery tracking; Telegram bot instead of link-based outreach.

## User preference
Be concise, simplest solution, minimal change, no over-engineering, no greetings or post-answer summaries.

## Token-Saving & Max-Quality Rules (Active Every Session)
- **Use Serena Symbols First:** Use Serena's symbol lookup/overview tools before reading full files. Never read all of index.html at once—run git grep -n "UC2-" index.html and read only the target UC2- section.
- **Ponytail Ultra Discipline:** Question whether every line is necessary before writing it. Make the smallest surgical diff that solves the root cause—never rewrite unrelated code.
- **Verify Before Finishing:** Run 
pm test (for index.html) or 
pm run test:agent (for Python) after every edit and fix any failures before reporting done.

## Zero-Quality-Loss Guardrails (Serena + Ponytail Ultra)
- **Symbol-First Navigation:** Use Serena symbol lookup before reading files; never dump full index.html.
- **Root-Cause Precision:** State the root cause in 1 sentence before editing; make minimal surgical diffs without skipping edge cases.
- **Mandatory Proof:** Always run 
pm test (frontend) or 
pm run test:agent (backend) and inspect git diff before concluding.
