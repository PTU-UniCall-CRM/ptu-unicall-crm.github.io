"""Manual accuracy evaluation against human-verified references. Reports hold ids and numbers only, never text.

    python eval/run.py export                      approved calls from Supabase -> eval/data/{asr,fields}.jsonl
    python eval/run.py asr eval/data/asr.jsonl     WER / CER, raw and normalized, per language
    python eval/run.py fields eval/data/fields.jsonl   precision / recall / F1 / accuracy per CRM field
    python eval/run.py compress call.wav           size of the 16 kHz AAC comparison copy

asr line:    {"id", "language": "uz|ru|mixed", "verified_transcript", "original_transcript", "candidate_transcript"}
fields line: {"id", "reference": {field: value|null}, "predicted": {field: value|null}}
Set "language" to "mixed" by hand for code-switched calls: the app stores only the main language.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import jiwer

HERE = Path(__file__).resolve().parent
REPORT = HERE / "last_report.json"
APOSTROPHES = str.maketrans({c: "'" for c in "‘’ʻʼ`´"})  # Uzbek o‘ / g‘ is typed many ways
CLASS_FIELDS = ("program", "intent", "admission_status")


def normalize(text: str) -> str:
    """Only what is not a recognition error: Unicode form, case, apostrophe glyph, punctuation, spacing."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(APOSTROPHES)
    text = re.sub(r"\[unclear\]|^\s*(operator|applicant):", " ", text, flags=re.M)
    text = re.sub(r"[^\w\s']", " ", text)
    return " ".join(text.split())


def score_asr(rows: list[dict]) -> dict:
    """Micro-averaged: total errors over total reference units. CER counts characters including single spaces."""
    report: dict = {}
    for language in sorted({r["language"] for r in rows}):
        group = [r for r in rows if r["language"] == language]
        report[language] = {"calls": len(group)}
        for system in ("original", "candidate"):
            usable = [r for r in group if r.get(f"{system}_transcript") is not None and normalize(r["verified_transcript"])]
            if not usable:
                continue
            refs = [r["verified_transcript"] for r in usable]
            hyps = [r[f"{system}_transcript"] for r in usable]
            clean_refs, clean_hyps = [normalize(x) for x in refs], [normalize(x) for x in hyps]
            report[language][system] = {
                "calls": len(usable),
                "wer_raw": round(jiwer.wer(refs, hyps), 4), "cer_raw": round(jiwer.cer(refs, hyps), 4),
                "wer_normalized": round(jiwer.wer(clean_refs, clean_hyps), 4),
                "cer_normalized": round(jiwer.cer(clean_refs, clean_hyps), 4),
            }
    return report


def score_fields(rows: list[dict]) -> dict:
    def clean(value) -> str:
        return normalize(str(value)) if value not in (None, "") else ""

    report: dict = {}
    for name in sorted({k for r in rows for k in {**r["reference"], **r["predicted"]}}):
        pairs = [(clean(r["reference"].get(name)), clean(r["predicted"].get(name))) for r in rows]
        correct = sum(1 for ref, got in pairs if got and got == ref)
        predicted = sum(1 for _, got in pairs if got)
        actual = sum(1 for ref, _ in pairs if ref)
        empty = [got for ref, got in pairs if not ref]
        precision = correct / predicted if predicted else None
        recall = correct / actual if actual else None
        report[name] = {
            "calls": len(pairs), "precision": precision, "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision and recall else (0.0 if predicted and actual else None),
            "accuracy": sum(1 for ref, got in pairs if ref == got) / len(pairs),
            "missing_value_accuracy": sum(1 for got in empty if not got) / len(empty) if empty else None,
            "classification_accuracy": recall if name in CLASS_FIELDS else None,
        }
    return report


def export() -> int:
    sys.path.insert(0, str(HERE.parent))
    import recording_agent as agent

    db = agent.create_client(agent.SUPABASE_URL, agent.SUPABASE_SERVICE_ROLE_KEY)
    rows, start = [], 0
    while True:
        page = db.table("call_recordings").select("id,detected_language,ai_original,human_transcript,final_fields") \
            .eq("review_status", "approved").range(start, start + 999).execute().data
        rows += page
        start += 1000
        if len(page) < 1000:
            break
    out = HERE / "data"
    out.mkdir(exist_ok=True)
    with (out / "asr.jsonl").open("w", encoding="utf-8") as asr, (out / "fields.jsonl").open("w", encoding="utf-8") as fields:
        for r in rows:
            ai = r.get("ai_original") or {}
            language = (r.get("detected_language") or "unknown").lower()
            asr.write(json.dumps({"id": r["id"], "language": language, "verified_transcript": r.get("human_transcript") or "",
                                  "original_transcript": ai.get("transcript"), "candidate_transcript": None}, ensure_ascii=False) + "\n")
            fields.write(json.dumps({"id": r["id"], "reference": r.get("final_fields") or {}, "predicted": ai.get("fields") or {}},
                                    ensure_ascii=False) + "\n")
    print(f"Exported {len(rows)} approved call(s) to {out}. This is personal data: keep it on this PC.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["asr", "fields", "export", "compress"])
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export()
    if not args.file:
        parser.error("a file is required")
    if args.command == "compress":
        sys.path.insert(0, str(HERE.parent))
        import outbox
        import recording_agent as agent

        (HERE / "data").mkdir(exist_ok=True)
        copy = outbox.compress(args.file, HERE / "data" / (args.file.stem + ".16k.m4a"))
        seconds = agent.audio_duration_seconds(args.file) or 0
        for label, path in (("original", args.file), ("16k aac", copy)):
            per_minute = path.stat().st_size / 1024 / (seconds / 60) if seconds else 0
            print(f"{label}: {path.stat().st_size} bytes, {per_minute:.0f} KB per minute")
        return 0
    rows = [json.loads(line) for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]
    result = (score_asr if args.command == "asr" else score_fields)(rows)
    report = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    report[args.command] = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "calls": len(rows), "results": result}
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
