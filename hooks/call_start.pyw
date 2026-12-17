# MicroSIP cmdCallStart hook. The number is untrusted caller ID: keep digits only, never pass it to a shell.
import re, sys, time
from pathlib import Path

with open(Path(__file__).resolve().parent.parent / "call_events.log", "a", encoding="utf-8") as log:
    log.write(f"{time.time()}\tstart\t{re.sub(r'\D', '', ''.join(sys.argv[1:]))[:15]}\n")
