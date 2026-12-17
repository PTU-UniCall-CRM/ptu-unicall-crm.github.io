# Local setup

Records are stored in `local_srm.db` on this PC. **Exception:** call analysis sends the audio to Google Gemini, and the
in-app AI copilot sends what you ask it. Use a paid API project (free-tier data may be used by Google to improve its
products) and get PTU approval and caller consent before recording.

## 1. Install and start the server
1. Install Python 3.10+ (tick **Add to PATH** and keep the **py launcher**).
2. Double-click `install_agent.bat`. It creates `.venv` and `.env`.
3. Edit `.env`: set `GEMINI_API_KEY`, `OPERATOR_NAME`, and keep `LOCAL_SRM=true`.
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
4. Start `.venv\Scripts\python.exe microsip_bridge.py`. Do not also run `recording_agent.py` / `start_watcher.bat`.
5. Make a test call. `call_events.log` gets a `start` and an `end` line; within a few minutes the caller appears in the
   app with the transcript, the five-step score and, if at risk, a recovery script.

**VB-Cable (optional, only if MicroSIP cannot record):** install VB-CABLE, set `VBCABLE_DEVICE=CABLE Output`
(`microsip_bridge.py devices` lists names). The cable must carry **both voices** (mix your microphone in with
VoiceMeeter), otherwise the operator cannot be scored. Never use this together with MicroSIP recording.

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

## 4. Start automatically with Windows
Run once in **Command Prompt** (replace `C:\PTU_UniCall`):
```
schtasks /Create /SC ONLOGON /TN "UniCall Server" /TR "\"C:\PTU_UniCall\.venv\Scripts\pythonw.exe\" \"C:\PTU_UniCall\local_server.py\""
schtasks /Create /SC ONLOGON /TN "UniCall Bridge" /TR "\"C:\PTU_UniCall\.venv\Scripts\pythonw.exe\" \"C:\PTU_UniCall\microsip_bridge.py\""
schtasks /Create /SC ONLOGON /TN "UniCall Tunnel" /TR "cloudflared tunnel run --url http://127.0.0.1:8000 unicall"
```
In Task Scheduler, untick **Stop the task if it runs longer than** for each. The tunnel task needs the fixed tunnel.

## 5. Recordings do not appear?
- `recording_agent.py` or `microsip_bridge.py` must stay running: a file is analysed only after it is 20 s unchanged.
- The app must show *Local Server · Live*, not *Local Demo Mode*.
- Check `LOG_DIR\recording_agent.jsonl` and the `FAILED_DIR` folder. A Gemini `503` is retried automatically.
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

## 7. Live in-call coaching
With `VBCABLE_DEVICE` set, the bridge sends 6-second chunks to the local server while you talk, and the battlecard panel
opens the matching card. Each chunk is sent to Gemini. MicroSIP's own recording gives no live audio, only the report.

## Backup
Stop both programs and copy `local_srm.db` to an encrypted drive. It is not encrypted itself: turn on BitLocker.
