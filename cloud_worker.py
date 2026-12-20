"""Queue worker for cloud mode: claims jobs from Supabase, analyses on the RTX PC, saves. Run it on any PC in the Tailscale network.

    python cloud_worker.py            loop forever
    python cloud_worker.py --once     drain the queue and exit
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import recording_agent as agent

PROMPT_VERSION = "2026-12-local-1"
LEASE_SECONDS = 1800
WORKER_ID = f"{os.getenv('K_REVISION') or agent.SOURCE_MACHINE}-{uuid.uuid4().hex[:8]}"

def analyse(path: Path, knowledge_base: str, recorded_at: datetime, on_stage) -> tuple[dict, dict]:
    """The RTX PC does the AI work. Returns (normalized analysis, immutable ai_original)."""
    started = time.time()
    on_stage("transcribing")
    analysis = agent.normalize_analysis(agent.local_analyse(path, knowledge_base, recorded_at), recorded_at, agent.audio_duration_seconds(path))
    spoken, follow_up = analysis["applicant_reference"], analysis["extracted_next_followup"]
    fields = {  # what staff verify; null = the call does not support a value
        "applicant_name": spoken["applicant_name"], "phone_number": spoken["phone_number"], "program": analysis["detected_program"],
        "education_background": analysis.get("education_background"), "intent": analysis.get("student_intent"),
        "questions": "; ".join(map(str, analysis["unanswered_questions"])), "follow_up": follow_up["action"],
        "callback_at": follow_up["callback_at"], "summary": analysis["summary"],
    }
    return analysis, {
        "transcript": analysis.get("transcript") or "", "fields": {key: value or None for key, value in fields.items()}, "analysis": analysis,
        "meta": {"provider": "local-rtx", "prompt_version": PROMPT_VERSION, "language": analysis.get("detected_language"),
                 "processed_at": agent.utc_now(), "duration_seconds": round(time.time() - started, 1)},
    }


def process(db, job: dict) -> None:
    row = db.table("call_recordings").select("*").eq("id", job["recording_row_id"]).single().execute().data

    def on_stage(status: str) -> None:
        db.table("call_recordings").update({"pipeline_status": status}).eq("id", row["id"]).execute()

    with tempfile.TemporaryDirectory() as folder:
        audio = Path(folder) / ("call" + Path(row["audio_path"]).suffix)
        audio.write_bytes(db.storage.from_(row.get("audio_bucket") or agent.AUDIO_BUCKET).download(row["audio_path"]))
        recorded_at = datetime.fromisoformat(row["recorded_at"]) if row.get("recorded_at") else datetime.now(timezone.utc)
        analysis, ai_original = analyse(audio, agent.load_knowledge_base(db), recorded_at, on_stage)

    spoken = analysis.get("applicant_reference") or {}
    telegram = row.get("telegram") or {}
    ref = {**spoken, "phone_number": row.get("matched_phone") or telegram.get("phone") or spoken.get("phone_number")}
    applicant, code, phone = agent.match_applicant(db, ref)
    if row.get("applicant_row_id"):  # staff linked it by hand: that wins over automatic matching
        linked = db.table("applicants").select("*").eq("id", row["applicant_row_id"]).limit(1).execute().data
        applicant = linked[0] if linked else applicant
        code = row.get("applicant_code") or code
    report = {"source_hash": row["source_hash"], "source_file": row["file_name"], "recorded_at": recorded_at.isoformat(),
              "processed_at": agent.utc_now(), "operator_name": row.get("operator_name") or ""}
    agent.add_applicant_followups(db, applicant, report, analysis)  # before completion, so a retry cannot lose them
    record = agent.build_recording_record(report, analysis, applicant, code, phone, row["audio_path"], row.get("audio_size_bytes"))
    record["ai_original"] = ai_original
    saved = db.rpc("complete_job", {"p_job": job["id"], "p_worker": WORKER_ID, "p_result": record,
                                    "p_details": ai_original["meta"]}).execute().data
    if not saved:
        agent.log.warning("Job %s was taken over by another worker; result discarded.", job["id"])


def run_one(db) -> bool:
    """Claim and process one job. False when the queue is empty."""
    jobs = db.rpc("claim_job", {"p_worker": WORKER_ID, "p_lease_seconds": LEASE_SECONDS}).execute().data
    if not jobs:
        return False
    job = jobs[0]
    try:
        process(db, job)
        agent.log.info("Job %s done.", job["id"])
    except Exception as exc:  # noqa: BLE001 - recorded on the job; the audio is untouched
        # Error text only: it can never include the audio or transcript.
        message = f"{type(exc).__name__}: {str(exc)[:300]}"
        infra = agent.is_infrastructure(exc)  # the prefix tells fail_job not to use up one of the job's attempts
        outcome = db.rpc("fail_job", {"p_job": job["id"], "p_worker": WORKER_ID,
                                      "p_error": f"infrastructure: {message}" if infra else message,
                                      "p_retryable": infra or agent.is_retryable(exc)}).execute().data
        agent.log.error("Job %s failed (%s): %s", job["id"], outcome, message)
    return True


def main() -> int:
    missing = [n for n in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "REMOTE_AI_URL", "REMOTE_AI_TOKEN") if not os.getenv(n, "").strip()]
    if missing:
        print("Missing environment variables: " + ", ".join(missing), file=sys.stderr)
        return 2
    from supabase import create_client
    db = create_client(agent.SUPABASE_URL, agent.SUPABASE_SERVICE_ROLE_KEY)
    once = "--once" in sys.argv
    while True:
        try:
            busy = run_one(db)
        except Exception as exc:  # noqa: BLE001 - a network error must not kill the worker
            agent.log.error("Worker error, retrying: %s: %s", type(exc).__name__, exc)
            if once:
                return 1
            time.sleep(agent.POLL_SECONDS)
            continue
        if not busy:
            if once:
                return 0
            time.sleep(agent.POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
