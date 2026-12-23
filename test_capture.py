"""Capture, hooks and shift lock: temporary folders only, no audio device."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

import httpx

import test_local_server  # noqa: F401  sets the temporary folders first, whatever order the tests load in

_TMP = Path(tempfile.mkdtemp(prefix="ptu_capture_test_"))
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ.setdefault(_name, str(_TMP / _name.lower()))
os.environ.setdefault("LEDGER_DB", str(_TMP / "ledger.db"))
os.environ.setdefault("LOCAL_SRM_DB", str(_TMP / "srm.db"))

import microsip_bridge as bridge  # noqa: E402
import recording_agent as agent  # noqa: E402

ACTIVE_CALL = bridge.active_call

RATE = 8000
LOUD = array("h", [3000, -3000] * RATE).tobytes()  # 1 s of stereo at 8 kHz
QUIET = bytes(len(LOUD))


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=_TMP))

    def test_partial_file_is_playable_then_finalized(self):
        capture = bridge.Capture(self.folder, RATE, 2, 12)
        for _ in range(4):
            capture.feed(LOUD)
        with wave.open(str(capture.part), "rb") as handle:  # what a crash would leave behind
            self.assertEqual((handle.getnframes(), handle.getnchannels()), (4 * RATE, 2))
        for _ in range(int(capture.SILENCE_SECONDS) + 1):
            capture.feed(QUIET)
        self.assertEqual([p.suffix for p in self.folder.iterdir()], [".wav"])

    def test_microphone_is_mixed_in_but_never_starts_a_recording(self):
        capture = bridge.Capture(self.folder, RATE, 2, 12)
        quiet, voice = array("h", [0] * 8).tobytes(), array("h", [30000] * 8).tobytes()
        capture.feed(quiet, mic=voice)
        self.assertIsNone(capture.out)
        self.assertEqual(array("h", bridge.mix(voice, voice))[0], 32767)
        self.assertEqual(bridge.mix(quiet, voice), voice)

    def test_operator_speech_keeps_the_call_open_while_the_caller_is_silent(self):
        capture = bridge.Capture(self.folder, RATE, 2, 12)
        capture.feed(LOUD)
        for _ in range(int(capture.SILENCE_SECONDS) + 2):
            capture.feed(QUIET, mic=LOUD)
        self.assertIsNotNone(capture.out)
        for _ in range(int(capture.SILENCE_SECONDS) + 1):
            capture.feed(QUIET, mic=QUIET)
        self.assertIsNone(capture.out)

    def test_chime_is_discarded(self):
        capture = bridge.Capture(self.folder, RATE, 2, 12)
        capture.feed(LOUD)
        capture.close()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_crash_leftover_is_recovered(self):
        capture = bridge.Capture(self.folder, RATE, 2, 12)
        capture.feed(LOUD)
        capture.file.close()  # process died: no close(), no rename
        self.assertEqual(bridge.recover_partials(self.folder), 1)
        self.assertEqual(len(list(self.folder.glob("*.wav"))), 1)


class CableRuleTests(unittest.TestCase):
    def test_stale_call_start_does_not_mute_the_cable(self):
        bridge.active_call = lambda: (0.0, "")
        self.addCleanup(setattr, bridge, "active_call", ACTIVE_CALL)
        listed = []
        bridge.subprocess.run, original = lambda *a, **k: type("R", (), {"stdout": listed[-1]})(), bridge.subprocess.run
        self.addCleanup(setattr, bridge.subprocess, "run", original)
        for output, expected in (("INFO: No tasks are running", False), ("microsip.exe  123", True)):
            listed.append(output)
            bridge._microsip[0] = 0.0
            self.assertEqual(bridge.sip_call_active(), expected)

    def test_very_long_call_is_split(self):
        folder = Path(tempfile.mkdtemp(dir=_TMP))
        capture = bridge.Capture(folder, RATE, 2, 12)
        capture.MAX_SECONDS = 4
        for _ in range(8):
            capture.feed(LOUD)
        capture.close()
        self.assertEqual(len(list(folder.glob("*.wav"))), 2)


class HookAndLockTests(unittest.TestCase):
    def test_missing_microphone_does_not_stop_recording(self):
        devices = mock.Mock(query_devices=lambda: [{"max_input_channels": 2, "name": "CABLE Output"}])
        with bridge.open_mic(devices, "Microphone Array", 16000, 2) as mic:
            self.assertIsNone(mic)
        devices.RawInputStream.assert_not_called()

    def test_microphone_that_cannot_start_does_not_stop_recording(self):
        stream = mock.Mock(start=mock.Mock(side_effect=OSError("busy")))
        devices = mock.Mock(query_devices=lambda: [{"max_input_channels": 1, "name": "Mic"}], RawInputStream=mock.Mock(return_value=stream))
        with bridge.open_mic(devices, "Mic", 16000, 1) as mic:
            self.assertIsNone(mic)
        stream.close.assert_called_once()

    def test_a_scan_does_not_look_like_a_running_shift(self):
        with agent.single_instance("work.lock"):
            with agent.single_instance():
                pass

    def test_broken_server_keeps_the_call_in_incoming(self):
        response = mock.Mock(status_code=401)
        self.assertTrue(agent.is_infrastructure(httpx.HTTPStatusError("x", request=mock.Mock(), response=response)))
        with mock.patch.object(agent.shutil, "which", return_value=None):
            self.assertTrue(agent.is_infrastructure(FileNotFoundError("ffmpeg")))
        self.assertFalse(agent.is_infrastructure(ValueError("bad audio")))

    def test_hooks_log_digits_only(self):
        root = Path(tempfile.mkdtemp(dir=_TMP))
        shutil.copytree(Path(__file__).parent / "hooks", root / "hooks")
        for name in ("call_start.pyw", "call_end.pyw"):
            subprocess.run([sys.executable, str(root / "hooks" / name), "+998 90 123-45-67 & calc"], check=True)
        rows = [line.split("\t")[1:] for line in (root / "call_events.log").read_text().splitlines()]
        self.assertEqual(rows, [["start", "998901234567"], ["end", "998901234567"]])

    def test_second_watcher_is_refused(self):
        with agent.single_instance():
            with self.assertRaises(RuntimeError):
                with agent.single_instance():
                    pass

    def test_failed_recording_keeps_its_name(self):
        path = agent.INCOMING / "998901234567.wav"
        path.write_bytes(b"y")
        agent.quarantine_file(path, ValueError("x"))
        self.assertTrue((agent.FAILED / path.name).exists())  # a date added here would be read as the call time
        (agent.FAILED / path.name).unlink()

    def test_call_waits_while_the_rtx_pc_is_off(self):
        path, ledger = agent.INCOMING / "wait.wav", agent.Ledger(_TMP / "wait.db")
        path.write_bytes(b"z")
        try:
            with mock.patch.object(agent, "local_analyse", side_effect=httpx.ConnectError("off")), mock.patch.object(agent, "FILE_RETRY_COOLDOWN_SECONDS", 0):
                for _ in range(agent.MAX_ATTEMPTS_PER_FILE + 2):
                    self.assertFalse(agent.process_file(path, None, "", ledger))
        finally:
            ledger.close()
            path.unlink()

    def test_failed_recording_returns_to_the_queue(self):
        (agent.FAILED / "again.wav").write_bytes(b"x")
        ledger = agent.Ledger(_TMP / "retry.db")
        try:
            self.assertEqual(agent.retry_failed(ledger), 1)
        finally:
            ledger.close()
        self.assertTrue((agent.INCOMING / "again.wav").exists())
        (agent.INCOMING / "again.wav").unlink()


if __name__ == "__main__":
    unittest.main()
