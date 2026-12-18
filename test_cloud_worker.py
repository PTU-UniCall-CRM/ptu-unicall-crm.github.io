"""Cloud worker with a mocked Gemini client and Supabase: no network."""
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as NS

_TMP = Path(tempfile.mkdtemp(prefix="ptu_worker_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import cloud_worker as worker  # noqa: E402
import recording_agent as agent  # noqa: E402

agent.RETRY_BASE_SECONDS, agent.RETRY_MAX_SECONDS = 0, 0

TRANSCRIPT = {"language": "UZ", "segments": [{"speaker": "Applicant", "start_sec": 0, "end_sec": 2, "text": "Narxi qancha?"}]}
EXTRACTION = {"fields": {"program": "Pharmacy", "applicant_name": None}, "call_summary": {"text": "s"}, "sentiment": "Neutral",
              "qa_score": {k: 50 for k in agent.QA_WEIGHTS}, "key_objections": [], "transcript": "INVENTED"}


class FakeGemini:
    def __init__(self, answers):
        self.answers, self.calls, self.deleted = list(answers), [], 0
        self.files = NS(upload=lambda **_: NS(name="f", state=None), delete=lambda **_: setattr(self, "deleted", self.deleted + 1))
        self.models = self

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return NS(text=json.dumps(answer), model_version=model + "-001", usage_metadata=NS(total_token_count=7))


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
    def test_two_stages_save_validated_result(self):
        db, gemini = FakeDb(wav()), FakeGemini([TRANSCRIPT, EXTRACTION])
        self.assertTrue(worker.run_one(db, gemini))
        name, args = db.calls[-1]
        self.assertEqual(name, "complete_job")
        result = args["p_result"]
        self.assertEqual(result["ai_original"]["transcript"], "Applicant: Narxi qancha?")  # not the second model's text
        self.assertEqual(result["transcript"], "Applicant: Narxi qancha?")
        self.assertIsNone(result["ai_original"]["fields"]["applicant_name"])
        self.assertEqual(result["ai_original"]["meta"]["extraction"]["model_version"], worker.EXTRACT_MODEL + "-001")
        self.assertEqual([u["pipeline_status"] for u in db.updates], ["transcribing", "extracting"])
        self.assertEqual(gemini.deleted, 1)

    def test_invalid_json_is_retried(self):
        db, gemini = FakeDb(wav()), FakeGemini([{"nope": 1}, TRANSCRIPT, {**EXTRACTION, "qa_score": {"greeting": 500}}, EXTRACTION])
        worker.run_one(db, gemini)
        self.assertEqual((db.calls[-1][0], len(gemini.calls)), ("complete_job", 4))

    def test_rate_limit_is_recorded_as_retryable(self):
        class RateLimit(Exception):
            code = 429

        db = FakeDb(wav())
        worker.run_one(db, FakeGemini([RateLimit("quota")] * agent.MAX_RETRIES))
        name, args = db.calls[-1]
        self.assertEqual((name, args["p_retryable"]), ("fail_job", True))


if __name__ == "__main__":
    unittest.main()
