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
os.environ.update(SUPABASE_URL="", SUPABASE_SERVICE_ROLE_KEY="", LOCAL_SRM="true", LOCAL_SRM_DB=str(Path(_TMP) / "srm.db"), LOCAL_API_TOKEN="test-token-123456789",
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

    def test_telegram_status_needs_token_and_hides_keys(self):
        self.assertEqual(client.get("/api/telegram/status").status_code, 401)
        session = Path(_TMP) / "tg"
        with mock.patch.dict(os.environ, {"TELEGRAM_API_ID": "", "TELEGRAM_API_HASH": "", "TELEGRAM_SESSION_PATH": str(session)}):
            self.assertEqual(client.get("/api/telegram/status", headers=AUTH).json(), {"configured": False, "session": False})
        Path(str(session) + ".session").write_bytes(b"x")
        with mock.patch.dict(os.environ, {"TELEGRAM_API_ID": "123", "TELEGRAM_API_HASH": "secret-hash", "TELEGRAM_SESSION_PATH": str(session)}):
            res = client.get("/api/telegram/status", headers=AUTH)
            self.assertEqual(res.json(), {"configured": True, "session": True})
            self.assertNotIn("secret-hash", res.text)

    def test_ai_text_needs_the_token_and_returns_text(self):
        self.assertEqual(client.post("/api/ai", json={"prompt": "hi"}).status_code, 401)
        with mock.patch.object(local_server.remote_ai_client, "chat", return_value="salom"):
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

    def test_shared_settings_round_trip(self):
        local_server.put_row("settings", {"id": "config", "value": {"compact": True}})
        self.assertEqual(local_server.list_rows("settings")[0]["value"], {"compact": True})

    def test_config_versions_are_append_only(self):
        for table in ("config_versions", "custom_values"):
            self.assertEqual(client.get("/api/" + table, headers=AUTH).status_code, 200)
        self.assertEqual(client.put("/api/config_versions/00000001", json={"doc": {"a": 1}}, headers=AUTH).status_code, 200)
        self.assertEqual(client.put("/api/config_versions/00000001", json={"doc": {"a": 2}}, headers=AUTH).status_code, 409)
        self.assertEqual(client.delete("/api/config_versions/00000001", headers=AUTH).status_code, 422)

    def test_audio_is_served_by_call_id_only_with_the_token(self):
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, "call.wav"), "wb") as handle:
            handle.write(b"RIFFdata")
        local_server.put_call({"source_hash": "a" * 64, "file_name": "..\\..\\call.wav"})
        url = "/api/audio/rec-" + "a" * 24
        with mock.patch.dict(os.environ, {"ARCHIVE_DIR": folder}):
            self.assertEqual(client.get(url).status_code, 401)
            self.assertEqual(client.get(url, headers=AUTH).content, b"RIFFdata")
            self.assertEqual(client.get("/api/audio/rec-none", headers=AUTH).status_code, 404)

    def test_ai_result_and_review_history_cannot_be_rewritten(self):
        local_server.put_call({"source_hash": "b" * 64, "summary": "ai", "qa_score": 40})
        row_id = "rec-" + "b" * 24
        first = {"id": row_id, "ai_original": {"transcript": "ai"}, "review_history": [{"action": "draft"}]}
        local_server.put_row("calls", first)
        saved = local_server.put_row("calls", {"id": row_id, "summary": "forged", "qa_score": 100, "review_status": "approved",
                                              "ai_original": {"transcript": "forged"}, "review_history": [{"action": "approve"}]})
        self.assertEqual((saved["summary"], saved["qa_score"], saved["review_status"]), ("ai", 40, "approved"))
        self.assertEqual(saved["ai_original"], {"transcript": "ai"})
        self.assertEqual([h["action"] for h in saved["review_history"]], ["approve", "draft"])
        self.assertEqual(client.delete("/api/calls/" + row_id, headers=AUTH).status_code, 403)

    def test_call_fills_only_empty_applicant_fields(self):
        row = local_server.put_row("applicants", {"id": "fill-1", "normalized_phone": "", "stage": "Contacted", "faculty_type": "MSci Pharmacy"})
        analysis = {"detected_program": "Business", "education_background": "11th grade",
                    "extracted_next_followup": {"callback_at": "2026-12-25T11:00:00+00:00"}}
        with mock.patch.object(agent, "LOCAL_SRM", True):
            agent.add_applicant_followups(None, row, {"source_hash": "f" * 64}, analysis)
        saved = next(r for r in local_server.list_rows("applicants") if r["id"] == "fill-1")
        self.assertEqual((saved["faculty_type"], saved["where_study"], saved["stage"], saved["callback_date"]),
                         ("MSci Pharmacy", "11th grade", "Callback Scheduled", "2026-12-25T11:00:00+00:00"))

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
        self.assertEqual(bridge.caller_id(Path("vbcable_telegram_20260501_115900.wav"), moment), "")
        self.assertEqual(bridge.caller_id(Path("vbcable_998901112233_20260501_115900.wav"), moment), "")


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

    def test_app_knowledge_base_is_used_for_analysis(self):
        self.assertEqual(client.put("/api/settings/knowledge_base", json={"value": "PUBLISHED"}, headers=AUTH).status_code, 200)
        self.assertEqual(agent.load_knowledge_base(), "PUBLISHED")
        local_server.delete_row("settings", "knowledge_base")
        self.assertIn("PTU", agent.load_knowledge_base())

    def test_report_keeps_the_link_made_by_staff(self):
        local_server.put_call({"source_hash": "c" * 64, "processing_status": "analysing"})
        local_server.put_row("calls", {"id": "rec-" + "c" * 24, "applicant_row_id": "chosen"})
        local_server.put_call({"source_hash": "c" * 64, "processing_status": "completed", "applicant_row_id": None})
        row = next(r for r in local_server.list_rows("calls") if r["source_hash"] == "c" * 64)
        self.assertEqual((row["applicant_row_id"], row["processing_status"]), ("chosen", "completed"))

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

            # staff save another field while the sync is running: both changes must survive
            book = openpyxl.load_workbook(path)
            book.active["D2"] = "edited again"
            book.save(path)
            real_put = local_server.put_row

            def staff_saves_first(table, row):
                real_put("applicants", {"id": row["id"], "ielts_link": "https://example.com/new"})
                return real_put(table, row)

            with mock.patch.object(local_server, "put_row", side_effect=staff_saves_first):
                excel_sync.sync()
            self.assertEqual((find("998905550011")["comment"], find("998905550011")["ielts_link"]), ("edited again", "https://example.com/new"))

            lock = path.with_name("~$" + path.name)
            lock.write_text("x")
            local_server.put_row("applicants", {"id": aziz["id"], "comment": "while locked"})
            self.assertIn("open in Excel", excel_sync.sync()["error"])
            lock.unlink()
            excel_sync.sync()
            self.assertEqual(cells(2)["Izoh"], "while locked")
            self.assertEqual(list(path.parent.glob("*.part")), [])

    def test_cell_values_are_written_raw_and_never_as_formulas(self):
        import openpyxl
        text = "=CMD|' /C calc'!A0"
        self.assertEqual(excel_sync.cell_value("comment", text), text)  # no literal quote leaks into Excel or the DB
        path = Path(_TMP) / "raw.xlsx"
        book = openpyxl.Workbook()
        book.active.append(["Phone number", "Izoh"])
        book.active.append(["+998905559999"])
        book.save(path)
        local_server.put_row("applicants", {"id": "raw-1", "phone_number": "+998905559999", "normalized_phone": "998905559999", "comment": text})
        with mock.patch.dict(os.environ, ONEDRIVE_EXCEL_PATH=str(path)):
            self.assertEqual(excel_sync.sync()["error"], "")
            excel_sync.sync()  # reading our own text back must not change it
        cells = [c for row in openpyxl.load_workbook(path).active.iter_rows() for c in row if c.value == text]
        self.assertEqual([c.data_type for c in cells], ["s"])
        self.assertEqual(next(r for r in local_server.list_rows("applicants") if r["id"] == "raw-1")["comment"], text)
        local_server.delete_row("applicants", "raw-1")

    def test_stale_save_is_refused_and_shared_phones_are_not_linked(self):
        first = local_server.put_row("applicants", {"id": "v-1", "normalized_phone": "998907776655"})
        local_server.put_row("applicants", {"id": "v-1", "comment": "agent", "base_updated_at": first["updated_at"]})
        with self.assertRaises(local_server.HTTPException):
            local_server.put_row("applicants", {"id": "v-1", "comment": "stale", "base_updated_at": first["updated_at"]})
        self.assertTrue(local_server.phone_in_use("+998 90 777-66-55"))
        local_server.put_row("applicants", {"id": "v-1", "archived": True})
        row, created = local_server.upsert_lead("998907776655")
        self.assertTrue(created)  # archived without merged_into does not swallow the new lead
        for row_id in ("v-1", row["id"]):
            local_server.delete_row("applicants", row_id)


if __name__ == "__main__":
    unittest.main()
