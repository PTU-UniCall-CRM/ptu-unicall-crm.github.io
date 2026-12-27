"""recorder.py against a small fake Supabase on localhost: sign-in, own folder only, session renewal, no secret keys."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

_TMP = Path(tempfile.mkdtemp(prefix="ptu_recorder_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import outbox  # noqa: E402
import recorder  # noqa: E402

UID = "00000000-0000-0000-0000-00000000000c"
REPO = Path(recorder.__file__).resolve().parent


class FakeSupabase(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        s, body = self.server, self.rfile.read(int(self.headers.get("Content-Length") or 0))
        s.seen.append((self.command, self.path, dict(self.headers)))
        if self.path.startswith("/auth/v1/token"):
            given = json.loads(body)
            if s.auth_status != 200 or ("password" in given and given["password"] != "right"):
                return self.answer(s.auth_status if s.auth_status != 200 else 400, {"error_code": "invalid_credentials", "msg": "no"})
            s.tokens += 1
            user = {"id": UID, "aud": "authenticated", "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z"}
            return self.answer(200, {"access_token": f"t{s.tokens}", "refresh_token": f"r{s.tokens}", "token_type": "bearer",
                                     "expires_in": s.expires_in, "expires_at": int(time.time()) + s.expires_in, "user": user})
        if self.headers.get("Authorization") != f"Bearer t{s.tokens}":
            return self.answer(401, {"message": "JWT expired"})
        if self.path.endswith("/rpc/is_active_staff"):
            return self.answer(200, s.active)
        if self.path.endswith("/rpc/register_my_recording"):
            s.registered.append(json.loads(body)["p"])
            return self.answer(200, "11111111-1111-1111-1111-111111111111")
        if "/storage/v1/object/call-audio/" in self.path:
            name = self.path.split("/call-audio/")[1]
            if self.command == "GET":
                return self.answer(200, s.objects[name])
            if name in s.objects:
                return self.answer(400, {"statusCode": "409", "error": "Duplicate", "message": "The resource already exists"})
            s.objects[name] = body
            return self.answer(200, {})
        return self.answer(200, [])

    do_GET = do_POST = do_PATCH = do_HEAD = handle_any


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSupabase)
        self.server.seen, self.server.objects, self.server.registered = [], {}, []
        self.server.tokens, self.server.active, self.server.auth_status, self.server.expires_in = 0, True, 200, 3600
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.folder = Path(tempfile.mkdtemp(dir=_TMP))
        self.session = self.folder / "session.json"
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        env = mock.patch.dict(os.environ, {"SUPABASE_URL": self.url, "SUPABASE_ANON_KEY": "public.anon.key"})
        env.start()
        self.addCleanup(env.stop)

    def queue(self, content=b"call audio"):
        spool = mock.patch.object(outbox, "SPOOL", self.folder / "spool")
        spool.start()
        self.addCleanup(spool.stop)
        queue = outbox.Outbox(self.folder / "o.db")
        self.addCleanup(queue.close)
        path = self.folder / "998901234567_20260501_100000.mp3"
        path.write_bytes(content)
        queue.ingest(path, {"phone": "998901234567"})
        return queue

    def test_sign_in_problems_leave_no_session(self):
        self.assertIn("Wrong email", recorder.sign_in("a@b.uz", "bad", self.session))
        self.server.active = False
        self.assertIn("not active", recorder.sign_in("a@b.uz", "right", self.session))
        self.assertFalse(self.session.exists())
        with self.assertRaises(SystemExit) as stop:
            recorder.StaffDb(self.session).session()
        self.assertEqual(stop.exception.code, recorder.SIGNED_OUT)

    def test_upload_goes_to_own_folder_and_is_never_replaced(self):
        self.assertEqual(recorder.sign_in("a@b.uz", "right", self.session), "")
        self.assertNotIn("right", self.session.read_text())
        db, queue = recorder.StaffDb(self.session), self.queue()
        storage = recorder.staff_storage(db)
        self.assertEqual(queue.drain(storage, db), 1, queue.rows()[0]["last_error"])
        (name, saved), = self.server.objects.items()
        self.assertTrue(name.startswith(f"staff/{UID}/2026/05/"), name)
        self.assertEqual((saved, self.server.registered[0]["audio_path"]), (b"call audio", name))
        queue.conn.execute("update outbox set upload_status = 'queued'")  # crashed after the upload: the duplicate is accepted
        self.assertEqual(queue.drain(storage, db), 1, queue.rows()[0]["last_error"])
        posts = [h for m, p, h in self.server.seen if m == "POST" and "/object/" in p]
        self.assertEqual({h.get("X-Upsert") or h.get("x-upsert") for h in posts}, {"false"})

    def test_session_is_renewed_and_kept(self):
        self.server.expires_in = 1
        recorder.sign_in("a@b.uz", "right", self.session)
        self.server.expires_in = 3600
        db, queue = recorder.StaffDb(self.session), self.queue()
        self.assertEqual(queue.drain(recorder.staff_storage(db), db), 1, queue.rows()[0]["last_error"])
        self.assertEqual(json.loads(self.session.read_text())["refresh_token"], f"r{self.server.tokens}")

    def test_busy_server_is_not_a_sign_out_but_a_revoked_session_is(self):
        self.server.expires_in = 1
        recorder.sign_in("a@b.uz", "right", self.session)
        db = recorder.StaffDb(self.session)
        self.server.auth_status = 503
        with self.assertRaises(Exception):
            db.session()
        self.assertTrue(self.session.exists())
        self.server.auth_status = 400
        with self.assertRaises(SystemExit):
            db.rpc("register_my_recording", {})

    def test_microsip_settings(self):
        old = "[Settings]\r\ncmdCallStart=\r\nvolume=7\r\n[Account1]\r\nlabel=Қўнғироқ\r\n"
        for encoding in ("utf-16", "utf-8-sig"):
            ini = self.folder / f"{encoding}.ini"
            ini.write_bytes(old.encode(encoding))
            recorder.connect_microsip(ini, Path(r"C:\Users\Op One\PTU_UniCall"))
            text = ini.read_bytes().decode(encoding)
            self.assertIn("cmdCallStart=" + str(Path(r"C:\Users\Op One\PTU_UniCall") / "hooks" / "call_start.unicallhook"), text)
            self.assertLess(text.index("cmdCallEnd="), text.index("[Account1]"))
            self.assertIn("volume=7", text)
            self.assertIn("label=Қўнғироқ", text)
            self.assertEqual(ini.with_suffix(".ini.bak").read_bytes(), old.encode(encoding))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_hook_gets_the_number_the_way_microsip_starts_it(self):
        import ctypes
        import winreg
        root, extension = self.folder / "Op One", ".unicallhooktest"
        (root / "hooks").mkdir(parents=True)
        try:
            recorder.register_hooks(root, extension)
            ctypes.windll.shell32.ShellExecuteW(None, None, str(root / "hooks" / ("call_start" + extension)), "+998901234567&calc", None, 0)
            log, until = root / "call_events.log", time.time() + 15
            while time.time() < until and not (log.exists() and log.read_text().endswith("\n")):
                time.sleep(0.2)
            self.assertRegex(log.read_text(), r"^[\d.]+\tstart\t998901234567\n$")
        finally:
            for key in (extension, *(f"UniCall{extension}" + tail for tail in (r"\shell\open\command", r"\shell\open", r"\shell", ""))):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, "Software\\Classes\\" + key)

    def test_env_has_only_the_public_key(self):
        (self.folder / "index.html").write_bytes((REPO / "index.html").read_bytes())
        recorder.write_env(self.folder)
        text = (self.folder / ".env").read_text(encoding="utf-8")
        import base64
        payload = text.split("SUPABASE_ANON_KEY=")[1].split("\n")[0].split(".")[1]
        self.assertEqual(json.loads(base64.urlsafe_b64decode(payload + "=="))["role"], "anon")
        self.assertNotIn("SERVICE_ROLE_KEY=", text)
        self.assertNotIn("REMOTE_AI", text)
        (self.folder / ".env").write_text("SUPABASE_SERVICE_ROLE_KEY=x")
        with self.assertRaises(SystemExit):  # the main PC keeps its own recorder
            recorder.write_env(self.folder)

    def test_whole_recorder_process(self):
        app = self.folder / "Op erator"
        app.mkdir()
        for name in ("recorder.py", "recording_agent.py", "outbox.py", "microsip_bridge.py", "telegram_caller.py", "local_server.py",
                     "excel_sync.py", "remote_ai_client.py", "index.html"):
            shutil.copy(REPO / name, app)
        recorder.write_env(app)
        recorder.sign_in("a@b.uz", "right", app / "data" / "session.json")
        (app / "Recordings").mkdir()
        (app / "Recordings" / "20260501-100000-998901234567.mp3").write_bytes(b"real call")
        started = time.time()
        (app / "call_events.log").write_text(f"{started}\tstart\t998901234567\n")
        clean = {k: v for k, v in os.environ.items() if not k.endswith("_DIR") and k not in ("LEDGER_DB", "LOCAL_SRM_DB", "SUPABASE_SERVICE_ROLE_KEY")}
        clean.update(POLL_SECONDS="3", STABLE_POLLS="2", STABLE_SECONDS="0", LOCAL_SRM_DB=str(app / "srm.db"))
        process = subprocess.Popen([sys.executable, "recorder.py", "watch"], cwd=app, env=clean, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            while not self.server.registered and time.time() - started < 45 and process.poll() is None:
                time.sleep(0.5)
        finally:
            process.kill()
            output = process.communicate()[0].decode(errors="replace")
        self.assertEqual(len(self.server.registered), 1, output[-2000:])
        sent = self.server.registered[0]
        self.assertEqual((sent["matched_phone"], sent["capture_source"]), ("998901234567", "microsip"))
        self.assertEqual(sent["source_hash"], hashlib.sha256(b"real call").hexdigest())
        self.assertTrue((app / "data" / f"outbox-{UID}.db").exists())


if __name__ == "__main__":
    unittest.main()
