"""MicroSIP & VB-Cable companion. MicroSIP records its own SIP calls; VB-Cable covers Telegram / Phone Link calls."""
from __future__ import annotations

import base64
import io
import json
import contextlib
import os
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from array import array
from datetime import datetime
from pathlib import Path

import recording_agent as agent
import telegram_caller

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
    if path.name.startswith("vbcable_"):
        return ""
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


def wav_bytes(pcm: bytes, rate: int, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def send_live_chunk(pcm: bytes, rate: int, phone: str, channels: int = 1) -> None:
    """Best effort: coaching must never interrupt the recording."""
    token = os.getenv("LOCAL_API_TOKEN", "").strip()
    if not token:
        return
    body = json.dumps({"audio": base64.b64encode(wav_bytes(normalize_gain(pcm), rate, channels)).decode(), "phone": phone}).encode()
    request = urllib.request.Request("http://127.0.0.1:8000/api/live-whisper", data=body,
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=20).close()
    except OSError as exc:
        agent.log.warning("Live whisper unavailable: %s", exc)


def find_device(sounddevice, wanted: str) -> int:
    """Windows lists one cable under several host APIs: take the first input (MME, which resamples)."""
    if wanted.isdigit():
        agent.log.warning("VBCABLE_DEVICE=%s is an index that changes between reboots; use the device name.", wanted)
        return int(wanted)
    for index, info in enumerate(sounddevice.query_devices()):
        if info["max_input_channels"] > 0 and wanted.lower() in info["name"].lower():
            return index
    raise ValueError(f"No input device matching '{wanted}'. Run: microsip_bridge.py devices")


def mix(a: bytes, b: bytes) -> bytes:
    """Add two equally long int16 streams, clipping at full scale."""
    return array("h", (max(-32768, min(32767, x + y)) for x, y in zip(array("h", a), array("h", b)))).tobytes()


class Capture:
    """One voice-activated WAV at a time, written to disk as it arrives: a crash keeps what was heard."""

    SILENCE_SECONDS = 10.0  # finalize after this much silence: ringing and pauses stay in one call
    MAX_SECONDS = 3600      # 16 kHz stereo is about 230 MB an hour; the bucket accepts 250 MB per file
    MIN_SECONDS = 3.0       # ignore notification chimes

    def __init__(self, folder: Path, rate: int, channels: int, threshold: float, mic_threshold: float = 500.0):
        self.folder, self.rate, self.channels, self.threshold = folder, rate, channels, threshold
        self.mic_threshold = mic_threshold  # a room microphone is never digital silence, unlike the cable
        self.out = self.file = self.part = None
        self.frames = 0
        self.silent = 0.0

    def feed(self, raw: bytes, phone: str = "", mic: bytes = b"") -> None:
        """raw (the cable) starts a recording; the microphone is mixed in and keeps an open one going."""
        seconds = len(raw) / (2 * self.channels * self.rate)
        loud = rms(raw) > self.threshold
        if self.out is None:
            if not loud:
                return
            self.part = self.folder / f"vbcable_{phone or 'telegram'}_{datetime.now():%Y%m%d_%H%M%S}.wav.part"
            if self.part.with_suffix("").exists():
                self.part = self.part.with_name(self.part.name.replace(".wav.part", f"_{time.time_ns() % 1000}.wav.part"))
            self.file = self.part.open("wb")
            self.out = wave.open(self.file, "wb")
            self.out.setnchannels(self.channels)
            self.out.setsampwidth(2)
            self.out.setframerate(self.rate)
            self.frames, self.silent = 0, 0.0
            agent.log.info("VB-Cable audio detected: recording call...")
        self.out.writeframes(mix(raw, mic) if mic else raw)  # also rewrites the header, so the partial file is always playable
        self.file.flush()
        self.frames += len(raw) // (2 * self.channels)
        talking = loud or (bool(mic) and rms(mic) > self.mic_threshold)  # the operator may talk while the caller listens
        self.silent = 0.0 if talking else self.silent + seconds
        if self.silent >= self.SILENCE_SECONDS or self.frames >= self.MAX_SECONDS * self.rate:
            self.close()

    def close(self) -> None:
        if self.out is None:
            return
        self.out.close()
        self.file.close()
        self.out = None
        duration = self.frames / self.rate
        if duration < self.MIN_SECONDS + self.silent:
            self.part.unlink()
            return
        os.replace(self.part, self.part.with_suffix(""))
        agent.log.info("VB-Cable saved %s (%.1fs)", self.part.stem, duration)


def recover_partials(folder: Path) -> int:
    """Recordings interrupted by a crash or power loss are finalized on the next start."""
    found = 0
    for part in folder.glob("vbcable_*.wav.part"):
        if part.stat().st_size > 44:
            os.replace(part, part.with_suffix(""))
            found += 1
        else:
            part.unlink()
    return found


def capture_rate(sounddevice, index: int, channels: int, native: float) -> int:
    """16 kHz when the host API can resample (MME), otherwise the device's own rate."""
    try:
        sounddevice.check_input_settings(device=index, channels=channels, dtype="int16", samplerate=16000)
        return 16000
    except Exception:  # noqa: BLE001 - WASAPI and WDM-KS refuse other rates
        return int(native)


_microsip = [0.0, True]  # checked at, running


def sip_call_active() -> bool:
    """A missed hang-up hook must not mute cable recording for hours: MicroSIP also has to be running."""
    if not active_call():
        return False
    if time.time() - _microsip[0] > 10:
        try:
            listed = subprocess.run(["tasklist", "/FI", "IMAGENAME eq microsip.exe", "/NH"], capture_output=True, text=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15).stdout
            _microsip[:] = [time.time(), "microsip.exe" in listed.lower()]
        except (OSError, subprocess.SubprocessError):
            _microsip[:] = [time.time(), True]
    return _microsip[1]


def open_mic(sounddevice, name: str, rate: int, channels: int):
    """A missing microphone must not stop the recording: the caller's side is still captured."""
    if name:
        try:
            stream = sounddevice.RawInputStream(samplerate=rate, channels=channels, dtype="int16", device=find_device(sounddevice, name))
            try:
                stream.start()  # a mic that opens but cannot start must not take the cable down with it
            except Exception:
                stream.close()
                raise
            return stream
        except Exception as exc:  # noqa: BLE001 - unplugged, renamed or refused by the driver
            agent.log.error("Microphone '%s' unavailable, only the caller is recorded: %s", name, exc)
    return contextlib.nullcontext()


def record_vbcable(device: str, stop: threading.Event) -> None:
    """Record the cable whenever call audio starts, except during a SIP call (MicroSIP records those itself)."""
    import sounddevice

    agent.log.info("VB-Cable voice-activated capture enabled on: %s", device)
    threshold = agent.to_float(os.getenv("VBCABLE_THRESHOLD"), 12.0)  # an idle cable is digital silence
    while not stop.is_set():
        capture = None
        try:
            index = find_device(sounddevice, device)
            info = sounddevice.query_devices(index)
            channels = min(2, int(info["max_input_channels"]))
            rate = capture_rate(sounddevice, index, channels, info["default_samplerate"])
            chunk = rate // 2
            capture = Capture(agent.INCOMING, rate, channels, threshold, agent.to_float(os.getenv("MIC_THRESHOLD"), 500.0))
            live: list[bytes] = []
            skipping = False
            mic_context = open_mic(sounddevice, os.getenv("MIC_DEVICE", "").strip(), rate, channels)
            with sounddevice.RawInputStream(samplerate=rate, channels=channels, dtype="int16", device=index) as stream, mic_context as mic_stream:
                while not stop.is_set():
                    raw = bytes(stream.read(chunk)[0])
                    mic = bytes(mic_stream.read(chunk)[0]) if mic_stream else b""
                    if sip_call_active():
                        if not skipping:
                            agent.log.info("SIP call in progress: MicroSIP records it, the cable is ignored.")
                        skipping = True
                        capture.close()
                        continue
                    skipping = False
                    capture.feed(raw, mic=mic)
                    live = live + [raw] if capture.out else []
                    if len(live) * chunk >= CHUNK_SECONDS * rate:
                        threading.Thread(target=send_live_chunk, args=(b"".join(live), rate, "", channels), daemon=True).start()
                        live = []
        except Exception as exc:  # noqa: BLE001
            agent.log.error("VB-Cable capture error: %s", exc)
            stop.wait(10)
        finally:
            if capture:
                capture.close()


def main() -> int:
    if sys.argv[1:] == ["devices"]:
        import sounddevice
        print(sounddevice.query_devices())
        return 0
    agent.CALLER_ID = caller_id
    agent.CALLER_TELEGRAM = telegram_caller.match
    device = os.getenv("VBCABLE_DEVICE", "").strip()
    with agent.single_instance():
        agent.STOP_FILE.unlink(missing_ok=True)
        recovered = recover_partials(agent.INCOMING)
        if recovered:
            agent.log.warning("Recovered %s interrupted recording(s).", recovered)
        listener = None
        if "--telegram" in sys.argv and os.getenv("TELEGRAM_API_ID", "").strip():  # start_watcher.bat; shift.py starts its own
            listener = subprocess.Popen([sys.executable, str(Path(__file__).with_name("telegram_caller.py")), "listen"])
        stop = threading.Event()
        thread = threading.Thread(target=record_vbcable, args=(device, stop), daemon=True) if device else None
        if thread:
            thread.start()
        try:
            agent.watch_forever()
        finally:
            stop.set()
            if thread:
                thread.join(15)  # lets the open WAV close cleanly
            if listener:
                agent.STOP_FILE.write_text("stop", encoding="utf-8")
                try:
                    listener.wait(15)
                except subprocess.TimeoutExpired:
                    listener.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
