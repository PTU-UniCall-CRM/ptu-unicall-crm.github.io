"""Outbox: temporary folders and an in-memory fake of Supabase Storage (httpx mock transport)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="ptu_outbox_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import httpx  # noqa: E402

import outbox  # noqa: E402
import recording_agent as agent  # noqa: E402


class FakeStorage:
    def __init__(self):
        self.objects, self.pending, self.fail_after, self.corrupt = {}, {}, None, False
        self.requests = []

    def __call__(self, request):
        path, method = request.url.path, request.method
        self.requests.append(method)
        if self.fail_after is not None and len(self.requests) > self.fail_after:
            raise httpx.ConnectError("Wi-Fi lost", request=request)
        if method == "POST" and path.endswith("/upload/resumable"):
            self.pending["u1"] = bytearray()
            return httpx.Response(201, headers={"Location": "https://x.test/storage/v1/upload/resumable/u1"})
        if method == "HEAD":
            return httpx.Response(200, headers={"Upload-Offset": str(len(self.pending["u1"]))})
        if method == "PATCH":
            assert int(request.headers["Upload-Offset"]) == len(self.pending["u1"])
            self.pending["u1"] += request.content
            self.objects["last"] = bytes(self.pending["u1"])
            return httpx.Response(204, headers={"Upload-Offset": str(len(self.pending["u1"]))})
        if method == "POST":
            self.objects["last"] = request.content
            return httpx.Response(200)
        return httpx.Response(200, content=self.objects["last"] + (b"!" if self.corrupt else b""))


class FakeDb:
    def __init__(self):
        self.registered = []

    def rpc(self, name, args):
        self.registered.append(args["p"])
        return self

    def execute(self):
        return None


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=_TMP))
        self.queue = outbox.Outbox(self.folder / "o.db")
        self.addCleanup(self.queue.close)
        outbox.SPOOL = self.folder / "spool"
        self.fake, self.db = FakeStorage(), FakeDb()
        self.storage = outbox.Storage("https://x.test", "key", "call-audio", httpx.Client(transport=httpx.MockTransport(self.fake)))

    def recording(self, content, name="+998901234567_20260501_100000.wav"):
        path = self.folder / name
        path.write_bytes(content)
        return path

    def retry_now(self):
        self.queue.conn.execute("update outbox set next_retry_at = 0")

    def test_upload_verify_register_once(self):
        key = self.queue.ingest(self.recording(b"audio-1"), {"phone": "998901234567"})
        self.assertEqual(self.queue.drain(self.storage, self.db), 1)
        row = self.queue.rows()[0]
        self.assertEqual((row["upload_status"], row["recording_id"]), ("registered", key))
        self.assertEqual(Path(row["original_file_path"]).read_bytes(), b"audio-1")
        self.assertEqual(self.db.registered[0]["matched_phone"], "998901234567")
        self.assertEqual(self.queue.ingest(self.recording(b"audio-1", "copy.wav"), {}), key)  # same audio again
        self.assertEqual((self.queue.drain(self.storage, self.db), len(self.queue.rows())), (0, 1))

    def test_resumes_after_network_loss_and_restart(self):
        content = os.urandom(outbox.CHUNK * 2 + 10)
        self.queue.ingest(self.recording(content), {})
        self.fake.fail_after = 2  # create + first chunk succeed, then the network drops
        self.assertEqual(self.queue.drain(self.storage, self.db), 0)
        row = self.queue.rows()[0]
        self.assertEqual((row["upload_status"], row["upload_attempts"]), ("uploading", 1))
        self.assertGreater(row["next_retry_at"], 0)
        self.queue.close()
        self.queue = outbox.Outbox(self.folder / "o.db")  # the process restarted
        self.retry_now()
        self.fake.fail_after, self.fake.requests = None, []
        self.assertEqual(self.queue.drain(self.storage, self.db), 1)
        self.assertEqual(self.fake.requests, ["HEAD", "PATCH", "PATCH", "GET"])  # resumed, not restarted
        self.assertEqual(self.fake.objects["last"], content)

    def test_corrupted_upload_is_sent_again(self):
        self.queue.ingest(self.recording(b"audio-2"), {})
        self.fake.corrupt = True
        self.queue.drain(self.storage, self.db)
        self.assertEqual((self.queue.rows()[0]["upload_status"], self.db.registered), ("queued", []))
        self.fake.corrupt = False
        self.retry_now()
        self.assertEqual(self.queue.drain(self.storage, self.db), 1)

    def test_crash_before_move_is_recovered(self):
        path = self.recording(b"audio-3")
        original = shutil.move
        shutil.move = lambda *_: (_ for _ in ()).throw(OSError("power cut"))
        try:
            with self.assertRaises(OSError):
                self.queue.ingest(path, {})
        finally:
            shutil.move = original
        self.queue.recover()
        self.assertEqual(self.queue.rows()[0]["upload_status"], "queued")
        self.assertFalse(path.exists())

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_compressed_copy_keeps_stereo_and_original(self):
        source = self.folder / "s.wav"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=3", "-ac", "2", str(source)], check=True)
        before = agent.sha256_file(source)
        copy = outbox.compress(source)
        info = agent.MutagenFile(str(copy)).info
        self.assertEqual((info.channels, info.sample_rate, agent.sha256_file(source)), (2, 16000, before))


if __name__ == "__main__":
    unittest.main()
