"""Self-check for recording_agent.py: python -m unittest test_recording_agent -v
Uses temporary folders only; no network, no AI, no Supabase."""

import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="ptu_agent_test_")
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ[_name] = str(Path(_TMP) / _name.lower())
os.environ["LEDGER_DB"] = str(Path(_TMP) / "processed_calls.db")
os.environ["LOCAL_SRM_DB"] = str(Path(_TMP) / "srm.db")
os.environ["STABLE_POLLS"] = "2"
os.environ["STABLE_SECONDS"] = "0"
os.environ["RETRY_BASE_SECONDS"] = "1"

import recording_agent as agent  # noqa: E402  (env must be set first)


class LocalAnalysisTests(unittest.TestCase):
    RECORDED = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)

    def analyse(self, texts, phone=""):
        prompts = []

        def chat(message, knowledge_base="", json_schema=None, max_tokens=None):
            prompts.append(message)
            if "speakers" in json_schema["properties"]:
                return {"speakers": ["Operator"] * json_schema["properties"]["speakers"]["minItems"]}
            return {"applicant_reference": {"applicant_code": "null", "applicant_name": "Madina", "phone_number": phone}, "qa_score": {"trust_events": []}}

        heard = {"text": " ".join(texts), "language": "ru", "segments": [{"start": i, "end": i + 1, "text": x} for i, x in enumerate(texts)]}
        with mock.patch.object(agent.remote_ai_client, "transcribe", return_value=heard), mock.patch.object(agent.remote_ai_client, "chat", side_effect=chat):
            return agent.local_analyse(Path("call.wav"), "PTU: +998 55 900 05 00", self.RECORDED), prompts

    def test_only_a_spoken_phone_number_is_kept(self):
        self.assertEqual(self.analyse(["Мой номер 97 123 45 67"], "+998971234567")[0]["applicant_reference"]["phone_number"], "+998971234567")
        result = self.analyse(["Здравствуйте"], "+998 55 900 05 00")[0]  # copied from the knowledge base
        self.assertEqual(result["applicant_reference"], {"applicant_code": "", "applicant_name": "Madina", "phone_number": ""})

    def test_long_call_keeps_every_segment_and_limits_the_prompt(self):
        result, prompts = self.analyse(["слово " * 20] * 130)
        self.assertEqual((len(result["transcript_segments"]), len(prompts)), (130, 4))  # 3 speaker batches + the report
        self.assertTrue(all(s["speaker"] == "Operator" for s in result["transcript_segments"]))
        self.assertLess(len(prompts[-1]), 13000)

    def test_old_server_makes_calls_wait(self):
        with mock.patch.object(agent.remote_ai_client, "transcribe", return_value={"text": "Yalvoniyu vunitsitet"}):
            with self.assertRaises(agent.ServerOutdated):
                agent.local_analyse(Path("call.wav"), "", self.RECORDED)

    def test_silence_is_not_sent_to_the_language_model(self):
        self.assertEqual(self.analyse([]), ({}, []))


class NormalizeAnalysisTests(unittest.TestCase):
    def test_qa_total_is_weighted_and_contract_keys_exist(self):
        recorded = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
        raw = {
            "detected_language": "Uzbek",
            "transcript": "Operator: Assalomu alaykum\nApplicant: Narxi qancha?",
            "call_summary": {"text": "Narx haqida so'radi", "bullets": ["a", "b"]},
            "sentiment": "worried",
            "key_objections": [{"category": "Tuition", "detail": "expensive", "timestamp_sec": 12}],
            "qa_score": {"greeting": 100, "needs_discovery": 80, "kb_accuracy": 60, "objection_handling": 40, "next_step": 20, "total": 1},
            "extracted_next_followup": {"callback_at": "2026-05-02T10:00:00+05:00", "suggested_stage": "Callback Scheduled"},
        }
        out = agent.normalize_analysis(raw, recorded, 61.5)
        self.assertEqual(out["detected_language"], "UZ")
        self.assertEqual(out["sentiment"], "Hesitant")
        self.assertEqual(out["key_objections"][0]["category"], "tuition_fee")
        # 100*.15 + 80*.25 + 60*.25 + 40*.20 + 20*.15 = 61
        self.assertEqual(out["qa_score"]["total"], 61)
        self.assertEqual(out["call_quality"]["overall_score"], 61)
        self.assertEqual(out["duration_seconds"], 61.5)
        self.assertEqual(out["transcript_segments"][0]["speaker"], "Operator")
        self.assertEqual(out["extracted_next_followup"]["callback_at"], "2026-05-02T05:00:00+00:00")

    def test_past_callback_and_unknown_stage_are_dropped(self):
        recorded = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
        out = agent.normalize_followup({"callback_at": "2026-04-01T10:00:00+05:00", "suggested_stage": "Bogus"}, recorded)
        self.assertIsNone(out["callback_at"])
        self.assertEqual(out["suggested_stage"], "")


class RetryTests(unittest.TestCase):
    def test_transient_error_is_retried_then_succeeds(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise agent.TransientError("boom")
            return "ok"

        original = time.sleep
        time.sleep = lambda _s: None
        try:
            self.assertEqual(agent.retry_call(flaky, what="test"), "ok")
        finally:
            time.sleep = original
        self.assertEqual(calls["n"], 3)

    def test_client_error_is_not_retried(self):
        class Boom(Exception):
            status_code = 400

        self.assertFalse(agent.is_retryable(Boom("bad request")))
        Boom.status_code = 503
        self.assertTrue(agent.is_retryable(Boom("unavailable")))


class LedgerAndStabilityTests(unittest.TestCase):
    def test_ledger_blocks_duplicates_and_tracks_attempts(self):
        ledger = agent.Ledger(Path(_TMP) / "ledger_test.db")
        try:
            self.assertEqual(ledger.begin_attempt("h1", "a.wav", 10), 1)
            self.assertEqual(ledger.begin_attempt("h1", "a.wav", 10), 2)
            ledger.mark_completed("h1", "a-h1", "sync_failed")
            self.assertEqual(ledger.get("h1")["status"], "completed")
            self.assertEqual([row["source_hash"] for row in ledger.pending_cloud_sync()], ["h1"])
            ledger.set_cloud_status("h1", "synced")
            self.assertEqual(ledger.pending_cloud_sync(), [])
        finally:
            ledger.close()

    def test_growing_file_is_never_stable(self):
        path = Path(_TMP) / "growing.wav"
        path.write_bytes(b"1234")
        tracker = agent.StabilityTracker()
        self.assertFalse(tracker.check(path))          # first sight
        with path.open("ab") as handle:
            handle.write(b"5678")                      # still being written
        self.assertFalse(tracker.check(path))
        self.assertFalse(tracker.check(path))          # 1 unchanged poll < STABLE_POLLS (2)
        self.assertTrue(tracker.check(path))           # 2 unchanged polls


if __name__ == "__main__":
    unittest.main()
