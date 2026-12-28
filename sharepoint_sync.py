"""Main admission list (SharePoint / OneDrive .xlsx) -> UniCall applicants.

Reads the sheets named in SHAREPOINT_SHEETS (a dry run suggests All,Rejected,IFY,IFYS,Bio; the first sheet wins per ID, so "All" comes first).
Without it a live run reads only SHAREPOINT_SHEET1 (default "Sheet1"), so new code never loads the whole list on its own from a temporary copy, so the master file is never locked or changed by the import.
New rows become applicants (source "Admission list") and go straight to the Admissions desk. Their stage comes from the Contract / Comment
columns (see map_status): paid = Admitted, signed or sent = Contract Sent, inner exam = Exam/Interview, "reject" or not passed = Rejected,
everything else = New Application. The Rejected sheet is imported as Rejected. A lead that came
another way (same phone, ID not in the file) and is still untouched with Call Center moves to Admissions too: blank fields are filled,
its source is kept. Other rows whose ID or phone already exist are skipped. Each changed result is written to import_log
(rows = created + moved + existing + invalid, plus the rows that need attention). UniCall data is never overwritten. Optional WRITE_SHEET2=1 writes a status table (stage, operator, callback) to the sheet
SHAREPOINT_SHEET2 (default "Sheet2") after a backup copy; Sheet1 is not touched.

    python sharepoint_sync.py          # one run, prints the result
    SHAREPOINT_INTAKE=2026 python sharepoint_sync.py   # one-time load of an old intake: unfinished rows go to the "2026 intake" list
    python sharepoint_sync.py --dry-run [file.xlsx]  # counts only: reads the file, needs no database, writes nothing
    python sharepoint_sync.py --watch  # repeat every SHAREPOINT_INTERVAL seconds (default 60); also answers the app's "Sync now" button within 5 s

The Call Center Google Sheet (CALLSHEET_ID in .env, shared as "anyone with the link can view") is read in the same loop: each row becomes or updates a
Call Center lead keyed by phone (applicant_id "CC-<phone>"). Sheet -> UniCall only; a lead that UniCall already has from another channel is never changed.
"""

from __future__ import annotations

import csv
import hashlib
import io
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
        page = rest(env, "applicants?select=id,applicant_id,normalized_phone,workflow_owner,admission_status,stage,archived,know_us,custom_fields"
                         f"&order=id&limit=1000&offset={offset}")
        for item in page:
            ids.add(item["applicant_id"])
            linked = (item.get("custom_fields") or {}).get("admission_list_id")
            if linked:
                ids.add(linked)
            if item["normalized_phone"] and phones.get(item["normalized_phone"], {"archived": True}).get("archived"):
                phones[item["normalized_phone"]] = item
        if len(page) < 1000:
            return ids, phones
        offset += 1000


def should_move(lead: dict[str, Any], file_ids: set[str]) -> bool:
    """True for a lead that did not come from the file and that only Call Center has worked on."""
    return (lead.get("applicant_id") not in file_ids and lead.get("workflow_owner") == "call_center"
            and lead.get("admission_status") == "Not started" and not lead.get("archived")
            and lead.get("stage") not in ("Contract Sent", "Admitted", "Rejected"))


def move_to_admissions(env: dict[str, str], lead_id: str, rec: dict[str, Any]) -> None:
    old = rest(env, f"applicants?select=*&id=eq.{lead_id}")[0]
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
    rest(env, f"applicants?id=eq.{lead_id}&workflow_owner=eq.call_center&admission_status=eq.Not%20started", "PATCH", patch, "return=minimal")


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
            if not env.get("SHAREPOINT_INTAKE") and not env.get("CLOUD_READ_ONLY_MATCHES") and should_move(lead, file_ids):
                move_to_admissions(env, lead["id"], rec)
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
    for start in range(0, len(fresh), 50):
        rest(env, "applicants?on_conflict=applicant_id", "POST", fresh[start:start + 50], "resolution=ignore-duplicates,return=minimal")
    out = {"rows": len(rows), "created": len(fresh), "moved": moved, "existing": existing, "invalid": invalid, "sheet2": 0}  # stages: see dry run
    write_log(env, path, out, problems)
    if env.get("WRITE_SHEET2") == "1" and len(sheet_names(env)) == 1:  # a multi-sheet load never edits the workbook
        out["sheet2"] = write_sheet2(env, path, rows, env.get("SHAREPOINT_SHEET2", "Sheet2"))
    return out


CALL_STAGES = (("new", "New Application"), ("call back", "Callback Scheduled"), ("callback", "Callback Scheduled"),
               ("follow", "Callback Scheduled"), ("contact", "Contacted"), ("called", "Contacted"), ("interest", "Contacted"))


TRACKED = ("name", "phone_number", "know_us", "faculty_type", "parent_phone", "comment", "operator_name", "callback_date", "last_contact_at")  # columns the sheet may change


def read_callsheet(env: dict[str, str]) -> list[dict[str, str]]:
    """Rows of the Call Center Google Sheet (header lower-cased and trimmed, empty rows dropped, _row = sheet row number)."""
    url = env.get("CALLSHEET_URL") or "https://docs.google.com/spreadsheets/d/%s/gviz/tq?tqx=out:csv&gid=%s" % (env["CALLSHEET_ID"], env.get("CALLSHEET_GID", "0"))
    with urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": "unicall-sync"}), timeout=60) as response:
        text = response.read().decode("utf-8-sig")
    if text.lstrip().lower().startswith("<"):  # Google answers with a sign-in page when the sheet is not shared by link
        raise ValueError("The Call Center sheet is not shared with 'anyone with the link can view'.")
    reader = csv.reader(io.StringIO(text))
    head = [h.strip().lower() for h in next(reader, [])]
    rows = []
    for number, cells in enumerate(reader, start=2):
        row = {h: c.strip() for h, c in zip(head, cells) if h}
        if any(row.values()):
            rows.append({**row, "_row": str(number)})
    return rows


def build_call_record(row: dict[str, str]) -> dict[str, Any] | None:
    """One applicants record from a Call Center sheet row, or None without a usable phone."""
    phone = normalize_phone(row.get("contact number"))
    if not phone:
        return None
    status = clean(row.get("status tracking"))
    stage = next((st for key, st in CALL_STAGES if key in status.lower()), "")
    follow, last = iso_date(row.get("next follow-up date"), today=False), iso_date(row.get("communication date"), today=False)
    fields = {"sheet_status": status, "school": clean(row.get("school")), "school_grade": clean(row.get("school grade")),
              "english_level": clean(row.get("level of english")), "next_action": clean(row.get("next follow-up action"))}
    custom = {k: v for k, v in fields.items() if v}
    custom["sheet_hash"] = hashlib.sha1(json.dumps({k: v for k, v in sorted(row.items()) if k != "_row"}).encode()).hexdigest()[:12]
    rec: dict[str, Any] = {
        "applicant_id": "CC-" + phone, "name": clean(row.get("full name")) or clean(row.get("contact number")), "last_name": "", "phone_number": clean(row.get("contact number")),
        "normalized_phone": phone, "know_us": clean(row.get("lead source")), "faculty_type": clean(row.get("academic interest")),
        "parent_phone": clean(row.get("parent's contact number")), "comment": clean(row.get("last communication notes")),
        "operator_name": clean(row.get("ptu staff name")), "application_date": last or iso_date(None), "custom_fields": custom,
        "callback_date": follow + "T09:00:00+05:00" if follow else None}
    rec["last_contact_at"] = last + "T00:00:00+05:00" if last else None
    if stage:
        rec["stage"] = stage
    custom["sheet_prev"] = {**{k: rec[k] for k in TRACKED}, **fields}  # what the sheet said, so a later run changes only what the sheet changed
    return rec


def run_callsheet(env: dict[str, str], dry: bool = False) -> dict[str, Any]:
    """Create new Call Center leads and update the ones this sheet created when their row changed. Others are never touched."""
    ids, phones = existing_keys(env)
    out = {"rows": 0, "created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "invalid": 0}
    now = datetime.now(timezone.utc).isoformat()
    fresh: list[dict[str, Any]] = []
    for row in read_callsheet(env):
        out["rows"] += 1
        rec = build_call_record(row)
        if rec is None:
            out["invalid"] += 1
            continue
        lead = phones.get(rec["normalized_phone"])
        if lead is None:
            rec["workflow_events"] = [{"id": "sheet-" + rec["normalized_phone"], "timestamp": now, "actor": "Call Center sheet", "team": "call_center",
                                       "kind": "lead", "action": "Imported from the Call Center sheet", "note": ""}]
            phones[rec["normalized_phone"]] = rec
            fresh.append(rec)
            out["created"] += 1
        elif lead.get("applicant_id") != rec["applicant_id"] or "id" not in lead:
            out["skipped"] += 1  # a phone UniCall has from another channel, or a repeat in the sheet: never overwritten
        else:
            old = lead.get("custom_fields") or {}
            if old.get("sheet_hash") == rec["custom_fields"]["sheet_hash"]:
                out["unchanged"] += 1
                continue
            prev, new = old.get("sheet_prev") or {}, rec["custom_fields"]["sheet_prev"]
            patch = {k: rec[k] for k in TRACKED if rec[k] != prev.get(k)}  # only what the sheet changed: edits made in UniCall survive
            custom = dict(old)
            for k, v in new.items():
                if k not in TRACKED and v != prev.get(k):  # school, grade, status ...: the sheet changed it (an emptied cell clears it)
                    custom[k] = v
                    if not v:
                        custom.pop(k)
            custom.update(sheet_hash=rec["custom_fields"]["sheet_hash"], sheet_prev=new)
            if "know_us" in patch:
                entry = {"from": lead.get("know_us") or "", "to": patch["know_us"], "reason": "Changed in the Call Center sheet", "by": "Call Center sheet", "at": datetime.now(timezone.utc).isoformat()}
                custom["source_changes"] = [*(old.get("source_changes") or []), entry]
            patch["custom_fields"] = custom
            if "stage" in rec and rec["custom_fields"].get("sheet_status") != prev.get("sheet_status"):
                patch["stage"] = rec["stage"]  # only when the sheet's own status changed, so work done in UniCall is not undone
            if not dry:
                rest(env, "applicants?id=eq." + lead["id"], "PATCH", patch, "return=minimal")
            out["updated"] += 1
    if not dry:
        for start in range(0, len(fresh), 50):
            rest(env, "applicants?on_conflict=applicant_id", "POST", fresh[start:start + 50], "resolution=ignore-duplicates,return=minimal")
    return out


def sync_once(env: dict[str, str]) -> dict[str, Any]:
    """Both sources; one failing never stops the other. The result (or the error) of each is kept for the app's status line."""
    result: dict[str, Any] = {}
    for name, job, wanted in (("admission", run, True), ("callsheet", run_callsheet, bool(env.get("CALLSHEET_ID") or env.get("CALLSHEET_URL")))):
        if not wanted:
            continue
        try:
            result[name] = job(env)
        except Exception as exc:  # SharePoint offline, file busy, sheet not shared ...
            result[name] = {"error": str(exc)[:200]}
    return result


def sync_request(env: dict[str, str]) -> str | None:
    """The time of the latest "Sync now" press (the database's clock, compared only with itself), "" when never pressed or migration 011 is missing,
    None when the database cannot be reached (the caller keeps what it knew)."""
    try:
        rows = rest(env, "sync_status?select=requested_at&id=eq.1")
    except urllib.error.HTTPError:
        return ""
    except Exception:  # no internet, DNS, timeout: the watch loop must keep running
        return None
    return (rows[0]["requested_at"] or "") if rows else ""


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


def loop(settings: dict[str, str], watch: bool) -> None:
    """One run, or with watch: a run every SHAREPOINT_INTERVAL seconds and whenever someone presses "Sync now"."""
    interval, due, seen = int(settings.get("SHAREPOINT_INTERVAL", "60")), 0.0, ""
    while True:
        asked = sync_request(settings) if watch else ""
        if asked is None:
            asked = seen  # database unreachable: no extra run, no crash
        if time.time() >= due or asked != seen:
            seen = asked  # noted before the run, so a press during the run starts another one
            started = datetime.now(timezone.utc).isoformat()
            result = sync_once(settings)
            print(datetime.now().strftime("%H:%M:%S"), result, flush=True)
            try:
                rest(settings, "sync_status?id=eq.1", "PATCH", {"last_run": started, "result": result}, "return=minimal")
            except Exception as exc:  # 404 = migration 011 not applied yet; URLError = offline: the sync itself still counts
                print("sync status not written:", getattr(exc, "code", exc), flush=True)
            due = time.time() + interval
            if not watch:
                if any("error" in r for r in result.values()):
                    sys.exit(1)
                break
        time.sleep(5)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        print(json.dumps(run({**os.environ, "SHAREPOINT_EXCEL_PATH": args[0] if args else os.environ.get("SHAREPOINT_EXCEL_PATH", "")}, dry=True), indent=1))
        sys.exit(0)
    settings = load_env()
    loop(settings, "--watch" in sys.argv)
