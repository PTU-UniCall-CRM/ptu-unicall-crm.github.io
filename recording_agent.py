"""PTU UniCall recording watcher (2026 edition).

Watches a local Windows folder for completed call recordings, analyses each file with
Gemini against the PTU Knowledge Base, writes Markdown + JSON reports, uploads the audio
and structured call intelligence (diarised transcript, sentiment, objections, QA score,
coaching tip, suggested follow-up) to Supabase, then archives the original recording.

Reliability features
  * write-completion checks: size + mtime must stay unchanged and the file must be openable
    for writing before it is read, so an active call recording is never processed mid-write;
  * exponential back-off with jitter for every network / API call;
  * SQLite ledger (processed_calls.db) so a restart or a re-dropped file never produces a
    duplicate upload, and failed cloud syncs are retried automatically;
  * structured (JSON-lines) rotating log file plus a readable console log.

The phone/PBX system must export recordings into INCOMING_DIR. This script does not guess
a vendor API or credentials.

Shared contract with supabase_setup.sql and index.html: the columns written to
public.call_recordings and the keys of the `analysis` JSON are defined in
`normalize_analysis()` / `sync_to_supabase()`; change them in all three files together.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import logging.handlers
import mimetypes
import os
import random
import re
import shutil
import socket
import sqlite3
import sys
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv

import local_server as local_db
from google import genai
from google.genai import types

try:
    from supabase import create_client
except ImportError:  # Supabase sync is optional in local-only mode.
    create_client = None

try:
    from mutagen import File as MutagenFile  # optional: exact duration of mp3/m4a/ogg/flac
except ImportError:
    MutagenFile = None

load_dotenv(Path(__file__).with_name(".env"))

ROOT = Path(__file__).resolve().parent


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default)).strip()))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


INCOMING = Path(os.getenv("INCOMING_DIR", r"C:\PTU_Call_Center\Recordings\Incoming"))
PROCESSED = Path(os.getenv("PROCESSED_DIR", r"C:\PTU_Call_Center\Recordings\Processed"))
ARCHIVE = Path(os.getenv("ARCHIVE_DIR", r"C:\PTU_Call_Center\Recordings\Archive"))
FAILED = Path(os.getenv("FAILED_DIR", r"C:\PTU_Call_Center\Recordings\Failed"))
LOG_DIR = Path(os.getenv("LOG_DIR", r"C:\PTU_Call_Center\Logs"))
LEDGER_DB = ROOT / os.getenv("LEDGER_DB", "processed_calls.db")  # absolute values stay absolute
STOP_FILE = LOG_DIR / "shift.stop"       # created by shift.py to ask the watcher to finish
HEARTBEAT = LOG_DIR / "heartbeat.txt"    # touched every loop; shift.py reads it to report health
POLL_SECONDS = _env_int("POLL_SECONDS", 10, 3)
STABLE_POLLS = _env_int("STABLE_POLLS", 3, 2)
STABLE_SECONDS = _env_int("STABLE_SECONDS", 20, 0)
MAX_FILE_MB = _env_int("MAX_FILE_MB", 250, 1)
MAX_RETRIES = _env_int("MAX_RETRIES", 5, 1)
RETRY_BASE_SECONDS = _env_int("RETRY_BASE_SECONDS", 2, 1)
RETRY_MAX_SECONDS = _env_int("RETRY_MAX_SECONDS", 90, 5)
MAX_ATTEMPTS_PER_FILE = _env_int("MAX_ATTEMPTS_PER_FILE", 3, 1)
FILE_RETRY_COOLDOWN_SECONDS = _env_int("FILE_RETRY_COOLDOWN_SECONDS", 300, 10)
RESYNC_EVERY_SECONDS = _env_int("RESYNC_EVERY_SECONDS", 300, 30)
LOG_MAX_MB = _env_int("LOG_MAX_MB", 5, 1)
LOG_BACKUPS = _env_int("LOG_BACKUPS", 10, 1)
UPLOAD_AUDIO = _env_bool("UPLOAD_AUDIO", True)
MAX_AUDIO_UPLOAD_MB = _env_int("MAX_AUDIO_UPLOAD_MB", 100, 1)
AUDIO_BUCKET = os.getenv("AUDIO_BUCKET", "call-audio").strip() or "call-audio"
LOCAL_UTC_OFFSET_HOURS = _env_int("LOCAL_UTC_OFFSET_HOURS", 5, 0)  # Asia/Tashkent
OPERATOR_FILENAME_REGEX = os.getenv("OPERATOR_FILENAME_REGEX", "").strip()  # needs (?P<operator>...)
SOURCE_MACHINE = os.getenv("SOURCE_MACHINE", os.environ.get("COMPUTERNAME", "PTU-CALL-CENTER-PC"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
# Local mode writes to local_srm.db instead of Supabase. Default unless a Supabase project is configured.
LOCAL_SRM = _env_bool("LOCAL_SRM", not SUPABASE_URL or "YOUR_PROJECT" in SUPABASE_URL)
# Set by microsip_bridge.py: (path, recorded_at) -> real caller-ID number or "".
CALLER_ID: Callable[[Path, datetime], str] | None = None
# Set by telegram_caller: (path, call start) -> matched Telegram caller dict or None.
CALLER_TELEGRAM: Callable[[Path, datetime], dict | None] | None = None
# Cloud mode only: the PC uploads audio and the cloud worker does all AI processing.
CLOUD_PIPELINE = _env_bool("CLOUD_PIPELINE", True)
SUPPORTED = {".wav", ".mp3", ".m4a", ".mp4", ".aac", ".ogg", ".flac", ".webm", ".mpga"}
MIME_BY_EXT = {
    ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
    ".mp4": "video/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
    ".flac": "audio/flac", ".webm": "audio/webm", ".mpga": "audio/mpeg",
}
LOCAL_TZ = timezone(timedelta(hours=LOCAL_UTC_OFFSET_HOURS))
REPORT_VERSION = "2.0"

# QA scorecard: five dimensions scored 0-100 by Gemini, combined with fixed weights so the
# total is reproducible and comparable between operators.
QA_WEIGHTS = {
    "greeting": 0.15,
    "needs_discovery": 0.25,
    "kb_accuracy": 0.25,
    "objection_handling": 0.20,
    "next_step": 0.15,
}
SENTIMENTS = ("Positive", "Neutral", "Hesitant", "Frustrated")
OBJECTION_CATEGORIES = (
    "tuition_fee", "ielts_exam", "dormitory", "scholarship", "location",
    "documents", "deadline", "trust", "competitor", "other",
)
# Stage values accepted by applicants.stage (see supabase_setup.sql).
STAGE_VALUES = (
    "New Application", "Contacted", "Callback Scheduled", "Documents Missing", "Docs Submitted",
    "Exam/Interview", "Contract Sent", "Admitted", "Rejected",
)
# Columns that exist even before the 2026 migration was applied (used for the safe fallback).
LEGACY_RECORDING_COLUMNS = {
    "source_hash", "file_name", "source_machine", "applicant_row_id", "applicant_code",
    "matched_phone", "recorded_at", "processed_at", "transcript", "summary", "analysis",
    "overall_quality_score", "processing_status", "cloud_sync_status",
}

for folder in (INCOMING, PROCESSED, ARCHIVE, FAILED, LOG_DIR, LEDGER_DB.parent):
    folder.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Structured, rotating logging
# ---------------------------------------------------------------------------
class JsonLineFormatter(logging.Formatter):
    """One JSON object per line: easy to grep, ship to a log platform, or load into Excel."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "machine": SOURCE_MACHINE,
        }
        ctx = getattr(record, "ctx", None)
        if isinstance(ctx, dict):
            payload.update(ctx)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class RedactPhones(logging.Filter):
    """Recording file names and error text can carry phone numbers; logs keep only the last two digits."""

    def filter(self, record: logging.LogRecord) -> bool:
        def hide(value):
            return re.sub(r"(?<![0-9a-fA-F-])\+?\d{7,13}(\d\d)(?![0-9a-fA-F-])", r"***\1", value) if isinstance(value, str) else value

        record.msg, record.args = hide(record.getMessage()), ()
        if isinstance(getattr(record, "ctx", None), dict):
            record.ctx = {key: hide(value) for key, value in record.ctx.items()}
        return True


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("ptu-recording-agent")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    rotating = logging.handlers.RotatingFileHandler(
        LOG_DIR / "recording_agent.jsonl",
        maxBytes=LOG_MAX_MB * 1024 * 1024,
        backupCount=LOG_BACKUPS,
        encoding="utf-8",
    )
    rotating.setFormatter(JsonLineFormatter())
    logger.addFilter(RedactPhones())
    logger.addHandler(console)
    logger.addHandler(rotating)
    return logger


log = configure_logging()

PROMPT = r"""
You are the call-quality and student-journey analyst for PTU (Pharmaceutical
Technology University). Analyse the attached recorded university admissions
call. The call may include Uzbek, Russian, English, or a mixture. Preserve the
original spoken language in the transcript. Do not silently translate, invent,
or fill gaps. Distinguish clearly between what was actually said and your
interpretation. If speech is unclear, mark it [unclear] rather than guessing.

Return ONLY valid JSON matching the structure below. Identify speakers neutrally
as "Operator" (the PTU staff member) and "Applicant" (the student, parent or other
caller); do not guess identity, age, gender, nationality or other personal
attributes. Only extract an applicant name, applicant ID, or phone number when it
is explicitly spoken and clear.

Reference moment of the recording: {{RECORDED_AT}} (local time zone UTC{{UTC_OFFSET}}).
Use it to resolve spoken dates such as "tomorrow at five".

Required JSON structure:
{
  "detected_language": "UZ or RU or EN (the main language of the call)",
  "language": "Uzbek/Russian/English/Mixed/Unknown",
  "duration_seconds": 0,
  "transcript": "faithful full transcript, original language, one line per turn: 'Operator: ...' / 'Applicant: ...'",
  "transcript_segments": [
    {"speaker": "Operator or Applicant", "start_sec": 0.0, "end_sec": 0.0, "text": "what was said", "tags": ["objection categories raised in this turn, if any"]}
  ],
  "applicant_reference": {
    "applicant_code": "exact spoken applicant ID or empty string",
    "applicant_name": "explicitly spoken name or empty string",
    "phone_number": "explicit spoken number or empty string"
  },
  "call_summary": {
    "language": "UZ or RU or EN (same language as the call)",
    "text": "2-3 sentence summary written IN THE CALL LANGUAGE",
    "bullets": ["up to 5 executive bullet points, written IN THE CALL LANGUAGE"]
  },
  "sentiment": "Positive or Neutral or Hesitant or Frustrated (the applicant's overall attitude)",
  "detected_program": "programme the applicant is interested in, or empty string",
  "key_objections": [
    {"category": "tuition_fee|ielts_exam|dormitory|scholarship|location|documents|deadline|trust|competitor|other", "detail": "what exactly worried the applicant", "quote": "short quote or paraphrase", "timestamp_sec": 0.0, "handled": true}
  ],
  "qa_score": {
    "greeting": 0,
    "needs_discovery": 0,
    "kb_accuracy": 0,
    "objection_handling": 0,
    "next_step": 0,
    "notes": {
      "greeting": "one short observable reason",
      "needs_discovery": "one short observable reason",
      "kb_accuracy": "one short observable reason",
      "objection_handling": "one short observable reason",
      "next_step": "one short observable reason"
    },
    "at_risk": false,
    "risk_reason": "why PTU may lose this applicant, in the call language, or empty string",
    "recovery_script": "exact words the operator should say on the callback, in the call language (UZ, RU or EN), or empty string",
    "trust_events": [
      {"type": "hesitation or trust_drop or competitor", "topic": "tuition_fee|ielts_exam|accreditation|visa_recognition|other", "competitor": "university name or empty string", "timestamp_sec": 0.0, "quote": "exact words from the call", "reason": "why this is a hesitation / what the operator did that reduced trust"}
    ],
    "recovery_messages": {"uz": "trust-rebuilding script in Uzbek or empty string", "ru": "same in Russian", "en": "same in English"}
  },
  "coaching_tip": "ONE specific, respectful, actionable coaching tip for the operator, in the call language",
  "extracted_next_followup": {
    "callback_at": "ISO-8601 date-time with offset if a callback time was agreed or clearly implied, else null",
    "when_text": "the spoken time expression, or empty string",
    "suggested_stage": "one of: New Application, Contacted, Callback Scheduled, Documents Missing, Docs Submitted, Exam/Interview, or empty string",
    "action": "what the operator must do next",
    "confidence": 0.0
  },
  "call_outcome": "one of: interested, callback, documents_needed, information_given, not_interested, unresolved, other",
  "student_intent": "hot/warm/cold/unclear",
  "programme_interest": "programme or undecided",
  "student_needs": ["specific needs, questions or requested support"],
  "key_information_communicated": ["what the operator actually told the caller"],
  "unanswered_questions": ["questions not answered or requiring escalation"],
  "objections_and_barriers": ["fees, requirements, timing, trust, documents or other barriers actually raised"],
  "commitments": [
    {"speaker": "Applicant or Operator", "commitment": "specific promise", "deadline": "spoken deadline or not stated"}
  ],
  "follow_up_actions": [
    {"team": "call_center or admissions", "action": "specific actionable task", "priority": "Urgent/High/Normal/Low", "due_description": "explicit deadline or suggested timing clearly labelled as a suggestion"}
  ],
  "call_quality": {
    "strengths": ["observable strengths"],
    "coaching_feedback": ["specific, respectful, observable coaching suggestions"]
  },
  "knowledge_base_gaps": [
    {"question": "caller question", "why_not_answered": "what was missing or uncertain", "suggested_kb_entry": "exact content PTU should verify and publish"}
  ],
  "compliance_and_risk_flags": [
    {"severity": "critical/high/medium/low", "issue": "specific observable statement or risk", "evidence": "short paraphrase or timestamp if possible", "corrective_action": "what should happen"}
  ],
  "system_recommendations": [
    {
      "section": "Call Center Operations / Admissions / Knowledge Base / Programme Information / Student Finance / Marketing / Website / CRM & Data Quality / Student Experience / Management & QA",
      "priority": "critical/high/medium/low",
      "recommendation": "specific system-level improvement supported by this call",
      "evidence": "brief evidence from this call; do not include unnecessary personal data",
      "recommended_change": "concrete change to workflow, script, policy content, screen, training or service",
      "expected_impact": "measurable operational or student-experience impact",
      "suggested_owner": "team responsible",
      "success_measure": "measurable KPI or audit check"
    }
  ],
  "comments_to_sections": [
    {
      "section": "exact PTU system section that needs attention",
      "severity": "critical/high/medium/low",
      "comment": "direct, evidence-based comment for that section owner",
      "recommended_change": "what to fix or investigate",
      "owner": "Call Center / Admissions / IT / Marketing / Finance / Academic team / Management"
    }
  ]
}

Lead-Saving Quality scoring rules: five sales steps, each 0-100.
- greeting (Greeting & Rapport): the operator greets, names PTU and themselves, is warm and clear, and uses the caller's language.
- needs_discovery (Needs & IELTS/Program Discovery): asks about programme, English level/IELTS, documents, timing and motivation.
- kb_accuracy (Accurate PTU Answers): every fee, scholarship, IELTS requirement, deadline, document list or programme claim is
  checked against the Knowledge Base below. Correct claims score high; contradictions score low; claims that cannot be verified
  are flagged in compliance_and_risk_flags as "requires verification" and are not declared wrong.
- objection_handling (Objection Handling & Value Framing): each objection is acknowledged, answered with Knowledge Base facts,
  framed around the value to this applicant, and checked for resolution.
- next_step (Next-Step Commitment / Callback Lock): ends with a next step the applicant agreed to, with a date and time.

Set at_risk to true when a real conversation leaves PTU likely to lose the applicant: an unresolved objection, a hesitant or
frustrated caller, or no agreed next step. Then fill risk_reason and a recovery_script of 2-4 sentences that uses only
Knowledge Base facts, answers that exact concern and asks for a specific callback time.

trust_events: list every moment where the applicant (a) hesitates or doubts (tuition, IELTS, accreditation, visa or diploma
recognition) = "hesitation"; (b) loses trust because of a vague answer, defensive tone or pushiness = "trust_drop"; (c) names a
competing university such as WIUT, INHA, Webster, Turin Polytechnic or New Uzbekistan University = "competitor". Quote the real
words with their timestamp. Whenever the list is not empty, fill recovery_messages: a 2-4 sentence script in each of the three
languages that rebuilds trust, uses only Knowledge Base facts, promises to confirm anything the Knowledge Base does not cover
and never criticises a competitor.

Do not reward unsupported promises. Be fair: a short or poor-quality recording may not support a reliable score; say so in
coaching_tip. Never invent timestamps: use 0.0 when timing cannot be determined. If the call has no real conversation
(voicemail, silence), return empty arrays and score every dimension 0.

PTU OFFICIAL KNOWLEDGE BASE (provided for checking, not for inventing):
{{KNOWLEDGE_BASE}}

Analyse only the attached recording and the official text above. Do not infer that the caller has been admitted or that a
payment has been made unless this is explicitly verified in the call.
"""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_stem(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    return stem[:90] or "call_recording"


def normalize_id(value: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"^id[\s:#-]*", "", str(value or "").strip(), flags=re.I)).lower()


normalize_phone = local_db.normalize_phone


def atomic_write_text(path: Path, content: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def to_float(value: Any, default: float | None = None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and number not in (float("inf"), float("-inf")) else default


def clamp_score(value: Any) -> int:
    number = to_float(value, 0.0) or 0.0
    return int(round(max(0.0, min(100.0, number))))


# ---------------------------------------------------------------------------
# Exponential back-off
# ---------------------------------------------------------------------------
T = TypeVar("T")


class TransientError(Exception):
    """Raised for failures that are worth retrying (for example an unparsable model reply)."""


def error_status(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    return value if isinstance(value, int) else None


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, TransientError):
        return True
    if isinstance(exc, (FileNotFoundError, PermissionError, KeyboardInterrupt)):
        return False
    status = error_status(exc)
    if status is not None:
        return status in (408, 409, 425, 429) or status >= 500
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout, socket.gaierror)):
        return True
    module = type(exc).__module__ or ""
    name = type(exc).__name__
    if module.startswith(("httpx", "httpcore", "requests", "urllib3", "websockets")):
        return any(token in name for token in ("Timeout", "Connect", "Read", "Write", "Network", "Protocol", "Remote", "Pool"))
    message = str(exc).lower()
    return any(token in message for token in (
        "timed out", "timeout", "temporarily", "unavailable", "overloaded", "rate limit",
        "resource_exhausted", "deadline_exceeded", "connection reset", "connection aborted",
        "connection refused", "bad gateway", "service unavailable", "try again",
    ))


def retry_call(func: Callable[..., T], *args: Any, what: str = "operation", **kwargs: Any) -> T:
    """Call func with exponential back-off + jitter. Non-retryable errors propagate at once."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return func(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - classified below
            if attempt >= MAX_RETRIES or not is_retryable(exc):
                raise
            delay = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** (attempt - 1)))
            delay += random.uniform(0, delay * 0.25)
            log.warning(
                "%s failed (attempt %s/%s): %s - retrying in %.1fs", what, attempt, MAX_RETRIES, exc, delay,
                extra={"ctx": {"event": "retry", "operation": what, "attempt": attempt, "delay_seconds": round(delay, 1)}},
            )
            time.sleep(delay)


# ---------------------------------------------------------------------------
# SQLite ledger: processed_calls.db
# ---------------------------------------------------------------------------
class Ledger:
    """Local record of every recording ever seen, keyed by the SHA-256 of its content."""

    def __init__(self, path: Path):
        self.path = path
        self.conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            """
            create table if not exists processed_calls (
              source_hash text primary key,
              file_name text not null,
              size_bytes integer not null default 0,
              status text not null,
              attempts integer not null default 0,
              report_stem text not null default '',
              cloud_sync_status text not null default '',
              audio_path text not null default '',
              last_error text not null default '',
              next_retry_at real not null default 0,
              first_seen_at text not null,
              updated_at text not null
            )
            """
        )
        self.conn.execute("create index if not exists processed_calls_status_idx on processed_calls (status, cloud_sync_status)")
        self.conn.commit()

    def get(self, source_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("select * from processed_calls where source_hash = ?", (source_hash,)).fetchone()

    def begin_attempt(self, source_hash: str, file_name: str, size_bytes: int) -> int:
        now = utc_now()
        self.conn.execute(
            """
            insert into processed_calls (source_hash, file_name, size_bytes, status, attempts, first_seen_at, updated_at)
            values (?, ?, ?, 'processing', 1, ?, ?)
            on conflict(source_hash) do update set
              attempts = attempts + 1, status = 'processing', file_name = excluded.file_name, updated_at = excluded.updated_at
            """,
            (source_hash, file_name, size_bytes, now, now),
        )
        self.conn.commit()
        row = self.get(source_hash)
        return int(row["attempts"]) if row else 1

    def mark_completed(self, source_hash: str, report_stem: str, cloud_sync_status: str, audio_path: str = "") -> None:
        self.conn.execute(
            """
            update processed_calls set status = 'completed', report_stem = ?, cloud_sync_status = ?,
              audio_path = ?, last_error = '', next_retry_at = 0, updated_at = ? where source_hash = ?
            """,
            (report_stem, cloud_sync_status, audio_path, utc_now(), source_hash),
        )
        self.conn.commit()

    def mark_failed(self, source_hash: str, error: str, final: bool) -> None:
        retry_at = 0.0 if final else time.time() + FILE_RETRY_COOLDOWN_SECONDS
        self.conn.execute(
            "update processed_calls set status = ?, last_error = ?, next_retry_at = ?, updated_at = ? where source_hash = ?",
            ("failed" if final else "retry_wait", error[:2000], retry_at, utc_now(), source_hash),
        )
        self.conn.commit()

    def set_cloud_status(self, source_hash: str, status: str, audio_path: str = "") -> None:
        self.conn.execute(
            "update processed_calls set cloud_sync_status = ?, audio_path = case when ? <> '' then ? else audio_path end, updated_at = ? where source_hash = ?",
            (status, audio_path, audio_path, utc_now(), source_hash),
        )
        self.conn.commit()

    def pending_cloud_sync(self) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "select * from processed_calls where status = 'completed' and cloud_sync_status = 'sync_failed' order by updated_at limit 50"
        ))

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass


# ---------------------------------------------------------------------------
# Write-completion / file-lock checks
# ---------------------------------------------------------------------------
def can_open_for_write(path: Path) -> bool:
    """On Windows a recorder that still holds the file blocks this; no data is modified."""
    try:
        with path.open("rb+"):
            return True
    except (PermissionError, OSError):
        return False


class StabilityTracker:
    """A file is stable when size and mtime stay unchanged for STABLE_POLLS polls and
    STABLE_SECONDS seconds, and no other process still holds it open for writing."""

    def __init__(self) -> None:
        self.seen: dict[str, tuple[int, int, int, float]] = {}

    def check(self, path: Path) -> bool:
        stat = path.stat()
        key = str(path)
        signature = (stat.st_size, stat.st_mtime_ns)
        previous = self.seen.get(key)
        now = time.time()
        if previous is None or (previous[0], previous[1]) != signature:
            self.seen[key] = (signature[0], signature[1], 0, now)
            return False
        polls = previous[2] + 1
        self.seen[key] = (signature[0], signature[1], polls, previous[3])
        if stat.st_size <= 0 or polls < STABLE_POLLS:
            return False
        if now - previous[3] < STABLE_SECONDS or now - stat.st_mtime < STABLE_SECONDS:
            return False
        return can_open_for_write(path)

    def forget(self, path: Path) -> None:
        self.seen.pop(str(path), None)


def wait_until_stable(path: Path, timeout_seconds: int = 180) -> bool:
    """Blocking variant used by --once: poll until the file stops changing or the timeout hits."""
    tracker = StabilityTracker()
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            if tracker.check(path):
                return True
        except FileNotFoundError:
            return False
        time.sleep(min(POLL_SECONDS, 3))
    return False


# ---------------------------------------------------------------------------
# Gemini analysis
# ---------------------------------------------------------------------------
def parse_json_response(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Gemini response did not contain a JSON object.")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("Gemini response JSON root was not an object.")
    return data


def audio_duration_seconds(path: Path) -> float | None:
    try:
        if path.suffix.lower() == ".wav":
            with wave.open(str(path), "rb") as handle:
                frames, rate = handle.getnframes(), handle.getframerate()
                return round(frames / float(rate), 2) if rate else None
        if MutagenFile is not None:
            info = MutagenFile(str(path))
            length = getattr(getattr(info, "info", None), "length", None)
            return round(float(length), 2) if length else None
    except Exception as exc:  # noqa: BLE001 - duration is optional metadata
        log.debug("Could not read audio duration for %s: %s", path.name, exc)
    return None


def recorded_at_for(path: Path) -> datetime:
    """Prefer a timestamp embedded in the file name (YYYYMMDD_HHMMSS); fall back to mtime."""
    match = re.search(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[-_ T.]?(\d{2})[-_.:]?(\d{2})[-_.:]?(\d{2})", path.stem)
    if match:
        try:
            year, month, day, hour, minute, second = (int(part) for part in match.groups())
            return datetime(year, month, day, hour, minute, second, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def filename_phone(path: Path) -> str:
    """Phone number written into the file name by the recorder; timestamps are not phone numbers."""
    stem = re.sub(r"20\d{2}[-_.]?\d{2}[-_.]?\d{2}[-_ T.]?\d{2}[-_.:]?\d{2}[-_.:]?\d{2}", " ", path.stem)
    for run in re.findall(r"\d{9,15}", stem):
        number = normalize_phone(run)
        if len(number) >= 11:
            return number
    return ""


def operator_from_filename(path: Path) -> str:
    fallback = os.getenv("OPERATOR_NAME", "").strip()  # one operator per workstation
    if not OPERATOR_FILENAME_REGEX:
        return fallback
    try:
        match = re.search(OPERATOR_FILENAME_REGEX, path.stem)
    except re.error:
        log.warning("OPERATOR_FILENAME_REGEX is not a valid regular expression; ignoring it.")
        return ""
    return (match.group("operator").strip() if match and "operator" in match.groupdict() and match.group("operator") else fallback)


def _gemini_state_name(uploaded: Any) -> str:
    state = getattr(uploaded, "state", None)
    return getattr(state, "name", str(state or "")).upper()


def gemini_analyse(path: Path, knowledge_base: str, recorded_at: datetime) -> dict[str, Any]:
    if not GEMINI_API_KEY or GEMINI_API_KEY.startswith("replace_with"):
        raise RuntimeError("Set a valid GEMINI_API_KEY in the .env file.")
    client = genai.Client(api_key=GEMINI_API_KEY)
    with gemini_file(client, path) as uploaded:
        local_stamp = recorded_at.astimezone(LOCAL_TZ).isoformat(timespec="seconds")
        prompt = (
            PROMPT.replace("{{KNOWLEDGE_BASE}}", knowledge_base[:18000] or "No approved Knowledge Base was supplied. Do not infer policy.")
            .replace("{{RECORDED_AT}}", local_stamp)
            .replace("{{UTC_OFFSET}}", f"{LOCAL_UTC_OFFSET_HOURS:+d}")
        )

        def generate() -> dict[str, Any]:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[uploaded, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                    max_output_tokens=16384,
                ),
            )
            try:
                text = response.text or ""
            except Exception as exc:  # blocked / empty candidates
                raise TransientError(f"Gemini returned no text: {exc}") from exc
            try:
                return parse_json_response(text)
            except (ValueError, json.JSONDecodeError) as exc:
                raise TransientError(f"Gemini returned malformed JSON: {exc}") from exc

        return retry_call(generate, what="Gemini analysis")


@contextlib.contextmanager
def gemini_file(client, path: Path):
    """Upload audio to the Gemini Files API, wait until it is usable, always remove it afterwards."""
    mime = MIME_BY_EXT.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    uploaded = None
    try:
        uploaded = retry_call(
            client.files.upload, file=str(path), config=types.UploadFileConfig(mime_type=mime), what="Gemini file upload",
        )
        # Audio uploads may be processed asynchronously by the Files API.
        for _ in range(90):
            state_name = _gemini_state_name(uploaded)
            if not state_name or state_name == "ACTIVE":
                break
            if state_name == "FAILED":
                raise RuntimeError("Gemini file processing failed.")
            time.sleep(2)
            uploaded = retry_call(client.files.get, name=uploaded.name, what="Gemini file status")
        else:
            raise TransientError("Gemini file was not ACTIVE after 180 seconds.")
        yield uploaded
    finally:
        if uploaded is not None:
            try:
                client.files.delete(name=uploaded.name)
            except Exception as exc:  # noqa: BLE001 - a temp-file cleanup failure must not fail the report
                log.warning("Could not remove temporary Gemini upload %s: %s", getattr(uploaded, "name", "?"), exc)


def load_knowledge_base(db=None) -> str:
    """Use the admin-published shared KB first; fall back to the local approved copy."""
    if db is not None:
        try:
            response = retry_call(
                lambda: db.table("app_settings").select("value").eq("key", "knowledge_base").limit(1).execute(),
                what="Knowledge Base fetch",
            )
            rows = response.data or []
            shared_value = rows[0].get("value", "") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else ""
            if str(shared_value).strip():
                log.info("Using the shared Supabase Knowledge Base for call analysis.")
                return str(shared_value).strip()
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not retrieve the shared Knowledge Base; using local fallback: %s", exc)

    kb_file = ROOT / "PTU_KNOWLEDGE_BASE.txt"
    if kb_file.exists():
        log.warning("Using local PTU_KNOWLEDGE_BASE.txt. Confirm it is the current approved policy version.")
        return kb_file.read_text(encoding="utf-8")
    log.warning("No PTU Knowledge Base is configured. Policy claims will be flagged for verification.")
    return ""


# ---------------------------------------------------------------------------
# Normalisation of the model output into the shared contract
# ---------------------------------------------------------------------------
_LANGUAGE_MAP = {
    "uz": "UZ", "uzb": "UZ", "uzbek": "UZ", "o'zbek": "UZ", "oʻzbek": "UZ", "o‘zbek": "UZ", "узбекский": "UZ",
    "ru": "RU", "rus": "RU", "russian": "RU", "русский": "RU",
    "en": "EN", "eng": "EN", "english": "EN", "английский": "EN",
}
_SENTIMENT_MAP = {
    "positive": "Positive", "pos": "Positive", "happy": "Positive", "satisfied": "Positive",
    "neutral": "Neutral", "mixed": "Neutral", "unclear": "Neutral",
    "hesitant": "Hesitant", "uncertain": "Hesitant", "worried": "Hesitant", "doubtful": "Hesitant", "negative": "Hesitant",
    "frustrated": "Frustrated", "angry": "Frustrated", "annoyed": "Frustrated", "upset": "Frustrated",
}
_OBJECTION_ALIASES = {
    "tuition": "tuition_fee", "fee": "tuition_fee", "fees": "tuition_fee", "price": "tuition_fee", "payment": "tuition_fee",
    "ielts": "ielts_exam", "exam": "ielts_exam", "english": "ielts_exam", "entrance": "ielts_exam",
    "dorm": "dormitory", "dormitory": "dormitory", "housing": "dormitory", "accommodation": "dormitory",
    "scholarship": "scholarship", "grant": "scholarship", "discount": "scholarship",
    "location": "location", "distance": "location", "address": "location",
    "document": "documents", "documents": "documents", "papers": "documents",
    "deadline": "deadline", "timing": "deadline", "date": "deadline",
    "trust": "trust", "accreditation": "trust", "recognition": "trust", "competitor": "competitor",
}


def normalize_language(value: Any) -> str | None:
    key = str(value or "").strip().lower()
    if key in _LANGUAGE_MAP:
        return _LANGUAGE_MAP[key]
    for token, code in _LANGUAGE_MAP.items():
        if len(token) > 2 and token in key:
            return code
    return None


def normalize_sentiment(value: Any) -> str:
    return _SENTIMENT_MAP.get(str(value or "").strip().lower(), "Neutral")


def normalize_objection_category(value: Any) -> str:
    key = re.sub(r"[^a-z_ ]", "", str(value or "").strip().lower()).replace(" ", "_")
    if key in OBJECTION_CATEGORIES:
        return key
    for token, category in _OBJECTION_ALIASES.items():
        if token in key:
            return category
    return "other"


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def segments_from_transcript(transcript: str) -> list[dict[str, Any]]:
    """Fallback when the model returned no timed segments: split 'Speaker: text' lines."""
    segments: list[dict[str, Any]] = []
    for line in str(transcript or "").splitlines():
        match = re.match(r"^\s*(operator|applicant|student|parent|caller|оператор|абитуриент|talaba|abituriyent)\s*[:\-]\s*(.+)$", line, re.I)
        if not match:
            continue
        speaker = "Operator" if match.group(1).lower() in {"operator", "оператор"} else "Applicant"
        segments.append({"speaker": speaker, "start_sec": None, "end_sec": None, "text": match.group(2).strip(), "tags": []})
    return segments


def normalize_segments(raw: Any, transcript: str) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for item in _as_list(raw):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        speaker_raw = str(item.get("speaker") or "").strip().lower()
        speaker = "Operator" if speaker_raw.startswith(("operator", "оператор", "agent", "staff")) else "Applicant"
        start = to_float(item.get("start_sec"))
        end = to_float(item.get("end_sec"))
        tags = []
        for tag in _as_list(item.get("tags")):
            category = normalize_objection_category(tag)
            if category not in tags:
                tags.append(category)
        segments.append({
            "speaker": speaker,
            "start_sec": round(start, 2) if start is not None and start >= 0 else None,
            "end_sec": round(end, 2) if end is not None and end >= 0 else None,
            "text": text,
            "tags": tags,
        })
    if not segments:
        segments = segments_from_transcript(transcript)
    if segments and all(seg["start_sec"] is not None for seg in segments):
        segments.sort(key=lambda seg: seg["start_sec"])
    return segments


TRUST_TYPES = ("hesitation", "trust_drop", "competitor")
# Safety net for competitor names the model left out of trust_events.
COMPETITORS = {
    "WIUT": r"\bwiut\b|westminster|вестминстер|vestminster",
    "INHA": r"\binha\b|\bинха\b",
    "Webster": r"webster|вебстер",
    "Turin": r"\bturin\b|турин",
    "New Uzbekistan University": r"new uzbekistan univ|новый узбекистан|yangi o.?zbekiston",
}


def normalize_trust_events(raw: Any, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def seconds(value: Any) -> float | None:
        number = to_float(value)
        return round(number, 2) if number is not None and number >= 0 else None

    events = []
    for item in _as_list(raw):
        if isinstance(item, dict) and item.get("type") in TRUST_TYPES:
            events.append({
                "type": item["type"], "timestamp_sec": seconds(item.get("timestamp_sec")),
                **{key: str(item.get(key) or "").strip() for key in ("topic", "competitor", "quote", "reason")},
            })
    for name, pattern in COMPETITORS.items():
        if any(re.search(pattern, event["competitor"], re.I) for event in events):
            continue
        for seg in segments:
            if seg["speaker"] == "Applicant" and re.search(pattern, seg["text"], re.I):
                events.append({"type": "competitor", "timestamp_sec": seg["start_sec"], "topic": "other",
                               "competitor": name, "quote": seg["text"][:200], "reason": ""})
                break
    return events


def normalize_followup(raw: Any, recorded_at: datetime) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    callback_at = None
    candidate = str(data.get("callback_at") or "").strip()
    if candidate:
        try:
            parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=LOCAL_TZ)
            parsed = parsed.astimezone(timezone.utc)
            if parsed >= recorded_at - timedelta(minutes=5):  # a callback in the past is meaningless
                callback_at = parsed.isoformat()
        except ValueError:
            callback_at = None
    stage = str(data.get("suggested_stage") or "").strip()
    return {
        "callback_at": callback_at,
        "when_text": str(data.get("when_text") or "").strip(),
        "suggested_stage": stage if stage in STAGE_VALUES else "",
        "action": str(data.get("action") or "").strip(),
        "confidence": max(0.0, min(1.0, to_float(data.get("confidence"), 0.0) or 0.0)),
    }


def lead_at_risk(breakdown: dict[str, int], total: int, sentiment: str, objections: list[dict[str, Any]], model_flag: bool) -> bool:
    """All-zero scores mean there was no conversation."""
    if not any(breakdown.values()):
        return False
    unresolved = any(not item["handled"] for item in objections)
    return model_flag or total < 60 or breakdown["next_step"] < 50 or (unresolved and sentiment in ("Hesitant", "Frustrated"))


def normalize_analysis(analysis: dict[str, Any], recorded_at: datetime, measured_duration: float | None = None) -> dict[str, Any]:
    """Return the analysis with the canonical 2026 keys guaranteed (and legacy keys kept)."""
    result = dict(analysis)
    transcript = str(result.get("transcript") or "")

    detected = normalize_language(result.get("detected_language")) or normalize_language(result.get("language"))
    summary_obj = result.get("call_summary") if isinstance(result.get("call_summary"), dict) else {}
    summary_text = str(summary_obj.get("text") or result.get("summary") or "").strip()
    bullets = [str(item).strip() for item in _as_list(summary_obj.get("bullets")) if str(item).strip()][:5]
    result["call_summary"] = {
        "language": normalize_language(summary_obj.get("language")) or detected,
        "text": summary_text,
        "bullets": bullets,
    }
    result["summary"] = summary_text  # legacy key used by older report viewers
    result["detected_language"] = detected
    result["sentiment"] = normalize_sentiment(result.get("sentiment"))
    result["detected_program"] = str(result.get("detected_program") or result.get("programme_interest") or "").strip()
    if result["detected_program"].lower() in {"undecided", "unknown", "none", "n/a", "not clear"}:
        result["detected_program"] = ""

    objections = []
    for item in _as_list(result.get("key_objections")):
        if isinstance(item, str):
            item = {"category": item, "detail": item}
        if not isinstance(item, dict):
            continue
        timestamp = to_float(item.get("timestamp_sec"))
        objections.append({
            "category": normalize_objection_category(item.get("category") or item.get("detail")),
            "detail": str(item.get("detail") or "").strip(),
            "quote": str(item.get("quote") or "").strip(),
            "timestamp_sec": round(timestamp, 2) if timestamp is not None and timestamp >= 0 else None,
            "handled": bool(item.get("handled")),
        })
    result["key_objections"] = objections

    qa_raw = result.get("qa_score") if isinstance(result.get("qa_score"), dict) else {}
    breakdown = {dimension: clamp_score(qa_raw.get(dimension)) for dimension in QA_WEIGHTS}
    notes_raw = qa_raw.get("notes") if isinstance(qa_raw.get("notes"), dict) else {}
    total = int(round(sum(breakdown[dimension] * weight for dimension, weight in QA_WEIGHTS.items())))
    result["qa_score"] = {
        "total": total,
        **breakdown,
        "notes": {dimension: str(notes_raw.get(dimension) or "").strip() for dimension in QA_WEIGHTS},
        "at_risk": lead_at_risk(breakdown, total, result["sentiment"], objections, qa_raw.get("at_risk") is True),
        "risk_reason": str(qa_raw.get("risk_reason") or "").strip(),
        "recovery_script": str(qa_raw.get("recovery_script") or "").strip(),
    }

    quality = result.get("call_quality") if isinstance(result.get("call_quality"), dict) else {}
    coaching_feedback = [str(item).strip() for item in _as_list(quality.get("coaching_feedback")) if str(item).strip()]
    result["call_quality"] = {
        "overall_score": total,
        "dimension_scores": dict(breakdown),
        "strengths": [str(item).strip() for item in _as_list(quality.get("strengths")) if str(item).strip()],
        "coaching_feedback": coaching_feedback,
    }
    result["coaching_tip"] = str(result.get("coaching_tip") or (coaching_feedback[0] if coaching_feedback else "")).strip()

    segments = normalize_segments(result.get("transcript_segments"), transcript)
    result["transcript_segments"] = segments
    trust = normalize_trust_events(qa_raw.get("trust_events"), segments)
    messages = qa_raw.get("recovery_messages") if isinstance(qa_raw.get("recovery_messages"), dict) else {}
    result["qa_score"]["trust_events"] = trust
    result["qa_score"]["recovery_messages"] = {lang: str(messages.get(lang) or "").strip() for lang in ("uz", "ru", "en")}
    if any(event["type"] == "trust_drop" for event in trust):
        result["qa_score"]["at_risk"] = True
    if not transcript and segments:
        result["transcript"] = "\n".join(f"{seg['speaker']}: {seg['text']}" for seg in segments)
    model_duration = to_float(result.get("duration_seconds"))
    last_end = max((seg["end_sec"] or 0.0 for seg in segments), default=0.0)
    result["duration_seconds"] = measured_duration or model_duration or (last_end or None)
    result["extracted_next_followup"] = normalize_followup(result.get("extracted_next_followup"), recorded_at)

    ref = result.get("applicant_reference") if isinstance(result.get("applicant_reference"), dict) else {}
    result["applicant_reference"] = {
        "applicant_code": str(ref.get("applicant_code") or "").strip(),
        "applicant_name": str(ref.get("applicant_name") or "").strip(),
        "phone_number": str(ref.get("phone_number") or "").strip(),
    }
    for key in (
        "student_needs", "key_information_communicated", "unanswered_questions", "objections_and_barriers",
        "commitments", "follow_up_actions", "knowledge_base_gaps", "compliance_and_risk_flags",
        "system_recommendations", "comments_to_sections",
    ):
        result[key] = _as_list(result.get(key))
    return result


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def build_markdown(report: dict[str, Any]) -> str:
    def bullets(values: Any, empty: str = "None recorded.") -> str:
        if not isinstance(values, list) or not values:
            return f"- {empty}"
        lines = []
        for item in values:
            if isinstance(item, dict):
                parts = [f"**{k.replace('_', ' ').title()}:** {v}" for k, v in item.items() if v not in (None, "", [])]
                lines.append("- " + " · ".join(parts))
            else:
                lines.append(f"- {item}")
        return "\n".join(lines)

    quality = report.get("call_quality") or {}
    qa = report.get("qa_score") or {}
    ref = report.get("applicant_reference") or {}
    call_summary = report.get("call_summary") or {}
    followup = report.get("extracted_next_followup") or {}
    transcript_lines = []
    for seg in report.get("transcript_segments") or []:
        start = seg.get("start_sec")
        stamp = f"[{int(start // 60):02d}:{int(start % 60):02d}] " if isinstance(start, (int, float)) else ""
        tags = f" _({', '.join(seg['tags'])})_" if seg.get("tags") else ""
        transcript_lines.append(f"- {stamp}**{seg.get('speaker', '')}:** {seg.get('text', '')}{tags}")
    sections = [
        f"# PTU Call Analysis — {report.get('summary', 'Recorded call') or 'Recorded call'}",
        f"\n**Source file:** {report.get('source_file', '')}  \n**Recorded at:** {report.get('recorded_at', '')}  \n**Language:** {report.get('detected_language') or report.get('language', 'Unknown')}  \n**Operator:** {report.get('operator_name') or 'Not identified'}  \n**Applicant reference (as spoken):** {ref.get('applicant_code') or 'Not identified'}  \n**AI processing:** {report.get('processed_at', '')}",
        "\n## Executive summary\n" + str(call_summary.get("text") or report.get("summary") or "No summary returned.") + "\n\n" + bullets(call_summary.get("bullets"), "No bullet points."),
        f"\n**Sentiment:** {report.get('sentiment', 'Neutral')}  \n**Programme:** {report.get('detected_program') or 'Not clear'}  \n**Call outcome:** {report.get('call_outcome', 'unresolved')}  \n**Student intent:** {report.get('student_intent', 'unclear')}",
        "\n## Key objections\n" + bullets(report.get("key_objections")),
        f"\n## QA scorecard — {qa.get('total', 'n/a')}/100\n" + bullets([{"dimension": k, "score": qa.get(k), "note": (qa.get("notes") or {}).get(k, "")} for k in QA_WEIGHTS]) + f"\n\n**Coaching tip:** {report.get('coaching_tip') or 'None'}",
        "\n## Suggested next follow-up\n" + bullets([followup] if any(followup.values()) else [], "No follow-up detected."),
        "\n## Student needs\n" + bullets(report.get("student_needs")),
        "\n## Information communicated\n" + bullets(report.get("key_information_communicated")),
        "\n## Questions requiring an answer\n" + bullets(report.get("unanswered_questions")),
        "\n## Objections and barriers\n" + bullets(report.get("objections_and_barriers")),
        "\n## Commitments made\n" + bullets(report.get("commitments")),
        "\n## Follow-up actions\n" + bullets(report.get("follow_up_actions")),
        f"\n## Call quality\n**Overall score:** {quality.get('overall_score', 'Not scored')}/100",
        "\n### Strengths\n" + bullets(quality.get("strengths")),
        "\n### Coaching feedback\n" + bullets(quality.get("coaching_feedback")),
        "\n## Knowledge-base gaps\n" + bullets(report.get("knowledge_base_gaps")),
        "\n## Compliance and risk flags\n" + bullets(report.get("compliance_and_risk_flags")),
        "\n## System-wide recommendations\n" + bullets(report.get("system_recommendations")),
        "\n## Comments to PTU system sections\n" + bullets(report.get("comments_to_sections")),
        "\n## Transcript\n\n" + ("\n".join(transcript_lines) if transcript_lines else str(report.get("transcript", "Transcript not returned."))),
        "\n---\nAI-generated quality analysis. Verify important claims, applicant identity, admission eligibility, contract status and payment evidence against the source recording and official PTU policy before acting.",
    ]
    return "\n\n".join(sections).strip() + "\n"


def connect_supabase():
    if LOCAL_SRM or not (SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY):
        return None
    if "YOUR_PROJECT" in SUPABASE_URL or "replace_with" in SUPABASE_SERVICE_ROLE_KEY:
        return None
    if create_client is None:
        log.warning("supabase package is unavailable; cloud sync is disabled.")
        return None
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def match_applicant(db, reference: dict[str, Any]) -> tuple[dict[str, Any] | None, str, str]:
    """Only auto-match exact ID/phone values; leave uncertain matches unlinked."""
    code = str(reference.get("applicant_code") or "").strip()
    phone = normalize_phone(reference.get("phone_number") or "")
    columns = "id,applicant_id,name,last_name,normalized_phone,operator_name,call_history,workflow_tasks,workflow_events,workflow_owner,last_contact_at"
    candidates: list[dict[str, Any]] = []
    if db is None and LOCAL_SRM:
        codes = [code, f"ID {normalize_id(code)}", normalize_id(code)] if code else []
        found = local_db.find_applicant(phone, codes)
        return found, code or (found or {}).get("applicant_id", ""), phone
    if db and code:
        code_norm = normalize_id(code)
        code_options = list(dict.fromkeys([code, f"ID {code_norm}", code_norm]))
        try:
            response = retry_call(lambda: db.table("applicants").select(columns).in_("applicant_id", code_options).eq("archived", False).execute(), what="Applicant lookup by ID")
            candidates.extend(response.data or [])
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not match applicant code %s: %s", code, exc)
    if db and len(phone) >= 9 and not candidates:
        try:
            response = retry_call(lambda: db.table("applicants").select(columns).eq("normalized_phone", phone).eq("archived", False).limit(3).execute(), what="Applicant lookup by phone")
            candidates.extend(response.data or [])
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not match phone number: %s", exc)
    if len(candidates) == 1:
        return candidates[0], code or candidates[0].get("applicant_id", ""), phone
    return None, code, phone


def make_report(path: Path, source_hash: str, analysis: dict[str, Any], recorded_at: datetime, operator_name: str) -> dict[str, Any]:
    ref = analysis.get("applicant_reference") or {}
    report = dict(analysis)
    report.update({
        "report_version": REPORT_VERSION,
        "source_file": path.name,
        "source_hash": source_hash,
        "source_machine": SOURCE_MACHINE,
        "operator_name": operator_name,
        "recorded_at": recorded_at.isoformat(),
        "processed_at": utc_now(),
        "processing_status": "completed",
        "applicant_match": {
            "matched": False,
            "applicant_code": str(ref.get("applicant_code") or "").strip(),
            "applicant_name": str(ref.get("applicant_name") or "").strip(),
            "phone_number": normalize_phone(ref.get("phone_number") or ""),
        },
    })
    return report


def upload_audio(db, path: Path, source_hash: str, recorded_at: datetime) -> str:
    """Upload the recording to the private call-audio bucket. Returns the object path or ''."""
    if not (db and UPLOAD_AUDIO):
        return ""
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > MAX_AUDIO_UPLOAD_MB:
        log.warning("Audio %s is %.1f MB (> %s MB); analysis is kept but the audio is not uploaded.", path.name, size_mb, MAX_AUDIO_UPLOAD_MB)
        return ""
    object_path = f"{recorded_at:%Y/%m}/{source_hash[:24]}{path.suffix.lower()}"
    mime = MIME_BY_EXT.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    payload = path.read_bytes()
    retry_call(
        lambda: db.storage.from_(AUDIO_BUCKET).upload(object_path, payload, {"content-type": mime, "upsert": "true"}),
        what="Audio upload",
    )
    return object_path


def build_recording_record(report: dict[str, Any], analysis: dict[str, Any], applicant: dict[str, Any] | None, code: str, phone: str, audio_path: str, audio_size: int) -> dict[str, Any]:
    qa = analysis.get("qa_score") or {}
    telegram = {"telegram": report["telegram"]} if report.get("telegram") else {}
    operator_name = report.get("operator_name") or (applicant.get("operator_name") if applicant else "") or ""
    return {
        **telegram,
        "source_hash": report["source_hash"],
        "file_name": report["source_file"],
        "source_machine": SOURCE_MACHINE,
        "applicant_row_id": applicant.get("id") if applicant else None,
        "applicant_code": (applicant.get("applicant_id") if applicant else code) or None,
        "matched_phone": (applicant.get("normalized_phone") if applicant else phone) or None,
        "recorded_at": report["recorded_at"],
        "processed_at": report["processed_at"],
        "transcript": str(analysis.get("transcript") or ""),
        "summary": str(analysis.get("summary") or ""),
        "analysis": analysis,
        "overall_quality_score": qa.get("total"),
        "processing_status": "completed",
        "cloud_sync_status": "synced",
        "audio_bucket": AUDIO_BUCKET,
        "audio_path": audio_path or None,
        "audio_size_bytes": audio_size or None,
        "duration_seconds": analysis.get("duration_seconds"),
        "operator_name": operator_name,
        "detected_language": analysis.get("detected_language"),
        "detected_program": analysis.get("detected_program") or "",
        "sentiment": analysis.get("sentiment"),
        "qa_score": qa.get("total"),
        "coaching_tip": analysis.get("coaching_tip") or "",
        "call_summary": analysis.get("call_summary") or {},
        "key_objections": analysis.get("key_objections") or [],
        "transcript_segments": analysis.get("transcript_segments") or [],
        "qa_breakdown": qa,
        "extracted_next_followup": analysis.get("extracted_next_followup") or {},
    }


def upsert_recording(db, record: dict[str, Any]) -> None:
    if db is None:
        local_db.put_call(record)
        return

    def write(payload: dict[str, Any]) -> None:
        db.table("call_recordings").upsert(payload, on_conflict="source_hash").execute()

    try:
        retry_call(write, record, what="call_recordings upsert")
    except Exception as exc:  # noqa: BLE001
        message = str(exc).lower()
        if "column" in message and ("schema cache" in message or "does not exist" in message):
            log.warning("call_recordings is missing the 2026 columns - run the latest supabase_setup.sql. Saving the legacy columns only.")
            retry_call(write, {key: value for key, value in record.items() if key in LEGACY_RECORDING_COLUMNS}, what="call_recordings legacy upsert")
        else:
            raise


def sync_to_supabase(db, report: dict[str, Any], analysis: dict[str, Any], audio_path: str = "", audio_size: int = 0) -> str:
    """Write the recording row, link it to an applicant and create reviewable follow-up tasks.
    Returns the audio object path (possibly empty)."""
    if not (db or LOCAL_SRM):
        return audio_path
    ref = report.get("applicant_match") or {}
    applicant, code, phone = match_applicant(db, ref)
    number = str(ref.get("phone_number") or "")
    misheard = number.startswith("998") and len(number) != 12  # a garbled spoken number must not become a lead
    if not applicant and db is None and number and not misheard:  # caller ID, else the number spoken in the call
        name, _, last_name = str(ref.get("applicant_name") or "").partition(" ")
        try:
            applicant = local_db.upsert_lead(ref["phone_number"], name=name, last_name=last_name, source="Phone Inquiry")[0]
        except ValueError:
            log.warning("Caller number is not a valid phone; the recording stays unlinked.")
    report["applicant_match"]["matched"] = bool(applicant)
    if applicant:
        report["applicant_match"]["applicant_code"] = applicant.get("applicant_id") or code
        report["applicant_match"]["matched_name"] = " ".join(filter(None, [applicant.get("name"), applicant.get("last_name")]))
    report["operator_name"] = report.get("operator_name") or (applicant.get("operator_name") if applicant else "") or ""

    upsert_recording(db, build_recording_record(report, analysis, applicant, code, phone, audio_path, audio_size))

    add_applicant_followups(db, applicant, report, analysis)
    return audio_path


def add_applicant_followups(db, applicant: dict[str, Any] | None, report: dict[str, Any], analysis: dict[str, Any]) -> None:
    """Turn concrete AI follow-up actions into open tasks and one timeline event. Idempotent per recording.
    They are clearly marked as AI-generated for a human to review; nothing is auto-overwritten."""
    if not applicant:
        return
    source_hash = report["source_hash"]
    tasks = list(applicant.get("workflow_tasks") or [])
    existing_hashes = {task.get("source_recording_hash") for task in tasks if isinstance(task, dict)}
    if source_hash not in existing_hashes:
        for action in analysis.get("follow_up_actions") or []:
            if not isinstance(action, dict):
                continue
            team = str(action.get("team") or "").strip().lower()
            if team not in {"call_center", "admissions"}:
                continue
            tasks.insert(0, {
                "id": f"ai-{source_hash[:12]}-{len(tasks)}",
                "from_team": "ai_call_analysis",
                "to_team": team,
                "title": "AI call follow-up — human review required",
                "message": str(action.get("action") or "Review call report and determine next step."),
                "priority": str(action.get("priority") or "Normal"),
                "due_at": None,
                "due_description": str(action.get("due_description") or ""),
                "status": "open",
                "created_at": utc_now(),
                "created_by": "PTU Call Recording AI",
                "is_ai_generated": True,
                "source_recording_hash": source_hash,
            })
        followup = analysis.get("extracted_next_followup") or {}
        if followup.get("callback_at") or followup.get("suggested_stage"):
            tasks.insert(0, {
                "id": f"ai-{source_hash[:12]}-callback",
                "from_team": "ai_call_analysis",
                "to_team": "call_center",
                "title": "AI suggested callback — confirm and schedule",
                "message": str(followup.get("action") or followup.get("when_text") or "Schedule the callback agreed in the recorded call."),
                "priority": "High",
                "due_at": followup.get("callback_at"),
                "due_description": str(followup.get("when_text") or ""),
                "suggested_stage": followup.get("suggested_stage") or "",
                "status": "open",
                "created_at": utc_now(),
                "created_by": "PTU Call Recording AI",
                "is_ai_generated": True,
                "source_recording_hash": source_hash,
            })
    events = [event for event in (applicant.get("workflow_events") or []) if isinstance(event, dict)]
    event_id = f"ai-event-{source_hash[:12]}"
    if not any(event.get("id") == event_id for event in events):
        events.insert(0, {
            "id": event_id,
            "timestamp": utc_now(),
            "actor": "PTU Call Recording AI",
            "team": "ai_call_analysis",
            "kind": "ai_call",
            "action": "Recorded call analysed",
            "note": str(analysis.get("summary") or "")[:500],
            "sentiment": analysis.get("sentiment"),
            "qa_score": (analysis.get("qa_score") or {}).get("total"),
        })
    update: dict[str, Any] = {"workflow_tasks": tasks[:100], "workflow_events": events[:100]}
    recorded_at = report.get("recorded_at")
    previous_contact = applicant.get("last_contact_at")
    if recorded_at and (not previous_contact or str(recorded_at) > str(previous_contact)):
        update["last_contact_at"] = recorded_at
    if db is None:
        local_db.put_row("applicants", {**update, "id": applicant["id"]})
    else:
        retry_call(lambda: db.table("applicants").update(update).eq("id", applicant["id"]).execute(), what="Applicant task update")


def archive_file(path: Path, report_stem: str) -> None:
    destination = ARCHIVE / path.name
    if destination.exists():
        destination = ARCHIVE / f"{report_stem}{path.suffix.lower()}"
        if destination.exists():
            destination = ARCHIVE / f"{report_stem}-{int(time.time())}{path.suffix.lower()}"
    shutil.move(str(path), str(destination))


def quarantine_file(path: Path, error: BaseException) -> None:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    destination = FAILED / f"{safe_stem(path.name)}_{stamp}{path.suffix.lower()}"
    try:
        shutil.move(str(path), str(destination))
    except OSError:
        destination = path
    error_path = FAILED / f"{safe_stem(path.name)}_{stamp}.error.txt"
    error_path.write_text(f"File: {path.name}\nTime: {utc_now()}\nError: {error}\n", encoding="utf-8")
    log.error("Recording failed and was moved to Failed: %s (%s)", path.name, error, extra={"ctx": {"event": "quarantine", "file": path.name}})


# ---------------------------------------------------------------------------
# Processing
# ---------------------------------------------------------------------------
def process_file(path: Path, db, knowledge_base: str, ledger: Ledger) -> bool:
    """Process one stable recording. Returns True when the file was handled (or deduplicated)."""
    if path.suffix.lower() not in SUPPORTED:
        return False
    size_bytes = path.stat().st_size
    size_mb = size_bytes / (1024 * 1024)
    if size_mb > MAX_FILE_MB:
        raise RuntimeError(f"File is {size_mb:.1f} MB; configured limit is {MAX_FILE_MB} MB.")
    digest = sha256_file(path)
    report_stem = f"{safe_stem(path.name)}-{digest[:10]}"
    json_path = PROCESSED / f"{report_stem}.summary.json"
    md_path = PROCESSED / f"{report_stem}.summary.md"

    known = ledger.get(digest)
    if known is not None and known["status"] == "completed":
        log.info("Duplicate recording ignored (already in ledger): %s", path.name, extra={"ctx": {"event": "duplicate", "file": path.name, "source_hash": digest}})
        archive_file(path, f"{report_stem}-dup")
        return True
    if known is not None and known["status"] == "retry_wait" and float(known["next_retry_at"] or 0) > time.time():
        return False  # cooling down after a failure; try again later

    attempts = ledger.begin_attempt(digest, path.name, size_bytes)
    try:
        recorded_at = recorded_at_for(path)
        log.info("Analysing recording: %s (%.1f MB, attempt %s)", path.name, size_mb, attempts, extra={"ctx": {"event": "analyse", "file": path.name, "source_hash": digest, "attempt": attempts}})
        raw_analysis = gemini_analyse(path, knowledge_base, recorded_at)
        analysis = normalize_analysis(raw_analysis, recorded_at, audio_duration_seconds(path))
        report = make_report(path, digest, analysis, recorded_at, operator_from_filename(path))
        caller = CALLER_ID(path, recorded_at) if CALLER_ID else filename_phone(path)
        telegram = CALLER_TELEGRAM(path, recorded_at) if CALLER_TELEGRAM else None
        if telegram:
            report["telegram"] = telegram
            caller = caller or telegram.get("phone") or ""
        if caller:
            report["applicant_match"].update(phone_number=caller, caller_id=True)
        cloud_status = "local_only"
        audio_path = ""
        if db or LOCAL_SRM:
            try:
                audio_path = upload_audio(db, path, digest, recorded_at)
                sync_to_supabase(db, report, analysis, audio_path, size_bytes)
                cloud_status = "synced"
            except Exception as exc:  # noqa: BLE001 - the local report must still be saved
                cloud_status = "sync_failed"
                report["cloud_sync_error"] = str(exc)
                log.error("Cloud sync failed; the local report is still saved and the sync will be retried: %s", exc, extra={"ctx": {"event": "sync_failed", "file": path.name}})
        report["cloud_sync_status"] = cloud_status
        report["audio_path"] = audio_path
        atomic_write_text(json_path, json.dumps(report, ensure_ascii=False, indent=2))
        atomic_write_text(md_path, build_markdown(report))
    except Exception as exc:  # noqa: BLE001
        final = attempts >= MAX_ATTEMPTS_PER_FILE or not is_retryable(exc)
        ledger.mark_failed(digest, str(exc), final)
        if final:
            raise
        log.warning("Attempt %s/%s failed for %s: %s - will retry in %ss", attempts, MAX_ATTEMPTS_PER_FILE, path.name, exc, FILE_RETRY_COOLDOWN_SECONDS)
        return False

    ledger.mark_completed(digest, report_stem, cloud_status, audio_path)
    archive_file(path, report_stem)
    log.info("Saved report: %s and %s (cloud: %s)", json_path.name, md_path.name, cloud_status, extra={"ctx": {"event": "completed", "file": path.name, "source_hash": digest, "cloud": cloud_status}})
    return True


def resync_pending(db, ledger: Ledger) -> int:
    """Retry cloud sync for reports that were saved locally while Supabase was unreachable."""
    if not (db or LOCAL_SRM):
        return 0
    done = 0
    for row in ledger.pending_cloud_sync():
        json_path = PROCESSED / f"{row['report_stem']}.summary.json"
        try:
            report = json.loads(json_path.read_text(encoding="utf-8"))
            analysis = {key: value for key, value in report.items() if key not in {
                "report_version", "source_file", "source_hash", "source_machine", "recorded_at", "processed_at",
                "processing_status", "applicant_match", "cloud_sync_status", "cloud_sync_error", "audio_path", "operator_name",
            }}
            audio_path = str(report.get("audio_path") or "")
            archived_audio = next((p for p in ARCHIVE.glob(f"*{Path(report['source_file']).suffix}") if p.name == report["source_file"] or p.stem.startswith(row["report_stem"])), None)
            if not audio_path and archived_audio is not None:
                recorded = datetime.fromisoformat(report["recorded_at"])
                audio_path = upload_audio(db, archived_audio, row["source_hash"], recorded)
            sync_to_supabase(db, report, analysis, audio_path, int(row["size_bytes"] or 0))
            report["cloud_sync_status"] = "synced"
            report.pop("cloud_sync_error", None)
            report["audio_path"] = audio_path
            atomic_write_text(json_path, json.dumps(report, ensure_ascii=False, indent=2))
            ledger.set_cloud_status(row["source_hash"], "synced", audio_path)
            done += 1
            log.info("Cloud sync recovered for %s", row["file_name"], extra={"ctx": {"event": "resync_ok", "source_hash": row["source_hash"]}})
        except Exception as exc:  # noqa: BLE001
            log.warning("Cloud re-sync still failing for %s: %s", row["file_name"], exc)
    return done


@contextlib.contextmanager
def single_instance():
    """Two watchers would process and record every call twice. The OS drops the lock if the process dies."""
    handle = (LOG_DIR / "agent.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise RuntimeError("The recording watcher is already running.") from None
    try:
        yield
    finally:
        handle.close()


def retry_failed(ledger: Ledger) -> int:
    """Put quarantined recordings back into Incoming with a fresh attempt budget."""
    moved = 0
    for path in list(FAILED.iterdir()):
        if path.suffix.lower() not in SUPPORTED:
            continue
        ledger.conn.execute("delete from processed_calls where source_hash = ? and status <> 'completed'", (sha256_file(path),))
        ledger.conn.commit()
        shutil.move(str(path), str(INCOMING / path.name))
        moved += 1
    return moved


def open_outbox(db):
    """(outbox, storage) when this PC only captures and uploads; (None, None) when it analyses locally."""
    if not (db and CLOUD_PIPELINE):
        return None, None
    import outbox
    queue = outbox.Outbox(LEDGER_DB)
    queue.recover()
    return queue, outbox.Storage(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, AUDIO_BUCKET)


def spool_and_upload(queue, storage, db, paths: list[Path]) -> int:
    import outbox
    for path in paths:
        try:
            queue.ingest(path, outbox.metadata_for(path))
        except Exception as exc:  # noqa: BLE001 - stays in Incoming and is picked up again
            log.error("Could not register %s: %s", path.name, exc)
    done = queue.drain(storage, db)
    try:
        queue.reconcile(db)
    except Exception as exc:  # noqa: BLE001 - status mirroring is cosmetic
        log.debug("Could not read cloud status: %s", exc)
    return done


def iter_incoming() -> list[Path]:
    return [p for p in sorted(INCOMING.iterdir()) if p.is_file() and p.suffix.lower() in SUPPORTED]


def run_once() -> int:
    ledger = Ledger(LEDGER_DB)
    try:
        db = connect_supabase()
        queue, storage = open_outbox(db)
        if queue:
            resync_pending(db, ledger)
            count = spool_and_upload(queue, storage, db, [p for p in iter_incoming() if wait_until_stable(p)])
            log.info("One-time scan completed; %s recording(s) uploaded.", count)
            return count
        knowledge_base = load_knowledge_base(db)
        resync_pending(db, ledger)
        processed_count = 0
        for path in iter_incoming():
            if not wait_until_stable(path):
                log.warning("Skipping %s: the file is still being written or locked. Run the scan again later.", path.name)
                continue
            try:
                if process_file(path, db, knowledge_base, ledger):
                    processed_count += 1
            except Exception as exc:  # noqa: BLE001
                quarantine_file(path, exc)
        log.info("One-time scan completed; %s recording(s) processed.", processed_count)
        return processed_count
    finally:
        ledger.close()


def watch_forever() -> None:
    ledger = Ledger(LEDGER_DB)
    db = connect_supabase()
    queue, storage = open_outbox(db)
    if not queue and (not GEMINI_API_KEY or GEMINI_API_KEY.startswith("replace_with")):
        raise RuntimeError("Add a valid GEMINI_API_KEY to .env before starting the watcher.")
    if LOCAL_SRM:
        log.info("Local mode: results are saved to %s. No cloud database is used.", local_db.db_path())
    elif db:
        log.info("Supabase cloud sync enabled. Service-role key remains on this workstation.")
    else:
        log.warning("Supabase sync is not configured. Reports will be saved locally and can be imported into UniCall.")
    log.info("Watching %s", INCOMING)
    log.info("Reports: %s | Archive: %s | Failed: %s | Ledger: %s", PROCESSED, ARCHIVE, FAILED, LEDGER_DB)
    knowledge_base = "" if queue else load_knowledge_base(db)
    kb_loaded_at = time.time()
    last_resync = 0.0
    tracker = StabilityTracker()

    try:
        while not STOP_FILE.exists():
            try:
                HEARTBEAT.write_text(utc_now(), encoding="utf-8")
                if queue:
                    stable = []
                    for path in iter_incoming():
                        try:
                            if tracker.check(path):
                                tracker.forget(path)
                                stable.append(path)
                        except FileNotFoundError:
                            tracker.forget(path)
                    spool_and_upload(queue, storage, db, stable)  # due retries run even with no new file
                    if time.time() - last_resync > RESYNC_EVERY_SECONDS:
                        resync_pending(db, ledger)
                        last_resync = time.time()
                    time.sleep(POLL_SECONDS)
                    continue
                if time.time() - kb_loaded_at > 1800:  # pick up Knowledge Base edits without a restart
                    knowledge_base = load_knowledge_base(db)
                    kb_loaded_at = time.time()
                if (db or LOCAL_SRM) and time.time() - last_resync > RESYNC_EVERY_SECONDS:
                    resync_pending(db, ledger)
                    last_resync = time.time()
                for path in iter_incoming():
                    try:
                        if not tracker.check(path):
                            continue
                        tracker.forget(path)
                        try:
                            handled = process_file(path, db, knowledge_base, ledger)
                        except Exception as exc:  # noqa: BLE001
                            quarantine_file(path, exc)
                            continue
                        if not handled:
                            # Cooling down after a transient failure: re-check stability next round.
                            tracker.seen[str(path)] = (path.stat().st_size, path.stat().st_mtime_ns, STABLE_POLLS, time.time() - STABLE_SECONDS - 1)
                    except FileNotFoundError:
                        tracker.forget(path)
                time.sleep(POLL_SECONDS)
            except KeyboardInterrupt:
                log.info("Watcher stopped by operator.")
                break
            except Exception:  # noqa: BLE001
                log.exception("Unexpected watcher loop error.")
                time.sleep(POLL_SECONDS)
    finally:
        ledger.close()


if __name__ == "__main__":
    if "--once" in sys.argv:
        run_once()
    elif "--retry-failed" in sys.argv:
        _ledger = Ledger(LEDGER_DB)
        try:
            log.info("Returned %s failed recording(s) to Incoming.", retry_failed(_ledger))
        finally:
            _ledger.close()
    elif "--resync" in sys.argv:
        _ledger = Ledger(LEDGER_DB)
        try:
            log.info("Re-synced %s report(s).", resync_pending(connect_supabase(), _ledger))
        finally:
            _ledger.close()
    else:
        with single_instance():
            STOP_FILE.unlink(missing_ok=True)
            watch_forever()
