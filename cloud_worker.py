"""Queue worker for cloud mode: claims jobs from Supabase, analyses on the RTX PC, saves. Also answers the website's Copilot. Run it on any PC in the Tailscale network.

    python cloud_worker.py            loop forever
    python cloud_worker.py --once     drain the queue and exit
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import recording_agent as agent

PROMPT_VERSION = "2026-12-local-1"
LEASE_SECONDS = 1800
CHAT_POLL_SECONDS = 2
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


# In-memory only, scoped to the staff member and the exact rendered prompt.
_recent_answers = {}

def progressive_answer(db, row):
    """Stream on this RTX host only. The normal final RPC remains authoritative."""
    import httpx
    import json
    prompt = row["prompt"]
    if (db is None or not prompt.startswith("You are an expert University Admission Call Center Copilot.")
            or os.getenv("REMOTE_AI_URL", "").rstrip("/") not in ("http://localhost:8000", "http://127.0.0.1:8000")):
        return agent.remote_ai_client.chat(prompt)
    payload = {"model": "unicall-local", "messages": [{"role":"user","content":prompt}],
               "stream":True, "think":False, "keep_alive":-1}
    answer, last, writes = "", 0.0, 0
    try:
        with httpx.stream("POST", "http://127.0.0.1:11434/api/chat", json=payload,
                          timeout=90, trust_env=False) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                item = json.loads(line)
                if item.get("error"):
                    break
                answer += item.get("message", {}).get("content", "")
                if item.get("done"):
                    if answer.strip() and item.get("done_reason") != "length":
                        return answer.strip()
                    break
                if answer.strip() and writes < 20 and time.monotonic()-last >= 0.45:
                    try:
                        db.table("ai_requests").update({"reply":answer}, returning="minimal").eq(
                            "id",row["id"]).eq("status","working").execute()
                        writes += 1
                        last = time.monotonic()
                    except Exception:
                        writes = 20  # final answer still travels via finish_ai_request
                        agent.log.warning("Copilot partial updates unavailable")
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return agent.remote_ai_client.chat(prompt)


def fast_answer(row, db=None):
    prompt = row["prompt"]
    if not (row.get("asked_by") and prompt.startswith("You are an expert University Admission Call Center Copilot.")
            and "CALLER QUESTION:" in prompt and "APPLICANT CONTEXT" not in prompt):
        return progressive_answer(db, row)
    key = (row["asked_by"], hashlib.sha256(prompt.encode()).digest())
    now = time.monotonic()
    for old in list(_recent_answers):
        if _recent_answers[old][0] <= now:
            del _recent_answers[old]
    if key in _recent_answers:
        return _recent_answers[key][1]
    reply = progressive_answer(db, row)
    if isinstance(reply, str) and reply.strip() and len(reply) <= 4096:
        if len(_recent_answers) >= 64:
            del _recent_answers[next(iter(_recent_answers))]
        _recent_answers[key] = (time.monotonic() + 300, reply)
    return reply


def answer_one(db) -> bool:
    """Answer one Copilot question (migration 006). False when nobody is waiting."""
    asked = db.rpc("claim_ai_request", {}).execute().data
    if not asked:
        return False
    try:
        ok, reply = True, fast_answer(asked[0], db)
    except Exception as exc:  # noqa: BLE001 - the asker is told; the question is never logged
        ok, reply = False, ""
        agent.log.error("Copilot question failed: %s", type(exc).__name__)
    db.rpc("finish_ai_request", {"p_id": asked[0]["id"], "p_ok": ok, "p_reply": reply}).execute()
    return True


def answer_forever(connect) -> None:
    """Own thread and connection: a long call analysis must not keep staff waiting."""
    active_until = 0.0
    db, down = None, False
    while True:
        try:
            db = db or connect()
            busy = answer_one(db)
            if busy:
                active_until = time.monotonic() + 30
            down = False
        except Exception as exc:  # noqa: BLE001 - network errors pass; log the first, not one every 2 seconds
            if not down:
                agent.log.error("Copilot queue error, retrying: %s: %s", type(exc).__name__, exc)
            db, busy, down = None, False, True
        if not busy:
            delay = 0.25 if time.monotonic() < active_until else CHAT_POLL_SECONDS
            time.sleep(agent.POLL_SECONDS if down else delay)


def main() -> int:
    missing = [n for n in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "REMOTE_AI_URL", "REMOTE_AI_TOKEN") if not os.getenv(n, "").strip()]
    if missing:
        print("Missing environment variables: " + ", ".join(missing), file=sys.stderr)
        return 2
    from supabase import create_client
    db = create_client(agent.SUPABASE_URL, agent.SUPABASE_SERVICE_ROLE_KEY)
    once = "--once" in sys.argv
    if not once:
        threading.Thread(target=answer_forever, daemon=True,
                         args=(lambda: create_client(agent.SUPABASE_URL, agent.SUPABASE_SERVICE_ROLE_KEY),)).start()
        agent.log.info("Worker started: calls and Copilot.")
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
