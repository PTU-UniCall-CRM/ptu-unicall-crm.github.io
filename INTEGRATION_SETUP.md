# Local setup

Records are stored in `local_srm.db` on this PC. Call analysis, live coaching and the in-app AI copilot run on the RTX 5070
PC over your private Tailscale network (`remote_ai_client.py`); nothing goes to a cloud AI. Get PTU approval and caller consent
before recording.

## 0. The RTX 5070 PC (once)
1. Copy the `rtx_server` folder to that PC and run in it:
   `powershell -ExecutionPolicy Bypass -File setup_rtx.ps1 -Token <secret>`. It ends with **READY** and starts at every sign-in.
2. On this PC install `ffmpeg` (on PATH) and set `REMOTE_AI_URL=http://<its Tailscale IP>:8000` and `REMOTE_AI_TOKEN=<secret>` in `.env`.
- Uzbek calls use the Uzbek Whisper model, Russian and English calls the general one; the language is detected per call.
- If the RTX PC is off, calls stay in `INCOMING_DIR` and are analysed when it is back.
- The Knowledge Base saved in the app's Settings is also used for call analysis; `PTU_KNOWLEDGE_BASE.txt` is the fallback.

## One click (call-center PC, cloud UniCall)
Double-click `setup_callcenter.cmd`: it installs what is missing, checks the RTX PC, the cloud and VB-CABLE, signs in to Telegram and
starts the shift. It needs a filled `.env` (`LOCAL_SRM=false`) and, once, VB-CABLE with Telegram's output set to **CABLE Input**.

## 1. Install and start the server
1. Install Python 3.10+ (tick **Add to PATH** and keep the **py launcher**).
2. Double-click `install_agent.bat`. It creates `.venv` and `.env`.
3. Edit `.env`: set `REMOTE_AI_URL`, `REMOTE_AI_TOKEN`, `OPERATOR_NAME`, and keep `LOCAL_SRM=true`.
4. In this folder run `.venv\Scripts\python.exe local_server.py`. The first run prints a `LOCAL_API_TOKEN=...` line:
   paste it into `.env` and run it again.
5. Open the `http://127.0.0.1:8000/#token=...` link the server prints (not the GitHub Pages address; some browsers
   block it from reaching your PC). It signs this browser in; keep the link private.
6. Without the link: **Settings & KB** → *Local Server URL* and *Staff token* → **Save & Connect**. The badge shows *Local Server · Live*. Demo data disappears once the database has a record.

The token gives full access to every record. The role restrictions of the Supabase setup do not apply in local mode.

## 2. Connect MicroSIP
1. In MicroSIP **Settings**, turn on call recording (WAV or MP3) and choose a folder.
2. Set `INCOMING_DIR` in `.env` to that folder. Analysed files are moved to `ARCHIVE_DIR`.
3. Exit MicroSIP, open `%APPDATA%\MicroSIP\MicroSIP.ini`, and under `[Settings]` set (use your real path):
   ```
   cmdCallStart=C:\PTU_UniCall\hooks\call_start.pyw
   cmdCallEnd=C:\PTU_UniCall\hooks\call_end.pyw
   ```
4. Double-click `start_shift.bat` (and `stop_shift.bat` when the shift ends). A second start is refused.
5. Make a test call. `call_events.log` gets a `start` and an `end` line; within a few minutes the caller appears in the
   app with the transcript, the five-step score and, if at risk, a recovery script.

**VB-Cable, for Telegram Desktop and Phone Link calls:** install VB-CABLE and set `VBCABLE_DEVICE=CABLE Output` (use
the name, not a number: numbers move between reboots and may point at your microphone). Play the call app's sound into
the cable. Both voices must be recorded: either mix your microphone into the cable, or (simpler)
set `MIC_DEVICE` to your microphone name: the bridge then mixes it in by the bridge, and only call-app sound
starts a recording, so room talk is never recorded on its own. Set only the Telegram / Phone Link apps to use the cable, so MicroSIP stays the one recorder for SIP calls;
while a SIP call is active the bridge does not record the cable. Audio is written to disk as it arrives, and an
interrupted recording is finished on the next start.

## 2b. Telegram caller names
Passive: it never answers, rejects or acknowledges a call. It needs the institution's approval to read this account's calls.
1. Create an API ID and hash at https://my.telegram.org with the call-centre account; put `TELEGRAM_API_ID` and
   `TELEGRAM_API_HASH` in `.env`.
2. `.venv\Scripts\python.exe telegram_caller.py selftest` (offline), then `... telegram_caller.py login` once.
3. `start_shift.bat` then runs the listener. A ring is linked to a cable recording only when it is the single ring
   within `TELEGRAM_MATCH_SECONDS` (90) before the audio starts, or the phone number matches. Otherwise the call stays
   unlinked for staff. Calls answered after a long ring may need a larger value.
4. The session file is in `%LOCALAPPDATA%\PTU_UniCall` (owner-only), never in the project. To end it:
   `... telegram_caller.py logout`. If the PC is lost, also end the session in Telegram → Settings → Devices.

## 3. Instagram leads through Cloudflare Tunnel
Only `/webhook/instagram` answers through the tunnel; the app and records stay reachable from this PC only.
1. `winget install --id Cloudflare.cloudflared`
2. Test: `cloudflared tunnel --url http://127.0.0.1:8000` prints a temporary `https://....trycloudflare.com` address.
   It changes on every restart. For a fixed address (needs a domain on Cloudflare):
   ```
   cloudflared tunnel login
   cloudflared tunnel create unicall
   cloudflared tunnel route dns unicall leads.your-domain.uz
   cloudflared tunnel run --url http://127.0.0.1:8000 unicall
   ```
3. Connect **one** of:
   - **Meta directly:** developers.facebook.com → your app → add **Webhooks** → object **Page** → Callback URL
     `https://<address>/webhook/instagram`, Verify token = `META_VERIFY_TOKEN` → subscribe to **leadgen**. Subscribe your
     Page to the app. Put the app secret in `META_APP_SECRET` and a Page access token with `leads_retrieval` in
     `META_PAGE_ACCESS_TOKEN`. Meta may require App Review before real leads arrive.
   - **Make / Power Automate:** HTTP POST to the same URL, header `X-Webhook-Secret: <WEBHOOK_SHARED_SECRET>`, JSON body
     `{"full_name":"","phone_number":"","program":"","ad_name":"","campaign_name":"","lead_id":""}`. The lead passes
     through that service's cloud.
4. Restart `local_server.py` after editing `.env`. Send a test lead (Meta *Lead Ads Testing Tool*): it appears as
   *New Application*, source *Instagram Ads*, priority *High*. A known phone number is not duplicated.

Leads sent while this PC is off are retried by Meta only for a limited time, so check Meta's Leads Center after downtime.

## 4. Starting and stopping
Recording runs only between `start_shift.bat` and `stop_shift.bat`; do not add it to Windows startup.
If you added the older `UniCall Bridge` scheduled task, remove it: `schtasks /Delete /TN "UniCall Bridge" /F`.
The server and tunnel for Instagram leads may still start at logon:
```
schtasks /Create /SC ONLOGON /TN "UniCall Server" /TR "\"C:\PTU_UniCall\.venv\Scripts\pythonw.exe\" \"C:\PTU_UniCall\local_server.py\""
schtasks /Create /SC ONLOGON /TN "UniCall Tunnel" /TR "cloudflared tunnel run --url http://127.0.0.1:8000 unicall"
```
In Task Scheduler, untick **Stop the task if it runs longer than** for each. The tunnel task needs the fixed tunnel.
Cloud processing and staff access are described in `docs/CLOUD.md`.

## 5. Recordings do not appear?
- The shift must be running (`python shift.py status`): a file is handled only after it is 20 s unchanged.
- The app must show *Local Server · Live*, not *Local Demo Mode*.
- Check `LOG_DIR\recording_agent.jsonl` and the `FAILED_DIR` folder. If the RTX PC is unreachable the call is retried automatically.
- Put the caller's number in the file name (`call_998901234567.wav`) to link it even if nobody says it.
  A number heard in the call also creates the applicant: check it, speech recognition can be wrong.

## 6. OneDrive Excel two-way sync
1. In `.env` set `ONEDRIVE_EXCEL_PATH` to an `.xlsx` inside your OneDrive folder; optionally `OPERATORS=Ali,Vali`.
2. Restart `local_server.py`. It syncs every 30 s; **Sync Excel Now** in the header syncs at once.
- The first sheet is used; a phone column is required. Headers may be Uzbek, Russian or English. Missing columns are added.
- A cell you change in Excel updates the app; otherwise the app's value is written back. If both changed, the app wins.
- While the file is open in desktop Excel nothing is written; it is retried after you close it.
- *Contract Sent* / *Admitted* typed into Excel are refused until all four documents are verified.
- Keep a copy of the workbook before the first sync: images and some advanced formatting may not survive a rewrite.

## 6b. Main admission list (SharePoint) -> UniCall
1. In SharePoint open the library with `Main list admission 2027.xlsx`, `...` > **Add shortcut** (or **Sync**), then in File Explorer right-click the file > **Always keep on this device**.
2. In `.env` set `SHAREPOINT_EXCEL_PATH` (Shift + right-click the file > **Copy as path**), and `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` of the live project.
3. `python sharepoint_sync.py` for one run, `python sharepoint_sync.py --watch` to repeat every minute.
- The live sync reads only `Sheet1` of `Main list admission 2027.xlsx` (leave `SHAREPOINT_SHEETS` unset in `.env`).
- **One-time load of the previous intake workbook ("Main admission 2026-27")**: this is a separate file, never set in `.env`. First `python sharepoint_sync.py --dry-run "<file.xlsx>"`: it needs no database, writes nothing and prints counts per stage, new applications per month and problem rows. After approval and a Supabase data backup, run it once in a terminal with the variables set only for that run (a process variable beats `.env`): `set SHAREPOINT_EXCEL_PATH=<file.xlsx>`, `set SHAREPOINT_SHEETS=All,Rejected,IFY,IFYS,Bio`, `set SHAREPOINT_INTAKE=2026` (rows that are not Admitted or Rejected get `custom_fields.intake`, no admission task, and show only in the "2026 intake" list, not in the daily queues or counts), `python sharepoint_sync.py` (no `--watch`; the first sheet wins per ID, a missing sheet stops the run with its name, and a multi-sheet load never edits the workbook). The stage comes from the Contract and Comment columns: paid = Admitted, signed or sent = Contract Sent, inner exam = Exam/Interview, a Comment starting with "reject" or Contract "not pass" = Rejected (the Rejected sheet too); the rest = New Application. Unclear Contract text (refund, grant, retake, a bare date) is not imported and is listed in the import log as `contract_review`.
- **Call Center Google Sheet and "Sync now"**: add `CALLSHEET_ID=<id from the sheet address>` (and `CALLSHEET_GID` if it is not the first tab) to `.env`; the sheet must be shared as "anyone with the link can view". The same `--watch` loop then reads it every minute (sheet -> UniCall only): a new phone becomes a Call Center lead `CC-<phone>`; a lead this sheet created is updated when its row changes (the stage only when the sheet's own status changed); a phone UniCall already has from another channel is never touched. Run `supabase/migrations/011_sync_status.sql` once: it adds the "Sync now" button (top bar, all staff) and the last-sync time beside it (red after 5 minutes without a run). The PC checks for a press every 5 seconds. The office PC must be on and running `start_sharepoint_sync.cmd`.
- Sheets are read from a temporary copy; the master file is never changed by the import. New rows become applicants (stage New Application, source *Website*, the "Know us" answer is kept and counted separately) and go straight to the Admissions desk. A lead from another channel with the same phone, still untouched with Call Center, moves to Admissions too (blank fields filled, source kept). Other IDs or phones already in UniCall are skipped, never overwritten.
- `WRITE_SHEET2=1` adds a status table (stage, operator, priority, callback, last contact, source) on `Sheet2` after saving `<file>.xlsx.bak`. Sheet2 is rewritten each run; do not edit it by hand. Close desktop Excel first.

## 7. Live in-call coaching
With `VBCABLE_DEVICE` set, the bridge sends 6-second chunks to the local server while you talk, and the battlecard panel
opens the matching card. Each chunk goes to the RTX PC. MicroSIP's own recording gives no live audio, only the report.

## Backup
Stop both programs and copy `local_srm.db` to an encrypted drive. It is not encrypted itself: turn on BitLocker.
