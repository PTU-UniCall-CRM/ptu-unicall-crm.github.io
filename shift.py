"""Start / stop / check the call-centre shift: python shift.py start|stop|status"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import psutil

import recording_agent as agent

ROOT = Path(__file__).resolve().parent
STATE = agent.LOG_DIR / "shift.json"


def running() -> bool:
    try:
        with agent.single_instance():
            return False
    except RuntimeError:
        return True


def spawn(script: str, *args: str) -> int:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable), str(ROOT / script), *args], cwd=ROOT,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=flags).pid


def heartbeat_age() -> float:
    try:
        return time.time() - agent.HEARTBEAT.stat().st_mtime
    except OSError:
        return float("inf")


def start(timeout: float = 30) -> int:
    if running():
        print("The shift is already running.")
        return 0
    ledger = agent.Ledger(agent.LEDGER_DB)
    try:
        print(f"Returned {agent.retry_failed(ledger)} failed recording(s) to the queue.")
    finally:
        ledger.close()
    if not shutil.which("ffmpeg"):
        print("WARNING: ffmpeg is not on PATH. Calls are recorded but wait in Incoming until it is installed.")
    began = time.time()
    agent.STOP_FILE.unlink(missing_ok=True)
    state = {"bridge": spawn("microsip_bridge.py")}
    if os.getenv("LOCAL_API_TOKEN", "").strip():
        pid = spawn("local_server.py")
        state["server"] = {"pid": pid, "created": psutil.Process(pid).create_time()}
    if os.getenv("TELEGRAM_API_ID", "").strip():
        state["telegram"] = spawn("telegram_caller.py", "listen")  # exits on the stop file; logs if not signed in
    STATE.write_text(json.dumps(state), encoding="utf-8")
    while time.time() - began < timeout:
        if running() and heartbeat_age() < time.time() - began:
            agent.log.info("Shift started: %s", state)
            print("Shift started. Recording is ON.")
            return 0
        time.sleep(1)
    print(f"Startup FAILED. See {agent.LOG_DIR / 'recording_agent.jsonl'}")
    stop()
    return 1


def stop(timeout: float = 600) -> int:
    agent.STOP_FILE.write_text("stop", encoding="utf-8")
    began = time.time()
    while running() and time.time() - began < timeout:
        time.sleep(1)  # an analysis in progress is allowed to finish
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    server = state.get("server")
    if isinstance(server, dict):
        try:
            process = psutil.Process(server["pid"])
            if process.create_time() == server["created"] and str(ROOT / "local_server.py") in process.cmdline():
                process.terminate()
        except psutil.NoSuchProcess:
            pass
    STATE.unlink(missing_ok=True)
    if running():
        print("The watcher is still busy; it will stop when the current file is done.")
        return 1
    print("Shift stopped. Recording is OFF.")
    return 0


def outbox_counts() -> str:
    """Upload pipeline at a glance: states, retries and waiting files."""
    conn = sqlite3.connect(str(agent.LEDGER_DB))
    try:
        rows = conn.execute("select upload_status, count(*), sum(upload_attempts) from outbox group by 1").fetchall()
    except sqlite3.OperationalError:  # no outbox yet (local mode)
        rows = []
    finally:
        conn.close()
    waiting = sum(1 for p in agent.INCOMING.iterdir() if p.suffix.lower() in agent.SUPPORTED)
    failed = sum(1 for p in agent.FAILED.iterdir() if p.suffix.lower() in agent.SUPPORTED)
    states = ", ".join(f"{state}: {count} ({retries or 0} retries)" for state, count, retries in rows)
    return f"Waiting in Incoming: {waiting}. Failed: {failed}. Uploads: {states or 'none'}."


def status() -> int:
    print(outbox_counts())
    if not running():
        print("Stopped.")
        return 1
    print(f"Running. Last heartbeat {heartbeat_age():.0f}s ago.")
    return 0


if __name__ == "__main__":
    commands = {"start": start, "stop": stop, "status": status}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    sys.exit(commands[sys.argv[1]]())
