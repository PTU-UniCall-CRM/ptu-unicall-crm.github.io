"""Main admission list (SharePoint / OneDrive .xlsx) -> UniCall applicants.

Reads the sheets named in SHAREPOINT_SHEETS (a dry run suggests All,Rejected,IFY,IFYS,Bio; the first sheet wins per ID, so "All" comes first).
Without it a live run reads only SHAREPOINT_SHEET1 (default "Sheet1"), so new code never loads the whole list on its own from a temporary copy, so the master file is never locked or changed by the import.
New rows become applicants (source "Admission list") and go straight to the Admissions desk. Their stage comes from the Contract / Comment
columns (see map_status): paid = Admitted, signed or sent = Contract Sent, inner exam = Exam/Interview, "reject" or not passed = Rejected,
everything else = New Application. The Rejected sheet is imported as Rejected. A lead that came
another way (unique phone match, matching passport, ID not in the file) and is still untouched with Call Center moves to Admissions too: blank fields are filled,
its source is kept. Other rows whose ID or phone already exist are skipped. Each changed result is written to import_log
(rows = created + moved + existing + invalid, plus the rows that need attention). UniCall data is never overwritten. Optional WRITE_SHEET2=1 writes a status table (stage, operator, callback) to the sheet
SHAREPOINT_SHEET2 (default "Sheet2") after a backup copy; Sheet1 is not touched.

    python sharepoint_sync.py          # one run, prints the result
    SHAREPOINT_INTAKE=2026 python sharepoint_sync.py   # one-time load of an old intake: unfinished rows go to the "2026 intake" list
    python sharepoint_sync.py --dry-run [file.xlsx]  # counts only: reads the file, needs no database, writes nothing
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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import openpyxl

SOURCE = "Admission list"  # intake channel; heard_from remains separate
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
EMPTY = {"", "-", "-1", "0", "—", "none", "null", "n/a"}  # "0" and "-1" are filler left by the sheet formulas


def clean(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in EMPTY else text


def iso_date(value: Any, today: bool = True) -> str:
    """ISO date, or "" for text that is not a date. An empty cell gives today when `today` is set."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, (int, float)) and 20000 < value < 80000:  # Excel serial number
        return (datetime(1899, 12, 30) + timedelta(days=int(value))).date().isoformat()
    text = clean(value)
    if not text:
        return datetime.now(timezone.utc).date().isoformat() if today else ""
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%m/%d/%Y", "%Y-%m-%d %H:%M:%S"):  # d/m first; m/d only when the day is above 12
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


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
            header = [str(h or "").strip().lower().rstrip("_") for h in next(rows, [])]
            if not {"id", "phone number"}.issubset(header):
                raise ValueError(f"Missing ID or phone number header in {sheet_name}")
            return [{**dict(zip(header, row)), "_row": n} for n, row in enumerate(rows, 2) if any(c not in (None, "") for c in row)]
        finally:
            book.close()


def read_all(path: Path, names: list[str]) -> list[dict[str, Any]]:
    """Rows of every wanted sheet that exists, in the order given. Raises when none exists, so a wrong sheet name is never silent."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.xlsx"
        shutil.copyfile(path, copy)
        book = openpyxl.load_workbook(copy, read_only=True)
        found = [n for n in names if n in book.sheetnames]
        sheets = list(book.sheetnames)
        book.close()
    if not found:
        raise ValueError(f"None of the sheets {names} exists in {path.name}; it has {sheets}. Set SHAREPOINT_SHEETS in .env.")
    rows: list[dict[str, Any]] = []
    for name in found:
        for row in read_rows(path, name):
            row["_sheet"] = name
            if name.lower() == "rejected":
                # The sheet has no "Know us" header and the columns after "Home number" are shifted differently from row to row:
                # [postal code,] know-us, reason...
                tail = [t for t in (clean(row.get(k)) for k in ("postal code", "conditional offer", "comment", "столбец1", "столбец2")) if t]
                postal = tail.pop(0) if tail and tail[0].isdigit() else ""
                row.update({"postal code": postal, "know us": tail[0] if tail else "", "comment": " ".join(tail[1:]), "_reject": True})
            rows.append(row)
    return rows


REASONS = (("other_university", ("another uni", "other uni", "chose", "textile", "another plans", "other plans", "boshqa", "abroad", "china", "narxoz", "tsue", "uzswlu",
                                  "khorezm", "samarkand", "andijan", "khorizmi", "dtm", "diplomac", "university", "institute", "college", "british")),
           ("fee", ("grant", "scholarship", "fee", "money", "expens", "price", "tuition", "pul")),
           ("not_eligible", ("grade", "not pass", "failed", "age", "ielts", "english")),
           ("no_answer", ("no answer", "not answer", "raqami", "unreachable")),
           ("not_interested", ("not interested", "no interest", "don't want", "doesn")))


def lost_reason(text: str) -> str:
    low = text.lower()
    return next((key for key, words in REASONS if any(w in low for w in words)), "other")


def map_status(row: dict[str, Any]) -> dict[str, str]:
    """UniCall stage for a row of the admission list, from its Contract, Comment and Reply text."""
    contract, comment, reply = (clean(row.get(k)).lower() for k in ("contract", "comment", "reply"))
    if any(w in contract for w in ("refund", "grant", "retake")) or contract in ("inner pass",) or re.fullmatch(r"[\d\-: ]+", contract):
        return {"stage": "New Application", "admission_status": "In review", "workflow_owner": "admissions", "review": contract}  # unclear: held back
    if row.get("_reject") or comment.startswith("reject") or "not pass" in contract or "reject" in contract:
        reason = re.sub(r"^reject\w*[\s.:,-]*", "", clean(row.get("comment")), flags=re.I) if not row.get("_reject") else clean(row.get("comment"))
        reason = reason or ("Did not pass the inner exam" if "not pass" in contract else "")
        return {"stage": "Rejected", "admission_status": "Rejected", "workflow_owner": "completed", "reason": reason, **({"lost": lost_reason(reason)} if reason else {})}  # no reason written = left unknown
    if "paid" in contract:
        return {"stage": "Admitted", "admission_status": "Admitted", "workflow_owner": "completed"}
    if "exam" in contract or "exam" in reply:
        return {"stage": "Exam/Interview", "admission_status": "In review", "workflow_owner": "admissions"}
    if contract.startswith("sign") or contract in ("sent", "send", "waiting"):
        return {"stage": "Contract Sent", "admission_status": "Contract issued", "workflow_owner": "admissions"}
    return {"stage": "New Application", "admission_status": "In review", "workflow_owner": "admissions"}


HEARD = (("Instagram", ("instagram", "инстаграм")), ("Facebook", ("facebook",)), ("Telegram", ("telegram", "телеграм")), ("School presentation", ("presentation", "school", "maktab", "principal", "teacher")),
         ("Friends", ("friend", "sister", "brother", "father", "mother", "relative", "family", "student", "do'st", "tanish")),
         ("Campus tour", ("campus", "tour")), ("Advertising", ("ads", "reklama", "реклам")), ("Seminar / marketers", ("seminar", "market")),
         ("Website", ("website", "web", "сайт", "sayt")))


def heard_group(text: str) -> str:
    low = text.lower()
    return next((name for name, words in HEARD if any(w in low for w in words)), "Other" if low else "")


def admission_task(key: str, message: str, now: str) -> dict[str, str]:
    return {"id": "task-xl-" + key, "from_team": "call_center", "to_team": "admissions", "title": "New applicant ready for admission review",
            "message": message, "priority": "Normal", "status": "open", "created_at": now, "created_by": "Admission list"}


def build_record(row: dict[str, Any], intake: str = "") -> dict[str, Any] | None:
    """One applicants record, or None when the row has no usable phone or ID.
    With `intake` (e.g. "2026") a row that is not finished (not Admitted / Rejected) is marked custom_fields.intake and gets no admission task:
    UniCall keeps it out of the daily queues and counts and shows it in the "2026 intake" list."""
    rec = {db: clean(row.get(header)) for header, db in COLUMNS.items() if db not in ("application_date", "know_us")}
    phone = normalize_phone(row.get("phone number"))
    if not phone or not rec["applicant_id"]:
        return None
    heard = clean(row.get("know us"))
    now = datetime.now(timezone.utc).isoformat()
    status = map_status(row)
    old = bool(intake) and status["stage"] not in ("Admitted", "Rejected")
    fresh = status["stage"] == "New Application" and not old
    rec["date_of_birth"] = iso_date(row.get("date of birth"), today=False) or rec["date_of_birth"]
    rec.update(
        application_date=iso_date(row.get("application date")), phone_number=clean(row.get("phone number")), normalized_phone=phone,
        know_us=SOURCE, comment=("Heard about us: " + heard) if heard else "", stage=status["stage"], priority="Normal",
        workflow_owner=status["workflow_owner"], admission_status=status["admission_status"],
        custom_fields={"admission_list_id": rec["applicant_id"], **({"heard_from": heard, "heard_group": heard_group(heard)} if heard else {}),
                       **({"_lost": status["lost"]} if "lost" in status else {}), **({"admission_year": intake} if intake else {}), **({"intake": intake} if old else {})},
        workflow_tasks=[admission_task(rec["applicant_id"], "Imported from the main admission list", now)] if fresh else [],
        workflow_events=[{"id": "xl-" + rec["applicant_id"], "timestamp": now, "actor": "Admission list",
                          "team": "call_center", "kind": "lead", "action": "Imported from the main admission list",
                          "note": "" if fresh else "Stage taken from the list: " + status["stage"]}],
    )
    if status.get("reason") is not None and status["stage"] == "Rejected":
        rec["admission_notes"] = "[Rejection] " + (status["reason"] or "Rejected in the main admission list")
    if intake:
        rec["applicant_id"] = f"{intake}:{rec['applicant_id']}"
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


def existing_keys(env: dict[str, str]) -> tuple[set[str], dict[str, dict[str, Any]]]:
    """Applicant IDs in use, and the live (non-archived, if any) lead behind each phone."""
    ids: set[str] = set()
    phones: dict[str, dict[str, Any]] = {}
    offset = 0
    while True:
        page = rest(env, "applicants?select=id,applicant_id,normalized_phone,passport_series_number,workflow_owner,admission_status,stage,archived,custom_fields"
                         f"&order=id&limit=1000&offset={offset}")
        for item in page:
            fields = item.get("custom_fields") or {}
            year = fields.get("admission_year") or fields.get("intake")
            linked = fields.get("admission_list_id")
            ids.add(item["applicant_id"])
            if linked:
                ids.add(f"{year}:{linked}" if year else linked)
            if year and linked and env.get("SHAREPOINT_INTAKE") and year != env["SHAREPOINT_INTAKE"]:
                continue
            phone = item["normalized_phone"]
            if phone:
                phones[phone] = item if phone not in phones else {"ambiguous": True}
        if len(page) < 1000:
            return ids, phones
        offset += 1000


def same_passport(lead: dict[str, Any], rec: dict[str, Any]) -> bool:
    def normalized(row):
        return "".join(clean(row.get("passport_series_number")).upper().split())
    return bool(normalized(rec)) and normalized(rec) == normalized(lead)


def should_move(lead: dict[str, Any], file_ids: set[str]) -> bool:
    """True for a lead that did not come from the file and that only Call Center has worked on."""
    return (lead.get("applicant_id") not in file_ids and lead.get("workflow_owner") == "call_center"
            and lead.get("admission_status") == "Not started" and not lead.get("archived")
            and lead.get("stage") not in ("Contract Sent", "Admitted", "Rejected"))


def move_to_admissions(env: dict[str, str], lead_id: str, rec: dict[str, Any]) -> bool:
    records = rest(env, f"applicants?select=*&id=eq.{lead_id}")
    if not records:
        return False
    old = records[0]
    if not old.get("updated_at") or not should_move(old, {rec["applicant_id"]}) or old.get("normalized_phone") != rec["normalized_phone"] or not same_passport(old, rec):
        return False
    now = datetime.now(timezone.utc).isoformat()
    note = f"Also in the main admission list as {rec['applicant_id']} ({rec['name']} {rec['last_name']})"
    patch = {db: rec[db] for db in COLUMNS.values() if db not in ("applicant_id", "know_us") and rec.get(db) and not old.get(db)}
    patch.update(
        workflow_owner="admissions", admission_status="In review",
        custom_fields={**rec["custom_fields"], **(old.get("custom_fields") or {}), "preserved_first_touch": bool(old.get("know_us")), "admission_list_id": rec["applicant_id"]},
        workflow_tasks=[admission_task(rec["applicant_id"], note, now), *(old.get("workflow_tasks") or [])],
        workflow_events=[{"id": "xl-" + rec["applicant_id"], "timestamp": now, "actor": "Admission list", "team": "call_center",
                          "kind": "lead", "action": "Moved to Admissions: found in the main admission list", "note": note},
                         *(old.get("workflow_events") or [])])
    # The filters stop this from undoing a hand-over made since the row was read.
    version = urllib.parse.quote(old["updated_at"], safe="")
    return bool(rest(env, f"applicants?id=eq.{lead_id}&updated_at=eq.{version}&select=id", "PATCH", patch, "return=representation"))


def validate_output_sheet(env, output):
    if output.casefold() in {name.casefold() for name in sheet_names(env)}:
        raise ValueError("Status output must use a separate worksheet")


def write_sheet2(env: dict[str, str], path: Path, rows: list[dict[str, Any]], sheet_name: str) -> int:
    validate_output_sheet(env, sheet_name)
    original = path.stat()
    prefix = env.get("SHAREPOINT_INTAKE", "")
    ids = [clean(r.get("id")) for r in rows if clean(r.get("id"))]
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        keys = batch + [f"{prefix}:{key}" for key in batch] if prefix else batch
        chunk = ",".join(urllib.parse.quote('"' + key + '"') for key in keys)
        select = "applicant_id,stage,operator_name,priority,callback_date,last_contact_at,know_us,custom_fields"
        for item in rest(env, f"applicants?select={select}&applicant_id=in.({chunk})") or []:
            fields = item.get("custom_fields") or {}
            if prefix and (fields.get("admission_year") or fields.get("intake")) != prefix:
                continue
            key = fields.get("admission_list_id") if prefix else item["applicant_id"]
            found[key or item["applicant_id"]] = item
    book = openpyxl.load_workbook(path)
    sheet = book[sheet_name] if sheet_name in book.sheetnames else book.create_sheet(sheet_name)
    sheet.delete_rows(1, sheet.max_row)
    sheet.append(["ID", "UniCall stage", "Operator", "Priority", "Next callback", "Last contact", "Source"])
    for applicant_id in ids:
        a = found.get(applicant_id)
        if a:
            sheet.append([applicant_id, a["stage"], a["operator_name"], a["priority"], a.get("callback_date") or "", a.get("last_contact_at") or "", a["know_us"]])
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / "output.xlsx"
        book.save(candidate)
        book.close()
        backup = Path(tmp) / "backup.xlsx"
        shutil.copyfile(path, backup)
        current = path.stat()
        if (current.st_mtime_ns, current.st_size) != (original.st_mtime_ns, original.st_size):
            raise PermissionError("Workbook changed during sync")
        backup.replace(path.with_suffix(".xlsx.bak"))
        candidate.replace(path)
    return len(found)


def write_log(env: dict[str, str], path: Path, out: dict[str, int], problems: list[dict[str, Any]]) -> None:
    """Add an import_log row when the result differs from the last one (the sync runs every minute)."""
    row = {"file_name": path.name, "total": out["rows"], "created": out["created"], "moved": out["moved"],
           "existing": out["existing"], "invalid": out["invalid"], "problems": problems[:200]}
    try:
        last = rest(env, "import_log?select=" + ",".join(row) + "&channel=eq.admission_sync&order=id.desc&limit=1")
        if last != [row]:
            rest(env, "import_log", "POST", row, "return=minimal")
    except urllib.error.HTTPError as exc:
        print("import log not written:", exc.code, flush=True)  # migration 005 not applied yet: the import itself still counts


def sheet_names(env: dict[str, str], dry: bool = False) -> list[str]:
    # A live run keeps reading only Sheet1 until SHAREPOINT_SHEETS is set on purpose, so updating the code never loads the whole list by itself.
    wanted = env.get("SHAREPOINT_SHEETS") or ("All,Rejected,IFY,IFYS,Bio" if dry else env.get("SHAREPOINT_SHEET1") or "Sheet1")
    return [n.strip() for n in wanted.split(",") if n.strip()]


def run(env: dict[str, str], dry: bool = False) -> dict[str, Any]:
    """One pass. With dry=True nothing is read from or written to the database; the result also carries counts per stage."""
    path = Path(env["SHAREPOINT_EXCEL_PATH"])
    if not dry and env.get("WRITE_SHEET2") == "1":
        validate_output_sheet(env, env.get("SHAREPOINT_SHEET2", "Sheet2"))
    rows = read_all(path, sheet_names(env, dry))
    ids, phones = (set(), {}) if dry else existing_keys(env)
    fresh: list[dict[str, Any]] = []
    file_ids = {clean(r.get("id")) for r in rows}
    existing = invalid = moved = 0
    problems: list[dict[str, Any]] = []  # row numbers and reasons only, no personal data
    seen: set[str] = set()
    passports: set[str] = set()
    stages: dict[str, int] = {}
    first_stage: dict[str, str] = {}
    new_by_month: dict[str, int] = {}
    for row in rows:
        rec = build_record(row, env.get("SHAREPOINT_INTAKE", ""))
        where = {"sheet": row["_sheet"], "row": row["_row"]}
        if rec is None:
            invalid += 1
            problems.append({**where, "reason": "no_id" if not clean(row.get("id")) else "no_phone"})
            continue
        if map_status(row).get("review"):  # unclear Contract text (refund, grant, retake ...): staff decide, so it is not imported
            problems.append({**where, "reason": "contract_review"})
            invalid += 1
            continue
        if clean(row.get("application date")) and not isinstance(row.get("application date"), (datetime, int, float)) and not iso_date(row.get("application date"), today=False):
            problems.append({**where, "reason": "bad_date"})
        if rec["applicant_id"] in seen:
            problems.append({**where, "reason": "duplicate_id"})
            if row.get("_reject") and first_stage.get(rec["applicant_id"]) not in (None, "Rejected"):
                problems.append({**where, "reason": "rejected_sheet_conflict"})  # the earlier sheet wins; staff decide
            existing += 1  # a repeat of an ID already read (an earlier sheet wins)
            continue
        seen.add(rec["applicant_id"])
        first_stage[rec["applicant_id"]] = rec["stage"]
        passport = rec["passport_series_number"].upper().replace(" ", "")
        if passport and passport in passports:
            problems.append({**where, "reason": "duplicate_passport"})
            existing += 1
            continue
        passports.add(passport)
        if rec["stage"] == "Rejected" and "paid" in clean(row.get("contract")).lower():
            problems.append({**where, "reason": "paid_but_rejected"})  # the reject comment wins; staff must look
        if rec["applicant_id"] in ids:
            existing += 1
            continue
        lead = phones.get(rec["normalized_phone"])
        if lead is not None:
            if not env.get("SHAREPOINT_INTAKE") and not env.get("CLOUD_READ_ONLY_MATCHES") and should_move(lead, file_ids) and same_passport(lead, rec):
                if not move_to_admissions(env, lead["id"], rec):
                    problems.append({**where, "reason": "concurrent_change"})
                    existing += 1
                    continue
                lead["workflow_owner"] = "admissions"
                lead["custom_fields"] = {"admission_list_id": rec["applicant_id"]}
                moved += 1
            else:
                existing += 1
                # Someone else already has this phone: not imported, so staff must look at it.
                if (lead.get("custom_fields") or {}).get("admission_list_id") != rec["applicant_id"]:
                    problems.append({**where, "reason": "phone_in_use"})
            continue
        ids.add(rec["applicant_id"])
        phones[rec["normalized_phone"]] = rec
        fresh.append(rec)
        stages[rec["stage"]] = stages.get(rec["stage"], 0) + 1
        if rec["stage"] == "New Application":
            month = rec["application_date"][:7]
            new_by_month[month] = new_by_month.get(month, 0) + 1
    if dry:
        return {"rows": len(rows), "created": len(fresh), "existing": existing, "invalid": invalid, "stages": stages,
                "intake_list": sum(1 for r in fresh if r["custom_fields"].get("intake")), "new_by_month": dict(sorted(new_by_month.items())),
                "problems": {r: sum(1 for p in problems if p["reason"] == r) for r in sorted({p["reason"] for p in problems})}}
    created = 0
    for start in range(0, len(fresh), 50):
        batch = fresh[start:start + 50]
        inserted = rest(env, "applicants?on_conflict=applicant_id&select=applicant_id", "POST", batch,
                        "resolution=ignore-duplicates,return=representation")
        created += len(inserted)
        existing += len(batch) - len(inserted)
    out = {"rows": len(rows), "created": created, "moved": moved, "existing": existing, "invalid": invalid, "sheet2": 0}  # stages: see dry run
    write_log(env, path, out, problems)
    if env.get("WRITE_SHEET2") == "1" and len(sheet_names(env)) == 1:  # a multi-sheet load never edits the workbook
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
    if "--dry-run" in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        print(json.dumps(run({**os.environ, "SHAREPOINT_EXCEL_PATH": args[0] if args else os.environ.get("SHAREPOINT_EXCEL_PATH", "")}, dry=True), indent=1))
        sys.exit(0)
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
