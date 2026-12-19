# MicroSIP cmdCallStart hook. The number is untrusted caller ID: keep digits only, never pass it to a shell.
import re, sys, time
from pathlib import Path

number = re.sub(r"\D", "", "".join(sys.argv[1:]))[:15]  # outside the f-string: Python 3.10 and 3.11 refuse a backslash there
with open(Path(__file__).resolve().parent.parent / "call_events.log", "a", encoding="utf-8") as log:
    log.write(f"{time.time()}\tstart\t{number}\n")
