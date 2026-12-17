"""MicroSIP & VB-Cable companion: analyses call recordings into local_srm.db (never a cloud database)."""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import threading
import time
import urllib.request
import wave
from array import array
from datetime import datetime
from pathlib import Path

os.environ["LOCAL_SRM"] = "true"

import recording_agent as agent  # noqa: E402

EVENT_LOG = Path(__file__).resolve().parent / "call_events.log"
CHUNK_SECONDS = 6
MAX_CALL_SECONDS = 2 * 3600


def events() -> list[tuple[float, str, str]]:
    if not EVENT_LOG.exists():
        return []
    rows = []
    for line in EVENT_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]:
        parts = line.split("\t")
        if len(parts) == 3 and parts[1] in ("start", "end"):
            rows.append((agent.to_float(parts[0], 0.0), parts[1], agent.normalize_phone(parts[2])))
    return rows


def caller_id(path: Path, recorded_at: datetime) -> str:
    named = agent.filename_phone(path)
    if named:
        return named
    moment = recorded_at.timestamp()
    log_rows = events()
    for started, kind, number in reversed(log_rows):
        if kind != "start" or len(number) < 11 or started - 120 > moment:
            continue
        ended = next((t for t, k, n in log_rows if k == "end" and n == number and t >= started), started + MAX_CALL_SECONDS)
        return number if moment <= ended + 180 else ""
    return ""


def active_call() -> tuple[float, str] | None:
    rows = events()
    if rows and rows[-1][1] == "start" and time.time() - rows[-1][0] < MAX_CALL_SECONDS:
        return rows[-1][0], rows[-1][2]
    return None


def rms(raw: bytes) -> float:
    samples = array("h", raw)
    return (sum(x * x for x in samples) / len(samples)) ** 0.5 if samples else 0.0


def normalize_gain(raw: bytes, target: int = 23000, max_gain: float = 20.0) -> bytes:
    """Peak-normalise quiet Telegram / softphone audio. Loud audio is never touched."""
    samples = array("h", raw)
    peak = max(map(abs, samples), default=0)
    gain = min(max_gain, target / peak) if peak else 1.0
    if gain <= 1.0:
        return raw
    return array("h", (int(x * gain) for x in samples)).tobytes()


def wav_bytes(pcm: bytes, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def send_live_chunk(pcm: bytes, rate: int, phone: str) -> None:
    """Best effort: coaching must never interrupt the recording."""
    token = os.getenv("LOCAL_API_TOKEN", "").strip()
    if not token:
        return
    body = json.dumps({"audio": base64.b64encode(wav_bytes(normalize_gain(pcm), rate)).decode(), "phone": phone}).encode()
    request = urllib.request.Request("http://127.0.0.1:8000/api/live-whisper", data=body,
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=20).close()
    except OSError as exc:
        agent.log.warning("Live whisper unavailable: %s", exc)


def find_device(sounddevice, wanted: str) -> int:
    """Windows lists one cable under several host APIs: take the first input (MME, which resamples to 16 kHz)."""
    if wanted.isdigit():
        return int(wanted)
    for index, info in enumerate(sounddevice.query_devices()):
        if info["max_input_channels"] > 0 and wanted.lower() in info["name"].lower():
            return index
    raise ValueError(f"No input device matching '{wanted}'. Run: microsip_bridge.py devices")


def record_vbcable(device: str) -> None:
    """Record CABLE Output automatically whenever call audio starts (Telegram, Phone Link, or MicroSIP)."""
    import sounddevice

    agent.log.info("VB-Cable voice-activated capture enabled on: %s", device)
    rate = 16000
    chunk = 8000          # 0.5 second per read
    threshold = agent.to_float(os.getenv("VBCABLE_THRESHOLD"), 12.0)  # an idle cable is digital silence
    silence_limit = 5.0   # finalize WAV after 5s of silence
    min_seconds = 3.0     # ignore brief notification chimes
    live_frames = CHUNK_SECONDS * rate // chunk

    while True:
        try:
            with sounddevice.RawInputStream(samplerate=rate, channels=1, dtype="int16", device=find_device(sounddevice, device)) as stream:
                frames: list[bytes] = []
                recording = False
                last_sound = 0.0
                while True:
                    raw = bytes(stream.read(chunk)[0])
                    now = time.time()
                    if rms(raw) > threshold:
                        if not recording:
                            recording = True
                            frames = []
                            agent.log.info("VB-Cable audio detected: recording call...")
                        last_sound = now
                    if not recording:
                        continue
                    frames.append(raw)
                    call = active_call()
                    phone = call[1] if call else ""
                    if len(frames) % live_frames == 0 and now - last_sound < silence_limit:
                        threading.Thread(target=send_live_chunk, args=(b"".join(frames[-live_frames:]), rate, phone), daemon=True).start()
                    if now - last_sound < silence_limit:
                        continue
                    recording = False
                    duration = len(frames) * chunk / rate
                    if duration >= min_seconds:
                        name = f"vbcable_{phone or 'telegram'}_{datetime.now():%Y%m%d_%H%M%S}"
                        part = agent.INCOMING / f"{name}.part"
                        part.write_bytes(wav_bytes(normalize_gain(b"".join(frames)), rate))
                        os.replace(part, agent.INCOMING / f"{name}.wav")
                        agent.log.info("VB-Cable saved %s.wav (%.1fs) -> queued for AI analysis", name, duration)
                    frames = []
        except Exception as exc:  # noqa: BLE001
            agent.log.error("VB-Cable capture error: %s", exc)
            time.sleep(10)


def main() -> int:
    if sys.argv[1:] == ["devices"]:
        import sounddevice
        print(sounddevice.query_devices())
        return 0
    agent.CALLER_ID = caller_id
    device = os.getenv("VBCABLE_DEVICE", "").strip()
    if device:
        threading.Thread(target=record_vbcable, args=(device,), daemon=True).start()
    agent.watch_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
