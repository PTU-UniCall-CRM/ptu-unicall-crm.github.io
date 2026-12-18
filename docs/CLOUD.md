# Cloud pipeline: deploy, operate, recover

```
MicroSIP / VB-Cable -> Incoming -> outbox (SQLite + spool) -> private Storage -> processing_jobs
   -> cloud_worker.py (Gemini: speech to text, then extraction) -> call_recordings -> staff review -> applicants
```

The laptop only records and uploads. Local mode (`LOCAL_SRM=true`) keeps working as before and analyses on the PC.

## Before real student audio goes to the cloud
Do not switch on until the institution has confirmed in writing: recording consent, the privacy notice, the retention
periods below, and that storing and processing this data abroad (Supabase, Google Gemini) is permitted under Uzbek
personal-data rules. This software does not establish compliance. Test with synthetic recordings only until then.
Use a paid Gemini API project (free-tier content may be used by Google to improve its products).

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
supabase secrets set GEMINI_API_KEY=... GEMINI_MODEL=gemini-3.5-flash-lite APP_ORIGIN=https://<your-pages-origin>
```
**Rotate the Gemini key.** Earlier versions stored one in each staff browser. The account owner should create a new key
in Google AI Studio, use it only in the secrets above and `.env`, then delete the old one. This has not been done for you.

## 3. Worker (Cloud Run Job; needs a Google Cloud project with billing)
```
gcloud secrets create unicall-supabase-key --data-file=-     # repeat for unicall-gemini-key
gcloud run jobs deploy unicall-worker --source . --region REGION --task-timeout 3600 --memory 1Gi \
  --set-env-vars SUPABASE_URL=https://<ref>.supabase.co,GEMINI_MODEL=gemini-3.5-flash-lite \
  --set-secrets SUPABASE_SERVICE_ROLE_KEY=unicall-supabase-key:latest,GEMINI_API_KEY=unicall-gemini-key:latest
gcloud scheduler jobs create http unicall-worker-every-5 --location REGION --schedule "*/5 * * * *" --http-method POST \
  --uri "https://run.googleapis.com/v2/projects/PROJECT_ID/locations/REGION/jobs/unicall-worker:run" \
  --oauth-service-account-email SERVICE_ACCOUNT_EMAIL
```
Why not an Edge Function: it would mean a second copy of the prompt and clean-up code in TypeScript, inside a
150/400 s wall-clock and 256 MB limit. Any container host works; `python cloud_worker.py` loops on its own.
Overlapping runs are safe: a job is leased to one worker, retried with backoff five times, then parked as
`failed_terminal`. An administrator can press **Retry processing** in Call review.

`GEMINI_ASR_MODEL` (speech to text) is separate from `GEMINI_MODEL` (extraction). Both default to
`gemini-3.5-flash-lite`. Compare candidates with the evaluation below before changing them.

## 4. Call-centre PC
`.env`: `LOCAL_SRM=false`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `CLOUD_PIPELINE=true`.
The secret key on this PC can read and write everything: use a dedicated Windows account and BitLocker.

Supabase also has a project-wide upload limit (Storage settings; 50 MB on the free plan): raise it to 250 MB, or long
calls will keep retrying. VB-Cable calls longer than an hour are split into two recordings.

`start_shift.bat` / `stop_shift.bat` (`python shift.py status` shows queue counts).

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
