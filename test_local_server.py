"""Self-check for local_server.py and the agent's local mode: temp database, no network."""

import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ptu_local_test_")
os.environ.update(LOCAL_SRM="true", LOCAL_SRM_DB=str(Path(_TMP) / "srm.db"), LOCAL_API_TOKEN="test-token-123456789",
                  WEBHOOK_SHARED_SECRET="shared", META_APP_SECRET="appsecret", META_VERIFY_TOKEN="verify", OPERATOR_NAME="")
for _name in ("INCOMING_DIR", "PROCESSED_DIR", "ARCHIVE_DIR", "FAILED_DIR", "LOG_DIR"):
    os.environ[_name] = str(Path(_TMP) / _name.lower())
os.environ["LEDGER_DB"] = str(Path(_TMP) / "ledger.db")

from fastapi.testclient import TestClient  # noqa: E402

import excel_sync  # noqa: E402
import local_server  # noqa: E402
import microsip_bridge as bridge  # noqa: E402
import recording_agent as agent  # noqa: E402

client = TestClient(local_server.app, base_url="http://127.0.0.1:8000")
AUTH = {"Authorization": "Bearer test-token-123456789"}


def applicants():
    return client.get("/api/applicants", headers=AUTH).json()


class ServerTests(unittest.TestCase):
    def test_token_and_tunnel_guard(self):
        self.assertEqual(client.get("/api/applicants").status_code, 401)
        self.assertEqual(client.get("/api/applicants", headers={**AUTH, "cf-connecting-ip": "1.2.3.4"}).status_code, 404)
        self.assertEqual(client.get("/api/applicants", headers={**AUTH, "host": "evil.example"}).status_code, 404)
        self.assertEqual(client.get("/.env").status_code, 404)

    def test_ai_text_needs_the_token_and_returns_text(self):
        self.assertEqual(client.post("/api/ai", json={"prompt": "hi"}).status_code, 401)
        with mock.patch.object(local_server, "generate_text", return_value="salom"):
            self.assertEqual(client.post("/api/ai", json={"prompt": "hi"}, headers=AUTH).json(), {"text": "salom"})
            self.assertEqual(client.post("/api/ai", json={"prompt": ""}, headers=AUTH).status_code, 400)

    def test_instagram_dedup_normalisation_and_signature(self):
        lead = {"full_name": "Test Person", "phone_number": "90 123-45-67", "program": "MSci Pharmacy", "lead_id": "1"}
        headers = {"X-Webhook-Secret": "shared", "cf-connecting-ip": "1.2.3.4"}
        self.assertEqual(client.post("/webhook/instagram", json=lead).status_code, 401)
        for extra in ("1", "1", "2"):
            self.assertEqual(client.post("/webhook/instagram", json={**lead, "lead_id": extra}, headers=headers).status_code, 200)
        rows = [r for r in applicants() if r["normalized_phone"] == "998901234567"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["phone_number"], rows[0]["know_us"], rows[0]["source"], rows[0]["priority"], rows[0]["stage"]),
                         ("+998901234567", "Instagram Ads", "Instagram Ads", "High", "New Application"))
        self.assertEqual(len(rows[0]["workflow_events"]), 2)  # redelivery adds nothing

        raw = json.dumps({"object": "page", "entry": []}).encode()
        good = "sha256=" + hmac.new(b"appsecret", raw, hashlib.sha256).hexdigest()
        self.assertEqual(client.post("/webhook/instagram", content=raw, headers={"X-Hub-Signature-256": good}).status_code, 200)
        self.assertEqual(client.post("/webhook/instagram", content=raw, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code, 401)
        challenge = client.get("/webhook/instagram?hub.mode=subscribe&hub.verify_token=verify&hub.challenge=42")
        self.assertEqual(challenge.text, "42")

    def test_stale_browser_save_keeps_added_events(self):
        client.put("/api/applicants/x", headers=AUTH, json={"name": "A", "workflow_events": [{"id": "e1"}]})
        client.put("/api/applicants/x", headers=AUTH, json={"name": "B", "workflow_events": []})
        row = next(r for r in applicants() if r["id"] == "x")
        self.assertEqual((row["name"], row["workflow_events"]), ("B", [{"id": "e1"}]))


class AgentLocalModeTests(unittest.TestCase):
    def test_caller_is_created_and_recording_linked_and_scored(self):
        self.assertIsNone(agent.connect_supabase())
        recorded = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
        analysis = agent.normalize_analysis(
            {"qa_score": {"greeting": 90, "needs_discovery": 40, "kb_accuracy": 50, "objection_handling": 30, "next_step": 10,
                          "recovery_script": "Call back"}}, recorded)
        self.assertTrue(analysis["qa_score"]["at_risk"])
        silent = agent.normalize_analysis({"qa_score": {}}, recorded)
        self.assertFalse(silent["qa_score"]["at_risk"])

        caller = bridge.caller_id(Path("call_998935550000_20260501_120000.wav"), recorded)
        report = agent.make_report(Path("a.wav"), "h" * 64, analysis, recorded, "Op")
        report["applicant_match"].update(phone_number=caller, caller_id=True)
        agent.sync_to_supabase(None, report, analysis)
        agent.sync_to_supabase(None, report, analysis)
        rows = [r for r in applicants() if r["normalized_phone"] == "998935550000"]
        calls = [c for c in client.get("/api/calls", headers=AUTH).json() if c["source_hash"] == "h" * 64]
        self.assertEqual((len(rows), len(calls), calls[0]["applicant_row_id"]), (1, 1, rows[0]["id"]))
        self.assertEqual(calls[0]["qa_breakdown"]["recovery_script"], "Call back")

    def test_hook_log_supplies_number_when_file_name_has_none(self):
        bridge.EVENT_LOG = Path(_TMP) / "events.log"
        moment = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
        t = moment.timestamp()
        bridge.EVENT_LOG.write_text(f"{t - 60}\tstart\t901112233\n{t}\tend\t901112233\n", encoding="utf-8")
        self.assertEqual(bridge.caller_id(Path("20260501_115900.mp3"), moment), "998901112233")


class UpgradeTests(unittest.TestCase):
    def test_spoken_or_filename_number_creates_applicant_and_trust_is_kept(self):
        recorded = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
        analysis = agent.normalize_analysis({
            "transcript": "Applicant: WIUT is cheaper",
            "qa_score": {"greeting": 90, "trust_events": [{"type": "trust_drop", "quote": "not sure", "timestamp_sec": 4}],
                         "recovery_messages": {"uz": "a", "ru": "b", "en": "c"}},
        }, recorded)
        qa = analysis["qa_score"]
        self.assertTrue(qa["at_risk"])
        self.assertEqual([e["type"] for e in qa["trust_events"]], ["trust_drop", "competitor"])
        self.assertEqual(qa["recovery_messages"]["ru"], "b")
        self.assertEqual(agent.filename_phone(Path("test_applicant_998907770001.wav")), "998907770001")
        self.assertEqual(agent.filename_phone(Path("call_20260501_120000.wav")), "")
        report = agent.make_report(Path("x.wav"), "s" * 64, analysis, recorded, "Op")
        report["applicant_match"].update(phone_number="998907770002", applicant_name="Spoken Name")
        agent.sync_to_supabase(None, report, analysis)
        row = next(r for r in applicants() if r.get("normalized_phone") == "998907770002")
        self.assertEqual((row["name"], row["last_name"]), ("Spoken", "Name"))
        garbled = agent.make_report(Path("y.wav"), "g" * 64, analysis, recorded, "Op")
        garbled["applicant_match"].update(phone_number="998909100230045")
        agent.sync_to_supabase(None, garbled, analysis)
        self.assertNotIn("998909100230045", [r.get("normalized_phone") for r in applicants()])

    def test_quiet_audio_is_amplified_and_loud_audio_untouched(self):
        from array import array
        quiet, loud = array("h", [0, 100, -200]).tobytes(), array("h", [30000, -30000]).tobytes()
        self.assertEqual(max(array("h", bridge.normalize_gain(quiet))), 2000)  # gain is capped at 20x
        self.assertEqual(bridge.normalize_gain(loud), loud)

    def test_live_whisper(self):
        self.assertEqual(client.post("/api/live-whisper", json={"audio": "aGk="}, headers=AUTH).status_code, 400)
        audio = base64.b64encode(bridge.wav_bytes(b"\0\0" * 100, 16000)).decode()
        answer = {"transcript": "too expensive", "objection": "tuition_fee"}
        with mock.patch.object(local_server, "classify_chunk", return_value=answer):
            self.assertEqual(client.post("/api/live-whisper", json={"audio": audio}, headers=AUTH).json(), answer)
        self.assertEqual(client.get("/api/live-whisper", headers=AUTH).json()["objection"], "tuition_fee")
        self.assertEqual(client.get("/api/live-whisper").status_code, 401)

    def test_round_robin(self):
        with mock.patch.dict(os.environ, OPERATORS="Ali,Vali"):
            got = [local_server.upsert_lead(f"99890888000{i}")[0]["operator_name"] for i in range(4)]
        self.assertEqual(sorted(got), ["Ali", "Ali", "Vali", "Vali"])


class ExcelSyncTests(unittest.TestCase):
    def test_two_way_sync(self):
        import openpyxl
        path = Path(_TMP) / "sync.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["Телефон", "Ism", "Bosqich", "Izoh", "Ota-ona qarori", "Total"])
        sheet.append(["90 555 00 11", "Aziz", "Contacted", "from excel", "rozi", "=1+1"])
        sheet.append(["+998905550011", "Duplicate", "", "", "", ""])
        sheet.append([998905550022, "Laylo", "Admitted", "", "maybe", ""])
        book.save(path)

        def find(phone):
            return next(r for r in applicants() if r.get("normalized_phone") == phone)

        def cells(row):
            current = openpyxl.load_workbook(path).active
            return {h.value: c.value for h, c in zip(current[1], current[row])}

        with mock.patch.dict(os.environ, ONEDRIVE_EXCEL_PATH=str(path)):
            first = excel_sync.sync()
            self.assertEqual((first["error"], first["created"], first["skipped"]), ("", 2, 1))
            aziz = find("998905550011")
            self.assertEqual((aziz["name"], aziz["stage"], aziz["comment"], aziz["parent_status"]),
                             ("Aziz", "Contacted", "from excel", "Approved"))
            self.assertEqual(find("998905550022")["stage"], "New Application")  # document gate
            self.assertEqual(cells(4)["Bosqich"], "New Application")
            self.assertEqual(cells(4)["Ota-ona qarori"], "maybe")  # unreadable text is left alone
            self.assertEqual(cells(2)["Total"], "=1+1")
            self.assertEqual(excel_sync.sync()["written"], 0)  # stable: nothing to do

            local_server.put_row("applicants", {"id": aziz["id"], "comment": "from app", "visit_status": "No-Show",
                                                "callback_date": "2026-05-02T09:00:00+00:00"})
            excel_sync.sync()
            self.assertEqual((cells(2)["Izoh"], cells(2)["Attendance"]), ("from app", "No-Show"))
            self.assertEqual(cells(2)["Callback date"], datetime(2026, 5, 2, 14, 0))  # Tashkent time

            book = openpyxl.load_workbook(path)
            book.active["D2"] = "edited in excel"
            book.save(path)
            excel_sync.sync()
            self.assertEqual(find("998905550011")["comment"], "edited in excel")

            lock = path.with_name("~$" + path.name)
            lock.write_text("x")
            local_server.put_row("applicants", {"id": aziz["id"], "comment": "while locked"})
            self.assertIn("open in Excel", excel_sync.sync()["error"])
            lock.unlink()
            excel_sync.sync()
            self.assertEqual(cells(2)["Izoh"], "while locked")
            self.assertEqual(list(path.parent.glob("*.part")), [])


if __name__ == "__main__":
    unittest.main()
