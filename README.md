# PTU UniCall SRM — 2026 enterprise upgrade

**Cloud processing, staff review, Telegram caller names and shift scripts:** see [docs/CLOUD.md](docs/CLOUD.md) and [INTEGRATION_SETUP.md](INTEGRATION_SETUP.md).

Files: `index.html` (single-file app, GitHub Pages ready), `supabase_setup.sql` (idempotent — safe to re-run), `recording_agent.py` (Windows watcher), `test_recording_agent.py`, `.env.example`, `requirements.txt`, `.bat` helpers and `PTU_KNOWLEDGE_BASE.txt`.

## Deploy order

1. **Database:** run `supabase_setup.sql` in the Supabase SQL editor. It adds the new columns, indexes, triggers and the private `call-audio` bucket. Run it again after any update.
2. **Agent:** copy `.env.example` to `.env`, fill in the keys, run `install_agent.bat`, then `start_watcher.bat`. Use `python recording_agent.py --resync` to re-push analyses whose upload failed, `--once` for a single scan.
3. **App:** publish `index.html`. With no keys it runs in **Local Demo Mode** (seeded applicants, duplicate pair, diarized demo calls in UZ/RU/EN).

If the database is not migrated yet, the app detects the missing columns and falls back to the legacy schema instead of failing.

## What is new

- **Command palette** `Ctrl/Cmd + K` (or `/`): search by name, phone, ID or passport; `Tab` on a result opens actions (move stage, schedule callback, message, call, merge). `G` then `C / D / A / P / S` jumps between workspaces.
- **Pipeline workspace** (all roles): table with sort, column chooser, inline stage / priority edit and pagination; Kanban with drag-and-drop, per-stage conversion rates, SLA badges and a mobile `select` fallback. Contract / admission / rejection stay guarded by the Admissions desk.
- **Power Dialer** (call center): prioritised queue, auto-advance, live timer, 6 one-key dispositions (`1`–`6`), `j` / `k` navigation, callback presets, timeline, document checklist, call recordings and AI Copilot with applicant context.
- **Scoring:** lead score 0–100, SLA engine (first contact, overdue callback, stale lead, contract follow-up) and a Next Best Action on every record.
- **Call intelligence:** summary, sentiment, programme, language, objections, QA score with breakdown, coaching tip and an extracted follow-up; diarized transcript synced to the audio player; **Generate Follow-Up Message** (Gemini, with a local template fallback).
- **Outreach:** Telegram, WhatsApp, SMS and Email templates in UZ/RU/EN; every message is logged to the applicant timeline.
- **Data quality:** phone normalisation (`0`/`8` trunk prefixes, scientific notation), duplicate finder and merger (archives duplicates and keeps call history and recordings).
- **Import / export:** Excel/CSV importer with column mapping, saved mapping templates, duplicate policy and a rejected-rows download; multi-sheet workbook export (Applicants, Pipeline, Operators, Call QA, Follow-ups, Duplicates).
- **Analytics** (admin): funnel with bottleneck, operator leaderboard and QA dashboard for Today / 7d / 30d / This intake / Custom.

## Bugs fixed

XSS vectors in inline handlers and document links; Supabase 1000-row truncation; missing `updated_at`; unbounded table rendering; full refresh on every realtime event; O(n²) imports; stale audio between applicants; chart leaks; filters not resetting the page; modals not closing consistently.

## Agent reliability

Write-completion checks before a file is read, exponential backoff with jitter, a SQLite ledger (`processed_calls.db`), rotating JSON-lines logs (`recording_agent.jsonl`) and optional audio upload to the private bucket.

---

# Previous documentation (still accurate for the workspace model and installation)

## Coordinated workspaces + recorded-call AI

This upgrade contains the updated UniCall browser application, a role-aware Supabase schema with RLS and team-write guardrails, and a Windows companion agent that watches a recordings folder and generates call reports.

## What changed

### 1. Separate workspaces with controlled hand-offs

- **Call Center:** screen-pop lookup, qualification, call logging, callbacks, AI copilot, recordings and a dedicated inbox of tasks sent by Admissions.
- **Admissions:** a separate review queue for applicants handed over by Call Center; document verification; internal review notes; student-intent and contract status; contract issue, admission and rejection decisions; and the ability to return specific actions to Call Center.
- **Pipeline & Improvement:** lead-to-PTU-student funnel, conversion rate, department workload, recorded-call quality and a system-wide improvement board.
- A shared applicant record keeps both teams aligned. Every hand-off and major action is appended to a workflow event timeline. Admissions requests and contract-follow-up tasks are visible to the receiving team.
- The browser UI is role-aware: `call_center`, `admissions`, and `admin`. Database triggers protect team-owned edits, require a confirmed student reply and accepted document checklist before contract issuance, require a signed contract before admission, and require a documented reason for rejection.
- English, Uzbek and Russian strings are available for the principal new workspace labels. The original forms retain their existing translations.

**Data-visibility boundary:** both active teams currently read the shared applicant rows so that hand-offs work without duplicate records. The UI hides the other team's workspace and the database trigger limits what each team may change, but this version does not implement per-column read redaction: a technically skilled authenticated staff user could inspect shared row fields through browser developer tools or direct API calls. Do not store confidential internal notes in fields that the other team must not read. For stricter confidentiality, add role-claim-based Supabase views/RPCs and remove direct table-wide `SELECT` before production.

### 2. Automatic call recording analysis on the Call Center PC

`recording_agent.py` watches the `Incoming` folder. When a supported audio/video file stops changing, it:

1. Sends the recording to Gemini for speech transcription and structured analysis.
2. Creates a `.summary.json` report and a readable `.summary.md` report in `Processed`.
3. Evaluates the call against the admin-published shared Supabase Knowledge Base where cloud sync is configured; otherwise it uses the local `PTU_KNOWLEDGE_BASE.txt` fallback. It never treats unverified AI output as official policy.
4. Produces caller needs, intent, objections, unanswered questions, commitments, follow-up tasks, operator coaching and quality scores.
5. Creates evidence-based recommendations and comments for the relevant PTU system sections, including Call Center, Admissions, Knowledge Base, Programme Information, Student Finance, Marketing, Website, CRM/Data Quality, Student Experience, and Management/QA.
6. Attempts an exact applicant match using a spoken applicant code or phone number. Uncertain matches remain unlinked.
7. Optionally syncs the transcript, analysis and AI-created follow-up tasks to Supabase. AI-created tasks remain open for human review.
8. Moves the original recording to `Archive`. Failed recordings and their error notes go to `Failed`.

The browser app reads the `call_recordings` table in cloud mode. In Local Demo Mode, an operator can import the JSON report from `Processed` using **Import report JSON**.

## Important boundary: phone-system download

The watcher automatically processes files once they appear in `Incoming`. It does **not** download recordings from an unknown PBX, CRM telephony product, call-recording vendor or cloud account. The source platform must be configured to export/download recordings to the watched folder, or a provider-specific API/Power Automate flow must be connected. No phone-system vendor or credentials were supplied, so this package does not pretend to implement that vendor-specific download step.

Default folder layout on the PTU Call Center PC:

```text
C:\PTU_Call_Center\
  Recordings\
    Incoming\     # call platform/export tool saves audio here
    Processed\    # .summary.json and .summary.md reports
    Archive\      # original audio after successful processing
    Failed\       # files that could not be analysed + .error.txt
  Logs\
    recording_agent.log
```

To use a different telephony export path, edit `INCOMING_DIR` in `.env`.

## Install the database

1. Back up the existing Supabase project.
2. Open **Supabase → SQL Editor**.
3. Run the complete `supabase_setup.sql` file as project owner.
4. Open **Authentication → Users** and create/invite each PTU staff user. Public self-registration is not provided in the app.
5. Activate the first administrator by replacing the email in this SQL statement and running it in the SQL Editor:

```sql
update public.profiles
set role = 'admin', is_active = true, full_name = 'PTU System Administrator'
where email = 'admin@your-ptu-domain.uz';
```

6. The administrator can activate other users using `role = 'call_center'` or `role = 'admissions'` and `is_active = true`:

```sql
update public.profiles
set role = 'call_center', is_active = true, full_name = 'Call Center Operator'
where email = 'operator@your-ptu-domain.uz';

update public.profiles
set role = 'admissions', is_active = true, full_name = 'Admissions Officer'
where email = 'admissions@your-ptu-domain.uz';
```

7. Open `index.html`, select **Settings & KB**, and enter the Supabase Project URL and **anon/publishable key**. Do not paste the service-role key into the web page.

The SQL removes the old anonymous full-access policies. The browser requires a signed-in active staff profile. Applicant data is not silently loaded into Local Demo Mode if the configured cloud connection fails. The browser's existing Gemini copilot key is stored in that browser's local storage and can be inspected by a user with access to that browser profile; use it only as a controlled prototype convenience. For production, move copilot requests behind a server-side function/proxy and keep the Gemini key there. The recording watcher uses a separate `.env` key on the trusted Call Center PC.

For deployment, host `index.html` from a PTU-controlled HTTPS site rather than sharing a `file://` path. The original front end loads Tailwind, Lucide, SheetJS and Supabase JavaScript from CDNs, so the browser needs internet access for those libraries. Configure the Supabase Auth Site URL and allowed redirect URLs to match the hosted PTU URL.

## Install the Windows recording agent

On the Call Center PC:

1. Copy this folder to a controlled location, for example `C:\PTU_UniCall_Agent`.
2. Install Python 3.10 or newer.
3. Run `install_agent.bat`.
4. Edit `.env` and set `GEMINI_API_KEY`.
5. Keep the default folders or set the actual `INCOMING_DIR`, `PROCESSED_DIR`, `ARCHIVE_DIR`, `FAILED_DIR`, and `LOG_DIR`.
6. To enable cloud sync, set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` in this PC's `.env` file. The service-role key bypasses RLS, so keep the `.env` file readable only by the Windows service/operator account. Never distribute it with the web application or share it with ordinary users.
7. Run `scan_once.bat` with a test recording first. Review the Markdown report and JSON. Then run `start_watcher.bat` for continuous monitoring.
8. Record only during shifts: use `start_shift.bat` / `stop_shift.bat`; do not add recording to Windows startup.

Supported extensions: `.wav`, `.mp3`, `.m4a`, `.mp4`, `.aac`, `.ogg`, `.flac`, `.webm`, `.mpga`. Maximum file size is configurable with `MAX_FILE_MB` (default 250 MB). The agent waits until the file size is stable before analysing it.

## Knowledge Base and AI governance

`PTU_KNOWLEDGE_BASE.txt` repeats the fees, programme thresholds, scholarship statements and deadlines contained in the uploaded prototype. Those facts were not independently verified. A PTU owner must replace or approve the contents against current official regulations before using the reports for coaching or policy audits. AI analysis must never be used as the sole basis for admission, rejection, scholarship award, eligibility or payment decisions.

## Privacy and operations

Call recordings, transcripts, phone numbers, applicant names, passport links and disability/support information can be personal or sensitive data. Before enabling recording analysis:

- confirm PTU has the required notice, lawful basis/consent and staff permissions;
- inform callers about recording and processing as required by applicable law and PTU policy;
- restrict Windows folder access and Supabase access to authorised staff;
- verify Google/Gemini data-processing terms, account configuration, region, retention and internal approval before uploading real calls;
- define a retention/deletion schedule for audio, transcripts and reports;
- review AI outputs against the original call before acting on them.

The agent does not delete archived audio automatically. Set a retention policy with PTU IT/Data Protection before production use. Supabase staff policies allow all active staff roles to read the shared `call_recordings` rows in this version; use the same role-claim/RPC approach mentioned above if transcripts need team-specific viewing restrictions.

## Validation performed

- Inline JavaScript syntax check with Node.js: passed.
- Static HTML ID uniqueness check: passed (no duplicate IDs found).
- Python bytecode compile check for `recording_agent.py`: passed.
- Live Supabase authentication, Gemini audio transcription and a real PBX download were not testable in this environment because no project credentials, call-provider account or production recording were supplied.
