"""rtx_server/remote_ai_server.py with fake models: no GPU, no network. Skipped where numpy/scipy/faster-whisper are not installed."""
import importlib.util
import io
import os
import unittest
import wave
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

READY = all(importlib.util.find_spec(name) for name in ("numpy", "scipy", "requests", "fastapi", "faster_whisper", "multipart"))


class FakeModel:
    def __init__(self, path, **_):
        self.says, self.english, self.heard = "", 0.0, []

    def detect_language(self, audio, **_):
        return "", 0.0, [("en", self.english), ("ru", 0.9)]

    def transcribe(self, audio, language, **_):
        self.heard.append(audio)
        return [SimpleNamespace(start=0.0, end=1.0, text=self.says)], None


def wav(channels):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(array("h", [16384] * 4800 * channels).tobytes())
    return out.getvalue()


@unittest.skipUnless(READY, "RTX server packages are not installed here")
class RtxServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        spec = importlib.util.spec_from_file_location("rtx", Path(__file__).parent / "rtx_server" / "remote_ai_server.py")
        cls.rtx = importlib.util.module_from_spec(spec)
        with mock.patch("faster_whisper.WhisperModel", FakeModel), mock.patch.dict(os.environ, UNICALL_API_TOKEN="t"):
            spec.loader.exec_module(cls.rtx)
        cls.client = TestClient(cls.rtx.app)

    def call(self, uz, ru, english=0.0, better="A", channels=1, token="t"):
        self.rtx.uzbek_asr.says, self.rtx.general_asr.says, self.rtx.general_asr.english = uz, ru, english
        with mock.patch.object(self.rtx, "ask_ollama", return_value='{"better": "%s"}' % better):
            return self.client.post("/transcribe", files={"file": ("a.wav", wav(channels))}, headers={"X-API-Token": token})

    def test_stereo_is_scaled_like_mono(self):
        for channels in (1, 2):
            self.call("salom", "", channels=channels)
            self.assertAlmostEqual(float(abs(self.rtx.uzbek_asr.heard[-1]).max()), 0.5, places=2)

    def test_language_choice(self):
        self.assertEqual(self.call("Salom", "Субтитры создавал DimaTorzok", better="B").json()["language"], "uz")
        self.assertEqual(self.call("Yalvoniyu vunitsitet", "Я звоню в университет", better="B").json()["text"], "Я звоню в университет")
        self.assertEqual(self.call("Salom", "Саламу", better="A").json()["language"], "uz")
        self.assertEqual(self.call("x", "Hello", english=0.99).json()["language"], "en")

    def test_wrong_token_is_refused(self):
        self.assertEqual(self.call("a", "b", token="wrong").status_code, 401)

    def test_live_gives_up_while_an_audit_holds_the_model(self):
        with self.rtx.asr_lock:
            self.assertEqual(self.call("salom", "").json()["segments"], [])
        self.assertEqual(self.call("salom", "").json()["language"], "uz")

    def test_uses_asr_lock_and_per_request_ollama_post(self):
        import threading

        self.assertIsInstance(self.rtx.asr_lock, type(threading.Lock()))
        self.assertFalse(hasattr(self.rtx, "ollama"))
        resp = mock.Mock(ok=True)
        resp.json.return_value = {"message": {"content": "ok"}}
        with mock.patch.object(self.rtx.requests, "post", return_value=resp) as post:
            self.assertEqual(self.rtx.ask_ollama({"messages": []}), "ok")
        post.assert_called_once()

    def test_a_bad_request_is_not_reported_as_a_broken_server(self):
        requests = self.rtx.requests
        for status, expected in ((400, 500), (404, 502), (500, 502)):
            with mock.patch.object(requests, "post", return_value=mock.Mock(ok=False, status_code=status, text="x")), \
                    self.assertRaises(self.rtx.HTTPException) as caught:
                self.rtx.ask_ollama({})
            self.assertEqual(caught.exception.status_code, expected)
        for error, expected in ((requests.ReadTimeout, 500), (requests.ConnectTimeout, 502), (requests.ConnectionError, 502)):
            with mock.patch.object(requests, "post", side_effect=error()), self.assertRaises(self.rtx.HTTPException) as caught:
                self.rtx.ask_ollama({})
            self.assertEqual(caught.exception.status_code, expected)


if __name__ == "__main__":
    unittest.main()
