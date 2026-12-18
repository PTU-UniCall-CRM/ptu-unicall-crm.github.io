"""Metric arithmetic and log redaction."""
import logging
import os
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="ptu_eval_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import recording_agent as agent  # noqa: E402
from eval import run  # noqa: E402


class MetricTests(unittest.TestCase):
    def test_wer_and_cer_by_language_raw_and_normalized(self):
        rows = [{"id": "1", "language": "uz", "verified_transcript": "Narxi qancha bo‘ladi?",
                 "original_transcript": "narxi qancha bo'ladi", "candidate_transcript": "narxi ancha bo‘ladi"}]
        uz = run.score_asr(rows)["uz"]
        self.assertEqual(uz["original"]["wer_normalized"], 0)        # case, punctuation, apostrophe only
        self.assertGreater(uz["original"]["wer_raw"], 0)
        self.assertAlmostEqual(uz["candidate"]["wer_normalized"], 1 / 3, places=3)  # one substitution in three words
        self.assertAlmostEqual(uz["candidate"]["cer_normalized"], 1 / 20, places=3)

    def test_field_precision_recall_and_missing_values(self):
        rows = [{"reference": {"program": "Pharmacy"}, "predicted": {"program": "pharmacy"}},
                {"reference": {"program": "Business"}, "predicted": {"program": None}},
                {"reference": {"program": None}, "predicted": {"program": "Pharmacy"}},
                {"reference": {"program": None}, "predicted": {"program": None}}]
        got = run.score_fields(rows)["program"]
        self.assertEqual((got["precision"], got["recall"], got["f1"], got["accuracy"], got["missing_value_accuracy"]),
                         (0.5, 0.5, 0.5, 0.5, 0.5))

    def test_phone_numbers_are_redacted_from_logs(self):
        record = logging.LogRecord("x", logging.INFO, "", 0, "Saved %s", ("vbcable_998901234567_20261218_101500.wav",), None)
        agent.RedactPhones().filter(record)
        self.assertEqual(record.msg, "Saved vbcable_***67_20261218_101500.wav")
        keep = logging.LogRecord("x", logging.INFO, "", 0, "job 3f2a1b9c-1234-5678-9abc-123456789012", (), None)
        agent.RedactPhones().filter(keep)
        self.assertIn("123456789012", keep.msg)


if __name__ == "__main__":
    unittest.main()
