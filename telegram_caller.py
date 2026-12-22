"""Who is calling on Telegram. Passive: it reads incoming-call updates and never accepts, rejects or acknowledges a call.

    python telegram_caller.py login      sign in once (interactive)
    python telegram_caller.py listen     run during a shift (shift.py starts it)
    python telegram_caller.py status     is the session signed in?
    python telegram_caller.py selftest   offline check of matching; touches no real data
    python telegram_caller.py logout     end the Telegram session and delete the session file
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import recording_agent as agent

ROOT = Path(__file__).resolve().parent
WINDOW_SECONDS = agent._env_int("TELEGRAM_MATCH_SECONDS", 90, 1)
LATE_SECONDS = 5  # clock granularity: a ring can be stamped just after the audio starts


def store(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or agent.LEDGER_DB), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("""create table if not exists ring_events (call_id text primary key, telegram_user_id integer,
        first_name text not null default '', last_name text not null default '', username text not null default '',
        phone text not null default '', rang_at real not null, recording text, confidence real)""")
    return conn


def ring_from_update(update, self_id: int) -> dict | None:
    """Only an incoming call: PhoneCallRequested where this account is the participant (admin_id is the caller)."""
    call = getattr(update, "phone_call", None)
    if type(call).__name__ != "PhoneCallRequested" or call.participant_id != self_id:
        return None
    date = call.date if isinstance(call.date, datetime) else datetime.fromtimestamp(call.date, timezone.utc)
    return {"call_id": str(call.id), "telegram_user_id": call.admin_id, "rang_at": date.timestamp()}


def save_ring(conn: sqlite3.Connection, ring: dict, user=None) -> None:
    conn.execute("""insert or ignore into ring_events (call_id, telegram_user_id, first_name, last_name, username, phone, rang_at)
        values (?,?,?,?,?,?,?)""", (ring["call_id"], ring["telegram_user_id"], getattr(user, "first_name", None) or "",
        getattr(user, "last_name", None) or "", getattr(user, "username", None) or "",
        agent.normalize_phone(getattr(user, "phone", None) or ""), ring["rang_at"]))
    conn.commit()


def match(path: Path, started: datetime, db_path: Path | None = None) -> dict | None:
    """One ring for one recording, or nothing. Ambiguity is left for staff to resolve."""
    if not path.name.startswith("vbcable_"):  # SIP calls are never Telegram calls
        return None
    conn = store(db_path)
    try:
        taken = conn.execute("select * from ring_events where recording = ?", (path.stem,)).fetchone()
        if taken:
            return describe(taken)
        at = started.timestamp()
        rings = conn.execute("select * from ring_events where recording is null and rang_at between ? and ?",
                             (at - WINDOW_SECONDS, at + LATE_SECONDS)).fetchall()
        phone = agent.filename_phone(path)
        if phone:
            rings = [r for r in rings if not r["phone"] or r["phone"] == phone]
            exact = [r for r in rings if r["phone"] == phone]
            rings = exact or rings
        if len(rings) != 1:
            return None
        ring = rings[0]
        confidence = 0.99 if phone and ring["phone"] == phone else round(0.9 - 0.3 * min(1, abs(at - ring["rang_at"]) / WINDOW_SECONDS), 2)
        conn.execute("update ring_events set recording = ?, confidence = ? where call_id = ?", (path.stem, confidence, ring["call_id"]))
        conn.commit()
        return describe(ring, confidence)
    finally:
        conn.close()


def describe(ring: sqlite3.Row, confidence: float | None = None) -> dict:
    keys = ("call_id", "telegram_user_id", "first_name", "last_name", "username", "phone")
    return {**{k: ring[k] for k in keys}, "direction": "incoming",
            "confidence": ring["confidence"] if confidence is None else confidence}


def session_path() -> Path:
    default = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "PTU_UniCall" / "telegram"
    path = Path(os.getenv("TELEGRAM_SESSION_PATH", "").strip() or default).resolve()
    if ROOT == path or ROOT in path.parents:
        raise RuntimeError("TELEGRAM_SESSION_PATH must be outside the project folder.")
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and os.getenv("USERNAME"):
        # owner-only access to the folder that holds the session key
        subprocess.run(["icacls", str(path.parent), "/inheritance:r", "/grant:r", f"{os.environ['USERNAME']}:(OI)(CI)F"],
                       capture_output=True, check=False)
    return path


def make_client():
    from telethon import TelegramClient

    api_id, api_hash = os.getenv("TELEGRAM_API_ID", "").strip(), os.getenv("TELEGRAM_API_HASH", "").strip()
    if not api_id.isdigit() or not api_hash:
        raise RuntimeError("Set TELEGRAM_API_ID and TELEGRAM_API_HASH in .env (https://my.telegram.org).")
    return TelegramClient(str(session_path()), int(api_id), api_hash, connection_retries=None)  # survive long Wi-Fi drops


async def publish(db, ring: dict, user) -> None:
    """Best effort cloud copy so staff can see unmatched calls from another computer."""
    if db is None:
        return
    row = {"call_id": ring["call_id"], "telegram_user_id": ring["telegram_user_id"],
           "first_name": getattr(user, "first_name", None) or "", "last_name": getattr(user, "last_name", None) or "",
           "username": getattr(user, "username", None) or "", "phone": agent.normalize_phone(getattr(user, "phone", None) or ""),
           "rang_at": datetime.fromtimestamp(ring["rang_at"], timezone.utc).isoformat()}
    try:
        await asyncio.to_thread(lambda: db.table("telegram_ring_events").upsert(row, on_conflict="call_id").execute())
    except Exception as exc:  # noqa: BLE001
        agent.log.warning("Could not publish a Telegram ring event: %s", type(exc).__name__)


async def listen() -> int:
    from telethon import events, types

    client = make_client()
    await client.connect()
    if not await client.is_user_authorized():
        agent.log.error("Telegram is not signed in. Run: python telegram_caller.py login")
        return 1
    me = await client.get_me()
    db = agent.connect_supabase()

    async def on_call(update):
        ring = ring_from_update(update, me.id)
        if not ring:
            return
        user = (getattr(update, "_entities", None) or {}).get(ring["telegram_user_id"])
        if user is None:
            try:
                user = await client.get_entity(types.PeerUser(ring["telegram_user_id"]))
            except Exception:  # noqa: BLE001 - identity is optional
                user = None
        conn = store()
        try:
            save_ring(conn, ring, user)
        finally:
            conn.close()
        agent.log.info("Incoming Telegram call noted.")  # no names or numbers in logs
        await publish(db, ring, user)

    client.add_event_handler(on_call, events.Raw(types.UpdatePhoneCall))
    agent.log.info("Telegram caller listener is running.")
    while not agent.STOP_FILE.exists() and client.is_connected():
        await asyncio.sleep(2)
    await client.disconnect()
    return 0


def selftest() -> int:
    with tempfile.TemporaryDirectory() as folder:
        database = Path(folder) / "selftest.db"
        conn = store(database)
        now = datetime.now(timezone.utc)
        save_ring(conn, {"call_id": "selftest", "telegram_user_id": 1, "rang_at": now.timestamp() - 3})
        conn.close()
        found = match(Path("vbcable_telegram_selftest.wav"), now, database)
    ok = bool(found and found["call_id"] == "selftest")
    print("Matching self-test:", "OK" if ok else "FAILED")
    return 0 if ok else 1


def main() -> int:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "selftest":
        return selftest()
    if command == "listen":
        return asyncio.run(listen())
    if command == "login":
        phone = input("Phone number of the call-centre Telegram account (+998...): ").strip().replace(" ", "")
        if len(phone) == 9 and phone.isdigit():  # local Uzbek number
            phone = "+998" + phone
        if ":" in phone:
            print("That is a bot token. A bot cannot see calls: enter the account's phone number.")
            return 1
        with make_client().start(phone=phone):  # asks for the code and the 2FA password
            pass
        print("Signed in.")
        return 0
    if command in ("status", "logout"):
        async def run() -> int:
            client = make_client()
            await client.connect()
            signed_in = await client.is_user_authorized()
            if signed_in and await client.is_bot():  # an earlier sign-in with a bot token: drop it
                await client.log_out()
                signed_in = False
            if command == "logout" and signed_in:
                await client.log_out()  # revokes the session on Telegram and removes the file
                signed_in = False
                print("Logged out.")
            else:
                print("Signed in." if signed_in else "Not signed in.")
            await client.disconnect()
            if command == "logout":
                session_path().with_suffix(".session").unlink(missing_ok=True)
                return 0
            return 0 if signed_in else 1
        return asyncio.run(run())
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
