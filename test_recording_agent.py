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
agent.STABLE_POLLS, agent.STABLE_SECONDS = 2, 0  # another test module may have imported the agent first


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

    def test_speaker_label_mismatch_and_bad_types_retry_instead_of_crashing(self):
        heard = {"text": "salom", "language": "uz", "segments": [{"start": 0, "end": 1, "text": "salom"}, {"start": 1, "end": 2, "text": "narxi"}]}
        speaker_calls = {"n": 0}
        report_calls = {"n": 0}

        def chat(message, knowledge_base="", json_schema=None, max_tokens=None):
            if "speakers" in json_schema["properties"]:
                speaker_calls["n"] += 1
                if speaker_calls["n"] == 1:
                    return {"speakers": ["Operator"]}  # truncated reply
                return {"speakers": ["Operator", "Applicant"]}
            report_calls["n"] += 1
            if report_calls["n"] == 1:
                return {"applicant_reference": "not-a-dict", "qa_score": None}
            return {"applicant_reference": {"applicant_code": "", "applicant_name": "", "phone_number": ""}, "qa_score": {"trust_events": []}}

        with (
            mock.patch.object(agent.remote_ai_client, "transcribe", return_value=heard),
            mock.patch.object(agent.remote_ai_client, "chat", side_effect=chat),
            mock.patch.object(agent.time, "sleep", return_value=None),
        ):
            out = agent.local_analyse(Path("call.wav"), "", self.RECORDED)
        self.assertEqual((speaker_calls["n"], report_calls["n"]), (2, 2))
        self.assertEqual([s["speaker"] for s in out["transcript_segments"]], ["Operator", "Applicant"])

        with mock.patch.object(agent.remote_ai_client, "chat", return_value={"speakers": "Operator"}):
            with self.assertRaises(agent.TransientError):
                agent.label_speakers([{"text": "hi"}])

        with (
            mock.patch.object(agent.remote_ai_client, "transcribe", return_value={"text": "x", "language": "uz", "segments": "bad"}),
            mock.patch.object(agent.time, "sleep", return_value=None),
        ):
            with self.assertRaises(agent.TransientError):
                agent.local_analyse(Path("call.wav"), "", self.RECORDED)


class AuditFixTests(unittest.TestCase):
    def test_cloud_match_applicant_selects_staff_fields(self):
        selected = []

        class Query:
            def select(self, columns):
                selected.append(columns)
                return self

            def eq(self, *_args):
                return self

            def in_(self, *_args):
                return self

            def limit(self, *_args):
                return self

            def execute(self):
                return type("R", (), {"data": []})()

        db = mock.Mock()
        db.table.return_value = Query()
        agent.match_applicant(db, {"applicant_code": "PTU-1", "phone_number": "998901234567"})
        cols = set(selected[0].split(","))
        self.assertTrue({"callback_date", "faculty_type", "where_study", "stage"}.issubset(cols))

    def test_redacts_hyphen_and_separated_phones_and_exceptions(self):
        import json as _json
        import logging as _logging
        import sys as _sys

        self.assertEqual(agent.redact_phones("Saved call-998901234567.wav"), "Saved call-***67.wav")
        self.assertEqual(agent.redact_phones("vbcable_998901234567_20261218_101500.wav"), "vbcable_***67_20261218_101500.wav")
        self.assertEqual(agent.redact_phones("Call +998 90 123-45-67 now"), "Call ***67 now")
        self.assertEqual(agent.redact_phones("Alt 90 123 45 67 / 90-123-45-67"), "Alt ***67 / ***67")
        self.assertEqual(agent.redact_phones("job 3f2a1b9c-1234-5678-9abc-123456789012"), "job 3f2a1b9c-1234-5678-9abc-123456789012")
        self.assertEqual(agent.redact_phones("at 2026-12-19 10:30:00"), "at 2026-12-19 10:30:00")

        try:
            raise ValueError("Failed call-998901234567.wav for +998 90 765-43-21")
        except ValueError:
            record = _logging.LogRecord("x", _logging.ERROR, "", 0, "boom", (), _sys.exc_info())
        agent.RedactPhones().filter(record)
        payload = _json.loads(agent.JsonLineFormatter().format(record))
        self.assertNotIn("998901234567", payload["exc"])
        self.assertNotIn("765-43-21", payload["exc"])
        self.assertIn("call-***67.wav", payload["exc"])
        self.assertIn("***21", payload["exc"])

    def test_cli_flags_respect_single_instance_lock(self):
        import subprocess as _subprocess
        import sys as _sys

        with agent.single_instance("work.lock"):
            env = {
                **os.environ,
                "INCOMING_DIR": str(agent.INCOMING),
                "PROCESSED_DIR": str(agent.PROCESSED),
                "ARCHIVE_DIR": str(agent.ARCHIVE),
                "FAILED_DIR": str(agent.FAILED),
                "LOG_DIR": str(agent.LOG_DIR),
                "LEDGER_DB": str(agent.LEDGER_DB),
            }
            for flag in ("--once", "--retry-failed", "--resync"):
                proc = _subprocess.run(
                    [_sys.executable, str(Path(__file__).parent / "recording_agent.py"), flag],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=15,
                )
                self.assertNotEqual(proc.returncode, 0, flag)
                self.assertIn("already being processed", proc.stderr + proc.stdout, flag)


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
