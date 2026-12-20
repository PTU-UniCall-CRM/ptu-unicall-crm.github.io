"""Two-way sync between a OneDrive-synced .xlsx (ONEDRIVE_EXCEL_PATH) and local_srm.db.

Three-way merge per cell against the value of the last sync: a cell edited in Excel updates the database,
anything else is written back from the database (the app wins when both changed).

    python excel_sync.py      # one sync, prints the status
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import local_server as db

LOCAL_TZ = timezone(timedelta(hours=5))  # Asia/Tashkent: Excel cells carry no zone
INTERVAL_SECONDS = 30
status: dict[str, Any] = {"configured": False, "last_synced": None, "created": 0, "updated": 0, "written": 0, "skipped": 0, "error": ""}
_lock = threading.Lock()

# field: header written when the column is missing, then accepted spellings (EN / RU / UZ)
COLUMNS: dict[str, tuple[str, ...]] = {
    "applicant_id": ("ID", "applicant id", "candidate id", "ид"),
    "name": ("Name", "first name", "имя", "ism", "ismi"),
    "last_name": ("Last Name", "surname", "фамилия", "familiya", "familiyasi"),
    "phone_number": ("Phone number", "phone", "mobile", "телефон", "номер телефона", "telefon", "telefon raqami", "tel raqam"),
    "email_address": ("Email", "email address", "почта", "pochta"),
    "faculty_type": ("Faculty type", "faculty", "program", "programme", "факультет", "направление", "yo'nalish", "fakultet"),
    "ielts": ("IELTS", "ielts score", "балл ielts"),
    "stage": ("Stage", "status", "этап", "статус", "bosqich", "holat"),
    "doc_passport": ("Passport status", "passport/id", "паспорт", "pasport"),
    "doc_academic": ("Diploma status", "diploma/certificate", "diploma", "диплом", "аттестат", "attestat"),
    "doc_english": ("IELTS status", "ielts/cefr", "cefr status", "статус ielts", "ielts holati"),
    "doc_photo": ("Photo status", "photo", "фото", "rasm"),
    "parent_name": ("Parent name", "guardian name", "имя родителя", "ota-ona ismi"),
    "parent_phone": ("Parent phone", "guardian phone", "телефон родителя", "ota-ona telefoni"),
    "parent_status": ("Parent approval", "parent decision", "решение родителей", "ota-ona qarori"),
    "visit_at": ("Visit / exam date", "campus visit", "exam date", "дата визита", "дата экзамена", "tashrif sanasi", "imtihon sanasi"),
    "visit_status": ("Attendance", "visit status", "посещение", "davomat"),
    "contract": ("Contract", "contract status", "договор", "контракт", "shartnoma"),
    "comment": ("Operator notes", "notes", "comment", "комментарий", "заметки", "izoh"),
    "callback_date": ("Callback date", "callback", "перезвонить", "дата звонка", "qayta qo'ng'iroq"),
    "operator_name": ("Operator", "manager", "оператор", "menejer"),
    "qa_score": ("QA score", "qa", "оценка qa", "qa bahosi"),
}
DATES = ("visit_at", "callback_date")
PHONES = ("phone_number", "parent_phone")
DOCS = ("doc_passport", "doc_academic", "doc_english", "doc_photo")
STAGES = ("New Application", "Contacted", "Callback Scheduled", "Documents Missing", "Docs Submitted",
          "Exam/Interview", "Contract Sent", "Admitted", "Rejected")
GATED_STAGES = ("Contract Sent", "Admitted")
CHOICES: dict[str, dict[str, str]] = {
    "parent_status": {"pending": "Pending", "ожидает": "Pending", "kutilmoqda": "Pending", "approved": "Approved", "одобрено": "Approved",
                      "rozi": "Approved", "hesitant": "Hesitant", "сомневается": "Hesitant", "ikkilanmoqda": "Hesitant",
                      "declined": "Declined", "отказ": "Declined", "rad etdi": "Declined"},
    "visit_status": {"scheduled": "Scheduled", "запланирован": "Scheduled", "rejalashtirilgan": "Scheduled", "showed up": "Showed Up",
                     "пришел": "Showed Up", "пришёл": "Showed Up", "keldi": "Showed Up", "no-show": "No-Show", "no show": "No-Show",
                     "не пришел": "No-Show", "не пришёл": "No-Show", "kelmadi": "No-Show"},
    "stage": {**{s.lower(): s for s in STAGES}, "новая заявка": "New Application", "yangi ariza": "New Application"},
    **{key: {"missing": "Missing", "нет": "Missing", "yo'q": "Missing", "uploaded": "Uploaded", "загружен": "Uploaded",
             "yuklangan": "Uploaded", "verified": "Verified", "проверен": "Verified", "tasdiqlangan": "Verified"} for key in DOCS},
}
# Database defaults that mean "nothing entered yet", so the workbook may fill them.
DEFAULTS = {"stage": "New Application"}


def norm_header(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("’", "'").replace("‘", "'").replace("ʻ", "'")).strip().lower()


ALIASES = {norm_header(alias): field for field, names in COLUMNS.items() for alias in names}


def canon(field: str, value: Any) -> str:
    """One text form for a cell and a database value, so they can be compared."""
    if value is None:
        return ""
    if field in DATES:
        if isinstance(value, str):
            text = value.strip()
            for pattern in ("%d.%m.%Y %H:%M", "%d.%m.%Y", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
                try:
                    value = datetime.strptime(text, pattern)
                    break
                except ValueError:
                    pass
            else:
                try:
                    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
                except ValueError:
                    return ""
        if not isinstance(value, datetime):
            value = datetime(value.year, value.month, value.day) if isinstance(value, date) else None
        if value is None:
            return ""
        if value.tzinfo:
            value = value.astimezone(LOCAL_TZ)
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if field in PHONES:
        digits = db.normalize_phone(text)
        return "+" + digits if digits else ""
    if field in CHOICES:
        return CHOICES[field].get(norm_header(text), "")
    return text


def db_value(row: dict[str, Any], field: str, qa: dict[str, Any]) -> str:
    if field in DOCS:
        state = (row.get("admission_checklist") or {}).get(field[4:], "")
        return {"missing": "Missing", "problem": "Missing", "uploaded": "Uploaded", "verified": "Verified"}.get(state, "")
    if field == "qa_score":
        return canon(field, qa.get(row["id"]))
    value = canon(field, row.get(field))
    return "" if value == DEFAULTS.get(field) else value


def apply(row: dict[str, Any], field: str, value: str) -> None:
    if field in DOCS:
        row["admission_checklist"] = {**(row.get("admission_checklist") or {}), field[4:]: value.lower() or "pending"}
    elif field in DATES:
        row[field] = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=LOCAL_TZ).isoformat() if value else None
    else:
        row[field] = value or DEFAULTS.get(field, "")
        if field == "phone_number":
            row["normalized_phone"] = db.normalize_phone(value)


def gate_open(row: dict[str, Any]) -> bool:
    checklist = row.get("admission_checklist") or {}
    return all(checklist.get(key) in ("verified", "not_required") for key in ("passport", "photo", "english", "academic"))


def cell_value(field: str, value: str) -> Any:
    if field in DATES and value:
        return datetime.strptime(value, "%Y-%m-%d %H:%M")
    if field == "qa_score" and value:
        return float(value) if "." in value else int(value)
    return value or None


def find_header(sheet) -> tuple[int, dict[str, int]]:
    """First row (within 10) that has a phone column: {field: column number}."""
    for number in range(1, min(sheet.max_row, 10) + 1):
        found: dict[str, int] = {}
        for cell in sheet[number]:
            field = ALIASES.get(norm_header(cell.value))
            if field and field not in found:
                found[field] = cell.column
        if "phone_number" in found:
            return number, found
    raise ValueError("No phone column found in the first 10 rows")


def _sync(path: Path) -> dict[str, int]:
    import openpyxl

    mtime = path.stat().st_mtime_ns
    book = openpyxl.load_workbook(path)
    sheet = book.active
    header_row, columns = find_header(sheet)
    counts = {"created": 0, "updated": 0, "written": 0, "skipped": 0}
    changed_book = False
    for field, names in COLUMNS.items():
        if field not in columns:
            columns[field] = sheet.max_column + 1
            sheet.cell(header_row, columns[field], names[0])
            changed_book = True

    qa: dict[str, Any] = {}
    for call in sorted(db.list_rows("calls"), key=lambda c: str(c.get("recorded_at") or "")):
        if call.get("applicant_row_id") and call.get("qa_score") is not None:
            qa[call["applicant_row_id"]] = call["qa_score"]
    with db.store() as conn:
        conn.execute("create table if not exists excel_base (id text primary key, data text not null)")
        bases = {key: json.loads(data) for key, data in conn.execute("select id, data from excel_base")}
    rows = db.list_rows("applicants")
    by_code = {str(r.get("applicant_id")): r for r in rows if r.get("applicant_id") and not r.get("archived")}
    by_phone = {r.get("normalized_phone"): r for r in rows if r.get("normalized_phone") and not r.get("archived")}

    seen: set[str] = set()
    new_bases: dict[str, dict[str, str]] = {}
    for number in range(header_row + 1, sheet.max_row + 1):
        cells = {field: sheet.cell(number, column) for field, column in columns.items()}
        # formulas are the user's: never read, never overwritten (text that merely starts with "=" is data)
        values = {field: "" if cell.data_type == "f" else canon(field, cell.value) for field, cell in cells.items()}
        digits = db.normalize_phone(values["phone_number"])
        row = by_code.get(values["applicant_id"]) or by_phone.get(digits)
        is_new = row is None
        if is_new:
            if not 11 <= len(digits) <= 15:
                counts["skipped"] += any(c.value not in (None, "") for c in cells.values())
                continue
            row, created = db.upsert_lead(digits, source="OneDrive Excel")
            is_new = created
            if values["applicant_id"] and created:
                row["applicant_id"] = values["applicant_id"]
            by_phone[digits] = row
        if row["id"] in seen:  # duplicate line in the workbook: the first one is authoritative
            counts["skipped"] += 1
            continue
        seen.add(row["id"])

        base = bases.get(row["id"], {})
        patched = dict(row)
        for field in COLUMNS:
            current = db_value(patched, field, qa)
            excel = values[field]
            default = DEFAULTS.get(field)
            if default and not current and default in (excel, base.get(field)):
                current = default
            refused = False
            if field not in ("qa_score", "applicant_id") and excel != current:
                if field in base:
                    from_excel = excel != base[field] and current == base[field]
                else:
                    from_excel = bool(excel) and (not current or is_new)
                if from_excel and field == "stage" and excel in GATED_STAGES and not gate_open(patched):
                    from_excel, refused = False, True  # documents are not verified: the cell is reverted
                    current = patched.get("stage") or DEFAULTS["stage"]
                if from_excel and not (field == "phone_number" and not excel):
                    apply(patched, field, excel)
                    current = excel
            raw = cells[field].value
            formula = cells[field].data_type == "f"
            # an unreadable entry (e.g. an unknown status word) is left alone while the database has nothing
            if current != excel and not formula and (current or refused or field in base):
                cells[field].value = cell_value(field, current)
                if isinstance(cells[field].value, str):
                    cells[field].data_type = "s"  # text even when it starts with "=": never a formula
                if field in DATES and current:
                    cells[field].number_format = "yyyy-mm-dd hh:mm"
                counts["written"] += 1
                changed_book = True
            new_bases.setdefault(row["id"], {})[field] = current
        if patched != row or is_new:
            patched["updated_at"] = db.utc_now()
            # only what changed: the app may have saved this applicant since the rows were read
            db.put_row("applicants", patched if is_new else {"id": row["id"], **{k: v for k, v in patched.items() if row.get(k) != v}})
            counts["created" if is_new else "updated"] += 1

    if changed_book:
        if path.with_name("~$" + path.name).exists():
            raise PermissionError("The workbook is open in Excel: close it to receive app changes")
        handle, temp = tempfile.mkstemp(suffix=".xlsx.part", dir=path.parent)
        os.close(handle)
        try:
            book.save(temp)
            if path.stat().st_mtime_ns != mtime:
                raise PermissionError("The workbook changed during sync; retrying shortly")
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    # Bases are stored only after the file is safely written, so a locked workbook is retried.
    with db.store() as conn:
        for key, data in new_bases.items():
            conn.execute("insert or replace into excel_base (id, data) values (?, ?)", (key, json.dumps(data, ensure_ascii=False)))
    return counts


def sync() -> dict[str, Any]:
    configured = db.env("ONEDRIVE_EXCEL_PATH")
    with _lock:
        status.update(configured=bool(configured), error="")
        if not configured:
            status["error"] = "ONEDRIVE_EXCEL_PATH is not set in .env"
            return dict(status)
        path = Path(configured)
        try:
            if path.suffix.lower() != ".xlsx":
                raise ValueError("Only .xlsx workbooks are supported")
            status.update(_sync(path), last_synced=db.utc_now())
        except Exception as exc:  # noqa: BLE001 - shown in the app; the watcher keeps running
            status["error"] = f"{type(exc).__name__}: {exc}"
        return dict(status)


def watch() -> None:
    while True:
        sync()
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    print(json.dumps(sync(), indent=2))
