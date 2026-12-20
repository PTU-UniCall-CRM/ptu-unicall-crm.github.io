"""Telegram caller matching with real Telethon types and temporary databases. No network."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

_TMP = Path(tempfile.mkdtemp(prefix="ptu_tg_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

from telethon.tl import types  # noqa: E402

import telegram_caller as tg  # noqa: E402

NOW = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)
ME, CALLER = 100, 200
PROTOCOL = types.PhoneCallProtocol(min_layer=92, max_layer=92, library_versions=["1"])


def update(admin=CALLER, participant=ME, kind="requested", call_id=1):
    common = dict(id=call_id, access_hash=1, date=NOW, admin_id=admin, participant_id=participant, protocol=PROTOCOL)
    call = types.PhoneCallRequested(g_a_hash=b"x", **common) if kind == "requested" else types.PhoneCallWaiting(**common)
    return types.UpdatePhoneCall(phone_call=call)


class CallerTests(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp(dir=_TMP)) / "r.db"

    def ring(self, call_id, seconds_before, phone=None):
        conn = tg.store(self.db)
        tg.save_ring(conn, {"call_id": call_id, "telegram_user_id": CALLER, "rang_at": (NOW - timedelta(seconds=seconds_before)).timestamp()},
                     NS(first_name="Test", last_name=None, username="tester", phone=phone))
        conn.close()

    def match(self, name="vbcable_telegram_1.wav"):
        return tg.match(Path(name), NOW, self.db)

    def test_only_incoming_requests_count(self):
        self.assertEqual(tg.ring_from_update(update(), ME)["telegram_user_id"], CALLER)
        self.assertIsNone(tg.ring_from_update(update(admin=ME, participant=CALLER), ME))  # we are calling them
        self.assertIsNone(tg.ring_from_update(update(admin=ME, participant=CALLER, kind="waiting"), ME))
        self.assertIsNone(tg.ring_from_update(update(kind="waiting"), ME))

    def test_single_ring_matches_once(self):
        self.ring("a", 4)
        found = self.match()
        self.assertEqual((found["username"], found["phone"], found["direction"]), ("tester", "", "incoming"))
        self.assertTrue(0.6 <= found["confidence"] <= 0.9)
        self.assertEqual(self.match()["call_id"], "a")                  # same recording, same answer
        self.assertIsNone(self.match("vbcable_telegram_2.wav"))          # one ring, one recording

    def test_ambiguous_or_out_of_window_is_not_assigned(self):
        self.ring("a", 4)
        self.ring("b", 8)
        self.assertIsNone(self.match())
        self.db = self.db.with_name("old.db")
        self.ring("c", tg.WINDOW_SECONDS + 5)
        self.assertIsNone(self.match())

    def test_ring_a_minute_before_the_audio_still_matches(self):
        self.ring("slow", 60)
        self.assertEqual(self.match()["call_id"], "slow")

    def test_phone_evidence_decides(self):
        self.ring("a", 4, "998901111111")
        self.ring("b", 8, "998902222222")
        self.assertEqual(self.match("vbcable_998902222222_x.wav")["call_id"], "b")
        self.assertIsNone(self.match("vbcable_998903333333_x.wav"))

    def test_sip_recordings_and_selftest(self):
        self.ring("a", 1)
        self.assertIsNone(self.match("microsip_call.mp3"))
        self.assertEqual(tg.selftest(), 0)

    def test_session_must_live_outside_the_project(self):
        os.environ["TELEGRAM_SESSION_PATH"] = str(tg.ROOT / "tg")
        self.addCleanup(os.environ.pop, "TELEGRAM_SESSION_PATH")
        with self.assertRaises(RuntimeError):
            tg.session_path()


if __name__ == "__main__":
    unittest.main()
