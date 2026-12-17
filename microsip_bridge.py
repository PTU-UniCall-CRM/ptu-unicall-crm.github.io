"""MicroSIP companion: analyses call recordings into local_srm.db (never a cloud database).

    python microsip_bridge.py            # watch INCOMING_DIR (the MicroSIP recording folder)
    python microsip_bridge.py devices    # list audio devices for VBCABLE_DEVICE

This runs the recording_agent.py watcher, so do not run both at once.
MicroSIP's cmdCallStart / cmdCallEnd hooks (hooks/*.pyw) log the caller number to call_events.log.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

os.environ["LOCAL_SRM"] = "true"  # before the import: this companion never syncs to the cloud

import recording_agent as agent  # noqa: E402

EVENT_LOG = Path(__file__).resolve().parent / "call_events.log"
TIMESTAMP = re.compile(r"20\d{2}[-_.]?\d{2}[-_.]?\d{2}[-_ T.]?\d{2}[-_.:]?\d{2}[-_.:]?\d{2}")
MAX_CALL_SECONDS = 2 * 3600


def events() -> list[tuple[float, str, str]]:
    """(epoch, 'start' | 'end', digits) for every hook call, oldest first."""
    if not EVENT_LOG.exists():
        return []
    rows = []
    for line in EVENT_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]:
        parts = line.split("\t")
        if len(parts) == 3 and parts[1] in ("start", "end"):
            rows.append((agent.to_float(parts[0], 0.0), parts[1], agent.normalize_phone(parts[2])))
    return rows


def caller_id(path: Path, recorded_at: datetime) -> str:
    """Number from the file name, else from the hook log around the recording time."""
    for run in re.findall(r"\d{9,15}", TIMESTAMP.sub(" ", path.stem)):
        number = agent.normalize_phone(run)
        if len(number) >= 11:
            return number
    moment = recorded_at.timestamp()  # start time from the file name, or end time from the file date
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


def record_vbcable(device: str) -> None:
    """Record the cable while a call is active; the watcher then analyses the WAV."""
    import sounddevice  # optional: only needed for live capture

    while True:
        call = active_call()
        if not call:
            time.sleep(1)
            continue
        name = f"vbcable_{call[1] or 'unknown'}_{datetime.now():%Y%m%d_%H%M%S}"
        part = agent.INCOMING / f"{name}.part"
        try:
            with wave.open(str(part), "wb") as out, sounddevice.RawInputStream(samplerate=16000, channels=1, dtype="int16", device=device) as stream:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(16000)
                while active_call() == call:
                    out.writeframes(bytes(stream.read(16000)[0]))
            os.replace(part, agent.INCOMING / f"{name}.wav")
        except Exception as exc:  # noqa: BLE001 - a missing device must not stop the file watcher
            agent.log.error("VB-Cable capture failed: %s", exc)
            time.sleep(30)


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
