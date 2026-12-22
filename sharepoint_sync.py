"""Main admission list (SharePoint / OneDrive .xlsx) -> UniCall applicants.

Reads ONLY the sheet SHAREPOINT_SHEET1 (default "Sheet1") from a temporary copy, so the master file is never locked or changed by the
import. New rows become applicants (stage New Application, source "Website"); rows whose ID or phone already exist are skipped, so
UniCall data is never overwritten. Optional WRITE_SHEET2=1 writes a status table (stage, operator, callback) to the sheet
SHAREPOINT_SHEET2 (default "Sheet2") after a backup copy; Sheet1 is not touched.

    python sharepoint_sync.py          # one run, prints the result
    python sharepoint_sync.py --watch  # repeat every SHAREPOINT_INTERVAL seconds (default 60)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openpyxl

SOURCE = "Website"  # canonical UniCall source for rows that come from the ptu.uz application form
# Excel header (lower case) -> applicants column. "ID" is the applicant_id, "Phone number" also fills normalized_phone.
COLUMNS = {
    "application date": "application_date", "name": "name", "last name": "last_name", "middle name": "middle_name",
    "date of birth": "date_of_birth", "email address": "email_address", "phone number": "phone_number",
    "passport series and number": "passport_series_number", "fee type": "fee_type", "faculty type": "faculty_type",
    "photo url": "photo_url", "passport url": "passport_url", "ielts": "ielts", "ielts link": "ielts_link", "gcse": "gcse",
    "transcript": "transcript", "gcse link": "gcse_link", "id": "applicant_id", "reply": "reply", "contract": "contract",
    "disability": "disability", "country": "country", "city": "city", "district": "district", "street": "street",
    "home number": "home_number", "postal code": "postal_code", "extra documents": "extra_documents", "know us": "know_us",
}
EMPTY = {"", "-", "—", "none", "null", "n/a"}


def clean(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in EMPTY else text


def iso_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = clean(value)
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return datetime.now(timezone.utc).date().isoformat()


def normalize_phone(value: Any) -> str:
    digits = re.sub(r"\D", "", clean(value))
    if len(digits) == 9:
        digits = "998" + digits
    return digits if 11 <= len(digits) <= 15 else ""


def read_rows(path: Path, sheet_name: str) -> list[dict[str, Any]]:
    """Rows of the sheet as {header: raw value}, read from a temporary copy."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.xlsx"
        shutil.copyfile(path, copy)
        book = openpyxl.load_workbook(copy, read_only=True, data_only=True)
        try:
            sheet = book[sheet_name]
            rows = sheet.iter_rows(values_only=True)
            header = [str(h or "").strip().lower() for h in next(rows, [])]
            return [dict(zip(header, row)) for row in rows if any(c not in (None, "") for c in row)]
        finally:
            book.close()


def build_record(row: dict[str, Any]) -> dict[str, Any] | None:
    """One applicants record, or None when the row has no usable phone or ID."""
    rec = {db: clean(row.get(header)) for header, db in COLUMNS.items() if db not in ("application_date", "know_us")}
    phone = normalize_phone(row.get("phone number"))
    if not phone or not rec["applicant_id"]:
        return None
    heard = clean(row.get("know us"))
    rec.update(
        application_date=iso_date(row.get("application date")), phone_number=clean(row.get("phone number")), normalized_phone=phone,
        know_us=SOURCE, comment=("Heard about us: " + heard) if heard else "", stage="New Application", priority="Normal",
        workflow_events=[{"id": "xl-" + rec["applicant_id"], "timestamp": datetime.now(timezone.utc).isoformat(), "actor": "Admission list",
                          "team": "call_center", "kind": "lead", "action": "Imported from the main admission list", "note": ""}],
    )
    return rec


def rest(env: dict[str, str], path: str, method: str = "GET", body: Any = None, prefer: str = "") -> Any:
    request = urllib.request.Request(
        env["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"apikey": env["SUPABASE_SERVICE_ROLE_KEY"], "authorization": "Bearer " + env["SUPABASE_SERVICE_ROLE_KEY"],
                 "content-type": "application/json", **({"prefer": prefer} if prefer else {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def existing_keys(env: dict[str, str]) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    phones: set[str] = set()
    offset = 0
    while True:
        page = rest(env, f"applicants?select=applicant_id,normalized_phone&order=id&limit=1000&offset={offset}")
        for item in page:
            ids.add(item["applicant_id"])
            if item["normalized_phone"]:
                phones.add(item["normalized_phone"])
        if len(page) < 1000:
            return ids, phones
        offset += 1000


def write_sheet2(env: dict[str, str], path: Path, rows: list[dict[str, Any]], sheet_name: str) -> int:
    ids = [clean(r.get("id")) for r in rows if clean(r.get("id"))]
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 100):
        chunk = ",".join(urllib.parse.quote('"' + i + '"') for i in ids[start:start + 100])
        select = "applicant_id,stage,operator_name,priority,callback_date,last_contact_at,know_us"
        for item in rest(env, f"applicants?select={select}&applicant_id=in.({chunk})") or []:
            found[item["applicant_id"]] = item
    shutil.copyfile(path, path.with_suffix(".xlsx.bak"))
    book = openpyxl.load_workbook(path)
    sheet = book[sheet_name] if sheet_name in book.sheetnames else book.create_sheet(sheet_name)
    sheet.delete_rows(1, sheet.max_row)
    sheet.append(["ID", "UniCall stage", "Operator", "Priority", "Next callback", "Last contact", "Source"])
    for applicant_id in ids:
        a = found.get(applicant_id)
        if a:
            sheet.append([applicant_id, a["stage"], a["operator_name"], a["priority"], a.get("callback_date") or "", a.get("last_contact_at") or "", a["know_us"]])
    book.save(path)
    return len(found)


def run(env: dict[str, str]) -> dict[str, int]:
    path = Path(env["SHAREPOINT_EXCEL_PATH"])
    rows = read_rows(path, env.get("SHAREPOINT_SHEET1", "Sheet1"))
    ids, phones = existing_keys(env)
    fresh: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        rec = build_record(row)
        if rec is None or rec["applicant_id"] in ids or rec["normalized_phone"] in phones:
            skipped += 1
            continue
        ids.add(rec["applicant_id"])
        phones.add(rec["normalized_phone"])
        fresh.append(rec)
    for start in range(0, len(fresh), 50):
        rest(env, "applicants?on_conflict=applicant_id", "POST", fresh[start:start + 50], "resolution=ignore-duplicates,return=minimal")
    out = {"rows": len(rows), "created": len(fresh), "skipped": skipped, "sheet2": 0}
    if env.get("WRITE_SHEET2") == "1":
        out["sheet2"] = write_sheet2(env, path, rows, env.get("SHAREPOINT_SHEET2", "Sheet2"))
    return out


def load_env() -> dict[str, str]:
    env = dict(os.environ)
    dotenv = Path(__file__).with_name(".env")
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#"):
                env.setdefault(key.strip(), value.strip().strip("\"'"))
    for key in ("SHAREPOINT_EXCEL_PATH", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
        if not env.get(key) or "YOUR_PROJECT" in env[key] or env[key].startswith("replace"):
            sys.exit(f"Set {key} in .env (see .env.example).")
    return env


if __name__ == "__main__":
    settings = load_env()
    while True:
        try:
            print(datetime.now().strftime("%H:%M:%S"), run(settings), flush=True)
        except Exception as exc:  # keep watching: SharePoint may be offline or the file busy
            print("sync failed:", exc, flush=True)
            if "--watch" not in sys.argv:
                raise
        if "--watch" not in sys.argv:
            break
        time.sleep(int(settings.get("SHAREPOINT_INTERVAL", "60")))
