"""Cloud worker with a mocked RTX client and Supabase: no network."""
import os
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

_TMP = Path(tempfile.mkdtemp(prefix="ptu_worker_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import httpx  # noqa: E402

import cloud_worker as worker  # noqa: E402
import recording_agent as agent  # noqa: E402

agent.RETRY_BASE_SECONDS, agent.RETRY_MAX_SECONDS = 0, 0

HEARD = {"text": "Narxi qancha?", "language": "uz", "segments": [{"start": 0, "end": 2, "text": "Narxi qancha?"}]}
REPORT = {"applicant_reference": {"applicant_code": "", "applicant_name": "", "phone_number": ""}, "detected_program": "Pharmacy",
          "call_summary": {"text": "s"}, "qa_score": {**{k: 50 for k in agent.QA_WEIGHTS}, "trust_events": []}, "transcript": "INVENTED"}


class Chain:
    def __init__(self, db, data=None):
        self.db, self.data = db, data

    def __getattr__(self, name):
        def step(*args, **_):
            if name == "update":
                self.db.updates.append(args[0])
            return self
        return step

    def execute(self):
        return NS(data=self.data)


class FakeDb:
    def __init__(self, audio):
        self.updates, self.calls = [], []
        self.row = {"id": "r1", "source_hash": "h", "file_name": "a.wav", "audio_path": "2026/05/a.wav",
                    "recorded_at": "2026-05-01T10:00:00+00:00", "audio_size_bytes": len(audio)}
        self.storage = NS(from_=lambda _b: NS(download=lambda _p: audio))

    def table(self, name):
        return Chain(self, self.row if name == "call_recordings" else [])

    def rpc(self, name, args):
        self.calls.append((name, args))
        return Chain(self, {"claim_job": [{"id": "j1", "recording_row_id": "r1"}], "complete_job": True, "fail_job": "queued"}[name])


def wav() -> bytes:
    path = _TMP / "w.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(8000), out.writeframes(bytes(16000))
    return path.read_bytes()


class WorkerTests(unittest.TestCase):
    def run_with(self, replies, heard=HEARD):
        """replies: what the language model returns after the speaker labels."""
        db = FakeDb(wav())
        with mock.patch.object(agent.remote_ai_client, "transcribe", **({"side_effect": heard} if isinstance(heard, Exception) else {"return_value": heard})), \
                mock.patch.object(agent.remote_ai_client, "chat", side_effect=[{"speakers": ["Applicant"]}, *replies]) as chat:
            self.assertTrue(worker.run_one(db))
        return db, chat

    def test_result_is_saved_with_the_real_transcript(self):
        db, _ = self.run_with([REPORT])
        name, args = db.calls[-1]
        self.assertEqual(name, "complete_job")
        result = args["p_result"]
        self.assertEqual(result["ai_original"]["transcript"], "Applicant: Narxi qancha?")  # never the language model's text
        self.assertEqual(result["transcript"], "Applicant: Narxi qancha?")
        self.assertEqual(result["ai_original"]["fields"]["program"], "Pharmacy")
        self.assertIsNone(result["ai_original"]["fields"]["applicant_name"])
        self.assertEqual([u["pipeline_status"] for u in db.updates], ["transcribing"])

    def test_unusable_reply_is_asked_again(self):
        db, chat = self.run_with([{}, REPORT])
        self.assertEqual((db.calls[-1][0], chat.call_count), ("complete_job", 3))

    def test_rtx_pc_switched_off_is_recorded_as_retryable(self):
        db, _ = self.run_with([], heard=httpx.ConnectError("off"))
        name, args = db.calls[-1]
        self.assertEqual((name, args["p_retryable"]), ("fail_job", True))
        self.assertTrue(args["p_error"].startswith("infrastructure: "))

    def test_copilot_question_is_answered_or_marked_failed(self):
        for reply, expected in (("Salom", (True, "Salom")), (httpx.ConnectError("off"), (False, ""))):
            calls = []

            def rpc(name, args):
                calls.append((name, args))
                return Chain(None, [{"id": "q1", "prompt": "hi"}] if name == "claim_ai_request" else None)
            with mock.patch.object(agent.remote_ai_client, "chat", side_effect=[reply]):
                self.assertTrue(worker.answer_one(NS(rpc=rpc)))
            self.assertEqual(calls[-1][0], "finish_ai_request")
            self.assertEqual((calls[-1][1]["p_ok"], calls[-1][1]["p_reply"]), expected)
        self.assertFalse(worker.answer_one(NS(rpc=lambda *_: Chain(None, []))))


if __name__ == "__main__":
    unittest.main()
