"""Client for the RTX 5070 PC (rtx_server/remote_ai_server.py): Whisper speech to text and the local LLM.

No cloud AI is used here: audio and text go only to REMOTE_AI_URL on the private Tailscale network.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import wave
from typing import Any

import httpx

_client = httpx.Client(timeout=httpx.Timeout(300, connect=5))  # an hour-long call takes minutes; a switched-off PC fails fast


def _post(path: str, **kwargs: Any) -> dict[str, Any]:
    url, token = os.getenv("REMOTE_AI_URL", "").strip().rstrip("/"), os.getenv("REMOTE_AI_TOKEN", "").strip()
    if not url or not token:
        raise RuntimeError("Set REMOTE_AI_URL and REMOTE_AI_TOKEN in .env (the RTX 5070 PC).")
    response = _client.post(url + path, headers={"X-API-Token": token}, **kwargs)
    response.raise_for_status()
    return response.json()


def mono_wav(audio: str | bytes) -> bytes:
    """Any recording (path or bytes) as a 16 kHz mono WAV, quiet speech made louder. The 0.1.0 server ruins stereo files."""
    from_file = isinstance(audio, str)
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", audio if from_file else "pipe:0", "-vn", "-af", "dynaudnorm", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
        input=None if from_file else audio, stdin=subprocess.DEVNULL if from_file else None, capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=600, check=False)
    if done.returncode:
        raise ValueError(f"ffmpeg could not read the audio: {done.stderr.decode(errors='replace')[:200]}")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:  # ffmpeg cannot write a correct WAV header to a pipe
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(done.stdout)
    return out.getvalue()


def transcribe(audio: str | bytes, mode: str = "audit") -> dict[str, Any]:
    """mode "live" (fast) or "audit" (accurate). Returns {"text"}; server 2.0 adds "language" and "segments" [{"start", "end", "text"}]."""
    return _post("/transcribe", params={"mode": mode}, files={"file": ("call.wav", mono_wav(audio), "audio/wav")},
                 **({"timeout": 20} if mode == "live" else {}))  # a late hint is useless


def chat(message: str, knowledge_base: str = "", force_json: bool = False, json_schema: dict[str, Any] | None = None,
         max_tokens: int | None = None) -> Any:
    """Text reply, or the parsed object with force_json or a json_schema."""
    if force_json and not json_schema:
        json_schema = {"type": "object"}  # stricter than Ollama's plain JSON mode, which can break strings
    reply = _post("/chat", json={"message": message, "knowledge_base": knowledge_base, "force_json": bool(json_schema),
                                 "json_schema": json_schema, "max_tokens": max_tokens})["reply"]
    return json.loads(reply) if json_schema else reply
