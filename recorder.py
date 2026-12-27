"""Call recorder for an operator's own PC. MicroSIP records; this sends the recordings to UniCall as the signed-in person.

    python recorder.py setup    first installation (install_recorder.cmd runs it): MicroSIP hooks, start with Windows, sign in
    python recorder.py run      keep the recorder going (started by Windows)
    python recorder.py watch    one recorder process (started by "run")
    python recorder.py status   what is waiting and what was sent

There is no service-role key and no AI token on this PC: only the public key of the website and the person's own session.
Database side: supabase/migrations/009_staff_recordings.sql.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SESSION_FILE = ROOT / "data" / "session.json"  # inside the person's Windows profile, like the browser's own session
RECORDINGS = ROOT / "Recordings"
HOOK = ".unicallhook"
SIGNED_OUT = 3  # exit code of "watch": the person has to sign in again
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SIGN_IN = "UniCall: sign in / kirish / вход"
MICROSIP_STEPS = """O'ZBEKCHA
1. MicroSIP: Menu > Settings (Sozlamalar).
2. Qo'ng'iroqlarni avtomatik yozishni yoqing.
3. Yozuvlar papkasi: {folder}
4. Saqlang va bitta sinov qo'ng'irog'ini qiling.

РУССКИЙ
1. MicroSIP: Menu > Settings (Настройки).
2. Включите автоматическую запись звонков.
3. Папка для записей: {folder}
4. Сохраните и сделайте один пробный звонок.

ENGLISH
1. MicroSIP: Menu > Settings.
2. Turn on automatic call recording.
3. Recording folder: {folder}
4. Save, then make one test call."""


# --- Staff session ---------------------------------------------------------------------------------------------------

class SessionStore:
    """supabase-py keeps the session here. The password is never stored."""

    def __init__(self, path: Path):
        self.path = path

    def get_item(self, key: str) -> str | None:
        try:
            return self.path.read_text(encoding="utf-8")
        except OSError:
            return None

    def set_item(self, key: str, value: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")  # a power cut must not leave half a session
        part.write_text(value, encoding="utf-8")
        os.replace(part, self.path)

    def remove_item(self, key: str) -> None:
        self.path.unlink(missing_ok=True)


class StaffDb:
    """The two calls outbox.py makes, each with a session that is still valid."""

    def __init__(self, path: Path = SESSION_FILE):
        from supabase import ClientOptions, create_client
        self.client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"],
                                    ClientOptions(storage=SessionStore(path), auto_refresh_token=False))

    def session(self):
        from supabase_auth.errors import AuthApiError, AuthSessionMissingError
        try:
            session = self.client.auth.get_session()  # renews it when needed
        except AuthSessionMissingError:
            session = None
        except AuthApiError as exc:
            if exc.status == 429 or exc.status >= 500:
                raise  # the server is busy: try again later, the session is still good
            session = None
        if session is None:
            raise SystemExit(SIGNED_OUT)  # not an Exception on purpose: no retry loop may swallow it
        return session

    def rpc(self, name: str, args: dict):
        self.session()
        return self.client.rpc(name, args)

    def table(self, name: str):
        self.session()
        return self.client.table(name)


def staff_storage(db: StaffDb):
    import httpx
    import outbox

    class StaffStorage(outbox.Storage):
        folder = f"staff/{db.session().user.id}/"
        register = "register_my_recording"
        upsert = "false"  # staff may add audio, never replace it

        def __init__(self):
            self.base = os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1"
            self.bucket = outbox.agent.AUDIO_BUCKET
            self.client = httpx.Client(timeout=120)

        @property
        def headers(self) -> dict:
            return {"Authorization": f"Bearer {db.session().access_token}", "apikey": os.environ["SUPABASE_ANON_KEY"]}

    return StaffStorage()


def sign_in(email: str, password: str, path: Path = SESSION_FILE) -> str:
    """"" when signed in, otherwise what to tell the person."""
    from supabase_auth.errors import AuthApiError
    db = StaffDb(path)
    try:
        db.client.auth.sign_in_with_password({"email": email.strip(), "password": password})
        active = db.client.rpc("is_active_staff", {}).execute().data
    except AuthApiError:
        return "Wrong email or password / Email yoki parol noto'g'ri / Неверный email или пароль"
    except Exception:  # noqa: BLE001 - no network, server away
        SessionStore(path).remove_item("")
        return "No connection, try again / Aloqa yo'q, qayta urining / Нет связи, повторите"
    if active is not True:
        SessionStore(path).remove_item("")
        return "This account is not active / Hisob faol emas / Аккаунт не активен"
    return ""


def ask_sign_in() -> bool:
    """The sign-in window. False when it was closed."""
    import tkinter as tk
    done = []
    window = tk.Tk()
    window.title(SIGN_IN)
    window.attributes("-topmost", True)
    window.resizable(False, False)
    fields = []
    for row, (label, hidden) in enumerate((("Email", ""), ("Password / Parol / Пароль", "*"))):
        tk.Label(window, text=label, anchor="w").grid(row=row, column=0, padx=12, pady=8, sticky="w")
        field = tk.Entry(window, width=36, show=hidden)
        field.grid(row=row, column=1, padx=12, pady=8)
        fields.append(field)
    note = tk.Label(window, text="", fg="#b00020", wraplength=430)
    note.grid(row=2, column=0, columnspan=2, padx=12)

    def submit(_event=None) -> None:
        note.config(text="...")
        window.update()
        problem = sign_in(fields[0].get(), fields[1].get())
        if problem:
            note.config(text=problem)
        else:
            done.append(True)
            window.destroy()

    tk.Button(window, text="Sign in / Kirish / Войти", command=submit).grid(row=3, column=0, columnspan=2, pady=12)
    window.bind("<Return>", submit)
    fields[0].focus_force()
    window.mainloop()
    return bool(done)


# --- Recorder --------------------------------------------------------------------------------------------------------

def watch() -> int:
    import microsip_bridge
    import outbox
    import recording_agent as agent

    db = StaffDb()
    user = db.session().user.id

    def open_outbox(_db):
        # one queue per person: calls of a colleague who used this PC wait for that colleague's own sign-in
        queue = outbox.Outbox(agent.LEDGER_DB.with_name(f"outbox-{user}.db"))
        queue.recover()
        return queue, staff_storage(db)

    agent.connect_supabase = lambda: db
    agent.open_outbox = open_outbox
    return microsip_bridge.main()


def run() -> int:
    import recording_agent as agent
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    with agent.single_instance("recorder.lock"):
        while True:
            code = subprocess.run([str(pythonw if pythonw.exists() else sys.executable), str(ROOT / "recorder.py"), "watch"],
                                  cwd=ROOT, creationflags=NO_WINDOW).returncode
            if code == SIGNED_OUT and ask_sign_in():
                continue
            time.sleep(600 if code == SIGNED_OUT else 30)  # window closed: ask again in 10 minutes; otherwise start again soon


def status() -> int:
    import sqlite3
    import recording_agent as agent
    print("Waiting in", agent.INCOMING, ":", len(agent.iter_incoming()))
    for path in ROOT.glob("data/outbox-*.db"):
        with sqlite3.connect(str(path)) as conn:
            for state, count, error in conn.execute("select upload_status, count(*), max(last_error) from outbox group by 1"):
                print(f"{state}: {count} {error}")
    return 0


# --- Setup -----------------------------------------------------------------------------------------------------------

def website_keys(html: str) -> tuple[str, str]:
    """The public address and key the website itself uses, so they are written in one place only."""
    found = re.search(r"const OFFICIAL = .*?url: '([^']+)', key: '([^']+)'", html)
    if not found:
        raise SystemExit("index.html has no official Supabase address.")
    return found.group(1), found.group(2)


def write_env(root: Path = ROOT) -> None:
    env = root / ".env"
    if env.exists():
        if re.search(r"^SUPABASE_SERVICE_ROLE_KEY=\S", env.read_text(encoding="utf-8", errors="replace"), re.M):
            raise SystemExit("This is the main UniCall PC (its .env has the service-role key). Use start_shift.bat here.")
        return
    url, key = website_keys((root / "index.html").read_text(encoding="utf-8"))
    data = root / "data"
    env.write_text("\n".join([
        "# Written by recorder.py setup. Public website key only: never put a service-role key on this PC.",
        f"SUPABASE_URL={url}", f"SUPABASE_ANON_KEY={key}", "LOCAL_SRM=false", "CLOUD_PIPELINE=true",
        f"INCOMING_DIR={root / 'Recordings'}", f"PROCESSED_DIR={data / 'Processed'}", f"ARCHIVE_DIR={data / 'Archive'}",
        f"FAILED_DIR={data / 'Failed'}", f"LOG_DIR={data / 'Logs'}", f"LEDGER_DB={data / 'processed_calls.db'}", ""]), encoding="utf-8")


def set_ini(text: str, values: dict[str, str]) -> str:
    """Set keys of the [Settings] section and leave every other line alone."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().lower() == "[settings]"), None)
    if start is None:
        lines.append("[Settings]")
        start = len(lines) - 1
    for key, value in values.items():
        end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
        at = next((i for i in range(start + 1, end) if lines[i].split("=")[0].strip().lower() == key.lower()), None)
        if at is None:
            lines.insert(start + 1, f"{key}={value}")
        else:
            lines[at] = f"{key}={value}"
    return "\r\n".join(lines) + "\r\n"


def connect_microsip(ini: Path, root: Path = ROOT) -> None:
    """Call start / end hooks, so a recording gets the caller's number. The old file is kept as MicroSIP.ini.bak."""
    raw = ini.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "mbcs" if os.name == "nt" else "utf-8"
    text = set_ini(raw.decode(encoding), {"cmdCallStart": str(root / "hooks" / ("call_start" + HOOK)), "cmdCallEnd": str(root / "hooks" / ("call_end" + HOOK))})
    backup = ini.with_suffix(".ini.bak")
    if not backup.exists():
        backup.write_bytes(raw)
    ini.write_bytes(text.encode(encoding))


def microsip_running() -> bool:
    listed = subprocess.run(["tasklist", "/FI", "IMAGENAME eq microsip.exe", "/NH"], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    return "microsip.exe" in listed.lower()


def register_hooks(root: Path = ROOT, extension: str = HOOK) -> None:
    """MicroSIP can only start a file with the number as its argument. Some Python installations open .pyw files without the
    arguments, which loses the number, so the hooks get their own file type (this Windows user only)."""
    import winreg
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    for name in ("call_start", "call_end"):
        shutil.copyfile(ROOT / "hooks" / f"{name}.pyw", root / "hooks" / (name + extension))
    winreg.SetValue(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{extension}", winreg.REG_SZ, "UniCall" + extension)
    winreg.SetValue(winreg.HKEY_CURRENT_USER, rf"Software\Classes\UniCall{extension}\shell\open\command", winreg.REG_SZ, f'"{pythonw}" "%1" %*')


def setup() -> int:
    write_env()
    for folder in (RECORDINGS, ROOT / "data"):
        folder.mkdir(exist_ok=True)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")

    ini = Path(os.environ["APPDATA"]) / "MicroSIP" / "MicroSIP.ini"
    if not ini.exists():
        raise SystemExit("MicroSIP is not installed, or was never opened. Open it once, close it, then run this file again.")
    if microsip_running():  # it writes its settings when it closes and would undo ours
        raise SystemExit("MicroSIP is open. Close it (right-click its icon near the clock > Exit), then run this file again.")
    connect_microsip(ini)
    register_hooks()

    if not SESSION_FILE.exists() and not ask_sign_in():
        raise SystemExit("Not signed in. Run this file again.")

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    startup = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/UniCall-Recorder.cmd"
    # Windows reads a .cmd in the console code page: chcp first, for user names that are not ASCII
    startup.write_bytes(f'@chcp 65001 >nul\r\n@start "" "{pythonw}" "{ROOT / "recorder.py"}" run\r\n'.encode("utf-8"))
    subprocess.Popen(["cmd", "/c", str(startup)], creationflags=NO_WINDOW)

    from tkinter import Tk, messagebox
    window = Tk()
    window.withdraw()
    messagebox.showinfo("UniCall", MICROSIP_STEPS.format(folder=RECORDINGS))
    window.destroy()
    print("READY. The recorder is running and starts with Windows.")
    return 0


if __name__ == "__main__":
    commands = {"setup": setup, "run": run, "watch": watch, "status": status}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    sys.exit(commands[sys.argv[1]]())
