# Cloud pipeline: deploy, operate, recover

```
MicroSIP / VB-Cable -> Incoming -> outbox (SQLite + spool) -> private Storage -> processing_jobs
   -> cloud_worker.py (on the Tailscale network; the RTX PC does speech to text and extraction) -> call_recordings -> staff review -> applicants
```

The laptop only records and uploads. Local mode (`LOCAL_SRM=true`) keeps working as before and analyses on the PC.

## Before real student audio goes to the cloud
Do not switch on until the institution has confirmed in writing: recording consent, the privacy notice, the retention
periods below, and that storing and processing this data abroad (Supabase) is permitted under Uzbek
personal-data rules. This software does not establish compliance. Test with synthetic recordings only until then.
No cloud AI is used: audio is stored in Supabase but analysed only on the RTX 5070 PC.

## 1. Database
Use a separate **test project** first. In the SQL editor run, in order, `supabase_setup.sql` and then
`supabase/migrations/001_cloud_pipeline.sql`. Both are safe to run again. Export the existing tables before doing this
on production.

- Rollback: `supabase/rollback/001_cloud_pipeline.sql`. It drops review history and the queue, so export
  `review_audit_log`, `processing_jobs` and the review columns of `call_recordings` first.
- The migration stops staff browsers from editing a recording except linking it to an applicant. Importing a report
  that already exists now leaves the stored row untouched.
- Local database test: `npm run test:db` (Docker), or set `PGBIN` to a Postgres `bin` folder with `pgcrypto` and `pg_trgm`.

## 2. Server-side AI for the browser
```
supabase functions deploy ai-proxy
supabase secrets set APP_ORIGIN=https://<your-pages-origin>
```
Run `supabase/migrations/006_ai_requests.sql` first. A question waits in `ai_requests` until `cloud_worker.py` (step 3) answers it on
the RTX PC, so that PC is never opened to the internet. While the worker is off, the copilot shows the knowledge base and follow-ups
use the built-in templates.

## 3. Worker (any PC on the Tailscale network, for example the RTX PC)
Install as in `INTEGRATION_SETUP.md` (Python, `ffmpeg`, `requirements.txt`). In its `.env` set `LOCAL_SRM=false`, `SUPABASE_URL`,
`SUPABASE_SERVICE_ROLE_KEY`, `REMOTE_AI_URL` and `REMOTE_AI_TOKEN`, then run `python cloud_worker.py`; it loops on its own.
Overlapping runs are safe: a job is leased to one worker, retried with backoff five times, then parked as
`failed_terminal`. An administrator can press **Retry processing** in Call review.


## 4. Call-centre PC
`.env`: `LOCAL_SRM=false`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `CLOUD_PIPELINE=true`.
The secret key on this PC can read and write everything: use a dedicated Windows account and BitLocker.

Supabase also has a project-wide upload limit (Storage settings; 50 MB on the free plan): raise it to 250 MB, or long
calls will keep retrying. VB-Cable calls longer than an hour are split into two recordings.

`start_shift.bat` / `stop_shift.bat` (`python shift.py status` shows queue counts).

## 4b. Operators' own PCs (no secret key)
Send the operator only `install_recorder.cmd`. It installs to `%USERPROFILE%\PTU_UniCall`, connects MicroSIP, asks for the person's own
UniCall account and starts with Windows (`recorder.py`). Run `supabase/migrations/009_staff_recordings.sql` first.
- Any active staff account may send its own calls. The name on a recording comes from the account, not from the PC. An account switched off
  in UniCall can no longer send; calls wait on the PC.
- MicroSIP must be installed and opened once. Automatic recording and the folder are set by hand in MicroSIP (the installer shows how).
- Only MicroSIP calls. Telegram and mobile calls are not recorded.
- Never copy the `.env` of the call-centre PC to an operator. To update, run `install_recorder.cmd` again and restart Windows.
- Check: `.venv\Scripts\python.exe recorder.py status`. Audio also stays on that PC in `data\Archive\spool` (see Retention).

## Monitoring and recovery
- `select * from pipeline_metrics;` counts queued, processing, failed, awaiting review, approved, rejected, retries, latency.
- PC logs: `LOG_DIR\recording_agent.jsonl` (phone numbers are masked). Uploads: `outbox` table in `processed_calls.db`.
- Upload pending after sleep or lost Wi-Fi: nothing to do, it resumes. Check `last_error` if it stays.
- Original audio stays in `ARCHIVE_DIR\spool`. To send one again:
  `update outbox set upload_status='queued', upload_url='', next_retry_at=0 where recording_id='...'`.
- `Failed` folder (local mode): retried at every shift start, or `python recording_agent.py --retry-failed`.

## Retention
Nothing is deleted automatically. The institution must set each period; then an administrator deletes on that schedule.

- Original audio: PC `spool` and `Archive`, Storage bucket `call-audio`. Period: ____
- Compressed copies: only made by the evaluation tool in `eval/data`. Period: ____
- Transcripts and AI output: `call_recordings`. Period: ____
- Review audit: `review_audit_log` (append-only; removal needs the database owner to disable the trigger). Period: ____
- Telegram caller data: `telegram_ring_events`, `ring_events` in `processed_calls.db`, `call_recordings.telegram`. Period: ____
- Exports in `eval/data`: delete after each evaluation.

## Evaluation
`pip install -r requirements-eval.txt`, then `python eval/run.py export`, `... asr eval/data/asr.jsonl`,
`... fields eval/data/fields.jsonl`. Results: `eval/last_report.json` (ids and numbers only; not committed).

- Approve a few dozen real calls first: the reference is the human-verified text.
- Fill `candidate_transcript` to compare a new model or audio format against the same reference.
- Set `language` to `mixed` by hand for code-switched calls.
- WER = (S+D+I)/N over words; CER the same over characters. "Normalized" folds Unicode form, case, apostrophe
  glyphs, punctuation and speaker labels only; raw figures are reported beside it.

## Security summary
- Browser: publishable key only; audio through one-hour signed URLs from a private bucket.
- Reviewer identity and time come from the database session; `ai_original` cannot be changed by anyone.
- Approve and reject: Call Center or admin. Admissions can save drafts. Closed reviews reopen only for an admin.
- RLS is role-based, not column-based: all active staff can read all recordings and transcripts.
- The local API listens on 127.0.0.1 only.
