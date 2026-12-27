"""Durable upload outbox (cloud mode): finalized recording -> private Storage -> cloud processing job.

Every step is saved in processed_calls.db before the next one starts, so sleep, crashes and lost Wi-Fi only delay work.
The original file is moved to the spool and never deleted or modified."""
from __future__ import annotations

import base64
import hashlib
import json
import random
import shutil
import sqlite3
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

import recording_agent as agent

SPOOL = agent.ARCHIVE / "spool"
CHUNK = 6 * 1024 * 1024  # Supabase resumable uploads require exactly 6 MB chunks
MAX_BACKOFF_SECONDS = 3600
MIN_FREE_BYTES = 2 * 1024 ** 3
# upload_status: recorded -> finalized -> queued -> uploading -> uploaded -> integrity_verified -> registered | failed
COLUMNS = """
  recording_id text primary key, call_type text not null, capture_source text not null,
  created_at text not null, finalized_at text not null, original_file_path text not null,
  file_size integer not null, sha256 text not null unique, upload_status text not null,
  upload_attempts integer not null default 0, last_error text not null default '',
  next_retry_at real not null default 0, cloud_storage_path text not null default '',
  upload_url text not null default '', cloud_status text not null default '',
  meta text not null default '{}'
"""


class Outbox:
    def __init__(self, path: Path = agent.LEDGER_DB):
        self.conn = sqlite3.connect(str(path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(f"create table if not exists outbox ({COLUMNS})")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def rows(self, where: str = "1", args: tuple = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(f"select * from outbox where {where} order by created_at", args))

    def update(self, recording_id: str, **values) -> None:
        sets = ", ".join(f"{key} = ?" for key in values)
        self.conn.execute(f"update outbox set {sets} where recording_id = ?", (*values.values(), recording_id))
        self.conn.commit()

    def ingest(self, path: Path, meta: dict) -> str:
        """Register a finalized recording and move it to the spool. Safe to repeat for the same content."""
        digest = agent.sha256_file(path)
        recording_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "ptu-unicall:" + digest))  # same audio, same ID
        source = "vbcable" if path.name.startswith("vbcable_") else "microsip"
        SPOOL.mkdir(parents=True, exist_ok=True)
        target = SPOOL / f"{recording_id}{path.suffix.lower()}"
        now = agent.utc_now()
        self.conn.execute(
            """insert or ignore into outbox (recording_id, call_type, capture_source, created_at, finalized_at,
               original_file_path, file_size, sha256, upload_status, meta) values (?,?,?,?,?,?,?,?,'finalized',?)""",
            (recording_id, "sip" if source == "microsip" else "desktop_app", source,
             agent.recorded_at_for(path).isoformat(), now, str(path), path.stat().st_size, digest,
             json.dumps({**meta, "file_name": path.name}, ensure_ascii=False)),
        )
        self.conn.commit()
        if target.exists():  # a second copy of audio that is already spooled: keep it, out of the intake
            shutil.move(str(path), str(SPOOL / f"{recording_id}-duplicate-{int(time.time())}{path.suffix.lower()}"))
        else:
            shutil.move(str(path), str(target))
            self.update(recording_id, original_file_path=str(target), upload_status="queued")
        return recording_id

    def recover(self) -> None:
        """A crash between the insert and the move leaves a row that still points at the intake folder."""
        for row in self.rows("upload_status = 'finalized'"):
            source = Path(row["original_file_path"])
            target = SPOOL / f"{row['recording_id']}{source.suffix.lower()}"
            if source.exists() and source != target:
                SPOOL.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
            if target.exists():
                self.update(row["recording_id"], original_file_path=str(target), upload_status="queued")

    def due(self) -> list[sqlite3.Row]:
        return self.rows("upload_status not in ('registered', 'failed', 'finalized') and next_retry_at <= ?", (time.time(),))

    def fail(self, row: sqlite3.Row, error: BaseException) -> None:
        attempts = row["upload_attempts"] + 1
        delay = min(MAX_BACKOFF_SECONDS, 5 * 2 ** min(attempts, 10))
        permanent = isinstance(error, FileNotFoundError)  # everything else can be fixed outside: keep trying
        self.update(row["recording_id"], upload_attempts=attempts, last_error=str(error)[:500],
                    next_retry_at=time.time() + delay + random.uniform(0, delay / 4),
                    upload_status="failed" if permanent else row["upload_status"])

    def drain(self, storage: "Storage", db) -> int:
        done = 0
        if SPOOL.exists() and shutil.disk_usage(SPOOL).free < MIN_FREE_BYTES:
            agent.log.warning("Less than 2 GB free on the recording disk.")
        for row in self.due():
            try:
                self.process(row["recording_id"], storage, db)
                done += 1
            except Exception as exc:  # noqa: BLE001 - one bad upload must not block the others
                self.fail(self.rows("recording_id = ?", (row["recording_id"],))[0], exc)
                agent.log.warning("Upload of %s will be retried: %s", row["recording_id"], exc)
        return done

    def process(self, recording_id: str, storage: "Storage", db) -> None:
        def current() -> sqlite3.Row:
            return self.rows("recording_id = ?", (recording_id,))[0]

        row = current()
        path = Path(row["original_file_path"])
        recorded = datetime.fromisoformat(row["created_at"])
        object_path = f"{storage.folder}{recorded:%Y/%m}/{recording_id}{path.suffix.lower()}"
        mime = agent.MIME_BY_EXT.get(path.suffix.lower(), "application/octet-stream")
        if row["upload_status"] in ("queued", "uploading"):
            if not path.exists():
                raise FileNotFoundError(path)
            self.update(recording_id, upload_status="uploading", cloud_storage_path=object_path)
            storage.upload(path, object_path, mime, row["upload_url"],
                           lambda url: self.update(recording_id, upload_url=url))
            self.update(recording_id, upload_status="uploaded")
            row = current()
        if row["upload_status"] == "uploaded":
            if storage.sha256(object_path) != row["sha256"]:
                self.update(recording_id, upload_status="queued", upload_url="")
                raise RuntimeError("Uploaded audio does not match the original; uploading again.")
            self.update(recording_id, upload_status="integrity_verified")
            row = current()
        meta = json.loads(row["meta"])
        db.rpc(storage.register, {"p": {
            "recording_id": recording_id, "source_hash": row["sha256"], "file_name": meta.get("file_name", path.name),
            "source_machine": agent.SOURCE_MACHINE, "call_type": row["call_type"], "capture_source": row["capture_source"],
            "recorded_at": row["created_at"], "audio_bucket": agent.AUDIO_BUCKET, "audio_path": row["cloud_storage_path"],
            "audio_size_bytes": row["file_size"], "audio_mime": mime, "duration_seconds": meta.get("duration_seconds"),
            "operator_name": meta.get("operator_name", ""), "matched_phone": meta.get("phone", ""),
            "telegram": meta.get("telegram"),
        }}).execute()
        self.update(recording_id, upload_status="registered", upload_attempts=0, last_error="")
        agent.log.info("Recording %s uploaded and queued for cloud processing.", recording_id)

    def reconcile(self, db) -> None:
        """Mirror the cloud pipeline status of anything not finished yet."""
        open_ids = [r["recording_id"] for r in self.rows(
            "upload_status = 'registered' and cloud_status not in ('awaiting_review', 'failed_terminal')")][:100]
        if not open_ids:
            return
        response = db.table("call_recordings").select("recording_id,pipeline_status").in_("recording_id", open_ids).execute()
        for item in response.data or []:
            self.update(item["recording_id"], cloud_status=item["pipeline_status"])


class Storage:
    """Supabase Storage with the service key: resumable (TUS) above 6 MB, one request below. recorder.py signs in as staff instead."""

    folder, register, upsert = "", "register_recording", "true"

    def __init__(self, url: str, key: str, bucket: str, client: httpx.Client | None = None):
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self.client = client or httpx.Client(timeout=120)
        self.headers = {"Authorization": f"Bearer {key}", "apikey": key}

    @staticmethod
    def _stored(response: httpx.Response) -> bool:
        """Without upsert a repeated upload is refused as a duplicate (HTTP 400 with statusCode 409): the checksum decides next."""
        return response.status_code == 409 or (response.status_code == 400 and '"409"' in response.text)

    def upload(self, path: Path, name: str, mime: str, resume_url: str, remember) -> None:
        size = path.stat().st_size
        if size <= CHUNK:
            response = self.client.post(f"{self.base}/object/{self.bucket}/{name}", content=path.read_bytes(),
                                        headers={**self.headers, "content-type": mime, "x-upsert": self.upsert})
            if self._stored(response):
                return
            response.raise_for_status()
            return
        tus = {**self.headers, "Tus-Resumable": "1.0.0"}
        offset = None
        if resume_url:
            head = self.client.head(resume_url, headers=tus)
            if head.status_code == 200:
                offset, url = int(head.headers["Upload-Offset"]), resume_url
        if offset is None:  # nothing to resume, or the server forgot it (they expire after 24 h)
            values = {"bucketName": self.bucket, "objectName": name, "contentType": mime}
            meta = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in values.items())
            created = self.client.post(f"{self.base}/upload/resumable",
                                       headers={**tus, "Upload-Length": str(size), "Upload-Metadata": meta, "x-upsert": self.upsert})
            if self._stored(created):
                return
            created.raise_for_status()
            url, offset = created.headers["Location"], 0
            remember(url)
        with path.open("rb") as handle:
            while offset < size:
                handle.seek(offset)
                patched = self.client.patch(url, content=handle.read(CHUNK), headers={
                    **tus, "Upload-Offset": str(offset), "Content-Type": "application/offset+octet-stream"})
                patched.raise_for_status()
                offset = int(patched.headers["Upload-Offset"])

    def sha256(self, name: str) -> str:
        digest = hashlib.sha256()
        with self.client.stream("GET", f"{self.base}/object/{self.bucket}/{name}", headers=self.headers) as response:
            response.raise_for_status()
            for block in response.iter_bytes():
                digest.update(block)
        return digest.hexdigest()


def compress(path: Path, target: Path | None = None) -> Path:
    """16 kHz AAC copy for comparison; channels are kept and the original is left alone."""
    target = target or path.with_suffix(".16k.m4a")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-ar", "16000",
                    "-c:a", "aac", "-b:a", "32k", str(target)], check=True)
    return target


def metadata_for(path: Path) -> dict:
    """What is known about the call. Anything unknown stays empty."""
    recorded = agent.recorded_at_for(path)
    phone = agent.CALLER_ID(path, recorded) if agent.CALLER_ID else agent.filename_phone(path)
    meta = {"phone": phone, "operator_name": agent.operator_from_filename(path),
            "duration_seconds": agent.audio_duration_seconds(path)}
    if agent.CALLER_TELEGRAM:
        duration = meta["duration_seconds"] or 0
        started = recorded if path.name.startswith("vbcable_") else datetime.fromtimestamp(path.stat().st_mtime - duration, timezone.utc)
        meta["telegram"] = agent.CALLER_TELEGRAM(path, started)
        meta["phone"] = meta["phone"] or (meta["telegram"] or {}).get("phone", "")
    return meta
