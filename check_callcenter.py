"""One-click health check of a call-center PC (run by setup_callcenter.cmd). Exit code = number of failed checks."""
import io
import shutil
import sys
import wave

import httpx

import recording_agent as agent  # loads .env
import remote_ai_client

failed = 0


def check(name: str, test, hint: str) -> None:
    global failed
    try:
        ok = bool(test())
    except Exception as exc:  # any failure is a failed check, with its reason
        ok, hint = False, f"{hint} ({type(exc).__name__})"
    failed += not ok
    print(f"[OK]   {name}" if ok else f"[FAIL] {name}: {hint}")


def rtx() -> bool:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(bytes(32000))
    return "text" in remote_ai_client.transcribe(buf.getvalue())


def cloud() -> bool:
    key = agent.SUPABASE_SERVICE_ROLE_KEY
    return not agent.LOCAL_SRM and httpx.get(f"{agent.SUPABASE_URL.rstrip('/')}/rest/v1/applicants?select=id&limit=1",
                                             headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=15).is_success


def cable() -> bool:
    import sounddevice
    return any("CABLE OUTPUT" in d["name"].upper() for d in sounddevice.query_devices())


check("ffmpeg", lambda: shutil.which("ffmpeg"), "run: winget install Gyan.FFmpeg")
check("RTX PC speech recognition", rtx, "RTX PC off, or REMOTE_AI_URL / REMOTE_AI_TOKEN wrong in .env")
check("Cloud UniCall", cloud, "in .env set LOCAL_SRM=false, SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY")
check("VB-CABLE", cable, "install from https://vb-audio.com/Cable/ (run as administrator), then restart")
sys.exit(failed)
