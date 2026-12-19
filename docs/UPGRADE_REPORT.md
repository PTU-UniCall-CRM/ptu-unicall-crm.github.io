# M0-M6 upgrade report (18 December 2026)

> Historical. Since 2026-12-19 Gemini is removed and all AI runs on the RTX 5070 PC (`INTEGRATION_SETUP.md`).

Branch `upgrade/m0-m6`: not pushed, not merged, nothing deployed.

## 1. Summary and readiness
All seven milestones are implemented. They pass local and mocked tests. **Not production ready:** nothing has run
against a live Supabase project, live Gemini, Google Cloud, a real Telegram account or a real MicroSIP call.

## 2. Problems found
- MicroSIP hooks pointed at files that do not exist (`on_call_start.pyw`, `on_call_end.pyw`).
- `VBCABLE_DEVICE=9` was the laptop microphone, not the cable.
- The shift launcher did not start the bridge; VB-Cable audio was held in memory until silence.
- Audio reached the cloud only after a successful AI analysis; failed files were never retried.
- The browser stored a Gemini key; any active staff member could insert or update any recording.
- `GEMINI_MODEL=gemini-2.5-flash` (listed by Google as shut down on 1 December 2026).

## 3. Architecture
Before: PC records, analyses with Gemini, then optionally syncs. After (cloud mode): PC records and uploads through a
durable outbox; a worker does speech to text and extraction; staff review and approve. Local mode still works.

## 4. Milestones
- M0: hooks fixed, device set by name, incremental WAV with crash recovery, `shift.py` start/stop/status, retry.
- M1: SQLite outbox, resumable upload, download-and-hash verification, backoff, compressed comparison copy.
- M2: migration and rollback, job table with leases and dead letter (`SKIP LOCKED` instead of PGMQ), review
  transaction, immutable `ai_original`, append-only audit, RLS.
- M3: `cloud_worker.py` (two stages, strict schema, model and prompt recorded); browser AI calls moved to the server.
- M4: Call review screen: search, filters, paging, player, edits, draft/approve/reject, history, UZ/RU/EN.
- M5: passive Telethon listener, one-to-one matching with confidence, session outside the repository.
- M6: evaluation CLI, masked phone numbers in logs, queue counts, `pipeline_metrics`, documentation.

## 5. Files
`git diff --stat main...upgrade/m0-m6` lists them. New: `outbox.py`, `cloud_worker.py`, `telegram_caller.py`,
`shift.py`, `start_shift.bat`, `stop_shift.bat`, `eval/`, `supabase/`, `Dockerfile`, `docs/CLOUD.md`, tests. None removed.

## 6. Database
`supabase/migrations/001_cloud_pipeline.sql`, rollback in `supabase/rollback/`; one policy tightened in
`supabase_setup.sql`. No separate `ai_analysis_results` or `staff_reviews` table: columns plus the audit log cover them.

## 7. New dependencies
`telethon==1.46.0` (caller identity), `httpx` (already installed with supabase; resumable upload), `jiwer==4.0.0`
(evaluation only). Not added: tenacity wrapper and ffmpeg-python (existing retry code and ffmpeg are enough).

## 8. Worker
Python container, intended as a Cloud Run Job on a schedule. Edge Functions were rejected (time and memory limits,
duplicate prompt code). `ai-proxy` Edge Function serves the copilot.

## 9. Models and language performance
Defaults `gemini-3.5-flash-lite` for both stages, configurable. **No model or language accuracy has been measured.**

## 10. Telegram
Tested with real Telethon types and mocked events; never signed in. Unmatched calls stay reviewable; unmatched ring
events are visible only in the database.

## 11. Review workflow
Exercised in the browser test against demo data and a stand-in Supabase client; the SQL rules on real Postgres.

## 12. Security
Server-only AI key, private audio with signed URLs, server-set reviewer and time, field allow-list, column guard for
browsers. Remaining: RLS is role-based, so all active staff can read every transcript.

## 13. Test results
- Python: 42 passed, 0 failed.
- Browser: syntax check and 9 suites, exit code 0.
- Database: setup and migration applied twice, assertions, rollback and re-apply passed on a disposable Postgres
  with stand-ins for Supabase `auth` and `storage`.
- Live: VB-Cable capture of a synthetic tone, forced kill mid-recording, recovery.
- Blocked or not run: live Supabase, live Gemini, Docker image build, Cloud Run deploy, `ai-proxy` (never executed),
  Telegram sign-in, MicroSIP call, real laptop sleep, playback from a second computer, accuracy on real data.
- An independent review found seven defects; all were fixed and the suites rerun.

## 14. Resources
Cable listener idle: 87 MB, 0.2% of one core. Nothing else was measured. At 16 kHz the resampler's tail can delay the
end-of-call cut-off by a few seconds.

## 15. Outstanding
- Rotate the Gemini key (it was stored in browsers).
- Set `GEMINI_MODEL=gemini-3.5-flash-lite` in `.env`.
- VB-Cable needs VoiceMeeter (or similar) to carry the operator's voice.
- Raise the Supabase project upload limit to 250 MB.
- Written approval for recording, retention and storage abroad; retention periods are blank in `CLOUD.md`.
- After merging, the Pages copilot needs `ai-proxy` deployed, otherwise it shows the knowledge base only.

## 16-17. Configuration, migration, rollback
`docs/CLOUD.md`. MicroSIP: the previous ini is `MicroSIP.ini.bak-unicall`. Code: `main` is unchanged.
