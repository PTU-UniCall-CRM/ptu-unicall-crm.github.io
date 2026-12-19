"""remote_ai_client.py against a fake server: no network. Needs ffmpeg, as the client does."""
import io
import json
import os
import unittest
import wave
from unittest import mock

import httpx

import remote_ai_client as client


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def server(request):
            self.seen.append(request)
            if request.headers["X-API-Token"] != "t":
                return httpx.Response(401)
            return httpx.Response(200, json={"text": "salom"} if request.url.path == "/transcribe" else {"reply": '{"a": 1}'})

        for patch in (mock.patch.object(client, "_client", httpx.Client(transport=httpx.MockTransport(server))),
                      mock.patch.dict(os.environ, REMOTE_AI_URL="http://rtx:8000/", REMOTE_AI_TOKEN="t")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_chat_text_and_json(self):
        self.assertEqual(client.chat("hi", "KB", max_tokens=5), '{"a": 1}')
        self.assertEqual(json.loads(self.seen[0].content), {"message": "hi", "knowledge_base": "KB", "force_json": False, "json_schema": None, "max_tokens": 5})
        self.assertEqual(client.chat("hi", force_json=True), {"a": 1})
        self.assertEqual(client.chat("hi", json_schema={"type": "object", "x": 1}), {"a": 1})
        self.assertEqual(json.loads(self.seen[2].content)["json_schema"]["x"], 1)

    def test_stereo_is_uploaded_as_16k_mono_wav(self):
        source = io.BytesIO()
        with wave.open(source, "wb") as out:
            out.setnchannels(2), out.setsampwidth(2), out.setframerate(8000), out.writeframes(bytes(32000))
        self.assertEqual(client.transcribe(source.getvalue(), "live")["text"], "salom")
        self.assertEqual(self.seen[0].url.params["mode"], "live")
        body = self.seen[0].content
        with wave.open(io.BytesIO(body[body.index(b"RIFF"):])) as sent:
            self.assertEqual((sent.getnchannels(), sent.getframerate(), sent.getnframes()), (1, 16000, 16000))

    def test_wrong_token_and_missing_settings(self):
        with mock.patch.dict(os.environ, REMOTE_AI_TOKEN="bad"), self.assertRaises(httpx.HTTPStatusError):
            client.chat("hi")
        with mock.patch.dict(os.environ, REMOTE_AI_URL=""), self.assertRaises(RuntimeError):
            client.chat("hi")


if __name__ == "__main__":
    unittest.main()
